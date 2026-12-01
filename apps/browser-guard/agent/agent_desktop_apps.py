"""Pre-send guard for official AI desktop apps.

The browser extension can read the website composer before Send. These desktop
apps do not load that extension, so this module:

- tracks what is typed in ChatGPT / Claude / Gemini / Google Ask / Copilot /
  DeepSeek / Perplexity desktop windows when the composer is not exposed to UI Automation
- runs the same policy check before Enter or the Send button
- blocks a direct TLS/QUIC bypass (port 443) so those apps can only reach the
  network through the local Guard proxy

Other desktop programs are left alone.
"""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time

from desktop_ai_catalog import (
    DESKTOP_AI_IDE_EXES,
    DESKTOP_AI_MAC_APPS,
    DESKTOP_AI_MAC_BUNDLE_IDS,
    DESKTOP_AI_WIN_EXES,
    DESKTOP_AI_WIN_PATH_SEEDS,
    DESKTOP_AI_WIN_WALK_ROOTS,
    desktop_ai_firewall_basenames,
    desktop_ai_ide_basenames,
)
from guard_platform import IS_MAC, IS_WIN

# Windows-only ctypes symbols. Importing WINFUNCTYPE / wintypes / windll at
# module load crashes macOS Guard (ImportError) and kills PAC + predict.
WINFUNCTYPE = None  # type: ignore
HRESULT = None  # type: ignore
POINTER = None  # type: ignore
Structure = object  # type: ignore
Union = object  # type: ignore
byref = None  # type: ignore
c_int = None  # type: ignore
c_long = None  # type: ignore
c_longlong = None  # type: ignore
c_void_p = None  # type: ignore
cast = None  # type: ignore
sizeof = None  # type: ignore
wstring_at = None  # type: ignore
wintypes = None  # type: ignore
windll = None  # type: ignore

if IS_WIN:
    from ctypes import (  # type: ignore
        WINFUNCTYPE,
        HRESULT,
        POINTER,
        Structure,
        Union,
        byref,
        c_int,
        c_long,
        c_longlong,
        c_void_p,
        cast,
        sizeof,
        wstring_at,
        wintypes,
        windll,
    )

# Official desktop process names. Match is case-insensitive and exact.
_DESKTOP_APPS = dict(DESKTOP_AI_WIN_EXES)
_DESKTOP_MAC_APPS = dict(DESKTOP_AI_MAC_APPS)
_DESKTOP_MAC_BUNDLES = dict(DESKTOP_AI_MAC_BUNDLE_IDS)

# No hardcoded sibling aliases — only domains present in Target Websites apply.
_DESKTOP_HOST_ALIASES: dict[str, tuple[str, ...]] = {}
_SEND_NAMES = {
    "send",
    "send message",
    "send prompt",
    "send msg",
    "submit",
    "submit message",
    "ask",
    "ask chatgpt",
    "send message to claude",
    "send to claude",
    "message claude",
    "reply",
    "send reply",
    "submit message",
    "send a message",
    "talk to copilot",
    "send to copilot",
    "ask copilot",
    "message copilot",
    "ask gemini",
    "send to gemini",
    "ask google",
    "send to google",
    "ask deepseek",
    "send to deepseek",
    "ask perplexity",
    "send to perplexity",
    # ChatGPT / Claude / Copilot desktop aria & tooltip variants
    "send message to chatgpt",
    "submit prompt",
    "send prompt to claude",
    "send prompt to chatgpt",
    "send prompt to copilot",
    "submit to copilot",
}

_RULE_PREFIX = "YP-Raksha desktop "
_CREATE_NO_WINDOW = 0x08000000

_stop_event: threading.Event | None = None
_hook_thread_id = 0
_hooks_installed = False
_firewall_denied = False
_coverage_gap_logged: tuple = ()
_active_rule_names: set[str] = set()
_state_lock = threading.Lock()
_send_rects: list[tuple[int, int, int, int]] = []
_composer_cache = ""
_send_busy = False
# Visual Send OFF overlay for desktop AI chat apps (Apps Monitor ON + Block).
_VISUAL_SEND_LOCK_HOSTS = frozenset({
    "chatgpt.com",
    "chat.openai.com",
    "claude.ai",
    "gemini.google.com",
    "copilot.microsoft.com",
    "chat.deepseek.com",
    "www.perplexity.ai",
    "perplexity.ai",
    "cursor.com",
    "api2.cursor.sh",
    "antigravity.google",
})

# Catalog host ↔ admin Target URL aliases (Cursor API host vs cursor.com, etc.).
_DESKTOP_HOST_ALIAS_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"cursor.com", "www.cursor.com", "api2.cursor.sh", "cursor.sh"}),
    frozenset({"antigravity.google", "www.antigravity.google"}),
    frozenset({"chatgpt.com", "chat.openai.com", "openai.com"}),
    frozenset({"claude.ai", "www.claude.ai", "anthropic.com"}),
    frozenset({"gemini.google.com", "bard.google.com"}),
    # Copilot desktop + wire hosts (Sydney / Substrate / Edge Services) share one Send memory.
    frozenset({
        "copilot.microsoft.com",
        "copilot.cloud.microsoft",
        "copilot.com",
        "sydney.bing.com",
        "substrate.office.com",
        "edgeservices.bing.com",
        "bing.com",
    }),
    frozenset({"www.perplexity.ai", "perplexity.ai"}),
)
_send_visual_lock_state: dict[str, dict] = {}  # host -> {locked, reason, ts}
_send_visual_lock_mu = threading.Lock()
_win_send_overlays: list[int] = []
_mac_send_overlay = None  # AppKit NSWindow (lazy)
_mac_send_overlay_ready = False
_mac_injecting = False
_mac_pending_block_enter = False
# Windows-parity: Enter/Send policy runs on worker — never osascript/_check inside CGEventTap.
_mac_jobs: queue.Queue = queue.Queue()
_mac_send_busy = False

_kb_callback = None
_mouse_callback = None
_kb_hook = None
_mouse_hook = None
_jobs: queue.Queue = queue.Queue()


# Windows UI Automation / hooks ctypes layouts — never evaluate on macOS.
if IS_WIN:

    class GUID(Structure):
        _fields_ = [
            ("Data1", wintypes.DWORD),
            ("Data2", wintypes.WORD),
            ("Data3", wintypes.WORD),
            ("Data4", wintypes.BYTE * 8),
        ]

    class VARIANT_VALUE(Union):
        _fields_ = [
            ("llVal", c_longlong),
            ("lVal", c_long),
            ("bstrVal", c_void_p),
            ("punkVal", c_void_p),
        ]

    class VARIANT(Structure):
        _fields_ = [
            ("vt", wintypes.USHORT),
            ("wReserved1", wintypes.USHORT),
            ("wReserved2", wintypes.USHORT),
            ("wReserved3", wintypes.USHORT),
            ("value", VARIANT_VALUE),
        ]

    class RECT(Structure):
        _fields_ = [
            ("left", c_long),
            ("top", c_long),
            ("right", c_long),
            ("bottom", c_long),
        ]

    class KBDLLHOOKSTRUCT(Structure):
        _fields_ = [
            ("vkCode", wintypes.DWORD),
            ("scanCode", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", c_void_p),
        ]

    class POINT(Structure):
        _fields_ = [("x", c_long), ("y", c_long)]

    class MSLLHOOKSTRUCT(Structure):
        _fields_ = [
            ("pt", POINT),
            ("mouseData", wintypes.DWORD),
            ("flags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", c_void_p),
        ]

    class KEYBDINPUT(Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", c_void_p),
        ]

    class MOUSEINPUT(Structure):
        _fields_ = [
            ("dx", c_long),
            ("dy", c_long),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", c_void_p),
        ]

    class INPUT_UNION(Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", INPUT_UNION)]

    class MSG(Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", POINT),
        ]

    class PROCESSENTRY32W(Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", c_void_p),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]
else:
    GUID = VARIANT_VALUE = VARIANT = RECT = object  # type: ignore
    KBDLLHOOKSTRUCT = POINT = MSLLHOOKSTRUCT = object  # type: ignore
    KEYBDINPUT = MOUSEINPUT = INPUT_UNION = INPUT = MSG = PROCESSENTRY32W = object  # type: ignore


_VT_I4 = 3
_VT_BSTR = 8
_UIA_INVOKE = 10000
_UIA_VALUE = 10002
_UIA_TEXT = 10014
_UIA_BUTTON = 50000
_UIA_EDIT = 50004
_UIA_HYPERLINK = 50005
_UIA_CUSTOM = 50025
_UIA_DOCUMENT = 50030
_UIA_SPLITBUTTON = 50031
_UIA_NAME = 30005
_UIA_CONTROL_TYPE = 30003
_UIA_VALUE_VALUE = 30045
# ChatGPT desktop sometimes exposes Send as Custom / SplitButton / Hyperlink, not Button.
_SEND_CONTROL_TYPES = frozenset({_UIA_BUTTON, _UIA_CUSTOM, _UIA_SPLITBUTTON, _UIA_HYPERLINK})
_WH_KEYBOARD_LL = 13
_WH_MOUSE_LL = 14
_WM_KEYDOWN = 0x0100
_WM_KEYUP = 0x0101
_WM_SYSKEYDOWN = 0x0104
_WM_SYSKEYUP = 0x0105
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_WM_RBUTTONDOWN = 0x0204
_WM_RBUTTONUP = 0x0205
_WM_QUIT = 0x0012
_LLKHF_UP = 0x80
_LLKHF_INJECTED = 0x10
_LLMHF_INJECTED = 0x01
_VK_RETURN = 0x0D
_VK_SHIFT = 0x10
_VK_MENU = 0x12
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_ABSOLUTE = 0x8000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TH32CS_SNAPPROCESS = 0x00000002

_CLSCTX_INPROC_SERVER = 1
_COINIT_APARTMENTTHREADED = 2

_pid_names: dict[int, str] = {}
_swallow_enter_up = False
_swallow_click_up = False


def is_send_button_name(name: str) -> bool:
    """True for composer Send on ChatGPT / Claude / Gemini / Copilot / DeepSeek / …"""
    cleaned = " ".join((name or "").strip().lower().split())
    # Copilot/Claude often ship long AX labels; 48 chars dropped real Send buttons.
    if not cleaned or "feedback" in cleaned or len(cleaned) > 96:
        return False
    if cleaned in _SEND_NAMES:
        return True
    # Desktop apps label Send as "Send message", "Send to Claude", aria "Send", etc.
    if cleaned.startswith("send ") and "feedback" not in cleaned:
        return True
    if cleaned.startswith("submit ") and "feedback" not in cleaned:
        return True
    if cleaned.startswith("ask ") and any(
        brand in cleaned
        for brand in ("chatgpt", "claude", "gemini", "google", "copilot", "deepseek", "perplexity", "cursor", "antigravity")
    ):
        return True
    return False


def _window_title(hwnd: int) -> str:
    if not hwnd:
        return ""
    try:
        buf = (wintypes.WCHAR * 512)()
        windll.user32.GetWindowTextW(hwnd, buf, 512)
        return buf.value.strip()
    except Exception:
        return ""


_GENERIC_DOMAIN_LABELS = frozenset(
    {
        "www", "com", "ai", "app", "io", "co", "net", "org", "gov", "edu",
        "google", "microsoft", "openai", "anthropic", "chat", "api", "cdn",
        "static", "assets", "cloud", "azure", "aws", "vercel", "web",
    }
)


def _domain_match_labels(host: str) -> list[str]:
    """Meaningful labels from a Target host (e.g. chat.deepseek.com → deepseek, chat.deepseek.com)."""
    tn = _normalize_dom(host)
    if not tn:
        return []
    labels = [tn]
    for p in tn.split("."):
        if p and p not in _GENERIC_DOMAIN_LABELS and len(p) >= 3 and p not in labels:
            labels.append(p)
    return labels


def _desktop_host_candidates(host: str) -> set[str]:
    """Expand catalog/API hosts to admin Target aliases (cursor.com ↔ api2.cursor.sh)."""
    primary = _normalize_dom(host)
    out: set[str] = set()
    if primary:
        out.add(primary)
        if primary.startswith("www."):
            out.add(primary[4:])
        else:
            out.add("www." + primary)
    for group in _DESKTOP_HOST_ALIAS_GROUPS:
        if primary in group or any(
            primary.endswith("." + g) or g.endswith("." + primary) for g in group if primary
        ):
            out |= set(group)
    return out


def _require_apps_monitor(pair: tuple[str, str] | None) -> tuple[str, str] | None:
    """Desktop app identity is returned ONLY when Target → Apps Monitor is ON for that host.

    Apps Monitor OFF ⇒ do not monitor that desktop app (no predict / clipboard / send lock).
    Browser Monitoring / Block Website stay independent of this gate.
    """
    if not pair:
        return None
    host = (pair[0] or "").strip()
    if not host:
        return None
    if not _desktop_target_active(host):
        return None
    primary = _normalize_dom(host)
    try:
        from agent_extension import apps_monitor_hosts, host_monitored

        targets = list(apps_monitor_hosts() or [])
        # Prefer exact admin Target spelling (stable — never depend on set iteration order).
        for t in targets:
            raw = str(t or "").strip().lower().lstrip("*.")
            if not raw:
                continue
            if _normalize_dom(raw) == primary:
                # Keep bare host identity (strip www.) so catalog + Target agree.
                bare = raw[4:] if raw.startswith("www.") else raw
                return (bare, f"https://{bare}/")
        # Catalog primary when any alias is monitored (API sibling → admin host).
        if host_monitored(primary, targets) or host_monitored(host, targets):
            return (primary, pair[1] if _normalize_dom(pair[0]) == primary else f"https://{primary}/")
        matched = [
            c for c in _desktop_host_candidates(host) if host_monitored(c, targets)
        ]
        if matched:
            matched.sort(
                key=lambda c: (
                    0 if _normalize_dom(c) == primary else 1,
                    0 if not str(c).startswith("www.") else 1,
                    len(str(c)),
                )
            )
            cand = _normalize_dom(matched[0]) or matched[0]
            return (cand, f"https://{cand}/")
    except Exception:
        pass
    return (primary, pair[1] if _normalize_dom(pair[0]) == primary else f"https://{primary}/")


def _apps_monitor_match_text(text: str) -> tuple[str, str] | None:
    """Map window title / exe stem / platform label → Apps Monitor Target (host, url).

    Any URL added under Target Websites with Apps Monitor ON is eligible — not only
    the hardcoded ChatGPT/Claude/Gemini/DeepSeek list.
    """
    hay = " ".join((text or "").lower().replace("_", " ").replace("-", " ").split())
    if not hay:
        return None
    # "Google Ask" / "Ask Google" never contain "gemini" — alias to Gemini before scoring.
    # ("google" alone is a generic TLD label and must not steal gemini.google.com.)
    # Only when gemini.google.com has Apps Monitor ON (never bypass the toggle).
    if any(tok in hay for tok in ("google ask", "ask google", "gemini ask", "google gemini")):
        gem = _DESKTOP_APPS.get("gemini.exe")
        if gem and _desktop_target_active(gem[0]):
            return gem
    try:
        from agent_extension import apps_monitor_hosts, domain_platform_map
    except Exception:
        return None
    targets = list(apps_monitor_hosts() or [])
    if not targets:
        return None
    platforms = {}
    try:
        platforms = domain_platform_map() or {}
    except Exception:
        platforms = {}
    best_host = ""
    best_score = 0
    for t in targets:
        tn = _normalize_dom(str(t or ""))
        if not tn:
            continue
        score = 0
        for lab in _domain_match_labels(tn):
            if lab in hay or hay in lab:
                score = max(score, len(lab))
        plat = str(platforms.get(tn) or platforms.get(str(t) or "") or "").strip().lower()
        if plat:
            plat_l = " ".join(plat.replace("_", " ").replace("-", " ").split())
            if plat_l and (plat_l in hay or hay in plat_l or any(tok and tok in hay for tok in plat_l.split() if len(tok) >= 3)):
                score = max(score, len(plat_l))
        if score > best_score:
            best_score = score
            best_host = tn
    if best_host and best_score >= 3:
        return (best_host, f"https://{best_host}/")
    return None


def desktop_app_for_process(basename: str, hwnd: int = 0) -> tuple[str, str] | None:
    """Return (host, url) for a known desktop AI exe OR any Apps Monitor Target match.

    Hardcoded ChatGPT/Claude/… map is a fast path. Anything else (new AI desktop app,
    WebView2 shell, custom Electron build) resolves from Target Websites → Apps Monitor.
    Always gated: Apps Monitor OFF for that host ⇒ returns None (do not monitor).
    """
    base = (basename or "").strip().lower()
    if not base:
        return None
    h = 0
    title = ""
    try:
        h = hwnd or (windll.user32.GetForegroundWindow() if IS_WIN else 0)
        title = _window_title(h) if h else ""
    except Exception:
        title = ""

    # 1. Exact map in _DESKTOP_APPS (still requires Apps Monitor ON for that host).
    # If catalog host ≠ Target URL (legacy api2.cursor.sh), fall through to title/stem match.
    if base in _DESKTOP_APPS:
        hit = _require_apps_monitor(_DESKTOP_APPS[base])
        if hit:
            return hit
        stem = base.replace(".exe", "").replace(".", " ")
        hit = _require_apps_monitor(_apps_monitor_match_text(f"{stem} {title}"))
        if hit:
            return hit
        hit = _require_apps_monitor(_apps_monitor_match_text(stem))
        if hit:
            return hit
        return None

    # 1b. WebView2 / ApplicationFrameHost / RuntimeBroker — match title to Targets
    if base in ("msedgewebview2.exe", "applicationframehost.exe", "runtimebroker.exe"):
        hit = _apps_monitor_match_text(title)
        if hit:
            return _require_apps_monitor(hit)
        # Legacy brand fallbacks — still Apps Monitor gated
        title_l = title.lower()
        # Gemini Ask / Google Ask overlay titles → Gemini (not the Google search launcher)
        if any(
            tok in title_l
            for tok in ("google ask", "ask google", "google gemini", "gemini ask")
        ) or title_l.strip() in ("gemini", "google ask", "ask google"):
            hit_map = _require_apps_monitor(_DESKTOP_APPS.get("gemini.exe"))
            if hit_map:
                return hit_map
        for key, token in (
            ("copilot.exe", "copilot"),
            ("chatgpt.exe", "chatgpt"),
            ("codex.exe", "codex"),
            ("claude.exe", "claude"),
            ("gemini.exe", "gemini"),
            ("googlegemini.exe", "google gemini"),
            ("google.exe", "google app"),
            ("deepseek.exe", "deepseek"),
            ("perplexity.exe", "perplexity"),
            ("cursor.exe", "cursor"),
            ("antigravity.exe", "antigravity"),
        ):
            if token in title_l:
                hit_map = _require_apps_monitor(_DESKTOP_APPS.get(key))
                if hit_map:
                    return hit_map

    # Title-only Gemini Ask (any host process / Electron shell) — Apps Monitor gated
    title_l_all = title.lower()
    if any(
        tok in title_l_all
        for tok in ("google ask", "ask google", "gemini ask", "google gemini")
    ):
        hit_map = _require_apps_monitor(_DESKTOP_APPS.get("gemini.exe"))
        if hit_map:
            return hit_map

    # 2. Dynamic: exe stem / window title / platform_name vs Apps Monitor hosts
    app_stem = base.replace(".exe", "").replace(".", " ")
    hit = _apps_monitor_match_text(f"{app_stem} {title}")
    if hit:
        return _require_apps_monitor(hit)
    # Stem-only pass (poe.exe ↔ poe.com)
    hit = _apps_monitor_match_text(app_stem)
    if hit:
        return _require_apps_monitor(hit)
    return None


def _slot(obj: c_void_p, index: int, restype, *argtypes):
    # HRESULT restype makes ctypes raise and tear down the watcher on a normal miss.
    if restype is HRESULT:
        restype = c_long
    vtbl = cast(cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
    return WINFUNCTYPE(restype, c_void_p, *argtypes)(vtbl[index])


def _release(obj) -> None:
    if not obj:
        return
    try:
        _slot(obj, 2, wintypes.ULONG)(obj)
    except Exception:
        pass


def _guid(text: str) -> GUID:
    value = GUID()
    hr = windll.ole32.CLSIDFromString(text, byref(value))
    if hr != 0:
        raise OSError(f"CLSIDFromString failed for {text}: {hr}")
    return value


def _variant_init() -> VARIANT:
    value = VARIANT()
    windll.oleaut32.VariantInit(byref(value))
    return value


def _variant_clear(value: VARIANT) -> None:
    try:
        windll.oleaut32.VariantClear(byref(value))
    except Exception:
        pass


def _variant_text(value: VARIANT) -> str:
    if value.vt == _VT_BSTR and value.value.bstrVal:
        return wstring_at(value.value.bstrVal) or ""
    return ""


def _variant_int(value: VARIANT) -> int:
    if value.vt == _VT_I4:
        return int(value.value.lVal)
    return 0


# --- Chromium/Electron accessibility wake --------------------------------
# ChatGPT desktop exposes its composer/chips/Send to UI Automation, so file
# predict works there. Claude / Gemini / Copilot / DeepSeek desktop are
# Electron/Chromium wrappers whose web UI stays OUT of the accessibility tree
# until an assistive-tech client asks for it. Sending WM_GETOBJECT/OBJID_CLIENT
# to each "Chrome_RenderWidgetHostHWND" child wakes that tree on demand (the
# same thing screen readers do), so from_hwnd() can then read the composer.
_WM_GETOBJECT = 0x003D
_OBJID_CLIENT = -4  # 0xFFFFFFFC; truncates to OBJID_CLIENT as a DWORD
_SMTO_ABORTIFHUNG = 0x0002
_A11Y_WAKE_MS = 50          # never stall the fast hook path
_A11Y_WAKE_TTL = 10.0       # re-wake a window at most once per 10s
_a11y_woken: dict[int, float] = {}


def _wake_chromium_accessibility(hwnd: int) -> None:
    """Best-effort: ask a Chromium/Electron window to expose its a11y tree.

    Safe to call on any window — non-Chromium ones simply have no matching
    child. Throttled per-hwnd and uses SendMessageTimeout with a short,
    abort-if-hung timeout so it can run from the UIA read path without
    blocking input hooks. Never raises.
    """
    if not hwnd:
        return
    try:
        now = time.monotonic()
        last = _a11y_woken.get(hwnd)
        if last is not None and now - last < _A11Y_WAKE_TTL:
            return
        targets: list[int] = []

        def _child(h, _lp):
            try:
                cls = (wintypes.WCHAR * 64)()
                windll.user32.GetClassNameW(h, cls, 64)
                if (cls.value or "") == "Chrome_RenderWidgetHostHWND":
                    targets.append(int(h))
            except Exception:
                pass
            return True

        cb = WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_child)
        windll.user32.EnumChildWindows(hwnd, cb, 0)

        _a11y_woken[hwnd] = now
        if len(_a11y_woken) > 256:
            _a11y_woken.clear()
        if not targets:
            return
        result = c_void_p(0)
        for child in targets:
            try:
                windll.user32.SendMessageTimeoutW(
                    wintypes.HWND(child),
                    wintypes.UINT(_WM_GETOBJECT),
                    wintypes.WPARAM(0),
                    wintypes.LPARAM(_OBJID_CLIENT),
                    wintypes.UINT(_SMTO_ABORTIFHUNG),
                    wintypes.UINT(_A11Y_WAKE_MS),
                    byref(result),
                )
            except Exception:
                pass
    except Exception:
        pass


class _UIAutomation:
    """Tiny UI Automation client. One instance per thread, after CoInitialize."""

    def __init__(self) -> None:
        windll.ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        clsid = _guid("{ff48dba4-60ef-4201-aa87-54103eef594e}")
        iid = _guid("{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}")
        punk = c_void_p()
        hr = windll.ole32.CoCreateInstance(
            byref(clsid), None, _CLSCTX_INPROC_SERVER, byref(iid), byref(punk)
        )
        if hr != 0 or not punk.value:
            raise OSError(f"UI Automation unavailable ({hr})")
        self.auto = punk
        self.walker = c_void_p()
        hr = _slot(self.auto, 16, HRESULT, POINTER(c_void_p))(self.auto, byref(self.walker))
        if hr != 0 or not self.walker.value:
            raise OSError(f"UI Automation tree walker unavailable ({hr})")

    def root_name(self) -> str:
        root = c_void_p()
        hr = _slot(self.auto, 5, HRESULT, POINTER(c_void_p))(self.auto, byref(root))
        if hr != 0 or not root.value:
            return ""
        try:
            return self.name_of(root)
        finally:
            _release(root)

    def focused(self):
        element = c_void_p()
        hr = _slot(self.auto, 8, HRESULT, POINTER(c_void_p))(self.auto, byref(element))
        if hr != 0 or not element.value:
            return None
        return element

    def from_hwnd(self, hwnd):
        # Electron/Chromium AI desktop apps (Claude, Gemini, …) keep their web UI
        # out of the accessibility tree until asked — wake it before we read.
        _wake_chromium_accessibility(int(hwnd or 0))
        element = c_void_p()
        hr = _slot(self.auto, 6, HRESULT, c_void_p, POINTER(c_void_p))(
            self.auto, hwnd, byref(element)
        )
        if hr != 0 or not element.value:
            return None
        return element

    def _property(self, element, prop_id: int) -> VARIANT:
        value = _variant_init()
        hr = _slot(element, 10, HRESULT, c_int, POINTER(VARIANT))(
            element, prop_id, byref(value)
        )
        if hr != 0:
            _variant_clear(value)
            return _variant_init()
        return value

    def name_of(self, element) -> str:
        value = self._property(element, _UIA_NAME)
        try:
            return _variant_text(value).strip()
        finally:
            _variant_clear(value)

    def control_type(self, element) -> int:
        value = self._property(element, _UIA_CONTROL_TYPE)
        try:
            return _variant_int(value)
        finally:
            _variant_clear(value)

    def value_of(self, element) -> str:
        value = self._property(element, _UIA_VALUE_VALUE)
        try:
            text = _variant_text(value).strip()
        finally:
            _variant_clear(value)
        if text:
            return text
        try:
            pattern = c_void_p()
            hr = _slot(element, 16, HRESULT, c_int, POINTER(c_void_p))(
                element, _UIA_TEXT, byref(pattern)
            )
            if hr != 0 or not pattern.value:
                return ""
            document = c_void_p()
            try:
                hr = _slot(pattern, 7, HRESULT, POINTER(c_void_p))(pattern, byref(document))
                if hr != 0 or not document.value:
                    return ""
                bstr = c_void_p()
                hr = _slot(document, 12, HRESULT, c_int, POINTER(c_void_p))(
                    document, 20000, byref(bstr)
                )
                if hr != 0 or not bstr.value:
                    return ""
                try:
                    return (wstring_at(bstr.value) or "").strip()
                finally:
                    windll.oleaut32.SysFreeString(bstr)
            finally:
                _release(document)
                _release(pattern)
        except Exception:
            return ""

    def rect_of(self, element) -> tuple[int, int, int, int] | None:
        rect = RECT()
        hr = _slot(element, 43, HRESULT, POINTER(RECT))(element, byref(rect))
        if hr != 0 or rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))

    def parent_of(self, element):
        parent = c_void_p()
        hr = _slot(self.walker, 3, HRESULT, c_void_p, POINTER(c_void_p))(
            self.walker, element, byref(parent)
        )
        if hr != 0 or not parent.value:
            return None
        return parent

    def first_child(self, element):
        child = c_void_p()
        hr = _slot(self.walker, 4, HRESULT, c_void_p, POINTER(c_void_p))(
            self.walker, element, byref(child)
        )
        if hr != 0 or not child.value:
            return None
        return child

    def next_sibling(self, element):
        sibling = c_void_p()
        hr = _slot(self.walker, 6, HRESULT, c_void_p, POINTER(c_void_p))(
            self.walker, element, byref(sibling)
        )
        if hr != 0 or not sibling.value:
            return None
        return sibling

    def set_value(self, element, text: str) -> bool:
        pattern = c_void_p()
        hr = _slot(element, 16, HRESULT, c_int, POINTER(c_void_p))(
            element, _UIA_VALUE, byref(pattern)
        )
        if hr != 0 or not pattern.value:
            return False
        allocated = windll.oleaut32.SysAllocString(text or "")
        try:
            hr = _slot(pattern, 3, HRESULT, c_void_p)(pattern, allocated)
            return hr == 0
        finally:
            if allocated:
                windll.oleaut32.SysFreeString(allocated)
            _release(pattern)


# ChatGPT / Claude / Gemini / etc. composer placeholders — never treat as real prompts.
_PLACEHOLDER_PROMPTS = {
    "work with chatgpt",
    "message chatgpt",
    "ask chatgpt",
    "chat with chatgpt",  # ChatGPT desktop/web composer chrome (was logging as real prompts)
    "ask anything",
    "ask me anything",
    "send a message",
    "type a message",
    "write a message",
    "talk with chatgpt",
    "how can i help you today?",
    "how can i help you?",
    "ask claude",
    "talk to claude",
    "message claude",
    "chat with claude",
    "ask gemini",
    "ask google",
    "ask copilot",
    "message copilot",
    "ask perplexity",
    "ask deepseek",
}



# UIA/AX often glues the composer accessible-name onto typed text with NO space:
#   "Chat with ChatGPT613002" / "Chat with ChatGPThoe sre u"
# Strip these prefixes before evaluate/log so Prompt Logs show only user text.
_COMPOSER_UI_PREFIX_RE = re.compile(
    r"(?is)^\s*(?:"
    r"chat\s+with\s+chatgpt|"
    r"talk\s+with\s+chatgpt|"
    r"message\s+chatgpt|"
    r"ask\s+chatgpt|"
    r"work\s+with\s+chatgpt|"
    r"chat\s+with\s+claude|"
    r"talk\s+to\s+claude|"
    r"message\s+claude|"
    r"ask\s+claude|"
    r"ask\s+gemini|"
    r"ask\s+google|"
    r"message\s+copilot|"
    r"ask\s+copilot|"
    r"ask\s+me\s+anything|"
    r"ask\s+anything|"
    r"send\s+a\s+message|"
    r"type\s+a\s+message|"
    r"write\s+a\s+message"
    r")\s*"
)


def _strip_composer_ui_chrome(text: str) -> str:
    """Remove leading composer UI labels glued onto typed text (ChatGPT desktop bug)."""
    t = (text or "").strip()
    if not t:
        return ""
    # Repeat: NameProperty can appear twice in rare UIA scrapes.
    for _ in range(3):
        nxt = _COMPOSER_UI_PREFIX_RE.sub("", t, count=1).strip()
        if nxt == t:
            break
        t = nxt
    return t


def _alias_hosts_for_prompt(host: str) -> list[str]:
    """chatgpt.com / chat.openai.com share one last-sent memory for glue stripping."""
    h = (host or "").strip().lower()
    if not h:
        return []
    out = [h]
    for group in _DESKTOP_HOST_ALIAS_GROUPS:
        if h in group:
            for g in group:
                if g not in out:
                    out.append(g)
            break
    return out


def _latest_sent_for_host(host: str) -> tuple[str, float]:
    """Newest (text, sent_at) across host aliases — glue strip must not miss chat.openai.com."""
    best_text, best_at = "", 0.0
    for h in _alias_hosts_for_prompt(host):
        last, sent_at = _last_sent_prompt.get(h, ("", 0.0))
        at = float(sent_at or 0.0)
        if at >= best_at and (last or "").strip():
            best_text, best_at = (last or "").strip(), at
    return best_text, best_at


def _strip_stale_sent_prefix(host: str, text: str) -> str:
    """Drop a just-sent prompt still sitting in UIA/AX glued onto the NEXT typed text.

    Prompt Logs showed: hiii + how are u → "hiiihow are u", DESKLIVE…+hiii → glued.
    After Send the composer a11y tree often still contains the old string; never let it
    merge into the next Send / Prompt Log row.
    """
    t = (text or "").strip()
    if not t or not host:
        return t
    ls, sent_at = _latest_sent_for_host(host)
    if not ls:
        return t
    now = time.monotonic()
    # Keep stripping while the leftover is clearly the previous Send (UIA lag window).
    if now - float(sent_at or 0.0) > 30.0:
        return t
    typed_after = False
    for h in _alias_hosts_for_prompt(host):
        if float(_mac_last_input_at.get(h) or 0.0) > float(sent_at or 0.0):
            typed_after = True
            break
    # Exact resend of the same prompt after the user typed again → keep for predict.
    # Only blank when UIA is still showing the leftover of the PREVIOUS send.
    if t == ls:
        return t if typed_after else ""
    # Exact prefix glue (no separator): "hiii" + "how are u" → "hiiihow are u"
    # BUT: a short/partial last-send must NEVER eat the next prompt's leading letters.
    # That was the "hiiii" → Prompt Log "iiii" / "613002" → "3002" / "hope" → "e" bug:
    # Mode B often logged a truncated first SEND, then strip treated that stump as glue.
    if t.startswith(ls):
        rest = t[len(ls) :].lstrip(" \t\r\n-–—:|")
        if not rest:
            return "" if not typed_after else t
        # Clear two-prompt glue: previous send is substantial AND remainder looks like a
        # new phrase (space, or new sentence capital), or user has not typed again yet
        # (UIA still showing leftover+new with no fresh key evidence).
        clear_glue = (
            (not typed_after)
            or (" " in rest)
            or (len(ls) >= 4 and (rest[:1].isupper() and ls[-1:].islower()))
            or (len(ls) >= 6 and len(rest) >= 3)
        )
        # Ambiguous short overlap after fresh typing: keep the FULL composer text.
        # (Never treat a longer retype of the same stem as glue — that ate leading letters.)
        if typed_after and len(ls) < 4:
            return t
        if typed_after and len(rest) <= 2 and " " not in t and " " not in ls:
            return t
        if typed_after and _letters_only(t).startswith(_letters_only(ls)) and len(t) > len(ls) and " " not in rest:
            # Retype/extension of the previous prompt stem (e.g. longer same word) — keep full.
            return t
        if clear_glue:
            return rest.strip()
        return t
    # Suffix glue: "how are u" + leftover "okok" → "how are uokok"
    if len(t) > len(ls) and t.endswith(ls) and (typed_after or now - float(sent_at or 0.0) < 20.0):
        head = t[: -len(ls)].rstrip(" \t\r\n-–—:|")
        if head and _usable_prompt(head) and head != ls:
            return head
    # Old prompt embedded at start with a separator the UI inserted.
    for sep in ("\n", "\r\n", " — ", " - ", " | "):
        if t.startswith(ls + sep):
            return t[len(ls) + len(sep) :].strip()
    return t


def _looks_like_transcript(text: str) -> bool:
    """True for chat history / multi-turn dump — never treat as the live composer."""
    t = text or ""
    if t.count("\n") > 25 and len(t) > 3500:
        return True
    if t.count("\n") > 12 and len(t) > 1200:
        return True
    lowered = t.lower()
    if "chatgpt said" in lowered and "you said" in lowered:
        return True
    if "claude said" in lowered or ("human:" in lowered and "assistant:" in lowered):
        return True
    # Two prompts glued: long text with a clear turn break mid-buffer.
    if len(t) > 200 and t.count("\n\n") >= 3:
        return True
    return False


def _letters_only(text: str) -> str:
    """Compare prompts ignoring spaces/punct — key buffer often drops spaces on Windows."""
    return "".join(c for c in (text or "").lower() if c.isalnum())


def _reconcile_composer_texts(typed: str, live: str, host: str = "") -> str:
    """Merge key-buffer + UIA/AX without missing letters or joining two prompts.

    - Live extends typed (IME / missed hook keys) → prefer live (fills gaps).
    - Typed extends live (AX lag) → prefer typed.
    - Live looks like transcript / unrelated → keep typed only.
    - Never concatenate typed+live (that caused \"2 prompts as 1\").
    - Never keep a just-sent prompt glued onto the next typed text (hiii+how are u).
    - Prefer live when it is the same letters with spaces (howareu vs how are u).
    """
    t = _strip_composer_ui_chrome(typed or "")
    l = _strip_composer_ui_chrome(live or "")
    if host:
        t = _strip_stale_sent_prefix(host, t)
        l = _strip_stale_sent_prefix(host, l)
    if t and _is_placeholder_prompt(t):
        t = ""
    if l and (_is_placeholder_prompt(l) or _looks_like_transcript(l) or _is_symbol_or_json_junk(l)):
        l = ""
    if not t and not l:
        return ""
    if not t:
        return l if _usable_prompt(l) else ""
    if not l:
        return t if _usable_prompt(t) else ""
    if t == l:
        return t
    # Same letters, different spacing: Windows LL-hook often drops Space → prefer field.
    lt, ll = _letters_only(t), _letters_only(l)
    if lt and lt == ll and l != t:
        if l.count(" ") > t.count(" ") or (" " in l and " " not in t):
            return l
        if t.count(" ") > l.count(" ") or (" " in t and " " not in l):
            return t
        return l if len(l) >= len(t) else t
    # Missing leading keystroke(s) in one side (hiiiii vs iiiii) — prefer the longer.
    if lt and ll and ll.endswith(lt) and len(ll) > len(lt) and (len(ll) - len(lt)) <= 8:
        if not _looks_like_transcript(l):
            return l
    if lt and ll and lt.endswith(ll) and len(lt) > len(ll) and (len(lt) - len(ll)) <= 8:
        return t
    # Live is typed + a few more chars (missed keystrokes / IME commit).
    if l.startswith(t) and len(l) - len(t) <= 120 and not _looks_like_transcript(l):
        return l
    # Typed is ahead of lagging AX/UIA.
    if t.startswith(l) and len(t) - len(l) <= 120:
        return t
    # Live contains typed but is much longer → chat history scraped; keep typed.
    if t in l and len(l) > len(t) + 40:
        return t
    # UIA still has OLD sent text + NEW typed glued (hiiihow are u). Prefer key buffer
    # only when live actually starts with the last Send (real glue), not space diffs.
    if host and t in l and not l.startswith(t) and len(l) >= len(t):
        ls, _sent_at = _latest_sent_for_host(host)
        if ls and (l.startswith(ls) or l.startswith(ls + t) or (ls + t) == l.replace(" ", "")):
            return t
    # Both present but differ IN THE MIDDLE: the user clicked back and fixed a typo,
    # used Option+Delete / arrow keys, or autocorrect rewrote a word. The key buffer
    # can't replay those edits ("onlly" stayed while the field said "only"), so the
    # field value — what will actually be sent — wins when it is clearly the same
    # message. Unrelated text (another field / transcript) keeps the typed buffer.
    if len(l) <= len(t) + 120 and _same_message(t, l):
        return l
    return t


def _same_message(a: str, b: str) -> bool:
    """True when a and b are edits of one prompt (not two different texts)."""
    import difflib

    if not a or not b:
        return False
    sm = difflib.SequenceMatcher(None, a.lower(), b.lower(), autojunk=False)
    if sm.ratio() >= 0.6:
        return True
    # Missed keystrokes: nearly all of the shorter text appears, in order, in the longer.
    matched = sum(block.size for block in sm.get_matching_blocks())
    return min(len(a), len(b)) >= 4 and matched / min(len(a), len(b)) >= 0.9


def _is_placeholder_prompt(text: str) -> bool:
    # After stripping composer chrome, empty ⇒ placeholder-only (e.g. "Chat with ChatGPT").
    cleaned = " ".join(_strip_composer_ui_chrome(text or "").lower().split())
    if not cleaned:
        return True
    raw = " ".join((text or "").strip().lower().split())
    if raw in _PLACEHOLDER_PROMPTS or cleaned in _PLACEHOLDER_PROMPTS:
        return True
    # Exact short UI chrome labels (not real user input).
    if cleaned.startswith("work with ") and len(cleaned) <= 28:
        return True
    return False


def _is_symbol_or_json_junk(text: str) -> bool:
    """True for empty-file Prompt Log junk like ']},' scraped from JSON/UIA — not a real prompt."""
    t = (text or "").strip()
    if not t:
        return True
    # Pure punctuation / brackets / braces / quotes (ChatGPT wire crumbs in accessibility tree).
    if re.fullmatch(r"[\s\[\]\{\}\(\),:;\"'`\\/<>|=._\-!~@#$%^&*+?]+", t):
        return True
    if len(t) <= 16 and re.fullmatch(r"[\[\]\{\}\(\)\",:.\s\\/_-]+", t):
        return True
    # No letters/digits in any script → not typed chat.
    if not any(c.isalnum() or ord(c) > 127 for c in t):
        return True
    return False


_BARE_URL_RE = re.compile(
    r"(?i)^(?:www\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}(?::\d{2,5})?(?:[/?#]\S*)$"
)
_BARE_HOST_RE = re.compile(
    r"(?i)^(?:www\.)?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$"
)
_NOISE_BARE_HOSTS = (
    "chatgpt.com", "chat.openai.com", "openai.com", "claude.ai", "gemini.google.com",
    "copilot.microsoft.com", "chat.deepseek.com", "perplexity.ai", "raksha.yespanchi.com",
    "yespanchi.com", "google.com", "bing.com",
)


def _looks_like_bare_url(text: str) -> bool:
    """Scheme-less address-bar text ("chatgpt.com/c/…", "raksha.yespanchi.com/x?y") is not a prompt."""
    t = _strip_composer_ui_chrome(text or "")
    if not t or len(t) > 2048 or any(c.isspace() for c in t):
        return False
    if _BARE_URL_RE.match(t):
        return True
    if _BARE_HOST_RE.match(t):
        h = t.lower()
        if h.startswith("www."):
            h = h[4:]
        return h in _NOISE_BARE_HOSTS or any(h.endswith("." + d) for d in _NOISE_BARE_HOSTS)
    return False


def _usable_prompt(text: str) -> bool:
    """True for composer text. Window URLs, placeholders, and chat transcripts are not prompts."""
    cleaned = _strip_composer_ui_chrome(text or "")
    if not cleaned or len(cleaned) > 20000 or _looks_like_transcript(cleaned):
        return False
    if _is_placeholder_prompt(cleaned):
        return False
    if _is_symbol_or_json_junk(cleaned):
        return False
    if _looks_like_bare_url(cleaned):
        return False
    lowered = cleaned.lower()
    if lowered.startswith(("app://", "http://", "https://", "chrome://", "file://")):
        return False
    if " " not in cleaned and ("://" in cleaned or cleaned.endswith(".html")):
        return False
    return True


def apply_edit(current: str, selected: bool, op: str, payload: str = "") -> tuple[str, bool]:
    """Apply one composer edit. Used by the desktop key watcher and tests."""
    if op == "select_all":
        return current, True
    if op == "clear":
        return "", False
    if op == "backspace":
        if selected or not current:
            return "", False
        return current[:-1], False
    if op == "insert":
        base = "" if selected else current
        return base + (payload or ""), False
    return current, selected


def _looks_like_composer(name: str, control_type: int, text: str) -> bool:
    if not _usable_prompt(text):
        return False
    lowered = (name or "").lower()
    named = any(
        token in lowered
        for token in (
            "message", "prompt", "composer", "reply", "chatgpt", "claude", "chat",
            "copilot", "ask",
        )
    )
    if control_type == _UIA_EDIT and (named or not lowered or len(text) < 8000):
        return True
    if control_type == _UIA_DOCUMENT and named and text.count("\n") < 20:
        return True
    return False


def _is_claude_desktop_host(host: str) -> bool:
    """True for Claude Desktop domains only."""
    h = (host or "").strip().lower()
    if h.startswith("www."):
        h = h[4:]
    if not h:
        return False
    return (
        h == "claude.ai"
        or h.endswith(".claude.ai")
        or h == "anthropic.com"
        or h.endswith(".anthropic.com")
    )


def _is_primary_desktop_chat_host(host: str) -> bool:
    """ChatGPT / Claude / Copilot desktop — empty focus must still find the composer."""
    h = (host or "").strip().lower()
    if h.startswith("www."):
        h = h[4:]
    if not h:
        return False
    if _is_claude_desktop_host(h):
        return True
    if h in ("chatgpt.com", "chat.openai.com", "openai.com") or h.endswith(".chatgpt.com") or h.endswith(".openai.com"):
        return True
    if h in (
        "copilot.microsoft.com",
        "copilot.cloud.microsoft",
        "copilot.com",
        "sydney.bing.com",
        "substrate.office.com",
        "edgeservices.bing.com",
    ) or h.endswith(".copilot.microsoft.com") or h.endswith(".copilot.cloud.microsoft"):
        return True
    return False


def _find_composer_in_window(uia: _UIAutomation, hwnd) -> tuple[object | None, str]:
    """Scan HWND for chat composer Edit/Document. Electron apps often leave focus empty."""
    if not hwnd:
        return None, ""
    root = None
    best = None
    best_text = ""
    best_score = -1
    try:
        root = uia.from_hwnd(hwnd)
        if not root:
            return None, ""
        seen = 0
        stack = [(root, 0)]
        root = None
        while stack and seen < 500:
            node, depth = stack.pop()
            seen += 1
            keep = False
            try:
                ctype = uia.control_type(node)
                if ctype in (_UIA_EDIT, _UIA_DOCUMENT):
                    name = uia.name_of(node)
                    text = uia.value_of(node)
                    if _looks_like_composer(name, ctype, text):
                        score = len(text or "")
                        low = (name or "").lower()
                        if any(
                            tok in low
                            for tok in (
                                "message", "prompt", "composer", "claude", "chat",
                                "chatgpt", "copilot", "ask",
                            )
                        ):
                            score += 500
                        if ctype == _UIA_EDIT:
                            score += 50
                        if score > best_score:
                            if best is not None and best is not node:
                                _release(best)
                            best, best_text, best_score = node, text, score
                            keep = True
                if depth < 14:
                    child = uia.first_child(node)
                    kids = []
                    while child is not None and len(kids) < 32:
                        kids.append(child)
                        child = uia.next_sibling(child)
                    for kid in reversed(kids):
                        stack.append((kid, depth + 1))
            except Exception:
                pass
            finally:
                if not keep:
                    try:
                        _release(node)
                    except Exception:
                        pass
        return best, best_text
    except Exception:
        for obj in (best, root):
            if obj is not None:
                try:
                    _release(obj)
                except Exception:
                    pass
        return None, ""


def read_composer(uia: _UIAutomation, hwnd: int = 0, host: str = ""):
    """Return (element, text) for the focused ChatGPT/Claude composer, or (None, '')."""
    element = uia.focused()
    if element:
        current = element
        chosen = None
        chosen_text = ""
        extra = []
        try:
            for _ in range(8):
                name = uia.name_of(current)
                control = uia.control_type(current)
                text = uia.value_of(current)
                if _looks_like_composer(name, control, text):
                    chosen = current
                    chosen_text = text
                    break
                parent = uia.parent_of(current)
                if current is not element:
                    extra.append(current)
                if parent is None:
                    break
                current = parent
            for item in extra:
                if item is not chosen:
                    _release(item)
            if chosen is not None:
                if chosen is not element:
                    _release(element)
                return chosen, chosen_text
            _release(element)
        except Exception:
            try:
                _release(element)
            except Exception:
                pass
            if chosen is not None and chosen is not element:
                try:
                    _release(chosen)
                except Exception:
                    pass

    # ChatGPT / Claude / Copilot desktop: wake Chromium a11y + scan window for composer
    # when focus is empty (Electron often hides the live text box from FocusedElement).
    if hwnd and _is_primary_desktop_chat_host(host):
        try:
            return _find_composer_in_window(uia, hwnd)
        except Exception:
            return None, ""
    return None, ""


def find_send_rects(uia: _UIAutomation, hwnd) -> list[tuple[int, int, int, int]]:
    """Bounding boxes of Send controls in the foreground desktop-app window."""
    root = uia.from_hwnd(hwnd)
    if not root:
        return []
    rects: list[tuple[int, int, int, int]] = []
    seen = 0
    stack = [(root, 0)]
    while stack and seen < 900:
        node, depth = stack.pop()
        seen += 1
        try:
            ctype = uia.control_type(node)
            if ctype in _SEND_CONTROL_TYPES and is_send_button_name(uia.name_of(node)):
                rect = uia.rect_of(node)
                if rect:
                    rects.append(rect)
            if depth < 18:
                child = uia.first_child(node)
                kids = []
                while child is not None and len(kids) < 48:
                    kids.append(child)
                    nxt = uia.next_sibling(child)
                    child = nxt
                for kid in reversed(kids):
                    stack.append((kid, depth + 1))
        finally:
            _release(node)
    return rects


def _visual_send_lock_host(host: str) -> bool:
    """True for ChatGPT / Claude desktop apps (first visual-disable targets)."""
    h = _normalize_dom(host or "")
    if not h:
        return False
    if h in _VISUAL_SEND_LOCK_HOSTS:
        return True
    return any(h == d or h.endswith("." + d) for d in _VISUAL_SEND_LOCK_HOSTS)


def _win_clear_send_overlays() -> None:
    global _win_send_overlays
    if not IS_WIN or not windll:
        _win_send_overlays = []
        return
    for hwnd in list(_win_send_overlays):
        try:
            windll.user32.DestroyWindow(int(hwnd))
        except Exception:
            pass
    _win_send_overlays = []


def _win_show_send_overlays(rects: list[tuple[int, int, int, int]]) -> None:
    """Grey click-blocking overlays on Send button rects (ChatGPT/Claude Win)."""
    global _win_send_overlays
    if not IS_WIN or not windll:
        return
    _win_clear_send_overlays()
    if not rects:
        return
    WS_EX_TOPMOST = 0x00000008
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_LAYERED = 0x00080000
    WS_EX_NOACTIVATE = 0x08000000
    WS_POPUP = 0x80000000
    LWA_ALPHA = 0x2
    HWND_TOPMOST = -1
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    for left, top, right, bottom in rects[:4]:
        w = max(8, int(right) - int(left))
        h = max(8, int(bottom) - int(top))
        try:
            hwnd = windll.user32.CreateWindowExW(
                WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE,
                "Static",
                "YP-Raksha Send Lock",
                WS_POPUP,
                int(left),
                int(top),
                w,
                h,
                None,
                None,
                None,
                None,
            )
            if not hwnd:
                continue
            windll.user32.SetLayeredWindowAttributes(hwnd, 0, 110, LWA_ALPHA)
            windll.user32.SetWindowPos(
                hwnd, HWND_TOPMOST, int(left), int(top), w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW
            )
            _win_send_overlays.append(int(hwnd))
        except Exception:
            pass


_MAC_SEND_APP_TOKENS = (
    "chatgpt",
    "codex",
    "claude",
    "gemini",
    "copilot",
    "deepseek",
    "perplexity",
    "cursor",
    "antigravity",
    "chatbox",
    "jan",
)


def _mac_front_is_desktop_ai_applescript() -> str:
    """AppleScript snippet: return \"\" unless frontmost looks like a desktop AI app."""
    checks = " and ".join(
        f'lowName does not contain "{tok}"' for tok in _MAC_SEND_APP_TOKENS
    )
    return (
        "set frontApp to first application process whose frontmost is true\n"
        "      set appName to name of frontApp as text\n"
        "      set lowName to my toLower(appName)\n"
        f"      if {checks} then return \"\"\n"
    )


def _mac_find_send_rects() -> list[tuple[int, int, int, int]]:
    """Send button rects as (left, top, right, bottom) — Windows `_send_rects` parity.

    ChatGPT / Claude / Copilot Electron nest Send under windows/groups — scan those
    too (top-level `every button of frontApp` alone often misses the composer arrow).
    """
    gate = _mac_front_is_desktop_ai_applescript()
    script = f'''
    tell application "System Events"
      {gate}
      set outList to {{}}
      my collectSend(frontApp, outList, 0)
      set AppleScript's text item delimiters to "|"
      set joined to outList as text
      set AppleScript's text item delimiters to ""
      return joined
    end tell
    on collectSend(el, outList, depth)
      if depth > 4 then return
      try
        set btns to every button of el
        repeat with b in btns
          try
            set n to name of b
            if n is missing value then set n to ""
          on error
            set n to ""
          end try
          try
            set d to description of b
            if d is missing value then set d to ""
          on error
            set d to ""
          end try
          set hay to my toLower(n & " " & d)
          if hay contains "send" or hay contains "submit" or hay contains "ask" then
            if hay does not contain "feedback" then
              try
                set p to position of b
                set s to size of b
                set end of outList to ((item 1 of p) as text) & "," & ((item 2 of p) as text) & "," & ((item 1 of s) as text) & "," & ((item 2 of s) as text)
              end try
            end if
          end if
        end repeat
      end try
      if depth >= 4 then return
      try
        set wins to every window of el
        repeat with w in wins
          my collectSend(w, outList, depth + 1)
        end repeat
      end try
      try
        set grps to every group of el
        repeat with g in grps
          my collectSend(g, outList, depth + 1)
        end repeat
      end try
      try
        set scrolls to every scroll area of el
        repeat with sc in scrolls
          my collectSend(sc, outList, depth + 1)
        end repeat
      end try
    end collectSend
    on toLower(t)
      set s to t as text
      set lowerChars to "abcdefghijklmnopqrstuvwxyz"
      set upperChars to "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
      set out to ""
      repeat with i from 1 to length of s
        set ch to character i of s
        set idx to offset of ch in upperChars
        if idx > 0 then
          set out to out & character idx of lowerChars
        else
          set out to out & ch
        end if
      end repeat
      return out
    end toLower
    '''
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        blob = (r.stdout or "").strip()
        if not blob:
            return []
        rects: list[tuple[int, int, int, int]] = []
        for part in blob.split("|"):
            nums = [x.strip() for x in part.split(",") if x.strip()]
            if len(nums) != 4:
                continue
            try:
                x, y, w, h = (
                    int(float(nums[0])),
                    int(float(nums[1])),
                    int(float(nums[2])),
                    int(float(nums[3])),
                )
            except Exception:
                continue
            if w >= 8 and h >= 8:
                # Store LTRB so `_point_in_rects` / click intercept match Windows.
                rects.append((x, y, x + w, y + h))
        return rects[:4]
    except Exception:
        return []


def _mac_try_ax_disable_send(enabled: bool) -> bool:
    """Best-effort AXEnabled flip on desktop-AI Send (greys the control when supported)."""
    flag = "true" if enabled else "false"
    gate = _mac_front_is_desktop_ai_applescript().replace('return ""', 'return "skip"')
    script = f'''
    tell application "System Events"
      {gate}
      set changed to 0
      try
        set btns to every button of frontApp
        repeat with b in btns
          try
            set n to name of b
            if n is missing value then set n to ""
          on error
            set n to ""
          end try
          try
            set d to description of b
            if d is missing value then set d to ""
          on error
            set d to ""
          end try
          set hay to my toLower(n & " " & d)
          if (hay contains "send" or hay contains "submit" or hay contains "ask") and hay does not contain "feedback" then
            try
              set enabled of b to {flag}
              set changed to changed + 1
            end try
          end if
        end repeat
      end try
      return (changed as text)
    end tell
    on toLower(t)
      set s to t as text
      set lowerChars to "abcdefghijklmnopqrstuvwxyz"
      set upperChars to "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
      set out to ""
      repeat with i from 1 to length of s
        set ch to character i of s
        set idx to offset of ch in upperChars
        if idx > 0 then
          set out to out & character idx of lowerChars
        else
          set out to out & ch
        end if
      end repeat
      return out
    end toLower
    '''
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        out = (r.stdout or "").strip()
        return out.isdigit() and int(out) > 0
    except Exception:
        return False


def _mac_clear_send_overlay() -> None:
    global _mac_send_overlay
    if _mac_send_overlay is None:
        return
    try:
        _mac_send_overlay.orderOut_(None)
        _mac_send_overlay = None
    except Exception:
        _mac_send_overlay = None


def _mac_show_send_overlay(rects: list[tuple[int, int, int, int]]) -> None:
    """Semi-transparent click-blocking panel over Send (all desktop AI apps on Mac)."""
    global _mac_send_overlay, _mac_send_overlay_ready
    if not IS_MAC or not rects:
        _mac_clear_send_overlay()
        return
    try:
        from AppKit import (  # type: ignore
            NSApplication,
            NSColor,
            NSFloatingWindowLevel,
            NSMakeRect,
            NSBorderlessWindowMask,
            NSBackingStoreBuffered,
            NSWindow,
            NSScreen,
        )
        # Ensure a shared app instance exists for window hosting.
        if not _mac_send_overlay_ready:
            try:
                NSApplication.sharedApplication()
            except Exception:
                pass
            _mac_send_overlay_ready = True
        left, top, right, bottom = rects[0]
        x = float(left)
        y = float(top)
        w = float(max(8, int(right) - int(left)))
        h = float(max(8, int(bottom) - int(top)))
        # Screen Y is from top; Cocoa window origin is from bottom.
        screen = NSScreen.mainScreen()
        screen_h = float(screen.frame().size.height) if screen is not None else 900.0
        cocoa_y = screen_h - y - h
        frame = NSMakeRect(x, cocoa_y, w, h)
        if _mac_send_overlay is None:
            win = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                frame,
                NSBorderlessWindowMask,
                NSBackingStoreBuffered,
                False,
            )
            win.setLevel_(NSFloatingWindowLevel)
            win.setOpaque_(False)
            win.setBackgroundColor_(NSColor.colorWithCalibratedWhite_alpha_(0.15, 0.40))
            win.setIgnoresMouseEvents_(False)  # absorb clicks while locked
            win.setCollectionBehavior_(1 << 0)  # can join all spaces lightly
            _mac_send_overlay = win
        else:
            _mac_send_overlay.setFrame_display_(frame, True)
        _mac_send_overlay.orderFrontRegardless()
    except Exception as exc:
        print(f"[Gateway Guard] macOS Send overlay failed: {exc}", flush=True)
        _mac_clear_send_overlay()


def set_desktop_send_visual_locked(host: str, locked: bool, reason: str = "") -> None:
    """Visually disable desktop-AI Send (overlay + best-effort AX/UIA) on Win + Mac."""
    if not _visual_send_lock_host(host):
        return
    h = _normalize_dom(host)
    if IS_MAC and not GUARD_MAC_SEND_LOCK_VISUAL:
        with _send_visual_lock_mu:
            _send_visual_lock_state[h] = {"locked": False, "reason": "", "ts": time.monotonic()}
        return
    with _send_visual_lock_mu:
        prev = _send_visual_lock_state.get(h) or {}
        _send_visual_lock_state[h] = {
            "locked": bool(locked),
            "reason": (reason or prev.get("reason") or "Security Policy") if locked else "",
            "ts": time.monotonic(),
        }
    if locked:
        print(
            f"[Gateway Guard] Desktop Send visual LOCK | {h} | {reason or 'Security Policy'}",
            flush=True,
        )
        if IS_WIN:
            rects: list[tuple[int, int, int, int]] = []
            try:
                with _state_lock:
                    rects = list(_send_rects)
            except Exception:
                rects = []
            if not rects:
                try:
                    basename, hwnd = _foreground()
                    app = desktop_app_for_process(basename, hwnd)
                    if app and _normalize_dom(app[0]) == h:
                        uia = _UIAutomation()
                        rects = find_send_rects(uia, hwnd)
                except Exception:
                    rects = []
            # Empty UIA rects → no grey phantom overlays (Mac skips visual when no rects).
            # Zone + mouse hook still catch Send clicks.
            if rects:
                _win_show_send_overlays(rects)
            else:
                _win_clear_send_overlays()
        elif IS_MAC:
            _mac_try_ax_disable_send(False)
            rects_m: list[tuple[int, int, int, int]] = []
            try:
                with _state_lock:
                    rects_m = list(_send_rects)
            except Exception:
                rects_m = []
            if not rects_m:
                try:
                    rects_m = _mac_refresh_send_rects()
                except Exception:
                    rects_m = []
            if not rects_m:
                rects_m = _mac_find_send_rects()
            _mac_show_send_overlay(rects_m)
    else:
        print(f"[Gateway Guard] Desktop Send visual UNLOCK | {h}", flush=True)
        if IS_WIN:
            _win_clear_send_overlays()
        elif IS_MAC:
            _mac_try_ax_disable_send(True)
            _mac_clear_send_overlay()


def refresh_desktop_send_visual_lock(host: str = "") -> None:
    """Re-assert visual lock while Blocked prompt/file remains (Electron re-enables Send)."""
    targets: list[str] = []
    with _send_visual_lock_mu:
        if host:
            h = _normalize_dom(host)
            st = _send_visual_lock_state.get(h)
            if st and st.get("locked"):
                targets.append(h)
        else:
            for h, st in list(_send_visual_lock_state.items()):
                if st.get("locked"):
                    targets.append(h)
    for h in targets:
        reason = ""
        with _send_visual_lock_mu:
            reason = str((_send_visual_lock_state.get(h) or {}).get("reason") or "")
        set_desktop_send_visual_locked(h, True, reason)


def sync_desktop_send_visual_lock(host: str, *, prompt_blocked: bool = False, file_blocked: bool = False, reason: str = "") -> None:
    """Lock Send when prompt or hard file is blocked; unlock when both clear."""
    if not _visual_send_lock_host(host):
        return
    if prompt_blocked or file_blocked:
        set_desktop_send_visual_locked(host, True, reason or ("File Security Policy" if file_blocked else "Security Policy"))
    else:
        set_desktop_send_visual_locked(host, False, "")


def _process_basename(pid: int) -> str:
    cached = _pid_names.get(pid)
    if cached is not None:
        return cached
    name = ""
    if pid:
        handle = windll.kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            try:
                buf = wintypes.WCHAR * 1024
                path = buf()
                size = wintypes.DWORD(1024)
                if windll.kernel32.QueryFullProcessImageNameW(handle, 0, path, byref(size)):
                    name = os.path.basename(path.value).lower()
            finally:
                windll.kernel32.CloseHandle(handle)
    _pid_names[pid] = name
    if len(_pid_names) > 256:
        _pid_names.clear()
    return name


def _foreground() -> tuple[str, int]:
    if not IS_WIN or not windll or wintypes is None or byref is None:
        return "", 0
    hwnd = windll.user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    windll.user32.GetWindowThreadProcessId(hwnd, byref(pid))
    return _process_basename(int(pid.value)), int(hwnd or 0)


def _is_dialog_window(hwnd: int) -> bool:
    """True for the Windows Open / Save / message dialogs (#32770) an AI app owns.

    Those dialogs run inside ChatGPT.exe / Claude.exe, so the process check alone took
    Enter in the file picker as a chat Send (logged a caption-less FILE SEND on upload).
    """
    if not hwnd:
        return False
    try:
        cls = (wintypes.WCHAR * 64)()
        windll.user32.GetClassNameW(hwnd, cls, 64)
        return (cls.value or "") == "#32770"
    except Exception:
        return False


def _point_in_rects(x: int, y: int, rects: list[tuple[int, int, int, int]]) -> bool:
    for left, top, right, bottom in rects:
        if left - 6 <= x <= right + 6 and top - 6 <= y <= bottom + 6:
            return True
    return False


def _key_down(vk: int) -> bool:
    return bool(windll.user32.GetAsyncKeyState(vk) & 0x8000)


_typed_lock = threading.Lock()
_typed: dict[str, str] = {}
# Text just evaluated on Send, per host: (text, monotonic). The app clears its
# composer a moment AFTER we re-inject Enter; until then the predict loop re-reads
# the old field and used to write it back into the buffer → every later click near
# Send logged the same prompt again ("ui" ×4).
_mac_just_sent: dict[str, tuple[str, float]] = {}
_MAC_JUST_SENT_TTL = 4.0
# Last typed / pasted / edited key per host (monotonic). A keystroke AFTER the last Send means
# the composer holds a NEW prompt — even when its text equals the one just sent (user re-types
# the same prompt a second later). Without this the "stale duplicate" guard dropped that
# second Send: no Prompt Log row and the Enter went through unchecked.
_mac_last_input_at: dict[str, float] = {}
# Last key that really put TEXT into the composer (printable char / paste / delete) per host.
# Evidence that the composer holds a prompt even when AX and the key buffer both read empty.
_mac_last_text_input_at: dict[str, float] = {}
# Last composer text the worker's poll loop read while the app was focused: (text, monotonic).
_mac_polled_text: dict[str, tuple[str, float]] = {}
_MAC_POLLED_TEXT_TTL = 2.5
_mac_unread_notice_at: dict[str, float] = {}
# Cmd/Ctrl + these = page change (T new tab, N new window/chat, R reload, L address bar, W close,
# [ ] back/forward/prev-next tab, 1-9 jump to tab, Tab next tab). F5 reload has no modifier.
_MAC_PAGE_CHANGE_KEYS = frozenset(
    {17, 45, 15, 37, 13, 33, 30, 48, 18, 19, 20, 21, 23, 22, 26, 28, 25, 96}
)


def _mac_note_input(host: str) -> None:
    try:
        _mac_last_input_at[host] = time.monotonic()
    except Exception:
        pass


def _mac_recently_sent(host: str, text: str) -> bool:
    got = _mac_just_sent.get(host)
    if not got or not text:
        return False
    sent, at = got
    if time.monotonic() - at >= _MAC_JUST_SENT_TTL or sent.strip() != text.strip():
        return False
    # Typing / paste after the Send ⇒ a fresh prompt, never a stale leftover of the old one.
    if float(_mac_last_input_at.get(host) or 0.0) > at:
        return False
    return True
_typed_selected: dict[str, bool] = {}
_last_sent_prompt: dict[str, tuple[str, float]] = {}
_last_app_hwnd: dict[str, int] = {}
_staged_app_files: dict[str, list[dict]] = {}
_blocked_app_files: dict[str, list[dict]] = {}
_staged_lock = threading.Lock()
# host -> (monotonic, has_pending) — mouse-hook Send-zone cache (must exist before stage).
_pending_files_cache: dict[str, tuple[float, bool]] = {}
# Last eval_only decision per host — used so Send still Blocks if UIA text is late/empty.
_pending_decision_lock = threading.Lock()
_pending_decision: dict[str, tuple[str, dict]] = {}


# A staged file not sent within this window is stale (removed from the composer, app
# closed, chat abandoned). Same lifetime as the browser upload cache. Without it a file
# attached once was logged on a much later Send as if it had been attached again.
_STAGED_FILE_TTL = 15 * 60.0


def _prune_stale_staged_locked(host: str) -> None:
    bucket = list(_staged_app_files.get(host) or [])
    if not bucket:
        return
    now = time.monotonic()
    fresh = [
        f for f in bucket
        if f.get("scan_pending") or now - float(f.get("staged_at") or now) <= _STAGED_FILE_TTL
    ]
    if len(fresh) != len(bucket):
        dropped = [str(f.get("name") or "attachment") for f in bucket if f not in fresh]
        print(f"[Gateway Guard] Stale staged app files dropped | {host} | {', '.join(dropped)}", flush=True)
    if fresh:
        _staged_app_files[host] = fresh
    else:
        _staged_app_files.pop(host, None)


def _unstage_app_file(host: str, path: str = "", name: str = "") -> bool:
    """Remove one staged file (picked in a dialog, then replaced / not confirmed)."""
    key = (path or "").strip().lower()
    name_l = (name or "").strip().lower()
    if not host or (not key and not name_l):
        return False
    with _staged_lock:
        bucket = list(_staged_app_files.get(host) or [])
        kept = []
        removed = False
        for f in bucket:
            fp = str(f.get("path") or "").strip().lower()
            fn = str(f.get("name") or "").strip().lower()
            if key and fp == key:
                removed = True
                continue
            if name_l and fn == name_l:
                removed = True
                continue
            kept.append(f)
        if not removed:
            return False
        if kept:
            _staged_app_files[host] = kept
        else:
            _staged_app_files.pop(host, None)
    return True


def _staged_name_matches_chip(fname: str, chip: str) -> bool:
    """True when a composer chip label refers to this staged file name (truncated OK)."""
    a = (fname or "").strip().lower()
    b = (chip or "").strip().lower()
    if not a or not b:
        return False
    if a == b:
        return True
    # Chip shows the name without its extension ("mrd" for mrd.pdf) — exact base only.
    if not os.path.splitext(b)[1] and os.path.splitext(a)[0] == b:
        return True
    # Only a TRUNCATED chip may match by prefix: "invoice-TK7….pdf" / "mrd.p..." /
    # "9fc16e7a-…b82...". A full chip name must match exactly — prefix matching made
    # an old Blocked "x.docx" match the new chip "x (1).docx", so the next clean upload
    # was blocked with the previous file's name.
    trunc = re.search(r"(?:…|\.{3})", b)
    if not trunc:
        return False
    head = b[: trunc.start()].strip()
    tail = b[trunc.end():].strip()
    if len(head) < 3:
        return False
    if not a.startswith(head):
        return False
    # "name….pdf" style chip keeps the extension after the ellipsis — it must agree.
    if tail and tail.startswith(".") and not a.endswith(tail):
        return False
    return True


# Same-gesture attach window. Multi-select from ONE Open dialog lands within ~15s.
# Never use a long 180s window on Send — that let old Blocked Invoice ride md.pdf.
_STAGED_SEND_BURST = 12.0
_STAGED_SAME_GESTURE = 15.0


def _newest_attach_burst(staged: list[dict], burst_s: float | None = None) -> list[dict]:
    """Files from the current attach gesture only (never hours-old Project leftovers)."""
    if not staged:
        return []
    # Parallel multi-file predict stamps the same attach_batch — keep the whole set even
    # when large extracts finish minutes apart (time-window alone would drop early files).
    batches = [
        float(f.get("attach_batch"))
        for f in staged
        if f.get("attach_batch") is not None
    ]
    if batches:
        newest_batch = max(batches)
        batch_files = [
            f for f in staged
            if f.get("attach_batch") is not None
            and abs(float(f.get("attach_batch")) - newest_batch) < 1e-9
        ]
        if batch_files:
            return batch_files
    times = [float(f.get("staged_at") or 0) for f in staged]
    newest = max(times)
    oldest = min(times)
    if burst_s is None:
        # One Open-dialog multi-select → all timestamps cluster within SAME_GESTURE.
        # Otherwise only the newest file (tight BURST) — old Blocked cannot tag along.
        if len(staged) > 1 and (newest - oldest) <= _STAGED_SAME_GESTURE:
            burst_s = _STAGED_SAME_GESTURE
        else:
            burst_s = _STAGED_SEND_BURST
    return [
        f for f in staged
        if newest - float(f.get("staged_at") or 0) <= float(burst_s)
    ]


def _drop_staged_not_in(host: str, keep: list[dict], staged: list[dict], reason: str) -> None:
    keep_ids = {id(f) for f in keep}
    keep_names = {(str(f.get("name") or "").strip().lower()) for f in keep}
    keep_paths = {(str(f.get("path") or "").strip().lower()) for f in keep if str(f.get("path") or "").strip()}
    for f in staged:
        if id(f) in keep_ids:
            continue
        nm = str(f.get("name") or "attachment")
        fp = str(f.get("path") or "").strip().lower()
        fn = nm.strip().lower()
        if fn in keep_names or (fp and fp in keep_paths):
            continue
        print(f"[Gateway Guard] Drop stale staged ({reason}) | {host} | {nm}", flush=True)
        try:
            _unstage_app_file(host, str(f.get("path") or ""), str(f.get("name") or ""))
        except Exception:
            pass


def _drop_prior_hard_stops(host: str, keep_paths: set[str] | None = None, keep_names: set[str] | None = None) -> None:
    """Always remove prior Blocked/Redacted not in the current pick (any age)."""
    keep_paths = keep_paths or set()
    keep_names = keep_names or set()
    # A Blocked file STILL in the composer must stay staged — otherwise attaching a
    # second file one-by-one dropped it and the blocked file left on Send unchecked.
    live_chips: list[str] = []
    try:
        live_chips = list(_uia_attachment_names(_UIAutomation(), host) or [])
    except Exception:
        live_chips = []
    live_keep = set(keep_names)
    for c in live_chips:
        if c and str(c).strip():
            live_keep.add(str(c).strip().lower())
    try:
        for f in list(_peek_staged_app_files(host)):
            v = str(f.get("verdict") or "").lower()
            if v not in ("blocked", "redacted"):
                continue
            fp = str(f.get("path") or "").strip().lower()
            fn = str(f.get("name") or "").strip().lower()
            if fp in keep_paths or fn in keep_names:
                continue
            if any(_staged_name_matches_chip(fn, c) for c in live_chips):
                continue
            if not live_chips and host not in _chips_seen_hosts:
                # Cannot see the composer at all — keep it; Send decides from the live form.
                continue
            print(
                f"[Gateway Guard] Drop prior {v} after new attach | {host} | "
                f"{fn or os.path.basename(fp) or 'attachment'}",
                flush=True,
            )
            _unstage_app_file(host, fp, fn)
    except Exception as exc:
        print(f"[Gateway Guard] Prior blocked-stage cleanup failed: {exc}", flush=True)
    # Kill sticky previous-file upload Blocks that are not in this pick / live chips.
    try:
        keep_shas: set[str] = set()
        for f in list(_peek_staged_app_files(host) or []):
            fn = str(f.get("name") or "").strip().lower()
            if fn and (
                fn in live_keep
                or any(_staged_name_matches_chip(fn, k) for k in live_keep)
            ):
                sha = str(f.get("sha256") or "").strip().lower()
                if sha:
                    keep_shas.add(sha)
                live_keep.add(fn)
        _prune_proxy_upload_verdicts(host, keep_names=live_keep, keep_shas=keep_shas)
    except Exception as exc:
        print(f"[Gateway Guard] Prior upload-verdict prune failed: {exc}", flush=True)
    # File-originated sticky Block must not haunt the next prompt after a new attach.
    try:
        with _pending_decision_lock:
            item = _pending_decision.get(host)
            if item and isinstance(item[1], dict) and (item[1].get("violating_files") or []):
                _pending_decision.pop(host, None)
    except Exception:
        pass


def _active_staged_for_send(host: str, uia: _UIAutomation | None, staged: list[dict]) -> list[dict]:
    """Every Send (desktop EXE apps): ONLY files on this Send press — live form, no old cache.

    md.pdf in composer must never surface a previous Invoice-….pdf Blocked predict.
    Project Sources UIA names are ghosts — never trust them over the newest attach.
    """
    if not staged:
        return []

    chips: list[str] = []
    try:
        chips = list(_uia_attachment_names(uia, host) or [])
    except Exception:
        chips = []

    burst = _newest_attach_burst(staged)
    if chips:
        _chips_seen_hosts.add(host)

    if chips:
        # EVERY file that is in the composer right now — whatever order / time it was
        # attached (one-by-one uploads too). Old code kept only the newest attach burst,
        # so file A attached first was never checked when B was attached later.
        live: list[dict] = []
        live_keys: set[str] = set()
        for chip in chips:
            cands = [f for f in staged if _staged_name_matches_chip(str(f.get("name") or ""), chip)]
            if not cands:
                continue
            best = max(cands, key=lambda f: float(f.get("staged_at") or 0))
            k = (str(best.get("path") or "") or str(best.get("name") or "")).strip().lower()
            if k not in live_keys:
                live_keys.add(k)
                live.append(best)
        # Chips the user really attached earlier but whose scan was lost / expired →
        # re-extract now (or fail-closed). Unknown chips (Project Sources) stay ignored.
        missing_known = [
            c for c in chips
            if not any(_staged_name_matches_chip(str(f.get("name") or ""), c) for f in live)
            and _was_attached(host, c)
        ]
        if missing_known:
            app = _host_app(host)
            if app:
                print(
                    f"[Gateway Guard] Send re-check attached file(s) missing scan | {host} | {missing_known!r}",
                    flush=True,
                )
                try:
                    fresh = _ensure_composer_files_staged(host, app[1], uia, live, only_chips=missing_known)
                except Exception as exc:
                    print(f"[Gateway Guard] Send re-check failed: {exc}", flush=True)
                    fresh = live
                live = [
                    f for f in fresh
                    if any(_staged_name_matches_chip(str(f.get("name") or ""), c) for c in chips)
                ]
                staged = _peek_staged_app_files(host)
        if live:
            _drop_staged_not_in(host, live, staged, "not in composer on this Send")
            print(
                f"[Gateway Guard] Send check = live composer file(s) | {host} | "
                f"{[str(f.get('name') or '') for f in live]!r}",
                flush=True,
            )
            return [dict(f) for f in live]
        # Chips are Sources/history ghosts — trust newest burst only right after Open dialog.
        dialog_fresh = (time.monotonic() - float(_last_open_dialog_at.get(host) or 0)) < 4.0
        if burst and dialog_fresh:
            _drop_staged_not_in(host, burst, staged, "Sources chip ghost — use newest attach")
            print(
                f"[Gateway Guard] Send check = newest attach (ignore Sources chips) | {host} | "
                f"{[str(f.get('name') or '') for f in burst]!r} chips={chips!r}",
                flush=True,
            )
            return [dict(f) for f in burst]
        print(
            f"[Gateway Guard] No current upload in staging — clear old cache | {host} | "
            f"chips={chips!r}",
            flush=True,
        )
        _clear_staged_app_files(host)
        return []

    # No composer chips = user removed the file (or never attached). Do NOT keep ghost Invoice.
    # Only allow staged burst if Open dialog closed in the last few seconds (chip UIA lag).
    dialog_fresh = (time.monotonic() - float(_last_open_dialog_at.get(host) or 0)) < 4.0
    # App whose attachment chips UIA cannot read at all (never seen one this session):
    # "no chips" proves nothing, so keep checking the newest attach instead of letting
    # those files leave unchecked. Apps that DO show chips: empty composer = removed.
    unresolved_at = float(_dialog_unresolved_at.get(host) or 0)
    if burst and unresolved_at and unresolved_at > max(float(f.get("staged_at") or 0) for f in burst):
        print(
            f"[Gateway Guard] Send check skips old staged file(s) — newer attach not identified | {host} | "
            f"{[str(f.get('name') or '') for f in burst]!r}",
            flush=True,
        )
        _clear_staged_app_files(host)
        return []
    if burst and not dialog_fresh and host not in _chips_seen_hosts:
        print(
            f"[Gateway Guard] Send check = newest attach (app shows no readable chips) | {host} | "
            f"{[str(f.get('name') or '') for f in burst]!r}",
            flush=True,
        )
        if len(burst) < len(staged):
            _drop_staged_not_in(host, burst, staged, "outside newest attach burst")
        return [dict(f) for f in burst]
    if burst and dialog_fresh:
        if len(burst) < len(staged):
            _drop_staged_not_in(host, burst, staged, "outside newest attach burst")
        print(
            f"[Gateway Guard] Send check = fresh attach (no chips yet) | {host} | "
            f"{[str(f.get('name') or '') for f in burst]!r}",
            flush=True,
        )
        return [dict(f) for f in burst]

    # After a FULL STOP warning, empty/flaky chips must not erase hard verdicts —
    # dismiss+Send used to shrink Blocks until the file went through.
    if _in_hard_stop_hold(host):
        hard = [
            f for f in staged
            if str(f.get("verdict") or "").lower() in ("blocked", "redacted")
        ]
        if hard:
            print(
                f"[Gateway Guard] Empty chips during hard-stop hold — keep Blocked/Redacted | {host} | "
                f"{[str(f.get('name') or '') for f in hard]!r}",
                flush=True,
            )
            if len(hard) < len(staged):
                _drop_staged_not_in(host, hard, staged, "soft files during hard-stop hold")
            return [dict(f) for f in hard]
        print(
            f"[Gateway Guard] Empty chips during hard-stop hold — keep staged set | {host} | "
            f"{[str(f.get('name') or '') for f in staged]!r}",
            flush=True,
        )
        return [dict(f) for f in staged]

    print(
        f"[Gateway Guard] Empty composer — drop stale staged files | {host} | "
        f"{[str(f.get('name') or '') for f in staged]!r}",
        flush=True,
    )
    _clear_staged_app_files(host)
    # Clear proxy Blocks only when chips are proven readable AND empty (user removed
    # files). ChatGPT/Claude often never expose chips — wiping verdicts here let
    # Blocked uploads Send into the app UI.
    if host in _chips_seen_hosts:
        try:
            _clear_proxy_upload_verdicts(host)
        except Exception:
            pass
    return []


def _is_path_staged(host: str, path: str) -> bool:
    key = (path or "").strip().lower()
    with _staged_lock:
        _prune_stale_staged_locked(host)
        return any(str(f.get("path") or "").strip().lower() == key for f in (_staged_app_files.get(host) or []))


# Hosts whose composer attachment chips UIA has read at least once this session.
_chips_seen_hosts: set[str] = set()
# host -> {file name lower: monotonic time} of every file the user attached (for Send
# re-check when a still-attached file's scan was lost / expired). 2h memory, names only.
_attached_history: dict[str, dict[str, float]] = {}
_ATTACHED_HISTORY_TTL = 2 * 60 * 60.0


def _was_attached(host: str, chip: str) -> bool:
    now = time.monotonic()
    hist = _attached_history.get(host) or {}
    return any(
        now - t <= _ATTACHED_HISTORY_TTL and _staged_name_matches_chip(n, chip)
        for n, t in hist.items()
    )


def _stage_app_file(host: str, record: dict, path: str = "") -> None:
    """Thread-safe stage/replace of one imported desktop-app file."""
    if not host or not isinstance(record, dict):
        return
    key = (path or record.get("path") or "").strip()
    record.setdefault("staged_at", time.monotonic())
    _nm = str(record.get("name") or "").strip().lower()
    if _nm and record.get("path"):
        hist = _attached_history.setdefault(host, {})
        hist[_nm] = time.monotonic()
        if len(hist) > 500:
            for old in sorted(hist, key=hist.get)[:100]:
                hist.pop(old, None)
    with _staged_lock:
        _prune_stale_staged_locked(host)
        bucket = list(_staged_app_files.get(host) or [])
        if key:
            bucket = [f for f in bucket if f.get("path") != key]
        else:
            name = str(record.get("name") or "").strip().lower()
            if name:
                bucket = [f for f in bucket if str(f.get("name") or "").strip().lower() != name]
        bucket.append(record)
        _staged_app_files[host] = bucket
    _pending_files_cache.pop(host, None)


def _peek_staged_app_files(host: str, max_wait_s: float = 8.0) -> list[dict]:
    """Wait briefly for in-flight scans, return staged files WITHOUT clearing.

    Enter/Send must not hang forever on a stuck extract — cap the wait.
    """
    deadline = time.monotonic() + max(0.0, float(max_wait_s))
    while True:
        with _staged_lock:
            _prune_stale_staged_locked(host)
            staged = list(_staged_app_files.get(host) or [])
            if not any(f.get("scan_pending") for f in staged):
                return [dict(f) for f in staged]
            if time.monotonic() >= deadline:
                return [dict(f) for f in staged]
        time.sleep(0.05)


def _has_staged_app_files_nowait(host: str) -> bool:
    """Non-blocking: any staged file (scanned OR still scanning) for host.

    Hook/tap-safe. `_peek_staged_app_files` waits for in-flight scans with no
    ceiling — calling it from the CGEventTap / mouse hook froze all input while
    a large PDF was being extracted. A pending scan counts as "has files" so the
    Send is still intercepted; the worker does the blocking wait.
    """
    with _staged_lock:
        _prune_stale_staged_locked(host)
        return bool(_staged_app_files.get(host))


def _clear_staged_app_files(host: str) -> None:
    with _staged_lock:
        _staged_app_files.pop(host, None)
    _pending_files_cache.pop(host, None)


def _take_staged_app_files(host: str) -> list[dict]:
    """Wait briefly for in-flight scans, then take staged files for this Send."""
    staged = _peek_staged_app_files(host)
    _clear_staged_app_files(host)
    return staged


def _is_block_decision(decision: dict | None) -> bool:
    if not isinstance(decision, dict):
        return False
    action = str(decision.get("action") or "").strip().lower()
    return bool(decision.get("blocked")) or action in (
        "blocked",
        "block",
        "verification failed",
        "verification required",
    )


def _remember_pending_decision(host: str, text: str, decision: dict) -> None:
    body = (text or "").strip()
    if not host or not body or not isinstance(decision, dict):
        return
    with _pending_decision_lock:
        _pending_decision[host] = (body, dict(decision))


def _take_pending_decision(host: str, text: str) -> dict | None:
    body = (text or "").strip()
    if not host or not body:
        return None
    with _pending_decision_lock:
        item = _pending_decision.get(host)
        if not item:
            return None
        prev, decision = item
        if prev == body:
            return dict(decision)
        # Stale — composer changed.
        if prev and prev != body:
            _pending_decision.pop(host, None)
    return None


def _clear_pending_decision(host: str) -> None:
    with _pending_decision_lock:
        _pending_decision.pop(host, None)
_replay_until = 0.0
_suppress_enter = 0
_VK_BACK = 0x08
_VK_SPACE = 0x20
_VK_CONTROL = 0x11
_VK_A = 0x41
_VK_C = 0x43
_VK_S = 0x53
_VK_V = 0x56
_VK_X = 0x58
_VK_INSERT = 0x2D
_VK_SNAPSHOT = 0x2C
_VK_LWIN = 0x5B
_VK_RWIN = 0x5C
# Ctrl + T new tab, N new window/chat, R reload, L address bar, W close, Tab next tab,
# 1-9 jump to tab; F5 reload. Page change ⇒ text typed before it is not the next prompt.
_WIN_PAGE_CHANGE_CTRL_VKS = frozenset({0x54, 0x4E, 0x52, 0x4C, 0x57, 0x09, *range(0x31, 0x3A)})
_VK_F5 = 0x74
_gov_log_at: dict[str, float] = {}
# After a screenshot shortcut is eaten, scrub clipboard + kill snip tools briefly.
_screenshot_block_until = 0.0


def typed_prompt(host: str) -> str:
    with _typed_lock:
        return _typed.get(host, "")


def clear_typed(host: str) -> None:
    with _typed_lock:
        for h in _alias_hosts_for_prompt(host) or [host]:
            _typed[h] = ""
            _typed_selected[h] = False


def _remember_sent_prompt(host: str, text: str) -> None:
    """Record last Send on host + aliases so the next prompt cannot glue onto it."""
    body = (text or "").strip()
    if not body or not host:
        return
    now = time.monotonic()
    for h in _alias_hosts_for_prompt(host) or [host]:
        _last_sent_prompt[h] = (body, now)


def _store_typed(host: str, current: str, selected: bool) -> None:
    # Never let a just-sent prompt stay in the key buffer (next keys would append → glue).
    cleaned = _strip_stale_sent_prefix(host, current or "")
    # Block UIA re-seed of the exact leftover for a few seconds after Send.
    if cleaned and host:
        ls, sent_at = _latest_sent_for_host(host)
        if ls and cleaned == ls and time.monotonic() - float(sent_at or 0.0) < 6.0:
            cleaned = ""
    _typed[host] = cleaned
    _typed_selected[host] = selected if cleaned else False


def _clipboard_text() -> str:
    if not windll.user32.OpenClipboard(None):
        return ""
    try:
        handle = windll.user32.GetClipboardData(13)
        if not handle:
            return ""
        ptr = windll.kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return wstring_at(ptr) or ""
        finally:
            windll.kernel32.GlobalUnlock(handle)
    finally:
        windll.user32.CloseClipboard()


def _chars_for_key(vk: int, scan: int) -> str:
    state = (wintypes.BYTE * 256)()
    windll.user32.GetKeyboardState(state)
    out = (wintypes.WCHAR * 8)()
    count = windll.user32.ToUnicode(int(vk), int(scan), state, out, 8, 0)
    if count <= 0:
        return ""
    return "".join(out[i] for i in range(count))


def note_composer_key(host: str, vk: int, scan: int) -> None:
    """Track typing in ChatGPT/Claude. The desktop window does not expose the composer."""
    ctrl = _key_down(_VK_CONTROL)
    alt = _key_down(_VK_MENU)
    shift = _key_down(_VK_SHIFT)
    # New tab / new chat / reload / tab switch: the composer is a different page now — text
    # typed before it must never be merged into (and logged with) the next prompt.
    if (ctrl and vk in _WIN_PAGE_CHANGE_CTRL_VKS) or vk == _VK_F5:
        clear_typed(host)
        return
    # Browser Settings clipboard block — do not seed typed buffer from paste/cut.
    if _clipboard_policy_applies(host):
        if (ctrl and vk in (_VK_C, _VK_V, _VK_X)) or (shift and vk == _VK_INSERT):
            if ctrl and vk == _VK_X:
                with _typed_lock:
                    current = _typed.get(host, "")
                    selected = _typed_selected.get(host, False)
                    if selected:
                        _store_typed(host, *apply_edit(current, selected, "clear"))
            return
    pasted = _clipboard_text() if ctrl and vk == _VK_V else ""
    chars = ""
    if not ctrl and not alt and vk not in (_VK_BACK, _VK_RETURN):
        # LL-hook ToUnicode often returns empty for Space — pin it explicitly.
        if vk == _VK_SPACE:
            chars = " "
        else:
            chars = _chars_for_key(vk, scan)
            if not chars and vk == _VK_SPACE:
                chars = " "
    # Shared Mac+Win key ring — recovers leading letters UIA/host buffer miss (iiiii←hiiiii).
    try:
        if not ctrl and not alt:
            if vk == _VK_BACK:
                _mac_key_ring_push("\b")
            elif chars:
                _mac_key_ring_push(chars)
            elif pasted:
                _mac_key_ring_push(pasted)
    except Exception:
        pass
    with _typed_lock:
        current = _typed.get(host, "")
        selected = _typed_selected.get(host, False)
        if ctrl and vk == _VK_A:
            _store_typed(host, *apply_edit(current, selected, "select_all"))
            return
        if ctrl and vk == _VK_X and selected:
            _store_typed(host, *apply_edit(current, selected, "clear"))
            return
        if ctrl and vk == _VK_V:
            _mac_note_input(host)  # typed/pasted after the last Send ⇒ a NEW prompt
            # Mac parity: real TEXT into composer (paste) — HELD / unread rescue need this.
            try:
                _mac_last_text_input_at[host] = time.monotonic()
            except Exception:
                pass
            _store_typed(host, *apply_edit(current, selected, "insert", pasted))
            return
        if ctrl or alt:
            return
        if vk == _VK_BACK:
            _mac_note_input(host)
            try:
                _mac_last_text_input_at[host] = time.monotonic()
            except Exception:
                pass
            _store_typed(host, *apply_edit(current, selected, "backspace"))
            return
        if vk == _VK_RETURN and _key_down(_VK_SHIFT):
            _mac_note_input(host)
            try:
                _mac_last_text_input_at[host] = time.monotonic()
            except Exception:
                pass
            _store_typed(host, *apply_edit(current, selected, "insert", "\n"))
            return
        if not chars or any(not (ch.isprintable() or ch in "\n\t") for ch in chars):
            return
        _mac_note_input(host)
        try:
            _mac_last_text_input_at[host] = time.monotonic()
        except Exception:
            pass
        _store_typed(host, *apply_edit(current, selected, "insert", chars))


_last_host_send_time: dict[str, float] = {}


def _keyboard_proc(n_code, w_param, l_param):
    global _swallow_enter_up
    if n_code == 0:
        try:
            info = cast(l_param, POINTER(KBDLLHOOKSTRUCT)).contents
            injected = bool(info.flags & _LLKHF_INJECTED)
            # Guard-injected replay (Enter / paste) must ALWAYS pass through directly.
            # Never swallow or intercept injected keys.
            if injected:
                return windll.user32.CallNextHookEx(None, n_code, w_param, l_param)

            key_up = bool(info.flags & _LLKHF_UP) or w_param in (_WM_KEYUP, _WM_SYSKEYUP)
            vk = int(info.vkCode)
            if not injected and key_up and vk == _VK_RETURN and _swallow_enter_up:
                _swallow_enter_up = False
                return 1
            # Keep swallowing screenshot key-ups while a block is active (PrintScreen often
            # finishes capture on key-up / after the down we already ate).
            if (
                not injected
                and key_up
                and time.monotonic() < _screenshot_block_until
                and _is_screenshot_shortcut(vk)
            ):
                return 1
            if key_up:
                return windll.user32.CallNextHookEx(None, n_code, w_param, l_param)

            basename, _hwnd = _foreground()
            # File Open / Save dialog of the AI app: Enter there picks a file, not Send.
            if _is_dialog_window(_hwnd):
                return windll.user32.CallNextHookEx(None, n_code, w_param, l_param)
            app = desktop_app_for_process(basename, _hwnd)
            if app:
                _last_app_hwnd[app[0]] = _hwnd
                host, url = app[0], app[1]
                # If this desktop app corresponds to a blocked website, swallow Enter immediately
                try:
                    from agent_extension import blocked_hosts, host_monitored
                    clean_h = _normalize_dom(host)
                    b_hosts = blocked_hosts()
                    if host_monitored(clean_h, b_hosts) or host_monitored(host, b_hosts):
                        if vk == _VK_RETURN:
                            _swallow_enter_up = True
                            _notify(
                                "YP-Raksha - Application Blocked",
                                f"Access to {clean_h} is blocked by your organization's security policy.",
                                modal=False,
                                timeout_ms=3000,
                                owner_hwnd=_hwnd,
                            )
                            return 1
                except Exception:
                    pass
                # Browser Settings → desktop apps (clipboard / screenshot)
                if _desktop_target_active(host) and _try_block_desktop_governance(host, url, vk):
                    return 1
                # Enter OR Ctrl+Enter = Send in most AI desktop apps (Shift+Enter = newline).
                if (
                    vk == _VK_RETURN
                    and not _key_down(_VK_SHIFT)
                    and not _key_down(_VK_MENU)
                ):
                    # If send inspection is already in flight, drop duplicate Enter immediately!
                    if _send_busy:
                        return 1
                    _swallow_enter_up = True
                    snap_prompt = typed_prompt(host)
                    clear_typed(host)
                    _jobs.put_nowait(("key", host, snap_prompt))
                    return 1
                if vk == _VK_V and _key_down(_VK_CONTROL):
                    threading.Thread(target=_predict_clipboard_files, args=(host, url), daemon=True).start()
                note_composer_key(host, vk, int(info.scanCode))
            elif _is_browser_exe(basename):
                # Web browser without a live extension → EXE Mode B (governance + file DLP).
                bt = _browser_target_for(basename, _hwnd)
                if bt:
                    b_host, b_url = bt
                    try:
                        _mac_browser_pending_flush(b_host)
                    except Exception:
                        pass
                    if vk in _GOV_KEYS and _try_block_desktop_governance(
                        b_host, b_url, vk, policy=_browser_policy, where="website"
                    ):
                        return 1
                    # File paste → same extract+rules as desktop apps (extension OFF).
                    if vk == _VK_V and _key_down(_VK_CONTROL):
                        if _desktop_target_active(b_host) or _browser_site_in_targets(b_host):
                            threading.Thread(
                                target=_predict_clipboard_files,
                                args=(b_host, b_url),
                                daemon=True,
                            ).start()
                    # Mac parity: buffer typed keys on AI Target sites (Mode B). Without this
                    # the first letter(s) were often missing in Prompt Logs (UIA-only read).
                    if _browser_prompt_target(b_host) and not (
                        _key_down(_VK_CONTROL) or _key_down(_VK_MENU)
                    ):
                        note_composer_key(b_host, vk, int(info.scanCode))
                    # Enter/Send with staged files → Guard enforces verdicts (extension OFF).
                    if (
                        vk == _VK_RETURN
                        and not _key_down(_VK_SHIFT)
                        and not _key_down(_VK_MENU)
                        and not _key_down(_VK_CONTROL)
                        and (
                            # Extension OFF: text prompts on AI Target Websites get the
                            # desktop Enter gate too (Block never sent / Redact / Warn).
                            _browser_prompt_target(b_host)
                            or (
                                (_desktop_target_active(b_host) or _browser_site_in_targets(b_host))
                                and (_host_has_pending_files(b_host) or _has_staged_app_files_nowait(b_host))
                            )
                        )
                    ):
                        if _send_busy:
                            return 1
                        _swallow_enter_up = True
                        _last_app_hwnd[b_host] = _hwnd
                        snap_prompt = typed_prompt(b_host)
                        clear_typed(b_host)
                        _jobs.put_nowait(("key", b_host, snap_prompt))
                        return 1
                else:
                    # Tab host not resolved yet — keep first keystrokes (Mac pending parity).
                    if (
                        not _extension_live()
                        and not (_key_down(_VK_CONTROL) or _key_down(_VK_MENU))
                        and vk != _VK_RETURN
                    ):
                        try:
                            note_composer_key("__browser_pending__", vk, int(info.scanCode))
                        except Exception:
                            pass
        except Exception:
            pass
    return windll.user32.CallNextHookEx(None, n_code, w_param, l_param)


def _host_has_pending_files(host: str) -> bool:
    """Files waiting in this app's composer — used to INTERCEPT ChatGPT Send clicks.

    Cached ~1s — runs inside the low-level mouse hook (must stay fast).
    Broad on purpose: Enter always hooks; Send-button clicks only hook when this
    is True (or UIA rects hit). Warning content still uses LIVE-only filters later.
    """
    now = time.monotonic()
    got = _pending_files_cache.get(host)
    if got and now - got[0] < 1.0:
        return got[1]
    has = False
    try:
        has = _has_staged_app_files_nowait(host)
    except Exception:
        has = False
    if not has:
        try:
            # Any hard upload verdict still in TTL → catch the Send click (ChatGPT
            # often has no readable chips; 8s wave here let the arrow-button bypass).
            rows = _proxy_upload_verdicts(host)
            has = any(str(r.get("verdict") or "") in ("Blocked", "Redacted") for r in rows)
            if not has:
                has = bool(rows)  # Allowed/Warned uploads still in composer → intercept too
        except Exception:
            has = False
    _pending_files_cache[host] = (now, has)
    return has


def _send_zone_hit(hwnd: int, x: int, y: int, host: str) -> bool:
    """Treat a click as Send by position when the Send button can't be read by name.

    ChatGPT / Claude / Copilot / Gemini desktop often hide Send from UI Automation.
    Zone must catch the click the same way keyboard Enter is always caught — even when
    the key buffer is empty (ToUnicode miss). False positives (mic/Stop) are OK:
    worker checks then replays if Allowed (Stop is a no-op empty send).
    """
    try:
        rc = wintypes.RECT()
        if not windll.user32.GetWindowRect(hwnd, byref(rc)):
            return False
        left, top, right, bottom = int(rc.left), int(rc.top), int(rc.right), int(rc.bottom)
        w = max(1, right - left)
        h = max(1, bottom - top)
        if not (left <= x <= right and top <= y <= bottom):
            return False
        pending = _host_has_pending_files(host)
        # Wide bottom-right band — Store ChatGPT / Claude / Copilot composer Send is a
        # small blue circle; 30% band still missed on large maximized windows.
        band = max(260, int(h * 0.42)) if pending else max(200, int(h * 0.38))
        x_min = left + int(w * (0.45 if pending else 0.50))
        return y >= bottom - band and x >= x_min
    except Exception:
        return False
    return False


def _hwnd_at_point(x: int, y: int) -> int:
    """Top-level window under the cursor (more reliable than foreground for Send clicks)."""
    try:
        pt = wintypes.POINT(int(x), int(y))
        hwnd = int(windll.user32.WindowFromPoint(pt) or 0)
        if not hwnd:
            return 0
        # Walk to root owner so Store/WebView2 child HWNDs resolve to ChatGPT/Claude/Copilot.
        GA_ROOT = 2
        root = int(windll.user32.GetAncestor(hwnd, GA_ROOT) or 0)
        return root or hwnd
    except Exception:
        return 0


def _process_basename_for_hwnd(hwnd: int) -> str:
    if not hwnd:
        return ""
    try:
        pid = wintypes.DWORD()
        windll.user32.GetWindowThreadProcessId(hwnd, byref(pid))
        return _process_basename(int(pid.value))
    except Exception:
        return ""


def _mouse_proc(n_code, w_param, l_param):
    global _swallow_click_up
    if n_code == 0:
        try:
            info = cast(l_param, POINTER(MSLLHOOKSTRUCT)).contents
            injected = bool(info.flags & _LLMHF_INJECTED)
            if injected:
                return windll.user32.CallNextHookEx(None, n_code, w_param, l_param)
            if not injected and w_param == _WM_LBUTTONUP and _swallow_click_up:
                _swallow_click_up = False
                return 1
            if not injected and w_param in (_WM_RBUTTONDOWN, _WM_RBUTTONUP):
                basename, hwnd = _foreground()
                app = desktop_app_for_process(basename)
                if app and _desktop_target_active(app[0]) and _clipboard_policy_applies(app[0]):
                    gov = _desktop_gov()
                    msg = str(gov.get("clipboard_block_message") or gov.get("governance_block_message") or "")
                    if w_param == _WM_RBUTTONDOWN:
                        _empty_clipboard()
                        _log_desktop_governance(
                            app[0],
                            app[1],
                            "--copy paste [CLIPBOARD RIGHT CLICK / CONTEXT MENU]",
                            "Clipboard Restricted",
                            msg or "Clipboard copying and pasting via mouse right-click is restricted on this AI app by corporate security policy.",
                        )
                    return 1
                bt = _browser_target_for(basename, hwnd) if not app else None
                if bt and _browser_policy("clipboard", bt[0]):
                    gov = _desktop_gov()
                    msg = str(gov.get("clipboard_block_message") or gov.get("governance_block_message") or "")
                    if w_param == _WM_RBUTTONDOWN:
                        _empty_clipboard()
                        _log_desktop_governance(
                            bt[0], bt[1],
                            "--copy paste [CLIPBOARD RIGHT CLICK / CONTEXT MENU]",
                            "Clipboard Restricted",
                            msg or "Copy / paste via right-click is restricted on this website by corporate security policy.",
                            monitor="browser",
                        )
                    return 1
            # Drag start (Explorer → browser OR desktop AI app). Snap Recent for drop predict.
            if not injected and w_param == _WM_LBUTTONDOWN:
                _note_drag_start(int(info.pt.x), int(info.pt.y))
            if not injected and w_param == _WM_LBUTTONUP:
                _dx, _dy = int(info.pt.x), int(info.pt.y)
                _drag_snap = dict(_drag_src)
                _drag_src.update(exe="", at=0.0, recent_snap={})
                # Browser tab with drag-drop policy → cancel drop (EXE fallback).
                if _drop_onto_blocked_browser(_dx, _dy, _drag_snap):
                    return 1
                # Desktop AI app (+ or drag-drop): same extract + Guard Rules predict.
                try:
                    _schedule_desktop_drop_predict(_dx, _dy, _drag_snap)
                except Exception:
                    pass
            if not injected and w_param == _WM_LBUTTONDOWN:
                x, y = int(info.pt.x), int(info.pt.y)
                # Prefer window under cursor (ChatGPT/Claude/Copilot Send), else foreground.
                hwnd = _hwnd_at_point(x, y)
                basename = _process_basename_for_hwnd(hwnd) if hwnd else ""
                if not basename:
                    basename, hwnd = _foreground()
                app = None if _is_dialog_window(hwnd) else desktop_app_for_process(basename, hwnd)
                if app:
                    _last_app_hwnd[app[0]] = hwnd
                    with _state_lock:
                        rects = list(_send_rects)
                    hit = _point_in_rects(x, y, rects)
                    # Fallback when the app hides its Send button from UI Automation
                    # (ChatGPT / Claude / Copilot desktop): bottom-right composer zone.
                    if not hit and hwnd:
                        hit = _send_zone_hit(hwnd, x, y, app[0])
                    if hit:
                        if _send_busy:
                            return 1
                        _swallow_click_up = True
                        snap_prompt = typed_prompt(app[0])
                        clear_typed(app[0])
                        print(
                            f"[Gateway Guard] Desktop Send click intercepted | {app[0]} | "
                            f"snap_chars={len((snap_prompt or '').strip())} xy=({x},{y})",
                            flush=True,
                        )
                        _jobs.put_nowait(("click", x, y, app[0], snap_prompt))
                        return 1
                # Mode B browser (extension OFF): Send click on Target chat = same as Enter.
                elif not _extension_live() and hwnd and not _is_dialog_window(hwnd):
                    bt = _browser_target_for(basename, hwnd) if _is_browser_exe(basename) else None
                    if bt and _browser_prompt_target(bt[0]):
                        hit_b = False
                        try:
                            with _state_lock:
                                hit_b = _point_in_rects(x, y, list(_send_rects))
                        except Exception:
                            hit_b = False
                        if not hit_b:
                            hit_b = _send_zone_hit(hwnd, x, y, bt[0])
                        if hit_b:
                            if _send_busy:
                                return 1
                            _swallow_click_up = True
                            snap_b = typed_prompt(bt[0])
                            clear_typed(bt[0])
                            _last_app_hwnd[bt[0]] = hwnd
                            print(
                                f"[Gateway Guard] Browser Send click intercepted (Mode B) | {bt[0]} | "
                                f"snap_chars={len((snap_b or '').strip())}",
                                flush=True,
                            )
                            _jobs.put_nowait(("click", x, y, bt[0], snap_b))
                            return 1
        except Exception as exc:
            print(f"[Gateway Guard WARNING] Desktop mouse hook: {exc}", flush=True)
    return windll.user32.CallNextHookEx(None, n_code, w_param, l_param)


def _scan_for(vk: int) -> int:
    """Hardware scan code for a VK. Chromium/Electron apps (ChatGPT.exe) build
    KeyboardEvent.code from the scan code — wScan=0 gives code="" and the
    composer ignores the replayed Enter, so an Allowed prompt never sends."""
    try:
        return int(windll.user32.MapVirtualKeyW(int(vk), 0)) & 0xFFFF
    except Exception:
        return 0


def _replay_enter() -> None:
    global _replay_until
    _replay_until = time.monotonic() + 0.4
    sc = _scan_for(_VK_RETURN)
    down = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_RETURN, wScan=sc))
    up = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_RETURN, wScan=sc, dwFlags=_KEYEVENTF_KEYUP))
    batch = (INPUT * 2)(down, up)
    windll.user32.SendInput(2, batch, sizeof(INPUT))


def _replay_click(x: int, y: int) -> None:
    width = windll.user32.GetSystemMetrics(0) or 1
    height = windll.user32.GetSystemMetrics(1) or 1
    ax = int(x * 65535 / max(width - 1, 1))
    ay = int(y * 65535 / max(height - 1, 1))
    flags = _MOUSEEVENTF_LEFTDOWN | _MOUSEEVENTF_ABSOLUTE
    down = INPUT(type=_INPUT_MOUSE, mi=MOUSEINPUT(dx=ax, dy=ay, dwFlags=flags))
    up = INPUT(
        type=_INPUT_MOUSE,
        mi=MOUSEINPUT(dx=ax, dy=ay, dwFlags=_MOUSEEVENTF_LEFTUP | _MOUSEEVENTF_ABSOLUTE),
    )
    batch = (INPUT * 2)(down, up)
    windll.user32.SendInput(2, batch, sizeof(INPUT))


_last_notify_time: dict[str, float] = {}


_APP_NAMES = {
    "chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT", "claude.ai": "Claude",
    "gemini.google.com": "Gemini", "www.google.com": "Google Ask", "google.com": "Google Ask",
    "copilot.microsoft.com": "Microsoft Copilot",
    "chat.deepseek.com": "DeepSeek", "perplexity.ai": "Perplexity", "www.perplexity.ai": "Perplexity",
}


def _detailed_notice(kind: str, host: str = "", rule: str = "", reason: str = "", prompt: str = "", files: str = "") -> str:
    """Short, clean pop-up text: what happened, where/which rule, why, what to do.

    kind: block | warn | redact | file | site | corporate | governance | redact_fail
    Same text as browser-site popups (guard_platform.guard_notice_text).
    """
    from guard_platform import guard_notice_text

    return guard_notice_text(kind, host, rule, reason, files)


def _mac_applescript_str(s: str, limit: int = 500) -> str:
    """Escape text for AppleScript double-quoted strings (single-line / notification)."""
    t = (s or "")[: max(1, int(limit))]
    return (
        t.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("\t", " ")
    )


def _mac_dialog_body_expr(text: str, limit: int = 1800) -> str:
    """AppleScript expression for multiline dialog body (Windows MessageBox newline parity)."""
    raw = (text or "")[: max(1, int(limit))]
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines:
        lines = [""]
    parts: list[str] = []
    for line in lines[:40]:
        esc = (
            line.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\t", " ")
        )
        parts.append(f'"{esc}"')
    if len(parts) == 1:
        return parts[0]
    return " & return & ".join(parts)


_mac_hud_proc = None
_mac_hud_lock = threading.Lock()


def _notice_kind(title: str, message: str) -> str:
    """block | redact | warn — one colour per outcome, same on every app/site."""
    t = (title or "").lower()
    if "redact" in t and "fail" not in t:
        return "redact"
    if "warn" in t:
        return "warn"
    return "block"


def _mac_show_hud(title: str, message: str, kind: str, t_ms: int = 0) -> bool:
    """YP-Raksha popup (macOS) — shared with the proxy so every app and every site
    shows the SAME single warning (✕ + auto-close, one on screen at a time).
    `t_ms` is ignored: one duration everywhere (guard_platform.GUARD_POPUP_SECONDS)."""
    with _mac_hud_lock:
        from guard_platform import show_guard_popup

        return show_guard_popup(title, message, kind)


def _notify(
    title: str,
    text: str,
    modal: bool = True,
    timeout_ms: int = 0,
    owner_hwnd: int = 0,
    send_dialog: bool = False,
) -> None:
    """Native alert — same model on Windows and macOS.

    Windows: MessageBoxTimeoutW (icon + timeout + optional owner HWND).
    macOS: timed display dialog (same title/body/timeout/icon rules). Notification
    Center is optional only — dialog is the real UX so Focus cannot hide Block/Warn.

    One Send can hit agent + MitM + sticky predict within ms — Mac HUD replaces;
    Windows must share guard_popup_recent stamp or MessageBoxes stack 2–4 deep.
    """
    message = (text or "Blocked by company security policy.").strip()[:1800]
    safe_title = (title or "YP-Raksha").strip()
    print(f"[Gateway Guard] {safe_title}: {message.splitlines()[0] if message else ''}", flush=True)

    # Cross-process: agent EXE + MitM worker (Win+Mac stamp file).
    # Claim stamp FIRST so parallel Block paths cannot stack MessageBoxes.
    try:
        from guard_platform import guard_popup_recent, mark_guard_popup_shown

        if guard_popup_recent(8.0):
            return
        mark_guard_popup_shown()
    except Exception:
        mark_guard_popup_shown = None  # type: ignore

    now = time.monotonic()
    key = f"{safe_title}|{message[:80]}"
    # Modal Blocks used to skip dedupe → 2–4 stacked Win MessageBoxes for one Pin.
    ttl = 8.0 if modal else 1.2
    if now - _last_notify_time.get(key, 0) < ttl:
        return
    _last_notify_time[key] = now
    if len(_last_notify_time) > 64:
        _last_notify_time.clear()

    # Same icon keywords on Win + Mac (MessageBox 0x10 vs 0x30 parity).
    is_block = any(
        k in safe_title.lower() or k in message.lower()
        for k in ("block", "violation", "restricted", "fail")
    )
    try:
        t_ms = int(timeout_ms) if timeout_ms and int(timeout_ms) > 0 else (12000 if modal else 7000)
    except Exception:
        t_ms = 12000 if modal else 7000

    if IS_MAC:
        # Same YP-Raksha popup for every app and every website (Block / Redact / Warn):
        # floating, all Spaces, ignores Focus/Do Not Disturb, and NEVER takes keyboard
        # focus — so Guard's own Return/click replay after Redact/Warn still reaches the app.
        if _mac_show_hud(safe_title, message, _notice_kind(safe_title, message), t_ms):
            return

        def _show_mac() -> None:
            try:
                ttl = _mac_applescript_str(safe_title, 200)
                flat = _mac_applescript_str(message, 450)
                sub = _mac_applescript_str(
                    (message.splitlines()[0] if message else "Security notice"), 120
                )
                # Non-modal (predict Warn/Block tip): Notification Center only —
                # do NOT activate System Events (steals ChatGPT/Claude composer focus).
                if not modal:
                    try:
                        subprocess.run(
                            [
                                "osascript",
                                "-e",
                                f'display notification "{flat}" with title "{ttl}" '
                                f'subtitle "{sub}" sound name "Sosumi"',
                            ],
                            capture_output=True,
                            text=True,
                            timeout=2,
                            check=False,
                        )
                    except Exception as exc:
                        print(f"[Gateway Guard] macOS banner failed: {exc}", flush=True)
                    if send_dialog:
                        # Send-time Warn / Redact: banner + popup dialog (Focus-proof).
                        # No System Events activate here, so the chat app keeps focus.
                        try:
                            d_body = _mac_dialog_body_expr(message, 1800)
                            d_give = max(3, min(20, int(round(t_ms / 1000.0))))
                            d_icon = "stop" if is_block else "caution"
                            d_script = (
                                f"display dialog {d_body} with title \"{ttl}\" "
                                f'buttons {{"OK"}} default button 1 with icon {d_icon} '
                                f"giving up after {int(d_give)}"
                            )
                            subprocess.run(
                                ["osascript", "-e", d_script],
                                capture_output=True,
                                text=True,
                                timeout=max(14, d_give + 6),
                                check=False,
                            )
                        except Exception as exc:
                            print(f"[Gateway Guard] macOS send dialog failed: {exc}", flush=True)
                    return
                body_expr = _mac_dialog_body_expr(message, 1800)
                give_up = max(3, min(20, int(round(t_ms / 1000.0))))
                icon_name = "0" if is_block else "2"  # numeric: `stop` clashes with System Events terms (-2741)
                # Banner first (fast), then timed dialog — matches Windows MessageBox feel.
                try:
                    subprocess.run(
                        [
                            "osascript",
                            "-e",
                            f'display notification "{flat}" with title "{ttl}" '
                            f'subtitle "{sub}" sound name "Sosumi"',
                        ],
                        capture_output=True,
                        text=True,
                        timeout=2,
                        check=False,
                    )
                except Exception:
                    pass
                # Modal send Block = Windows MessageBoxTimeout analogue.
                script = (
                    'tell application "System Events"\n'
                    "    try\n"
                    "        set frontmost of first process whose frontmost is true to true\n"
                    "    end try\n"
                    "    activate\n"
                    f"    display dialog {body_expr} with title \"{ttl}\" "
                    f'buttons {{"OK"}} default button 1 with icon {icon_name} '
                    f"giving up after {int(give_up)}\n"
                    "end tell"
                )
                d = subprocess.run(
                    ["osascript", "-e", script],
                    capture_output=True,
                    text=True,
                    timeout=max(14, give_up + 6),
                    check=False,
                )
                if d.returncode != 0 and (d.stderr or "").strip():
                    print(
                        f"[Gateway Guard] macOS dialog rc={d.returncode}: "
                        f"{(d.stderr or '')[:240]}",
                        flush=True,
                    )
                    try:
                        subprocess.run(
                            [
                                "osascript",
                                "-e",
                                'tell application "System Events" to activate',
                                "-e",
                                f"display dialog {body_expr} with title \"{ttl}\" "
                                f'buttons {{"OK"}} default button 1 '
                                f"giving up after {int(give_up)}",
                            ],
                            capture_output=True,
                            timeout=max(14, give_up + 6),
                            check=False,
                        )
                    except Exception:
                        pass
            except Exception as exc:
                print(f"[Gateway Guard] macOS notice failed: {exc}", flush=True)

        threading.Thread(target=_show_mac, name="desktop-mac-notify", daemon=True).start()
        return

    if not IS_WIN or not windll:
        return

    # 0x10 = MB_ICONERROR, 0x30 = MB_ICONWARNING
    icon_flag = 0x10 if is_block else 0x30
    hwnd = int(owner_hwnd or 0)
    try:
        if hwnd and not windll.user32.IsWindow(hwnd):
            hwnd = 0
    except Exception:
        hwnd = 0
    if hwnd:
        u_type = icon_flag | (0x00010000 if modal else 0)
    else:
        u_type = (icon_flag | 0x00040000 | 0x00010000) if modal else (icon_flag | 0x00040000)

    def _show_native() -> None:
        mutex = None
        try:
            # One OS-level Block dialog at a time (agent + MitM worker race).
            try:
                mutex = windll.kernel32.CreateMutexW(None, False, "Local\\YPRakshaGuardPopup")
                if mutex and windll.kernel32.WaitForSingleObject(mutex, 0) not in (0, 0x80):
                    return
            except Exception:
                mutex = None
            if hasattr(windll.user32, "MessageBoxTimeoutW"):
                windll.user32.MessageBoxTimeoutW(hwnd or None, message, safe_title, u_type, 0, t_ms)
            else:
                windll.user32.MessageBoxW(hwnd or None, message, safe_title, u_type)
        except Exception as exc:
            print(f"[Gateway Guard] Native notice failed: {exc}", flush=True)
        finally:
            try:
                if mutex:
                    windll.kernel32.ReleaseMutex(mutex)
                    windll.kernel32.CloseHandle(mutex)
            except Exception:
                pass

    threading.Thread(target=_show_native, name="desktop-native-dialog", daemon=True).start()


def _app_notify_hwnd(host: str) -> int:
    """HWND of the desktop AI app for scoped file-check dialogs (Windows only)."""
    if not IS_WIN or not windll:
        return 0
    try:
        hwnd = int(_last_app_hwnd.get(host) or 0)
        if hwnd and windll.user32.IsWindow(hwnd):
            return hwnd
    except Exception:
        pass
    try:
        fg = int(windll.user32.GetForegroundWindow() or 0)
        if fg and windll.user32.IsWindow(fg):
            return fg
    except Exception:
        pass
    return 0


def _clear_composer(uia: _UIAutomation | None, element) -> None:
    """Clear composer content completely in desktop AI app using hotkeys and UIA."""
    try:
        _send_hotkey(_VK_A)
        time.sleep(0.04)
        down_bs = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_BACK))
        up_bs = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_BACK, dwFlags=_KEYEVENTF_KEYUP))
        batch = (INPUT * 2)(down_bs, up_bs)
        windll.user32.SendInput(2, batch, sizeof(INPUT))
        time.sleep(0.04)
    except Exception:
        pass
    if uia is not None and element is not None:
        try:
            uia.set_value(element, "")
        except Exception:
            pass


def _guard_log_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Gateway", "Guard", "gateway_guard.log")


def _one_line(text: str) -> str:
    return (text or "").replace("\r", " ").replace("\n", "\\n")


_prompt_log_dedupe_at: dict[str, float] = {}


def write_prompt_log(kind: str, url: str, prompt: str, action: str = "", file_name: str = "") -> None:
    """Append the full prompt to the Guard log the user is tailing."""
    # Predict rows are evaluation noise unless the text is a real composer prompt
    # (never page URLs, UI error dumps, placeholders or transcript scrapes).
    if kind == "PROMPT PREDICT" and not _usable_prompt(prompt or ""):
        return
    body = _one_line(prompt)
    # One Win Send used to print PROMPT SEND 4–8× (sticky + worker + proxy echoes).
    if kind in ("PROMPT SEND", "FILE SEND", "PROMPT PREDICT"):
        dkey = f"{kind}|{(url or '').strip()}|{(action or '').strip()}|{body[:160]}"
        now = time.monotonic()
        if now - float(_prompt_log_dedupe_at.get(dkey) or 0) < 3.0:
            return
        _prompt_log_dedupe_at[dkey] = now
        if len(_prompt_log_dedupe_at) > 256:
            _prompt_log_dedupe_at.clear()
            _prompt_log_dedupe_at[dkey] = now
        # Cross-process (agent + MitM): one Prompt Log row per Send/Predict.
        try:
            from guard_platform import data_dir

            stamp = os.path.join(data_dir(), "prompt_log_dedupe.stamp")
            payload = f"{dkey}|{time.time():.0f}"
            if os.path.isfile(stamp):
                prev = ""
                try:
                    with open(stamp, "r", encoding="utf-8") as sf:
                        prev = (sf.read() or "").strip()
                except Exception:
                    prev = ""
                if prev.startswith(dkey + "|"):
                    try:
                        at = float(prev.rsplit("|", 1)[-1])
                        if 0 <= time.time() - at < 3.0:
                            return
                    except Exception:
                        pass
            with open(stamp, "w", encoding="utf-8") as sf:
                sf.write(payload)
        except Exception:
            pass
    line = f"[Gateway Guard] {kind} | to={url}"
    if file_name:
        line += f" | file={file_name}"
    if action:
        line += f" | action={action}"
    line += f" | prompt={body}"
    print(line, flush=True)
    try:
        os.makedirs(os.path.dirname(_guard_log_path()), exist_ok=True)
        with open(_guard_log_path(), "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
    except Exception as exc:
        print(f"[Gateway Guard] prompt log write failed: {exc}", flush=True)


_prompt_predict_admin_at: dict[str, float] = {}
# Allow fresh Prompt Log rows as the user types; still dampen identical re-posts.
# Kept well under 1 s: the same prompt typed/pasted again ~1 s after a Send must still
# produce its own Admin row (only same-instant double posts are collapsed).
_PROMPT_PREDICT_ADMIN_TTL = 0.3


def _publish_prompt_predict_log(host: str, url: str, text: str, action: str = "", rule: str = "") -> None:
    """Post desktop PROMPT PREDICT to Admin Prompt Logs (evaluation_only). Never raises."""
    try:
        prompt = _strip_composer_ui_chrome(text or "")
        if not prompt or not _usable_prompt(prompt) or _is_placeholder_prompt(prompt):
            return
        key = f"{(host or '').lower()}|{prompt[:160]}"
        now = time.monotonic()
        if now - float(_prompt_predict_admin_at.get(key) or 0) < _PROMPT_PREDICT_ADMIN_TTL:
            return
        _prompt_predict_admin_at[key] = now
        if len(_prompt_predict_admin_at) > 256:
            _prompt_predict_admin_at.clear()
            _prompt_predict_admin_at[key] = now

        from agent_config import GATEWAY_BACKEND_URL
        from agent_http import _http_json
        from agent_identity import get_or_create_agent_id

        if not GATEWAY_BACKEND_URL:
            return
        agent_hostname = (
            os.environ.get("GATEWAY_AGENT_HOSTNAME")
            or os.environ.get("COMPUTERNAME")
            or ""
        )
        try:
            agent_id = os.environ.get("GATEWAY_AGENT_ID") or get_or_create_agent_id()
        except Exception:
            agent_id = os.environ.get("GATEWAY_AGENT_ID") or ""
        act = (action or "Allowed").strip() or "Allowed"
        meta = {
            "domain": host,
            "url": url,
            "method": "POST",
            "source": "desktop_app",
            "monitor": "app",
            "desktop_name": agent_hostname,
            "evaluation_only": True,
            "phase": "predict",
            "action": act,
            "rule": rule or "",
            "status": f"{act} ({rule})" if rule else act,
        }
        if act.lower().startswith("block"):
            meta["is_blocked"] = True
            meta["blocked_reason"] = rule or act
        elif act.lower().startswith("warn") or act.lower() == "alert":
            meta["is_warned"] = True
        elif act.lower().startswith("redact"):
            meta["is_redacted"] = True
        plat = _desktop_platform_label(host)
        payload = {
            "platform": plat,
            "prompt": prompt[:40_000],
            "client_ip": "127.0.0.1",
            "agent_id": agent_id,
            "agent_hostname": agent_hostname,
            "metadata": meta,
        }

        def _run() -> None:
            try:
                _http_json(
                    "POST",
                    f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept",
                    payload,
                    timeout=12,
                )
            except Exception as exc:
                print(f"[Gateway Guard] PROMPT PREDICT Admin log failed: {exc}", flush=True)

        threading.Thread(target=_run, name="desktop-prompt-predict-log", daemon=True).start()
    except Exception as exc:
        print(f"[Gateway Guard] PROMPT PREDICT Admin log setup failed: {exc}", flush=True)


def _desktop_platform_label(host: str) -> str:
    """Admin Prompt Log platform name for desktop apps (not generic 'Desktop App')."""
    h = _normalize_dom(host)
    if not h:
        return "Desktop App"
    pairs = (
        (("chatgpt.com", "chat.openai.com", "openai.com"), "ChatGPT"),
        (("claude.ai",), "Claude"),
        (("gemini.google.com", "bard.google.com"), "Gemini"),
        (("copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com"), "Copilot"),
        (("chat.deepseek.com", "deepseek.com"), "DeepSeek"),
        (("perplexity.ai",), "Perplexity"),
        (("cursor.com", "api2.cursor.sh", "cursor.sh"), "Cursor"),
        (("antigravity.google",), "Antigravity"),
        (("mistral.ai", "chat.mistral.ai"), "Mistral"),
    )
    for needles, label in pairs:
        for n in needles:
            if h == n or h.endswith("." + n) or n.endswith("." + h):
                return label
    if _is_claude_desktop_host(host):
        return "Claude"
    parts = h.split(".")
    main = parts[0] if parts and parts[0] not in ("www", "chat", "app", "api", "m") else (
        parts[1] if len(parts) > 1 else h
    )
    return main.title() if main else "Desktop App"


_FILENAME_STAMP_RES = [
    re.compile(r"(?:19|20)\d{2}[-_.]?(?:0[1-9]|1[0-2])[-_.]?(?:[0-2]\d|3[01])(?:[ _T.-]*\d{2}[.:_-]?\d{2}[.:_-]?\d{2}(?:\d{1,3})?)?"),
    re.compile(r"\b\d{1,2}[.:]\d{2}(?:[.:]\d{2})?\s*(?:[AaPp][Mm])?\b"),
    re.compile(r"\bWA\d{3,}\b", re.I),
    re.compile(r"\(\d{1,3}\)"),
]


def _filename_for_rules(name: str) -> str:
    """File name as Guard Rules see it (browser parity): camera / screenshot / WhatsApp
    timestamps removed so their digits never trip PIN / phone / Aadhaar rules."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    for rx in _FILENAME_STAMP_RES:
        base = rx.sub(" ", base)
    return " ".join(base.split())


_ACTION_RANK = {"BLOCK": 3, "BLOCKED": 3, "REDACT": 2, "REDACTED": 2, "WARN": 1, "WARNED": 1, "ALERT": 1}


def _image_b64_for_vision(data: bytes, ct: str) -> list[str]:
    """Image files go to the AI Guard Bot as base64 (same as the browser upload path)."""
    import base64 as _b64

    if not data or len(data) > 8 * 1024 * 1024:
        return []
    if (ct or "").lower().startswith("image/") and "svg" not in (ct or "").lower():
        return [_b64.b64encode(data).decode("ascii")]
    return []


def _ai_bot_file_verdict(host: str, url: str, fn: str, text: str, images: list[str]) -> tuple[str, str, str]:
    """One AI Guard Bot evaluation for ONE desktop file (evaluation_only, no log row).

    Returns (ACTION, rule_name, message); ACTION is '' when allowed / bot unavailable.
    Same backend call the browser proxy makes for every uploaded file.
    """
    try:
        from agent_http import _http_json
        from agent_config import GATEWAY_BACKEND_URL
    except Exception:
        return "", "", ""
    if not GATEWAY_BACKEND_URL or not (text or images):
        return "", "", ""
    chunk = (text or "")[:40_000]
    payload = {
        "platform": "Desktop App",
        "prompt": chunk,
        "client_ip": "127.0.0.1",
        "upload_images": images or [],
        "metadata": {
            "domain": host,
            "url": url,
            "method": "POST",
            "source": "desktop_app",
            "monitor": "app",
            "evaluation_only": True,
            "file_name": "",
            "extracted_text": chunk,
        },
    }
    try:
        code, res = _http_json("POST", f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept", payload, timeout=30)
    except Exception as exc:
        print(f"[Gateway Guard] AI bot file check failed (allowed) | {fn} | {exc}", flush=True)
        return "", "", ""
    if code != 200 or not isinstance(res, dict):
        return "", "", ""
    act = str(res.get("action") or "").upper()
    allowed = res.get("allowed", True)
    rule = str(res.get("rule_triggered") or res.get("rule") or "AI Guard Bot Policy")
    msg = str(res.get("warning_message") or res.get("message") or "")
    if (not allowed) or act in ("BLOCK", "BLOCKED"):
        if act in ("REDACT", "REDACTED"):
            return "REDACT", rule, msg
        if act in ("WARN", "WARNED", "ALERT"):
            return "WARN", rule, msg
        return "BLOCK", rule, msg
    if act in ("REDACT", "REDACTED"):
        return "REDACT", rule, msg
    if act in ("WARN", "WARNED", "ALERT"):
        return "WARN", rule, msg
    return "", "", ""


def _mac_resolve_file_path(filename: str) -> str:
    """Resolve a bare filename or relative path to a readable file path on macOS.
    Searches user's Downloads, Desktop, Documents, Home, /tmp, and current working directory.
    """
    if not filename:
        return ""
    clean = str(filename).strip().strip('"').strip("'")
    if not clean:
        return ""
    if os.path.isabs(clean) and os.path.isfile(clean):
        return clean
    base = os.path.basename(clean)
    home = os.path.expanduser("~")
    candidates = [
        clean,
        os.path.join(home, "Downloads", base),
        os.path.join(home, "Desktop", base),
        os.path.join(home, "Documents", base),
        os.path.join(home, base),
        os.path.join("/tmp", base),
        os.path.join(os.getcwd(), base),
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    # Check 1 level deep inside Downloads, Desktop, and Documents
    for parent in (os.path.join(home, "Downloads"), os.path.join(home, "Desktop"), os.path.join(home, "Documents")):
        if os.path.isdir(parent):
            try:
                for entry in os.listdir(parent):
                    sub = os.path.join(parent, entry)
                    if os.path.isdir(sub):
                        target = os.path.join(sub, base)
                        if os.path.isfile(target):
                            return target
            except Exception:
                pass
    return ""


def _check(
    host: str,
    url: str,
    prompt: str,
    eval_only: bool,
    files: list | None = None,
    *,
    is_blocked: bool = False,
    rule: str = "",
    action: str = "",
    message: str = "",
    monitor: str = "app",
    allowed_log: bool = True,
) -> dict:
    """Policy check + Guard rule: a TEXT Block travels the exact Redact path.

    _check_raw logs the attempt as Blocked (original text). The returned decision is then
    turned into Redacted with a FULL mask (613002 → XXXXXX), so every Redact-capable flow
    (desktop composer, browser tab, proxy) sends the masked text — one code path, same
    format. `block_masked` keeps the popup title "Blocked". Files / site / corporate
    blocks, and text that cannot be fully masked, stay hard Blocks.
    """
    dec = _check_raw(
        host, url, prompt, eval_only, files,
        is_blocked=is_blocked, rule=rule, action=action, message=message, monitor=monitor,
        allowed_log=allowed_log,
    )
    return _block_as_full_redact(dec, prompt, files)


# Guard policy for a BLOCK prompt (extension OFF):
#   - Enter (main or keypad) / Send click caught by this tap or hook: HARD BLOCK + warning,
#     the prompt is never sent (False below).
#   - Anything that still reaches the network (browser Send click, Gemini Ask panel, tap
#     cache miss) is fully masked on the wire by the Guard proxy (proxy BLOCK_TEXT_MASK_SEND
#     = True) and the answer comes back.
# The browser extension keeps its own BLOCK_TEXT_MASK_SEND (False = hard block).
GUARD_DESKTOP_BLOCK_MASK_SEND = False
# Mac Send overlay / AX disable on BLOCK. False = Send stays clickable (the tap already
# blocks the send and shows the warning; no invisible dead button).
GUARD_MAC_SEND_LOCK_VISUAL = False


def _block_text_mask_send_enabled() -> bool:
    return bool(GUARD_DESKTOP_BLOCK_MASK_SEND)


def _block_as_full_redact(dec: dict, prompt: str, files: list | None) -> dict:
    try:
        if not _block_text_mask_send_enabled():
            return dec
        if not isinstance(dec, dict) or not _is_block_decision(dec):
            return dec
        if files or (dec.get("violating_files") or []):
            return dec
        rule_name = str(dec.get("rule") or "")
        low = rule_name.lower()
        if not prompt or not rule_name or "site" in low or "corporate" in low or "verification" in low:
            return dec
        from agent_extension import full_mask_block_text

        masked, still = full_mask_block_text(prompt)
        masked = (masked or "").strip()
        if still or not masked or masked == (prompt or "").strip():
            return dec
        out = dict(dec)
        out.update(
            blocked=False,
            action="Redacted",
            redacted_prompt=masked,
            block_masked=True,
            message="Sensitive data was blocked and hidden. Only the masked message was sent.",
        )
        return out
    except Exception:
        return dec


def _check_raw(
    host: str,
    url: str,
    prompt: str,
    eval_only: bool,
    files: list | None = None,
    *,
    is_blocked: bool = False,
    rule: str = "",
    action: str = "",
    message: str = "",
    monitor: str = "app",
    allowed_log: bool = True,
) -> dict:
    """Evaluate desktop app prompts and staged files directly in the native agent EXE.
    Desktop applications are protected strictly via native OS hooks and UI automation,
    completely independent of the browser extension.
    """
    if (monitor or "app").strip().lower() != "browser":
        try:
            from guard_platform import mark_desktop_monitor_active
            mark_desktop_monitor_active(host)
        except Exception:
            pass

    clean_host = _normalize_dom(host)
    from agent_extension import (
        monitored_hosts,
        blocked_hosts,
        host_monitored,
        dynamic_rules,
        redact_prompt_text,
        extract_file_content,
        is_text_redactable_file,
        _compile_rule_pattern,
        _collect_rule_match_words,
        _record_extension_eval,
    )
    from agent_http import _http_json
    from agent_config import GATEWAY_BACKEND_URL

    # Empty file Send must log filename only — never JSON crumbs like "]}," from UIA.
    # Also strip ChatGPT "Chat with ChatGPT…" composer chrome glued onto typed text.
    raw_prompt = _strip_composer_ui_chrome(prompt or "")
    if raw_prompt and (not _usable_prompt(raw_prompt) or _is_symbol_or_json_junk(raw_prompt)):
        prompt = ""
        raw_prompt = ""
    else:
        prompt = raw_prompt

    # Desktop Apps: Apps Monitor ON only — never predict/control when 3rd toggle is OFF.
    mon = (monitor or "app").strip().lower() or "app"
    if mon == "app" and not (
        _desktop_target_active(clean_host) or _desktop_target_active(host)
    ):
        return {
            "blocked": False,
            "action": "Allowed",
            "message": "",
            "rule": "",
            "violating_files": [],
            "redacted_prompt": "",
            "matched_words": [],
            "rule_matched_words": "",
            "file_verdicts": {},
        }

    # 1. Target Website monitoring check
    b_hosts = blocked_hosts()
    if host_monitored(clean_host, b_hosts) or host_monitored(host, b_hosts):
        return {
            "blocked": True,
            "action": "Blocked",
            # Same copy as extension + proxy blocked-site page
            "message": f"Access to {clean_host} is blocked by your organization's security policy.",
            "rule": "Block Entire Website",
            "violating_files": [],
            "redacted_prompt": "",
            "matched_words": [],
            "rule_matched_words": "",
            "file_verdicts": {},
        }

    # 2. Extract staged files
    file_text_map = {}
    file_names = []
    file_bytes_map: dict[str, tuple[bytes, str]] = {}
    files_list = files if isinstance(files, list) else []
    for f in files_list:
        fn = (f.get("name") if isinstance(f, dict) else str(f)).strip() or "attachment"
        if fn not in file_names:
            file_names.append(fn)
        f_bytes = b""
        f_text = ""
        f_ct = "application/octet-stream"
        if isinstance(f, dict):
            f_ct = str(f.get("type") or "application/octet-stream").strip()
            f_text = str(f.get("text") or "").strip()
            fb64 = str(f.get("base64") or "").strip()
            if fb64:
                try:
                    import base64
                    f_bytes = base64.b64decode(fb64)
                except Exception:
                    pass
            elif f_text:
                f_bytes = f_text.encode("utf-8", errors="ignore")
            f_path = str(f.get("path") or "").strip()
            if IS_MAC and fn and (not f_path or not os.path.isfile(f_path)):
                resolved = _mac_resolve_file_path(fn)
                if resolved and os.path.isfile(resolved):
                    f_path = resolved
                    f["path"] = resolved
            if not f_bytes and f_path and os.path.isfile(f_path):
                try:
                    with open(f_path, "rb") as fp:
                        f_bytes = fp.read()
                except Exception:
                    pass
            extracted = str(f.get("extracted_text") or "").strip()
            # Always re-extract when bytes exist and prior extract is empty — empty
            # cache must never skip rule checking on import/Send.
            if (not extracted) and f_bytes:
                try:
                    extracted = (extract_file_content(f_bytes, file_name=fn, content_type=f_ct, raw_text=f_text) or "").strip()
                except Exception as _ex:
                    print(f"[Gateway Guard] extract_file_content failed | {fn} | {_ex}", flush=True)
                    extracted = ""
            f_content = extracted or f_text or ""
            if f_content:
                f["extracted_text"] = f_content
                file_text_map[fn] = f_content
            elif f_bytes:
                print(f"[Gateway Guard] WARNING: no text extracted | {fn} | type={f_ct} | bytes={len(f_bytes)}", flush=True)
            if f_bytes:
                file_bytes_map[fn] = (f_bytes, f_ct)

    # 3. Match rules on prompt and files
    raw_prompt = (prompt or "").strip()
    eval_text = raw_prompt
    for fn, fc in file_text_map.items():
        eval_text += f"\n{fc}"

    violating_files = []
    file_violation_map = {}
    matched_rule = None
    matched_act = action
    rule_name = rule
    matched_words_all: list[str] = []

    # Filename-only rules must still run when extract is empty (PDF image-only, etc.).
    if not is_blocked and (eval_text or file_names):
        for r in dynamic_rules():
            pat = str(r.get("pattern") or "")
            if not pat:
                continue
            try:
                rx = _compile_rule_pattern(pat)
                p_match = bool(raw_prompt and rx.search(raw_prompt))
                p_words = _collect_rule_match_words(rx, raw_prompt) if p_match else []
                f_matches = []
                f_words_map: dict[str, list[str]] = {}
                for fn, fc in file_text_map.items():
                    words = _collect_rule_match_words(rx, fc or "")
                    if words or (fc and rx.search(fc)):
                        if fn not in f_matches:
                            f_matches.append(fn)
                        f_words_map[fn] = words or ([m.group(0) for m in [rx.search(fc)] if m][:1])
                # Rules also see the file NAME (passwords_2026.xlsx) — browser parity.
                for fn in file_names:
                    if fn not in f_matches and fn != "attachment":
                        clean_fn = _filename_for_rules(fn)
                        if clean_fn and rx.search(clean_fn):
                            f_matches.append(fn)
                            f_words_map[fn] = [clean_fn]
                # Combined prompt+files fallback (browser parity).
                if not p_match and not f_matches and eval_text and rx.search(eval_text):
                    p_match = True
                    p_words = _collect_rule_match_words(rx, eval_text)
                if p_match or f_matches:
                    r_act = str(r.get("action") or "BLOCK").upper()
                    if r_act == "ALERT":
                        r_act = "WARN"
                    r_name = str(r.get("name") or "Security Policy")
                    r_warn = str(r.get("warning_message") or r.get("description") or "").strip()
                    if not matched_rule or _ACTION_RANK.get(r_act, 0) > _ACTION_RANK.get(str(matched_act or "").upper(), 0):
                        matched_rule = r
                        matched_act = r_act
                        rule_name = r_name
                    for w in p_words:
                        if w not in matched_words_all:
                            matched_words_all.append(w)
                    for fm in f_matches:
                        if fm not in violating_files:
                            violating_files.append(fm)
                        words = list(f_words_map.get(fm) or [])
                        for w in words:
                            if w not in matched_words_all:
                                matched_words_all.append(w)
                        prev_fv = file_violation_map.get(fm) or {}
                        prev_rank = 3 if prev_fv.get("is_blocked") else (
                            2 if str(prev_fv.get("action") or "").startswith("Redact") else (1 if prev_fv else 0)
                        )
                        if _ACTION_RANK.get(r_act, 0) < prev_rank:
                            # Keep stronger verdict; still merge matched words.
                            prev_words = list(prev_fv.get("matched_words") or [])
                            for w in words:
                                if w not in prev_words:
                                    prev_words.append(w)
                            if prev_fv:
                                prev_fv["matched_words"] = prev_words
                            continue
                        file_violation_map[fm] = {
                            "is_blocked": r_act in ("BLOCK", "BLOCKED"),
                            "action": "Blocked" if r_act in ("BLOCK", "BLOCKED") else ("Warned" if r_act in ("WARN", "WARNED", "ALERT") else "Redacted"),
                            "rule": r_name,
                            "message": r_warn,
                            "matched_words": words,
                        }
                    if r_act in ("BLOCK", "BLOCKED"):
                        is_blocked = True
                        # Browser parity: keep scanning until every file has a verdict.
                        if not file_text_map or len(violating_files) >= len(file_text_map):
                            break
            except Exception:
                pass

    # 3b. AI Guard Bot on every file (browser parity): the browser sends each uploaded
    # file's extract (and image) to the backend when AI Guard Bot rules exist. Desktop
    # files only had local regex, so AI-bot rules never applied to them.
    if files_list and not is_blocked and eval_only:
        try:
            from agent_extension import has_ai_bot_rules as _has_bot
            bot_on = bool(_has_bot())
        except Exception:
            bot_on = False
        if bot_on:
            for fn in file_names:
                if (file_violation_map.get(fn) or {}).get("is_blocked"):
                    continue
                fb, fct = file_bytes_map.get(fn, (b"", ""))
                b_act, b_rule, b_msg = _ai_bot_file_verdict(
                    host, url, fn, file_text_map.get(fn, ""), _image_b64_for_vision(fb, fct)
                )
                if not b_act:
                    continue
                print(f"[Gateway Guard] AI bot file verdict | {fn} -> {b_act} ({b_rule})", flush=True)
                if fn not in violating_files:
                    violating_files.append(fn)
                file_violation_map[fn] = {
                    "is_blocked": b_act == "BLOCK",
                    "action": {"BLOCK": "Blocked", "REDACT": "Redacted", "WARN": "Warned"}[b_act],
                    "rule": b_rule,
                    "message": b_msg,
                }
                if not matched_rule or _ACTION_RANK.get(b_act, 0) > _ACTION_RANK.get(str(matched_act or "").upper(), 0):
                    matched_rule = {"name": b_rule, "action": b_act, "warning_message": b_msg}
                    matched_act = b_act
                    rule_name = b_rule
                if b_act == "BLOCK":
                    is_blocked = True

    # 4. Resolve decision (Redact vs Binary Fallback to Block vs Warn vs Allowed)
    block_msg = (message or "").strip() if is_blocked else ""
    if matched_act in ("REDACT", "REDACTED"):
        text_redactable = []
        binary_unredactable = []
        for fn in violating_files:
            ct = ""
            for f in files_list:
                if isinstance(f, dict) and f.get("name") == fn:
                    ct = f.get("type") or ""
                    break
            # Desktop apps upload the file themselves - the EXE cannot mask its content,
            # so every file carrying REDACT-rule data is blocked (never "Redacted" while the
            # original file still goes out).
            binary_unredactable.append(fn)
        if binary_unredactable:
            is_blocked = True
            matched_act = "BLOCK"
            violating_files = binary_unredactable
            f_str = ", ".join(f"'{fn}'" for fn in binary_unredactable)
            f_label = "File" if len(binary_unredactable) == 1 else "Files"
            block_msg = f"{f_label} {f_str} contain restricted data ({rule_name}). Files cannot be masked inside desktop apps. Please remove the data or the file before sending."

    if is_blocked or matched_act in ("BLOCK", "BLOCKED"):
        b_msg = block_msg or (matched_rule.get("warning_message") if matched_rule else "") or f"Blocked by corporate DLP policy: {rule_name}"
        if violating_files and not any(fn in b_msg for fn in violating_files):
            f_str = ", ".join(f"'{fn}'" for fn in violating_files)
            f_label = "File" if len(violating_files) == 1 else "Files"
            b_msg = f"{b_msg} ({f_label}: {f_str}). Please remove before sending."
        decision = {
            "blocked": True,
            "action": "Blocked",
            "message": b_msg,
            "rule": rule_name or "Data Loss Prevention Rule",
            "violating_files": violating_files,
            "redacted_prompt": "",
        }
    elif matched_act in ("REDACT", "REDACTED"):
        decision = {
            "blocked": False,
            "action": "Redacted",
            "message": "Sensitive text was redacted before sending.",
            "rule": rule_name or "Data Redaction",
            "violating_files": [],
            "redacted_prompt": redact_prompt_text(raw_prompt, rule_name),
        }
    elif matched_act in ("WARN", "WARNED", "ALERT"):
        w_msg = (matched_rule.get("warning_message") if matched_rule else "") or "This prompt triggered a corporate security warning."
        if violating_files and not any(fn in w_msg for fn in violating_files):
            f_str = ", ".join(f"'{fn}'" for fn in violating_files)
            f_label = "File" if len(violating_files) == 1 else "Files"
            w_msg = f"{w_msg} ({f_label}: {f_str}). Please review before sending."
        decision = {
            "blocked": False,
            "action": "Warned",
            "message": w_msg,
            "rule": rule_name or "Security Warning",
            "violating_files": violating_files,
            "redacted_prompt": "",
        }
    else:
        decision = {
            "blocked": False,
            "action": "Allowed",
            "message": "",
            "rule": "",
            "violating_files": [],
            "redacted_prompt": "",
        }
    # After REDACT→Block fold, keep file_verdicts aligned (desktop cannot mask file bytes).
    if matched_act in ("BLOCK", "BLOCKED") or is_blocked:
        for fn in list(violating_files or []):
            prev = file_violation_map.get(fn) or {}
            # Preserve Redacted label when fold came from REDACT (Send filter drops these).
            if str(prev.get("action") or "").lower().startswith("redact"):
                file_violation_map[fn] = {
                    "is_blocked": True,
                    "action": "Redacted",
                    "rule": str(prev.get("rule") or rule_name or ""),
                    "message": str(prev.get("message") or block_msg or ""),
                }
            else:
                file_violation_map[fn] = {
                    "is_blocked": True,
                    "action": "Blocked",
                    "rule": str(prev.get("rule") or rule_name or ""),
                    "message": str(prev.get("message") or block_msg or ""),
                }
    decision["file_verdicts"] = {fn: str(fd.get("action") or "Blocked") for fn, fd in file_violation_map.items()}
    _mw = list(matched_words_all)[:20]
    decision["matched_words"] = _mw
    decision["rule_matched_words"] = ", ".join(_mw)

    # Browser text the proxy will carry on the wire: the proxy logs the Allowed row itself with
    # the text it really sent. Guard stays silent for Allowed (no 2nd row, no partial text row);
    # Block / Redact / Warn are still logged here because those never reach the proxy as Allowed.
    if not allowed_log and decision.get("action") == "Allowed":
        return decision

    # Tell MitM proxy this prompt was already handled by desktop Guard → no duplicate Prompt Log.
    try:
        _fn_list = []
        for f in (files or []) or []:
            if isinstance(f, dict):
                n = str(f.get("name") or "").strip()
                if n:
                    _fn_list.append({"name": n})
            elif f:
                _fn_list.append({"name": str(f)})
        _record_extension_eval(
            host=clean_host or host,
            prompt=raw_prompt or prompt or "",
            files=_fn_list or None,
            eval_id=f"desk_{int(time.time() * 1000)}_{abs(hash((raw_prompt or '')[:80])) % 10_000_000}",
            is_blocked=bool(decision.get("blocked")),
            action=str(decision.get("action") or "Allowed"),
            rule=str(decision.get("rule") or ""),
            message=str(decision.get("message") or ""),
        )
    except Exception:
        pass

    # 5. Post to Gateway Intercept (Audit Logging for Desktop Apps) — same Prompt Log as browser.
    if not eval_only and GATEWAY_BACKEND_URL:
        agent_hostname = os.environ.get("GATEWAY_AGENT_HOSTNAME") or os.environ.get("COMPUTERNAME") or ""
        try:
            from agent_identity import get_or_create_agent_id
            agent_id = os.environ.get("GATEWAY_AGENT_ID") or get_or_create_agent_id()
        except Exception:
            agent_id = os.environ.get("GATEWAY_AGENT_ID") or ""

        plat_label = _desktop_platform_label(clean_host or host)

        meta = {
            "domain": host,
            "url": url,
            "method": "POST",
            "source": "desktop_app",
            "monitor": monitor or "app",  # "app" or "browser" (EXE fallback for websites)
            "desktop_name": agent_hostname,
            "file_count": len(files_list),
            "is_blocked": decision["blocked"],
            "action": decision["action"],
            "rule": decision["rule"],
            "blocked_reason": decision["rule"] if decision["blocked"] else "",
            "status": f"{decision['action']} ({decision['rule']})" if decision["rule"] else decision["action"],
        }
        if decision.get("action") == "Redacted":
            meta["is_redacted"] = True
            meta["redacted_prompt"] = decision.get("redacted_prompt", "")
            meta["original_prompt"] = raw_prompt
        elif decision.get("action") == "Warned":
            meta["is_warned"] = True
            meta["warning_message"] = decision.get("message", "")
        elif decision.get("action") == "Blocked":
            meta["is_blocked"] = True
            meta["blocked_reason"] = decision.get("rule", "")

        # Double-Layer Consensus for Desktop Apps
        from agent_extension import _governance_cache
        gov_ctrls = _governance_cache.get("controls") or {}
        is_ollama_active = bool(gov_ctrls.get("enable_ollama_inspection"))
        ollama_targets = gov_ctrls.get("ollama_inspection_target_websites") or []
        if is_ollama_active and ollama_targets:
            is_ollama_active = any(t in host or host in t for t in ollama_targets)

        ollama_logged = False
        if not files_list and is_ollama_active:
            payload = {
                "platform": plat_label,
                "prompt": raw_prompt,
                "client_ip": "127.0.0.1",
                "agent_id": agent_id,
                "agent_hostname": agent_hostname,
                "metadata": meta,
            }
            try:
                be_res = _http_json("POST", f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept", payload, timeout=35)
                if isinstance(be_res, dict):
                    from agent_extension import canonical_log_action
                    be_act = canonical_log_action(be_res.get("action") or "")
                    if be_act:
                        decision["blocked"] = bool(be_res.get("blocked"))
                        decision["action"] = be_act
                        decision["rule"] = str(be_res.get("rule") or "")
                        if be_res.get("message"):
                            decision["message"] = str(be_res["message"])
                        if be_res.get("redacted_prompt"):
                            decision["redacted_prompt"] = str(be_res["redacted_prompt"])
                        decision["layer"] = be_res.get("layer", 2)
                        # Keep Admin Prompt Log aligned with the final Ollama verdict.
                        meta["is_blocked"] = bool(decision.get("blocked"))
                        meta["action"] = str(decision.get("action") or "Allowed")
                        meta["rule"] = str(decision.get("rule") or "")
                        meta["blocked_reason"] = meta["rule"] if decision.get("blocked") else ""
                        meta["status"] = (
                            f"{meta['action']} ({meta['rule']})" if meta["rule"] else meta["action"]
                        )
                        if decision.get("action") == "Redacted":
                            meta["is_redacted"] = True
                            meta["redacted_prompt"] = decision.get("redacted_prompt", "")
                            meta["original_prompt"] = raw_prompt
                        elif decision.get("action") == "Warned":
                            meta["is_warned"] = True
                            meta["warning_message"] = decision.get("message", "")
                        # Confirm final Ollama verdict in Admin Prompt Log (request meta may
                        # have been the pre-Ollama local action).
                        final_payload = {
                            "platform": plat_label,
                            "prompt": raw_prompt,
                            "original_prompt": raw_prompt,
                            "client_ip": "127.0.0.1",
                            "agent_id": agent_id,
                            "agent_hostname": agent_hostname,
                            "metadata": dict(meta),
                        }
                        if decision.get("redacted_prompt"):
                            final_payload["redacted_prompt"] = decision["redacted_prompt"]
                        threading.Thread(
                            target=_http_json,
                            args=(
                                "POST",
                                f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept",
                                final_payload,
                            ),
                            kwargs=dict(timeout=10),
                            daemon=True,
                        ).start()
                        ollama_logged = True
            except Exception as e:
                print(f"[Gateway Guard] Desktop Ollama check fallback: {e}", flush=True)

        if files_list:
            try:
                from agent_extension import _post_intercept_file
            except Exception:
                _post_intercept_file = None  # type: ignore
            for f_idx, f in enumerate(files_list):
                if not isinstance(f, dict):
                    continue
                fn = str(f.get("name") or "").strip() or "attachment"
                f_meta = dict(meta)
                f_meta["file_name"] = fn
                f_meta["multi_file_count"] = len(files_list)
                f_meta["multi_file_index"] = f_idx + 1
                f_ext = str(f.get("extracted_text") or file_text_map.get(fn) or f.get("text") or "")[:100000]
                if f_ext:
                    f_meta["extracted_text"] = f_ext
                f_dec = file_violation_map.get(fn)
                # Honor predict-time verdict when Send-time rule map has no hit (Allowed/Warned).
                pre_act = str(f.get("pre_action") or f.get("verdict") or "").strip()
                pre_rule = str(f.get("pre_rule") or f.get("verdict_rule") or "").strip()
                if not f_dec and pre_act:
                    pre_l = pre_act.lower()
                    if pre_l.startswith("block"):
                        f_dec = {"action": "Blocked", "is_blocked": True, "rule": pre_rule, "message": str(f.get("verdict_message") or "")}
                    elif pre_l.startswith("redact"):
                        f_dec = {"action": "Redacted", "is_blocked": True, "rule": pre_rule, "message": str(f.get("verdict_message") or "")}
                    elif pre_l.startswith("warn") or pre_l == "alert":
                        f_dec = {"action": "Warned", "is_blocked": False, "rule": pre_rule, "message": str(f.get("verdict_message") or "")}
                    elif pre_l.startswith("verification"):
                        f_dec = {"action": "Verification Failed", "is_blocked": True, "rule": pre_rule or "File Verification Failed", "message": str(f.get("verdict_message") or "")}
                if f_dec:
                    f_meta["is_blocked"] = bool(f_dec.get("is_blocked", False))
                    f_meta["action"] = str(f_dec.get("action") or "Blocked")
                    f_meta["blocked_reason"] = str(f_dec.get("rule") or "")
                    f_meta["status"] = f"{f_dec.get('action')} ({f_dec.get('rule')})" if f_dec.get("rule") else str(f_dec.get("action") or "")
                else:
                    f_meta["is_blocked"] = False
                    f_meta["action"] = "Allowed"
                    f_meta["status"] = "Allowed"
                f_label = f"{fn}({f_idx + 1}/{len(files_list)})" if len(files_list) > 1 else fn
                f_prompt = f"{f_label} -- {raw_prompt}" if raw_prompt else f_label
                f_ct = str(f.get("type") or "application/octet-stream")
                f_bytes = b""
                fb64 = str(f.get("base64") or "").strip()
                if fb64:
                    try:
                        import base64 as _b64
                        f_bytes = _b64.b64decode(fb64)
                    except Exception:
                        f_bytes = b""
                if not f_bytes:
                    f_path = str(f.get("path") or "").strip()
                    if f_path and os.path.isfile(f_path):
                        try:
                            with open(f_path, "rb") as fp:
                                f_bytes = fp.read(8_000_000)
                        except Exception:
                            f_bytes = b""
                write_prompt_log(
                    "FILE SEND",
                    url,
                    f_prompt,
                    action=str(f_meta.get("action") or "Allowed"),
                    file_name=fn,
                )
                if f_bytes and callable(_post_intercept_file):
                    threading.Thread(
                        target=_post_intercept_file,
                        kwargs=dict(
                            platform=plat_label,
                            prompt=f_prompt,
                            file_name=fn,
                            content_type=f_ct,
                            file_payload=f_bytes,
                            metadata=f_meta,
                            client_ip="127.0.0.1",
                            agent_id=agent_id,
                            agent_hostname=agent_hostname,
                        ),
                        daemon=True,
                    ).start()
                else:
                    f_payload = {
                        "platform": plat_label,
                        "prompt": f_prompt,
                        "client_ip": "127.0.0.1",
                        "agent_id": agent_id,
                        "agent_hostname": agent_hostname,
                        "metadata": f_meta,
                    }
                    threading.Thread(
                        target=_http_json,
                        args=("POST", f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept", f_payload),
                        kwargs=dict(timeout=10),
                        daemon=True,
                    ).start()
        elif not ollama_logged:
            payload = {
                "platform": plat_label,
                "prompt": raw_prompt,
                "original_prompt": raw_prompt,
                "client_ip": "127.0.0.1",
                "agent_id": agent_id,
                "agent_hostname": agent_hostname,
                "metadata": meta,
            }
            if decision.get("redacted_prompt"):
                payload["redacted_prompt"] = decision["redacted_prompt"]

            def _post_app_prompt(p_load):
                try:
                    c, d = _http_json("POST", f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept", p_load, timeout=10)
                    if c != 200:
                        from guard_platform import data_dir
                        log_file = os.path.join(data_dir(), "pending_audit_logs.json")
                        pending_logs = []
                        if os.path.isfile(log_file):
                            try:
                                with open(log_file, "r", encoding="utf-8") as pf:
                                    pending_logs = json.load(pf)
                            except Exception:
                                pass
                        if isinstance(pending_logs, list) and len(pending_logs) < 500:
                            pending_logs.append(p_load)
                            with open(log_file, "w", encoding="utf-8") as pf:
                                json.dump(pending_logs, pf)
                except Exception:
                    pass

            threading.Thread(
                target=_post_app_prompt,
                args=(payload,),
                daemon=True,
            ).start()

    return decision


def _host_app(host: str) -> tuple[str, str] | None:
    primary = _normalize_dom(host)
    for pair in _DESKTOP_APPS.values():
        if _normalize_dom(pair[0]) == primary or pair[0] == host:
            return _require_apps_monitor(pair)
    # Any Apps Monitor Target URL (not only hardcoded ChatGPT/Claude/…).
    if primary and _desktop_target_active(primary):
        return (primary, f"https://{primary}/")
    # Extension OFF Mode B: browser Target Website still gets file extract+rules+Send gate.
    if primary and _browser_site_in_targets(primary) and not _extension_live():
        return (primary, f"https://{primary}/")
    return None


def _normalize_dom(raw: str) -> str:
    """Same canonical host the PAC builder and the proxy use (agent_pac_content._normalize_domain).

    Strips scheme, path/query/fragment, port, IPv6 brackets, leading '*', '@', '.', 'www.' and a
    trailing dot. A weaker version here would let a URL-shaped target match nowhere on desktop
    while the PAC and proxy still treated it as the same host (silent miss).
    """
    d = (raw or "").strip().lower()
    if not d:
        return ""
    if "://" in d:
        d = d.split("://", 1)[1]
    d = d.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if d.startswith("[") and "]" in d:
        d = d[1:d.index("]")]
    elif d.count(":") == 1:
        host_part, port = d.rsplit(":", 1)
        if port.isdigit():
            d = host_part
    d = re.sub(r"^[*@.]+", "", d)
    if d.startswith("www."):
        d = d[4:]
    return re.sub(r"^[*@.]+", "", d).rstrip(".")


def _desktop_target_active(host: str) -> bool:
    """True when this desktop app's domain has Apps Monitor enabled in Target Websites.

    3rd Target toggle (apps_monitor_enabled): OFF → desktop apps not monitored for that domain.
    Browser Monitoring / Block Website stay independent.
    Includes catalog↔Target aliases (api2.cursor.sh ↔ cursor.com).
    """
    try:
        from agent_extension import apps_monitor_hosts, host_monitored
    except Exception:
        return False
    primary = _normalize_dom(host)
    if not primary:
        return False
    targets = list(apps_monitor_hosts() or [])
    if not targets:
        return False
    candidates = _desktop_host_candidates(primary)
    for cand in candidates:
        if host_monitored(cand, targets):
            return True
    for t in targets:
        tn = _normalize_dom(str(t or ""))
        if not tn:
            continue
        if tn in candidates:
            return True
        # App host subdomain of Target only (never reverse — gemini ≠ google.com).
        if any(c.endswith("." + tn) for c in candidates):
            return True
        # Target is an alias of the catalog host.
        if any(tn in _desktop_host_candidates(c) for c in candidates):
            return True
    return False


def _file_dlp_active(host: str) -> bool:
    """True when Guard must extract+rule-check files for this host.

    Covers desktop Apps Monitor AND browser Target Websites (extension OFF Mode B).
    """
    return bool(_desktop_target_active(host) or _browser_site_in_targets(host))


def _gov_raw_applies(host: str, raw: str, monitored_fallback: bool = True) -> bool:
    """Same semantics as extension Browser Settings target match (none/ALL/URL-safe hosts)."""
    value = (raw or "").strip()
    if not value or value.lower() == "none":
        return False
    if value.upper() in ("ALL", "*"):
        return monitored_fallback and _desktop_target_active(host)
    try:
        from agent_extension import _is_control_active_for_site

        return _is_control_active_for_site(host, value)
    except Exception:
        return False


def _desktop_gov() -> dict:
    try:
        from agent_extension import get_governance_controls, dynamic_rules

        try:
            dynamic_rules()
        except Exception:
            pass
        return get_governance_controls() or {}
    except Exception:
        return {}


def _control_target_raw(gov: dict, target_key: str) -> str:
    try:
        from agent_extension import control_target_raw

        return control_target_raw(gov, target_key)
    except Exception:
        return str((gov or {}).get(target_key) or "").strip()


def _policy_applies(host: str, enabled: bool, target_key: str) -> bool:
    """Browser Settings toggle + target websites — same gate as extension (empty / none = off)."""
    if not enabled or not _desktop_target_active(host):
        return False
    return _gov_raw_applies(host, _control_target_raw(_desktop_gov(), target_key))


def _clipboard_policy_applies(host: str) -> bool:
    gov = _desktop_gov()
    return _policy_applies(host, bool(gov.get("block_clipboard")), "clipboard_target_websites")


def _screenshot_policy_applies(host: str) -> bool:
    gov = _desktop_gov()
    return _policy_applies(host, bool(gov.get("block_screenshot")), "screenshot_target_websites")


def _upload_policy_applies(host: str) -> bool:
    gov = _desktop_gov()
    return _policy_applies(host, bool(gov.get("block_upload")), "upload_target_websites")


def _drag_drop_policy_applies(host: str) -> bool:
    gov = _desktop_gov()
    return _policy_applies(host, bool(gov.get("block_drag_drop")), "drag_drop_target_websites")


def _download_policy_applies(host: str) -> bool:
    gov = _desktop_gov()
    return _policy_applies(host, bool(gov.get("block_download")), "download_target_websites")


def _file_type_policy_applies(host: str) -> bool:
    gov = _desktop_gov()
    return _policy_applies(host, bool(gov.get("block_file_extension")), "file_extension_target_websites")


def _corporate_policy_applies(host: str) -> bool:
    gov = _desktop_gov()
    return _policy_applies(host, bool(gov.get("enforce_corporate_domains")), "corporate_target_websites")


def _file_extension_blocked(host: str, path: str) -> tuple[bool, str]:
    """Return (blocked, message) when Browser Settings file-type filter rejects this file."""
    if not path or not _file_type_policy_applies(host):
        return False, ""
    gov = _desktop_gov()
    mode = str(gov.get("file_extension_mode") or "block_listed").strip().lower()
    fname = os.path.basename(path)
    ext = os.path.splitext(fname)[1].lower().lstrip(".")
    restricted = [
        x.strip().lstrip(".").lower()
        for x in re.split(r"[,;\s]+", str(gov.get("restricted_file_extensions") or ""))
        if x.strip()
    ]
    allowed = [
        x.strip().lstrip(".").lower()
        for x in re.split(r"[,;\s]+", str(gov.get("allowed_file_extensions") or ""))
        if x.strip()
    ]
    blocked = False
    if mode == "allow_listed":
        if allowed and ext not in allowed:
            blocked = True
            msg = (
                str(gov.get("file_extension_block_message") or "").strip()
                or f"File '{fname}' is not permitted. Only approved file types "
                f"({', '.join('.' + e for e in allowed)}) may be uploaded."
            )
        else:
            msg = ""
    else:
        if restricted and ext in restricted:
            blocked = True
            msg = (
                str(gov.get("file_extension_block_message") or "").strip()
                or f"File '{fname}' (.{ext}) is restricted by corporate DLP policy."
            )
        else:
            msg = ""
    return blocked, (msg if blocked else "")


_seen_account_email: dict[str, str] = {}


def _remember_account_email(host: str, email: str) -> None:
    em = (email or "").strip().lower()
    if "@" not in em:
        return
    _seen_account_email[_normalize_dom(host)] = em


def _account_email_for(host: str) -> str:
    return _seen_account_email.get(_normalize_dom(host), "")


_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")


def _first_email_in(text: str) -> str:
    m = _EMAIL_RE.search(text or "")
    return (m.group(0).lower() if m else "")


def _harvest_account_email(uia: _UIAutomation | None, host: str) -> str:
    """Find the email shown inside the AI app UI only (never machine AD identity).

    Domain validation must prove the *app login*, not the Windows user UPN —
    otherwise a corporate laptop always passes while ChatGPT is on a personal account.
    """
    known = _account_email_for(host)
    if known:
        return known

    # Window title
    try:
        hwnd = windll.user32.GetForegroundWindow()
        title_buf = (wintypes.WCHAR * 512)()
        windll.user32.GetWindowTextW(hwnd, title_buf, 512)
        found = _first_email_in(title_buf.value or "")
        if found:
            _remember_account_email(host, found)
            return found
    except Exception:
        pass

    # Bounded UIA walk — profile menus / account labels often expose the address.
    if uia:
        try:
            hwnd = windll.user32.GetForegroundWindow()
            root = uia.from_hwnd(hwnd)
            if root:
                queue_: list = [root]
                seen = 0
                try:
                    while queue_ and seen < 350:
                        el = queue_.pop(0)
                        seen += 1
                        try:
                            blob = f"{uia.name_of(el) or ''} {uia.value_of(el) or ''}"
                            found = _first_email_in(blob)
                            if found:
                                _remember_account_email(host, found)
                                return found
                            ctype = uia.control_type(el)
                            # Skip huge chat documents — profile chrome is enough.
                            if ctype == _UIA_DOCUMENT:
                                continue
                            child = uia.first_child(el)
                            while child:
                                queue_.append(child)
                                child = uia.next_sibling(child)
                        finally:
                            _release(el)
                finally:
                    for el in queue_:
                        _release(el)
        except Exception:
            pass

    return ""


def _corporate_block_on_send(host: str, url: str, uia: _UIAutomation | None) -> tuple[bool, str]:
    """Domain validation on Send — same Browser Settings as the extension.

    Fail-closed when the AI app login email cannot be read: do not trust Windows AD
    identity (that wrongly allows personal ChatGPT on a corporate laptop).
    """
    if not _corporate_policy_applies(host):
        return False, ""
    gov = _desktop_gov()
    default_msg = str(gov.get("corporate_block_message") or "").strip() or (
        "Personal accounts are restricted by corporate security policy. Please log in with your company account."
    )
    email = _harvest_account_email(uia, host)
    if not email:
        print(
            f"[Gateway Guard] Desktop domain validation blocked ({host}): app login email not found",
            flush=True,
        )
        return True, default_msg
    email_domain = email.split("@")[-1] if "@" in email else ""
    try:
        from agent_extension import authorize_ai_session

        result = authorize_ai_session(
            {
                "provider": host,
                "page_url": url,
                "user_email": email,
                "email_domain": email_domain,
                "policy_version": 1,
            }
        ) or {}
    except Exception as exc:
        print(f"[Gateway Guard] Desktop corporate check failed ({host}): {exc}", flush=True)
        # Fail-closed when policy is on but the check itself errors.
        return True, default_msg
    decision = str(result.get("decision") or "allow").lower()
    reason = str(result.get("reason_code") or "").upper()
    if decision == "block" or reason in ("PENDING_AUTHENTICATION", "EMAIL_NOT_VERIFIED"):
        msg = str(result.get("message") or "").strip() or default_msg
        return True, msg
    return False, ""


def _log_desktop_governance(host: str, url: str, prompt: str, title: str, message: str, monitor: str = "app") -> None:
    """Log Browser Settings block to Prompt History (same prefixes as extension)."""
    key = f"{host}|{prompt[:40]}"
    now = time.monotonic()
    if now - float(_gov_log_at.get(key) or 0) < 4.0:
        return
    _gov_log_at[key] = now
    if len(_gov_log_at) > 64:
        _gov_log_at.clear()
    def _report() -> None:
        # Runs off the low-level hook thread: a slow backend must never stall input hooks.
        write_prompt_log("GOVERNANCE", url, prompt, action="Blocked")
        try:
            _check(
                host, url, prompt, eval_only=False,
                is_blocked=True, rule=title, action="BLOCK", message=message, monitor=monitor,
            )
        except Exception as exc:
            print(f"[Gateway Guard] Desktop governance log failed: {exc}", flush=True)
        notice = _detailed_notice("governance", host, title, (message or "").strip())
        _notify(f"YP-Raksha - {title}", notice, modal=True)

    threading.Thread(target=_report, name="gov-report", daemon=True).start()


_drag_src: dict = {"exe": "", "x": 0, "y": 0, "at": 0.0, "recent_snap": {}}
_VK_ESCAPE = 0x1B
_INPUT_MOUSE_LEFTUP = 0x0004


def _window_exe_at(x: int, y: int) -> tuple[str, int]:
    try:
        h = windll.user32.WindowFromPoint(wintypes.POINT(int(x), int(y)))
        root = _root_hwnd(int(h or 0))
        pid = wintypes.DWORD()
        windll.user32.GetWindowThreadProcessId(root, byref(pid))
        return _process_basename(int(pid.value)), root
    except Exception:
        return "", 0


def _note_drag_start(x: int, y: int) -> None:
    exe, _root = _window_exe_at(x, y)
    recent_snap: dict[str, float] = {}
    try:
        recent_snap = _snapshot_recent_mtimes()
    except Exception:
        recent_snap = {}
    _drag_src.update(exe=exe, x=x, y=y, at=time.monotonic(), recent_snap=recent_snap)


def _drop_onto_blocked_browser(x: int, y: int, src: dict | None = None) -> bool:
    """Mouse-up = a file drop from another app onto a browser tab whose drag-drop is blocked.

    Cancels the OLE drag (Esc) and releases the button, so nothing lands in the page.
    Only when the extension is not live (it blocks drops inside the page itself).
    """
    src = dict(src if src is not None else _drag_src)
    if not src.get("exe") or time.monotonic() - float(src.get("at") or 0) > 120:
        return False
    if abs(x - int(src["x"])) + abs(y - int(src["y"])) < 12:
        return False
    exe, root = _window_exe_at(x, y)
    if not _is_browser_exe(exe) or exe == src["exe"] or _extension_live():
        return False
    host = _browser_tab_host(root)
    if not host or not _browser_policy("drag_drop", host):
        return False
    try:
        esc_dn = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_ESCAPE, wScan=_scan_for(_VK_ESCAPE)))
        esc_up = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_ESCAPE, wScan=_scan_for(_VK_ESCAPE), dwFlags=_KEYEVENTF_KEYUP))
        btn_up = INPUT(type=_INPUT_MOUSE, mi=MOUSEINPUT(dwFlags=_INPUT_MOUSE_LEFTUP))
        batch = (INPUT * 3)(esc_dn, esc_up, btn_up)
        windll.user32.SendInput(3, batch, sizeof(INPUT))
    except Exception:
        return False
    gov = _desktop_gov()
    msg = str(gov.get("drag_drop_block_message") or gov.get("governance_block_message") or "")
    _log_desktop_governance(
        host, f"https://{host}/",
        "--drag drop [DRAG DROP RESTRICTED] File dropped onto website",
        "Drag & Drop Restricted",
        msg or "Dragging files onto this website is restricted by corporate security policy.",
        monitor="browser",
    )
    return True


def _schedule_desktop_drop_predict(x: int, y: int, src: dict | None = None) -> None:
    """Explorer/Finder drag onto Claude/ChatGPT/… OR browser tab (extension OFF) → extract+rules."""
    src = dict(src if src is not None else {})
    if not src.get("exe") or time.monotonic() - float(src.get("at") or 0) > 120:
        return
    if abs(x - int(src.get("x") or 0)) + abs(y - int(src.get("y") or 0)) < 12:
        return
    exe, root = _window_exe_at(x, y)
    # Drop must land on a desktop AI app or browser, not the same Explorer window.
    if not exe or exe == src.get("exe"):
        return
    app = desktop_app_for_process(exe, root)
    host = url = ""
    if app:
        host, url = app
    elif _is_browser_exe(exe) and not _extension_live():
        # Mode B: extension disconnected — Guard owns file extract+rules on the tab.
        tab = _browser_tab_host(root)
        if tab and (_desktop_target_active(tab) or _browser_site_in_targets(tab)):
            host, url = tab, f"https://{tab}/"
    if not host:
        return
    if not (_desktop_target_active(host) or _browser_site_in_targets(host)):
        return
    # Governance-only block still allows content predict (same as Open-dialog path).
    snap = dict(src.get("recent_snap") or {})
    _last_open_dialog_at[host] = time.monotonic()
    _last_app_hwnd[host] = root

    def _run() -> None:
        # Electron often updates Recent / chips a beat after the drop lands.
        paths: list[str] = []
        for delay in (0.35, 0.9, 1.6, 2.4):
            time.sleep(delay)
            try:
                recent = _recent_targets_newer_than(snap, max_age_s=90.0)
            except Exception:
                recent = []
            chip_paths: list[str] = []
            try:
                uia = _UIAutomation()
                chips = list(_uia_attachment_names(uia, host) or [])
            except Exception:
                chips = []
            for chip in chips:
                found = _find_named_file(chip)
                if found:
                    chip_paths.append(found)
            # Keep merging until chip count stabilizes or Recent covers the drop.
            paths = _merge_unique_paths(paths, recent, chip_paths)
            if chips and len(paths) >= len(chips):
                break
            if paths and not chips and delay >= 1.6:
                break
        clean = _merge_unique_paths(paths)
        print(
            f"[Gateway Guard] DROP DEBUG | {host} | recent={[os.path.basename(p) for p in recent]!r} | "
            f"chips={chips!r} | chip_paths={[os.path.basename(p) for p in chip_paths]!r} | "
            f"final={[os.path.basename(p) for p in clean]!r}",
            flush=True,
        )
        if not clean:
            print(
                f"[Gateway Guard] Desktop drag-drop — no file paths yet | {host} "
                f"(Send recover still applies)",
                flush=True,
            )
            return
        print(
            f"[Gateway Guard] Desktop drag-drop → predict | {host} | "
            f"{', '.join(os.path.basename(p) for p in clean)}",
            flush=True,
        )
        try:
            _predict_many(host, url, clean)
        except Exception as exc:
            print(f"[Gateway Guard] Desktop drag-drop predict failed: {exc}", flush=True)

    threading.Thread(target=_run, name="desktop-drop-predict", daemon=True).start()


def _schedule_dialog_late_recover(host: str, url: str, snap: dict, already: list[str]) -> None:
    """Open dialog closed but not every picked file was found yet.

    Windows writes the Recent .lnk entries and the app draws its chips a beat AFTER
    the dialog closes, so a multi-select often had 0-1 paths at close time and the
    rest were never predicted. Retry Recent + composer chips a few times (same as the
    drag-drop path) and predict only the files that are still missing.
    """
    done = {p.strip().lower() for p in (already or []) if p}

    def _run() -> None:
        paths: list[str] = []
        chips: list[str] = []
        for delay in (0.4, 0.9, 1.6, 2.5):
            time.sleep(delay)
            try:
                recent = _recent_targets_newer_than(snap, max_age_s=120.0) if snap else []
            except Exception:
                recent = []
            chip_paths: list[str] = []
            try:
                chips = list(_uia_attachment_names(_UIAutomation(), host) or [])
            except Exception:
                chips = []
            for chip in chips:
                found = _find_named_file(chip)
                if found:
                    chip_paths.append(found)
            paths = _merge_unique_paths(paths, recent, chip_paths)
            if chips and len(paths) >= len(chips):
                break
        new = [p for p in paths if p.strip().lower() not in done]
        if chips:
            # Only files really sitting in the composer — never an unrelated Recent file.
            new = [p for p in new if any(_staged_name_matches_chip(os.path.basename(p), c) for c in chips)]
        elif done:
            # No chips readable and the dialog already gave us files: trust those only.
            new = []
        print(
            f"[Gateway Guard] DIALOG LATE RECOVER DEBUG | {host} | chips={chips!r} | "
            f"found={[os.path.basename(p) for p in paths]!r} | "
            f"new={[os.path.basename(p) for p in new]!r}",
            flush=True,
        )
        if not new:
            if not paths and not (already or []):
                # A newer attach happened but its files could not be identified. Any file
                # staged before it is NOT what the user is sending now — never judge this
                # Send by that old file (the proxy still checks the real upload bytes).
                _dialog_unresolved_at[host] = time.monotonic()
                print(
                    f"[Gateway Guard] Newer attach unresolved — older staged files are stale | {host}",
                    flush=True,
                )
            return
        try:
            _predict_many(host, url, _merge_unique_paths(list(already or []), new))
        except Exception as exc:
            print(f"[Gateway Guard] Dialog late recover predict failed: {exc}", flush=True)

    threading.Thread(target=_run, name="desktop-dialog-late-recover", daemon=True).start()


def _empty_clipboard() -> None:
    if IS_WIN:
        try:
            if windll.user32.OpenClipboard(None):
                try:
                    windll.user32.EmptyClipboard()
                finally:
                    windll.user32.CloseClipboard()
        except Exception:
            pass
        return
    if IS_MAC:
        try:
            subprocess.run(["pbcopy"], input=b"", check=False, timeout=2)
        except Exception:
            pass
        try:
            from AppKit import NSPasteboard  # type: ignore

            NSPasteboard.generalPasteboard().clearContents()
        except Exception:
            pass


def _clipboard_has_user_content() -> bool:
    """True when clipboard holds text, image, or files (UI Copy buttons set these without Ctrl+C)."""
    if IS_WIN:
        try:
            # CF_UNICODETEXT=13, CF_TEXT=1, CF_BITMAP=2, CF_DIB=8, CF_HDROP=15, CF_DIBV5=17
            for fmt in (13, 1, 2, 8, 15, 17):
                if windll.user32.IsClipboardFormatAvailable(fmt):
                    return True
        except Exception:
            return False
        return False
    if IS_MAC:
        try:
            from AppKit import NSPasteboard, NSPasteboardTypeString  # type: ignore

            pb = NSPasteboard.generalPasteboard()
            types = list(pb.types() or [])
            if types:
                return True
            if pb.stringForType_(NSPasteboardTypeString):
                return True
        except Exception:
            try:
                r = subprocess.run(
                    ["pbpaste"],
                    capture_output=True,
                    timeout=2,
                    check=False,
                )
                return bool((r.stdout or b"").strip())
            except Exception:
                return False
        return False
    return False


_clip_ui_block_log_at = 0.0


def _scrub_ui_clipboard_copies() -> None:
    """Block in-app Copy buttons (ChatGPT ✓ / ⋯ Copy) — they bypass Ctrl+C hooks."""
    global _clip_ui_block_log_at
    if time.monotonic() < float(_replay_until or 0):
        return
    if time.monotonic() < _screenshot_block_until:
        return
    basename, hwnd = _foreground()
    host = url = ""
    where = "AI app"
    mon = "app"
    app = desktop_app_for_process(basename, hwnd) if basename else None
    if app and _desktop_target_active(app[0]) and _clipboard_policy_applies(app[0]):
        host, url = app[0], app[1]
    elif _is_browser_exe(basename):
        bt = _browser_target_for(basename, hwnd)
        if bt and _browser_policy("clipboard", bt[0]):
            host, url = bt[0], bt[1]
            where = "website"
            mon = "browser"
    if not host or not _clipboard_has_user_content():
        return
    _empty_clipboard()
    now = time.monotonic()
    if now - _clip_ui_block_log_at < 4.0:
        return
    _clip_ui_block_log_at = now
    gov = _desktop_gov()
    msg = str(gov.get("clipboard_block_message") or gov.get("governance_block_message") or "")
    _log_desktop_governance(
        host,
        url,
        "--copy paste [CLIPBOARD COPY]",
        "Clipboard Copy Restricted",
        msg or f"Clipboard copying from this {where} is restricted by corporate security policy.",
        monitor=mon,
    )


def _close_snip_tools() -> None:
    """Close Windows Snipping Tool / macOS Screenshot.app if a blocked capture started them."""
    try:
        if IS_WIN:
            for name in ("ScreenSketch.exe", "SnippingTool.exe", "SnipOverlay.exe", "ScreenClippingHost.exe"):
                subprocess.Popen(
                    ["taskkill", "/F", "/IM", name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=_CREATE_NO_WINDOW,
                )
        elif IS_MAC:
            for name in ("Screenshot", "screencaptureui", "ScreenCaptureEngine"):
                subprocess.Popen(
                    ["pkill", "-x", name],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            subprocess.Popen(
                ["pkill", "-f", "Screenshot.app"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except Exception:
        pass


def _screenshot_folders() -> list[str]:
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, "Pictures", "Screenshots"),
        os.path.join(home, "OneDrive", "Pictures", "Screenshots"),
        os.path.join(home, "OneDrive", "Screenshots"),
        os.path.join(home, "Desktop"),
        os.path.join(home, "Pictures"),
    ]
    # Localized / known-folder Pictures\Screenshots
    if IS_WIN:
        pics = _known_folder("pictures")
        if pics:
            candidates.append(os.path.join(pics, "Screenshots"))
    out: list[str] = []
    seen: set[str] = set()
    for path in candidates:
        key = os.path.normcase(os.path.abspath(path))
        if key in seen or not os.path.isdir(path):
            continue
        seen.add(key)
        out.append(path)
    return out


def _purge_recent_screenshot_files(since_unix: float) -> None:
    """Delete screenshot files the OS may have written despite the key hook."""
    cutoff = since_unix - 1.5
    for folder in _screenshot_folders():
        try:
            for name in os.listdir(folder):
                lower = name.lower()
                if not (lower.endswith(".png") or lower.endswith(".jpg") or lower.endswith(".jpeg")):
                    continue
                if "screen" not in lower and "snip" not in lower and "capture" not in lower:
                    # Win+PrtScn uses "Screenshot (N).png"; macOS "Screen Shot …" / "Screenshot …"
                    if not lower.startswith("screenshot") and not lower.startswith("screen shot"):
                        continue
                path = os.path.join(folder, name)
                try:
                    if os.path.getmtime(path) >= cutoff:
                        os.remove(path)
                except Exception:
                    pass
        except Exception:
            pass


def _flash_black_shield(duration_ms: int = 1600) -> None:
    """Cover all monitors with black so any in-flight capture is unusable."""

    def _run() -> None:
        try:
            import tkinter as tk

            root = tk.Tk()
            root.withdraw()
            windows: list = []
            vx, vy, vw, vh = 0, 0, 1920, 1080
            try:
                if IS_WIN and windll:
                    # Primary + virtual screen (covers multi-monitor span)
                    vx = int(windll.user32.GetSystemMetrics(76))  # SM_XVIRTUALSCREEN
                    vy = int(windll.user32.GetSystemMetrics(77))
                    vw = int(windll.user32.GetSystemMetrics(78)) or int(windll.user32.GetSystemMetrics(0))
                    vh = int(windll.user32.GetSystemMetrics(79)) or int(windll.user32.GetSystemMetrics(1))
                else:
                    vw = int(root.winfo_screenwidth() or 1920)
                    vh = int(root.winfo_screenheight() or 1080)
            except Exception:
                vx, vy, vw, vh = 0, 0, 1920, 1080
            win = tk.Toplevel(root)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            try:
                win.attributes("-alpha", 1.0)
            except Exception:
                pass
            win.configure(bg="#000000")
            win.geometry(f"{max(vw, 800)}x{max(vh, 600)}+{vx}+{vy}")
            win.update_idletasks()
            windows.append(win)

            def _close() -> None:
                for w in windows:
                    try:
                        w.destroy()
                    except Exception:
                        pass
                try:
                    root.destroy()
                except Exception:
                    pass

            root.after(max(400, int(duration_ms)), _close)
            root.mainloop()
        except Exception as exc:
            print(f"[Gateway Guard] Screenshot shield failed: {exc}", flush=True)

    threading.Thread(target=_run, name="screenshot-shield", daemon=True).start()


def _enforce_screenshot_block() -> None:
    """Really stop capture: black shield + kill snip + scrub clipboard + delete saved PNGs."""
    global _screenshot_block_until
    started = time.time()
    _screenshot_block_until = time.monotonic() + 3.0
    # Shield first — capture must see black, not the ChatGPT window / MessageBox.
    _flash_black_shield(1600)
    _empty_clipboard()
    _close_snip_tools()
    _purge_recent_screenshot_files(started)

    def _scrub_later() -> None:
        for delay in (0.05, 0.15, 0.35, 0.7, 1.2, 2.0, 2.8):
            time.sleep(delay)
            if time.monotonic() > _screenshot_block_until:
                break
            _empty_clipboard()
            _close_snip_tools()
            _purge_recent_screenshot_files(started)

    threading.Thread(target=_scrub_later, name="screenshot-scrub", daemon=True).start()


def _watch_snip_tools_while_restricted() -> None:
    """If Snipping Tool opens while a restricted AI app is focused, force the block again."""
    basename, hwnd = _foreground()
    app = desktop_app_for_process(basename, hwnd) if basename else None
    active = False
    if app and _desktop_target_active(app[0]) and _screenshot_policy_applies(app[0]):
        active = True
    elif _is_browser_exe(basename):
        bt = _browser_target_for(basename, hwnd)
        if bt and _browser_policy("screenshot", bt[0]):
            active = True
    if not active:
        return
    try:
        import subprocess

        out = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq ScreenSketch.exe"],
            creationflags=_CREATE_NO_WINDOW,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="ignore",
        )
        if "ScreenSketch.exe" in (out or ""):
            _enforce_screenshot_block()
            return
        out2 = subprocess.check_output(
            ["tasklist", "/FI", "IMAGENAME eq SnippingTool.exe"],
            creationflags=_CREATE_NO_WINDOW,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="ignore",
        )
        if "SnippingTool.exe" in (out2 or ""):
            _enforce_screenshot_block()
    except Exception:
        pass


def _is_screenshot_shortcut(vk: int) -> bool:
    """PrintScreen or Win/Ctrl+Shift+S snip hotkey."""
    if vk == _VK_SNAPSHOT:
        return True
    if vk == _VK_S and _key_down(_VK_SHIFT) and (_key_down(_VK_LWIN) or _key_down(_VK_RWIN) or _key_down(_VK_CONTROL)):
        return True
    return False


def _close_window(hwnd: int) -> None:
    try:
        # WM_CLOSE
        windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)
    except Exception:
        pass


# ── Browser dual-path (Win + Mac) ─────────────────────────────────────────────
# Extension ON/Connected (browser_enforcement_owner() == "extension"):
#   → Extension owns in-page Target UX (prompt check, clipboard, drag-drop, screenshot UI).
#   → EXE skips Mode B browser hotkeys / omnibox / osascript tab polling (CPU saver).
# Extension OFF/removed (browser_enforcement_owner() == "guard"):
#   → Guard EXE + MitM proxy Mode B owns the same Browser Settings on the active tab.
# Always (either owner):
#   → Proxy still enforces site block, uploads, and file downloads as safety net.

_BROWSER_EXES = frozenset({
    "chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
    "firefox.exe", "chromium.exe", "arc.exe", "yandex.exe", "browser.exe", "iexplore.exe",
})
_UIA_EDIT = 50004
_UIA_DOCUMENT = 50030
_GA_ROOT = 2
_browser_tab: dict[int, tuple[str, float]] = {}  # root hwnd -> (host, monotonic ts)
_browser_tab_page: dict[int, str] = {}  # root hwnd -> address-bar text of the active tab
_browser_tab_lock = threading.Lock()
_ext_live_cache: tuple[float, bool] = (0.0, False)
_URLISH = re.compile(r"^(?:[a-z][a-z0-9+.-]*://)?([a-z0-9-]+(?:\.[a-z0-9-]+)+)(?::\d+)?(?:[/?#].*)?$", re.I)


def _root_hwnd(hwnd: int) -> int:
    try:
        return int(windll.user32.GetAncestor(hwnd, _GA_ROOT) or hwnd or 0)
    except Exception:
        return int(hwnd or 0)


def _is_browser_exe(basename: str) -> bool:
    return (basename or "").strip().lower() in _BROWSER_EXES


def _extension_live() -> bool:
    """True while the YP-Raksha extension is Connected (Win+Mac, hook-safe cache).

    Connected → longer cache (less CPU). Off/missing → short cache so Mode B Guard
    picks up browser site-block / clipboard / search / Target sites quickly.
    """
    global _ext_live_cache
    now = time.monotonic()
    at, live = _ext_live_cache
    ttl = 3.0 if live else 1.0
    if now - at < ttl:
        return live
    try:
        from agent_extension import get_extension_status

        live = get_extension_status() == "connected"
    except Exception:
        live = False
    _ext_live_cache = (now, live)
    return live


def browser_enforcement_owner() -> str:
    """Who owns in-browser Target-site UX (Win+Mac).

    - \"extension\": extension ON/Connected → page Guard (prompt UI, clipboard, etc.)
    - \"guard\": extension OFF/removed → EXE + MitM proxy Mode B

    Site block / uploads / downloads stay enforced by the proxy as a safety net either way.
    """
    return "extension" if _extension_live() else "guard"


def _host_from_omnibox(text: str) -> str:
    t = (text or "").strip()
    if not t or " " in t:
        return ""
    m = _URLISH.match(t)
    return _normalize_dom(m.group(1)) if m else ""


def _read_browser_tab_host(uia: _UIAutomation, hwnd: int, out: dict | None = None) -> str:
    """Address-bar host of the active tab (Chrome/Edge/Brave/Opera/Vivaldi/Firefox).

    Breadth-first over the browser chrome only (page Documents are skipped), bounded.
    `out["page"]` receives the address-bar text (no #fragment) so callers can see page changes.
    """
    root = uia.from_hwnd(hwnd)
    if not root:
        return ""
    queue_: list = [root]
    seen = 0
    found = ""
    try:
        while queue_ and seen < 400 and not found:
            el = queue_.pop(0)
            seen += 1
            try:
                ctype = uia.control_type(el)
                if ctype == _UIA_EDIT:
                    _omni = uia.value_of(el)
                    found = _host_from_omnibox(_omni)
                    if found and out is not None:
                        out["page"] = str(_omni or "").split("#", 1)[0].strip()
                if ctype != _UIA_DOCUMENT and not found:
                    child = uia.first_child(el)
                    while child:
                        queue_.append(child)
                        child = uia.next_sibling(child)
            finally:
                _release(el)
    finally:
        for el in queue_:
            _release(el)
    return found


def _refresh_browser_tab(uia: _UIAutomation | None) -> None:
    """Worker-thread poll: remember the active tab host of the foreground browser."""
    if uia is None:
        return
    basename, hwnd = _foreground()
    if not hwnd or not _is_browser_exe(basename):
        return
    root = _root_hwnd(hwnd)
    seen_page: dict = {}
    host = _read_browser_tab_host(uia, root, seen_page)
    cleared_hosts: set[str] = set()
    with _browser_tab_lock:
        if host:
            prev_host = (_browser_tab.get(root) or ("", 0.0))[0]
            page = str(seen_page.get("page") or "")
            prev_page = _browser_tab_page.get(root)
            _browser_tab_page[root] = page
            # A different page / tab / chat: text typed on the previous page is not the next prompt.
            if prev_page is not None and page and prev_page != page:
                cleared_hosts = {h for h in (prev_host, host) if h}
            _browser_tab[root] = (host, time.monotonic())
        else:
            _browser_tab.pop(root, None)
            _browser_tab_page.pop(root, None)
        if len(_browser_tab) > 64:
            _browser_tab.clear()
            _browser_tab_page.clear()
    for h in cleared_hosts:
        try:
            clear_typed(h)
        except Exception:
            pass


def _browser_tab_host(hwnd: int) -> str:
    with _browser_tab_lock:
        ent = _browser_tab.get(_root_hwnd(hwnd))
    return ent[0] if ent else ""


# Hosts whose prompt request the Guard proxy reads AND rewrites on the wire
# (Prompt Log shows "REDACTED rewrite OK" for each). For these, Redact / Block→mask is
# applied in the network — the composer is never touched, so the user sees no change.
# Rewrite is fail-closed: a miss blocks the request, the original never leaves.
_WIRE_MASK_HOSTS = (
    "chatgpt.com",
    "chat.openai.com",
    "claude.ai",
    "chat.deepseek.com",
    "perplexity.ai",
    "chat.mistral.ai",
    "chat.z.ai",
    "chat.qwen.ai",
)
_wire_proxy_up: dict = {"at": 0.0, "ok": False}
_proxy_listen_cache: dict = {"at": 0.0, "ok": False}


def _proxy_listening() -> bool:
    """True when the Guard MitM proxy accepts connections (3 s cache, never raises)."""
    now = time.monotonic()
    if now - float(_proxy_listen_cache.get("at") or 0) < 3.0:
        return bool(_proxy_listen_cache.get("ok"))
    ok = False
    try:
        import socket

        port = 18103
        try:
            from agent_config import PROXY_PORT  # type: ignore

            port = int(PROXY_PORT or port)
        except Exception:
            pass
        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
            ok = True
    except Exception:
        ok = False
    _proxy_listen_cache["at"] = now
    _proxy_listen_cache["ok"] = ok
    return ok


def _wire_mask_ok(host: str, monitor: str = "app") -> bool:
    """True when this host's send can be masked by the proxy instead of the composer.

    Browser tabs only: desktop apps may send prompts outside the proxy (Codex desktop's
    prompt traffic never reaches the MitM) — they keep the composer mask so the
    original can never go out.
    """
    if (monitor or "app") != "browser":
        return False
    h = _normalize_dom(host)
    if not h or not any(h == d or h.endswith("." + d) for d in _WIRE_MASK_HOSTS):
        return False
    now = time.monotonic()
    if now - float(_wire_proxy_up.get("at") or 0) < 3.0:
        return bool(_wire_proxy_up.get("ok"))
    ok = False
    try:
        import socket

        port = 18103
        try:
            from agent_config import PROXY_PORT  # type: ignore

            port = int(PROXY_PORT or port)
        except Exception:
            pass
        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
            ok = True
    except Exception:
        ok = False
    _wire_proxy_up.update(at=now, ok=ok)
    return ok


_browser_prompt_target_cache: dict[str, tuple[float, bool]] = {}


def _browser_prompt_target(host: str) -> bool:
    """Extension OFF: browser tab is an AI Target Website → Guard gates Enter/Send for text too.

    Called per keystroke from the event tap / keyboard hook → 3s per-host cache.
    """
    if not host or _extension_live():
        return False
    now = time.monotonic()
    got = _browser_prompt_target_cache.get(host)
    if got and now - got[0] < 3.0:
        return got[1]
    val = bool(_browser_site_in_targets(host))
    if len(_browser_prompt_target_cache) > 256:
        _browser_prompt_target_cache.clear()
    _browser_prompt_target_cache[host] = (now, val)
    return val


def _browser_site_in_targets(host: str) -> bool:
    """Admin Target Website only (no 'any DLP rule → every site' shortcut used for apps)."""
    try:
        from agent_extension import host_monitored, monitored_hosts

        return bool(host_monitored(_normalize_dom(host), list(monitored_hosts() or [])))
    except Exception:
        return False


_BROWSER_GOV_KEYS = {
    "screenshot": ("block_screenshot", "screenshot_target_websites"),
    "download": ("block_download", "download_target_websites"),
    "clipboard": ("block_clipboard", "clipboard_target_websites"),
    "drag_drop": ("block_drag_drop", "drag_drop_target_websites"),
}


def _browser_policy(kind: str, host: str) -> bool:
    flag, key = _BROWSER_GOV_KEYS[kind]
    gov = _desktop_gov()
    if not host or not bool(gov.get(flag)):
        return False
    raw = _control_target_raw(gov, key)
    if not raw or raw.lower() == "none":
        return False
    if raw.upper() in ("ALL", "*"):
        return _browser_site_in_targets(host)
    return _gov_raw_applies(host, raw, monitored_fallback=False)


def _browser_target_for(basename: str, hwnd: int) -> tuple[str, str] | None:
    """(host, url) when this is a browser window on a known tab and the extension is NOT live."""
    if not _is_browser_exe(basename) or _extension_live():
        return None
    host = _browser_tab_host(hwnd)
    if not host:
        return None
    return host, f"https://{host}/"


_GOV_KEYS = frozenset({_VK_C, _VK_X, _VK_V, _VK_INSERT, _VK_S, _VK_SNAPSHOT})


def _app_policy(kind: str, host: str) -> bool:
    return {
        "screenshot": _screenshot_policy_applies,
        "download": _download_policy_applies,
        "clipboard": _clipboard_policy_applies,
        "drag_drop": _drag_drop_policy_applies,
    }[kind](host)


def _try_block_desktop_governance(host: str, url: str, vk: int, policy=None, where: str = "AI app") -> bool:
    """Swallow clipboard / screenshot / download shortcuts when Browser Settings say so.

    Returns True when the key must be eaten (not delivered to the desktop app).
    Injected Guard replay keys are never blocked by the caller.
    policy(kind, host) decides per feature (desktop apps vs browser tabs).
    """
    pol = policy or _app_policy
    _mon = "browser" if where == "website" else "app"

    def _gov_log(*a):
        _log_desktop_governance(*a, monitor=_mon)

    ctrl = _key_down(_VK_CONTROL)
    shift = _key_down(_VK_SHIFT)
    win = _key_down(_VK_LWIN) or _key_down(_VK_RWIN)
    gov = _desktop_gov()

    # Screenshot: PrintScreen / Alt+PrintScreen / Win+Shift+S / Ctrl+Shift+S / Win+PrintScreen
    # Eating the key alone is not enough on Windows — also scrub clipboard + kill snip tools.
    if _is_screenshot_shortcut(vk) and pol("screenshot", host):
        msg = str(gov.get("screenshot_block_message") or gov.get("governance_block_message") or "")
        _enforce_screenshot_block()
        _gov_log(
            host,
            url,
            "--screenshot [SCREEN CAPTURE RESTRICTED] Capture Shortcut Detected",
            "Screen Capture Restricted",
            msg or f"Screen capture is restricted on this {where} by corporate security policy.",
        )
        return True

    # Download / export: Ctrl+S (Save) — not Win+Shift+S or Ctrl+Shift+S snip
    if ctrl and not shift and not win and vk == _VK_S and pol("download", host):
        msg = str(gov.get("download_block_message") or gov.get("governance_block_message") or "")
        _gov_log(
            host,
            url,
            "--download [DOWNLOAD RESTRICTED] Save Shortcut Detected",
            "Download Restricted",
            msg or f"Downloading / saving from this {where} is restricted by corporate security policy.",
        )
        return True

    if pol("clipboard", host):
        is_copy = ctrl and vk in (_VK_C, _VK_X)
        is_paste = (ctrl and vk == _VK_V) or (shift and vk == _VK_INSERT)
        if is_copy or is_paste:
            msg = str(gov.get("clipboard_block_message") or gov.get("governance_block_message") or "")
            if is_copy:
                _empty_clipboard()
                _gov_log(
                    host,
                    url,
                    "--copy paste [CLIPBOARD COPY]",
                    "Clipboard Copy Restricted",
                    msg or f"Clipboard copying from this {where} is restricted by corporate security policy.",
                )
            else:
                _gov_log(
                    host,
                    url,
                    "--copy paste [CLIPBOARD PASTE]",
                    "Clipboard Paste Restricted",
                    msg or f"Clipboard pasting into this {where} is restricted by corporate security policy.",
                )
            return True
    return False


def _set_clipboard_text(text: str) -> bool:
    """Put Unicode text on the clipboard for Ctrl+A / Ctrl+V composer replace."""
    import ctypes as _ct

    data = text or ""
    if not windll.user32.OpenClipboard(None):
        return False
    try:
        windll.user32.EmptyClipboard()
        # CF_UNICODETEXT = 13; GMEM_MOVEABLE = 0x0002
        nbytes = (len(data) + 1) * 2
        alloc = windll.kernel32.GlobalAlloc(0x0002, nbytes)
        if not alloc:
            return False
        locked = windll.kernel32.GlobalLock(alloc)
        if not locked:
            windll.kernel32.GlobalFree(alloc)
            return False
        try:
            _ct.memmove(locked, _ct.create_unicode_buffer(data), nbytes)
        finally:
            windll.kernel32.GlobalUnlock(alloc)
        if not windll.user32.SetClipboardData(13, alloc):
            windll.kernel32.GlobalFree(alloc)
            return False
        return True
    finally:
        windll.user32.CloseClipboard()


def _send_hotkey(vk: int) -> None:
    global _replay_until
    _replay_until = time.monotonic() + 0.35
    sc_ctrl, sc_key = _scan_for(_VK_CONTROL), _scan_for(vk)
    down_ctrl = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_CONTROL, wScan=sc_ctrl))
    down_key = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, wScan=sc_key))
    up_key = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=vk, wScan=sc_key, dwFlags=_KEYEVENTF_KEYUP))
    up_ctrl = INPUT(type=_INPUT_KEYBOARD, ki=KEYBDINPUT(wVk=_VK_CONTROL, wScan=sc_ctrl, dwFlags=_KEYEVENTF_KEYUP))
    batch = (INPUT * 4)(down_ctrl, down_key, up_key, up_ctrl)
    windll.user32.SendInput(4, batch, sizeof(INPUT))


def _replace_composer_text(uia: _UIAutomation | None, element, text: str) -> bool:
    """Replace composer content without Electron set_value corruption (missing letters).

    Browser-style redact: verify the composer actually shows the masked text
    before Send (clipboard-only checks can false-pass while UI still has PII).
    """
    body = text or ""
    body_s = body.strip()
    if not body_s:
        return False

    def _composer_shows_masked() -> bool:
        if uia is None or element is None:
            return False
        try:
            live = (uia.value_of(element) or "").strip()
            if live and (live == body_s or body_s in live):
                return True
        except Exception:
            pass
        return False

    # Prefer clipboard paste — ValuePattern often truncates / garbles Electron apps.
    # Retry: ChatGPT.exe often ignores the first Ctrl+A/V if focus is late.
    for _attempt in range(4):
        if not _set_clipboard_text(body):
            break
        try:
            time.sleep(0.06 + (0.04 * _attempt))
            _send_hotkey(_VK_A)
            time.sleep(0.08)
            _send_hotkey(_VK_V)
            time.sleep(0.14)
            clipped = (_clipboard_text() or "").strip()
            clip_ok = clipped == body_s or (body_s and body_s in clipped)
            if _composer_shows_masked():
                return True
            if clip_ok and _attempt >= 2 and uia is None:
                return True
        except Exception as exc:
            print(f"[Gateway Guard] Desktop composer paste failed: {exc}", flush=True)
    if uia is not None and element is not None:
        try:
            if bool(uia.set_value(element, body)):
                time.sleep(0.08)
                if _composer_shows_masked():
                    return True
                # set_value wrote; UIA sometimes lags — accept only if clip matches.
                clipped = (_clipboard_text() or "").strip()
                if clipped == body_s or body_s in clipped:
                    return True
        except Exception:
            return False
    return False


def _prompt_text(uia: _UIAutomation | None, host: str, hwnd: int = 0, snap_typed: str = ""):
    """Prefer the typed key buffer; reconcile with UIA to fill missed letters (never merge 2 prompts).

    snap_typed: Enter/Send hook snapshot (typed buffer is cleared before the worker runs).
    """
    element = None
    uia_text = ""
    if uia is not None:
        element, uia_text = read_composer(uia, hwnd=int(hwnd or 0), host=host or "")
        if _is_placeholder_prompt(uia_text) or not _usable_prompt(uia_text) or _looks_like_transcript(uia_text):
            # Keep element for later replace/focus, but ignore placeholder / junk / history.
            uia_text = ""
    typed_raw = (snap_typed or typed_prompt(host) or "").strip()
    typed = _strip_stale_sent_prefix(host, typed_raw)
    if _is_placeholder_prompt(typed):
        typed = ""
    uia_text = _strip_stale_sent_prefix(host, uia_text or "")

    merged = _reconcile_composer_texts(typed, uia_text, host=host)
    merged = _strip_stale_sent_prefix(host, merged or "")
    # Mac parity: restore leading letters both typed buffer and UIA dropped.
    try:
        repaired = _repair_truncated_with_key_ring(merged, host=host)
        if repaired and len(repaired) > len(merged or ""):
            merged = repaired
    except Exception:
        pass
    if merged and _usable_prompt(merged):
        # Sync buffer forward when UIA filled missed keystrokes (prefix extend only).
        # Never re-seed right after Send — that reintroduced "okkok" then appended "nonle".
        try:
            with _typed_lock:
                cur = (_typed.get(host) or "").strip()
                ls, sent_at = _latest_sent_for_host(host)
                recent_send = bool(ls) and (time.monotonic() - float(sent_at or 0.0) < 4.0)
                typed_after = False
                for h in _alias_hosts_for_prompt(host):
                    if float(_mac_last_input_at.get(h) or 0.0) > float(sent_at or 0.0):
                        typed_after = True
                        break
                if recent_send and not typed_after and not cur:
                    pass  # leave buffer empty until the user types again
                elif merged != cur and (not cur or merged.startswith(cur)):
                    # Never seed a transcript or a totally different second prompt.
                    if not _looks_like_transcript(merged):
                        _store_typed(host, merged, False)
                elif (
                    _letters_only(cur)
                    and _letters_only(merged).endswith(_letters_only(cur))
                    and len(merged) > len(cur)
                    and not _looks_like_transcript(merged)
                ):
                    # Leading-letter rescue (hiiiii vs iiiii) — same as Mac composer seed.
                    _store_typed(host, merged, False)
        except Exception:
            pass
        return element, merged
    if element and not merged:
        _release(element)
        return None, ""
    return element, merged or ""


def _still_in_app(host: str) -> bool:
    basename, _hwnd = _foreground()
    app = desktop_app_for_process(basename, _hwnd)
    if app and app[0] == host:
        return True
    last_h = _last_app_hwnd.get(host)
    if last_h and _hwnd == last_h:
        return True
    return False


def _show_in_composer(uia: _UIAutomation | None, element, message: str, original: str = "") -> bool:
    """Put policy feedback inside the app composer (no separate MessageBox popup)."""
    notice = (message or "Blocked by company security policy.").strip()
    if len(notice) > 400:
        notice = notice[:397] + "..."
    body = f"[Blocked by YP-Raksha]\n{notice}"
    if original and original.strip() and original.strip() not in body:
        # Keep a short preview so the user sees what was stopped.
        preview = original.strip()
        if len(preview) > 120:
            preview = preview[:117] + "..."
        body = f"{body}\n\n— Your prompt —\n{preview}"
    return _replace_composer_text(uia, element, body)


# host -> uids of the Blocked/Redacted uploads the last upload-verdict stop showed.
_proxy_stop_shown: dict[str, tuple] = {}
# After a file FULL STOP, hold proxy/staged hard verdicts so MessageBox dismiss +
# flaky UIA chips cannot wipe Blocks one-by-one and eventually let files Send.
_hard_stop_hold_until: dict[str, float] = {}
_HARD_STOP_HOLD_S = 120.0


def _mark_hard_stop_hold(host: str) -> None:
    h = (host or "").strip().lower()
    if h:
        _hard_stop_hold_until[h] = time.monotonic() + _HARD_STOP_HOLD_S


def _in_hard_stop_hold(host: str) -> bool:
    h = (host or "").strip().lower()
    until = float(_hard_stop_hold_until.get(h) or 0)
    return bool(h and time.monotonic() < until)
_UPLOAD_VERDICT_TTL = 15 * 60.0


def _proxy_upload_verdicts(host: str) -> list[dict]:
    """Upload-time verdicts the proxy wrote for this app's domain (newest per file)."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "Gateway", "Guard", "upload_verdicts.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            items = json.load(fh)
    except Exception:
        return []
    h = (host or "").strip().lower()
    now = time.time()
    out: list[dict] = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        d = str(it.get("domain") or "").strip().lower()
        if not d or not (d == h or d.endswith("." + h) or h.endswith("." + d)):
            continue
        if now - float(it.get("ts") or 0) > _UPLOAD_VERDICT_TTL:
            continue
        out.append(it)
    return out


def _clear_proxy_upload_verdicts(host: str) -> None:
    """Composer empty / files removed — drop sticky upload verdicts so old Block warnings die."""
    _prune_proxy_upload_verdicts(host, keep_names=set(), keep_shas=set(), drop_all=True)


def _prune_proxy_upload_verdicts(
    host: str,
    keep_names: set[str] | None = None,
    keep_shas: set[str] | None = None,
    drop_all: bool = False,
) -> None:
    """Keep only LIVE upload verdicts for this host — previous Invoice/xlsx Blocks must die."""
    h = (host or "").strip().lower()
    if not h:
        return
    keep_names = {n.strip().lower() for n in (keep_names or set()) if n and str(n).strip()}
    keep_shas = {s.strip().lower() for s in (keep_shas or set()) if s and str(s).strip()}
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "Gateway", "Guard", "upload_verdicts.json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            items = json.load(fh)
        if not isinstance(items, list):
            items = []
    except Exception:
        return
    kept: list = []
    dropped = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        d = str(it.get("domain") or "").strip().lower()
        if not (d and (d == h or d.endswith("." + h) or h.endswith("." + d))):
            kept.append(it)
            continue
        if drop_all:
            dropped += 1
            continue
        nm = str(it.get("name") or "").strip().lower()
        sha = str(it.get("sha256") or "").strip().lower()
        if sha and sha in keep_shas:
            kept.append(it)
            continue
        if nm and (
            nm in keep_names
            or any(_staged_name_matches_chip(nm, k) or _staged_name_matches_chip(k, nm) for k in keep_names)
        ):
            kept.append(it)
            continue
        dropped += 1
    if dropped:
        print(
            f"[Gateway Guard] Pruned {dropped} stale upload verdict(s) | {host} | keep={sorted(keep_names)[:8]!r}",
            flush=True,
        )
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(kept, fh)
        os.replace(tmp, path)
    except Exception:
        pass
    if drop_all or dropped:
        _proxy_stop_shown.pop(host, None)


def _proxy_upload_stop(host: str, uia) -> tuple[list, list, list] | None:
    """(blocked, redacted, held) when a pending upload must stop this Send, else None.

    LIVE composer / staged files only. Previous Blocked Invoice/xlsx names must never
    reappear on a new Send. ALWAYS full-stop while hard verdicts remain on LIVE files.
    """
    rows = _proxy_upload_verdicts(host)
    if not rows:
        return None
    chips: list[str] = []
    try:
        chips = list(_uia_attachment_names(uia, host) or []) if uia is not None else []
    except Exception:
        chips = []
    staged_live = []
    try:
        staged_live = list(_peek_staged_app_files(host) or [])
    except Exception:
        staged_live = []

    if staged_live:
        live_names = {str(f.get("name") or "").strip().lower() for f in staged_live if f.get("name")}
        live_shas = {str(f.get("sha256") or "").strip().lower() for f in staged_live if f.get("sha256")}
        rows = [
            r for r in rows
            if (str(r.get("sha256") or "").strip().lower() in live_shas)
            or any(
                _staged_name_matches_chip(str(r.get("name") or ""), n)
                or _staged_name_matches_chip(n, str(r.get("name") or ""))
                for n in live_names
            )
        ]
    elif chips:
        rows = [r for r in rows if any(_staged_name_matches_chip(str(r.get("name") or ""), c) for c in chips)]
    else:
        # ChatGPT often has no readable chips. Keep the newest upload wave long enough
        # that a slow Send-button click (after extract) still FULL-STOPs — not 15min ghosts.
        rows_sorted = sorted(rows, key=lambda r: float(r.get("ts") or 0), reverse=True)
        newest_ts = float(rows_sorted[0].get("ts") or 0) if rows_sorted else 0.0
        rows = [r for r in rows_sorted if newest_ts - float(r.get("ts") or 0) <= 120.0]

    def _f(r: dict) -> dict:
        return {
            "name": str(r.get("name") or "attachment"),
            "verdict_rule": str(r.get("rule") or ""),
            "extract_ok": True,
        }

    hard = [r for r in rows if str(r.get("verdict") or "") in ("Blocked", "Redacted")]
    if not hard:
        return None
    key = tuple(sorted(str(r.get("uid") or r.get("sha256") or "") for r in hard))
    _proxy_stop_shown[host] = key
    blocked = [_f(r) for r in hard if r.get("verdict") == "Blocked"]
    redacted = [_f(r) for r in hard if r.get("verdict") == "Redacted"]
    held = [_f(r) for r in rows if str(r.get("verdict") or "") not in ("Blocked", "Redacted")]
    return blocked, redacted, held


def _decide_and_replay(uia: _UIAutomation | None, kind: str, point: tuple[int, int] | None, host: str, snap_prompt: str = "") -> None:
    global _send_busy
    element = None
    # ALWAYS clear _send_busy — early returns used to leave it True so later Enter
    # was swallowed forever with zero predict / Prompt Log (ChatGPT/Claude/Copilot/Gemini).
    try:
        now_m = time.monotonic()
        if now_m - _last_host_send_time.get(host, 0.0) < 0.2:
            return
        app = _host_app(host)
        if not app:
            return
        # Check if this desktop app is blocked by Target Website policy
        try:
            from agent_extension import blocked_hosts, host_monitored
            clean_h = _normalize_dom(host)
            b_hosts = blocked_hosts()
            if host_monitored(clean_h, b_hosts) or host_monitored(host, b_hosts):
                _notify(
                    "YP-Raksha - Application Blocked",
                    f"Access to {clean_h} is blocked by your organization's security policy.",
                    modal=True,
                    timeout_ms=4000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                clear_typed(host)
                _clear_pending_decision(host)
                _clear_staged_app_files(host)
                return
        except Exception:
            pass
        raw_snap = _strip_composer_ui_chrome(snap_prompt or "")
        text = _strip_stale_sent_prefix(host, raw_snap)
        if text and (not _usable_prompt(text) or _is_symbol_or_json_junk(text)):
            # Empty file Send: drop UIA/JSON crumbs ("]},") so Prompt Log stays filename-only.
            text = ""
        send_hwnd = int(_last_app_hwnd.get(host) or 0)
        if not send_hwnd:
            try:
                _bn, send_hwnd = _foreground()
                send_hwnd = int(send_hwnd or 0)
            except Exception:
                send_hwnd = 0
        # Monitor from FOREGROUND process — never from host alone.
        # chatgpt.com is both the website AND the desktop app; host-based
        # "_is_primary_desktop_chat_host → app" mistagged Chrome ChatGPT as App.
        # Browser exe → Browser; desktop AI exe → App (redact stays in-composer).
        _send_mon = "app"
        try:
            _fg_bn, _fg_h = _foreground()
            if _is_browser_exe(_fg_bn):
                _send_mon = "browser"
                try:
                    from guard_platform import clear_desktop_monitor_active

                    clear_desktop_monitor_active(host)
                except Exception:
                    pass
            elif _is_primary_desktop_chat_host(host):
                _send_mon = "app"
                try:
                    from guard_platform import mark_desktop_monitor_active

                    mark_desktop_monitor_active(host)
                except Exception:
                    pass
            elif _browser_site_in_targets(host):
                _send_mon = "browser"
        except Exception:
            _send_mon = "browser" if _browser_site_in_targets(host) else "app"
        # Fast text Send: skip heavy UIA when snap already looks complete. Only reconcile
        # when spaces may be missing (LL-hook drop) or when files may be attached.
        files_likely = bool(
            _has_staged_app_files_nowait(host)
            or _host_has_pending_files(host)
            or _in_hard_stop_hold(host)
        )
        live = ""
        need_uia = (not text) or files_likely or (
            bool(text) and (" " not in text) and len(_letters_only(text)) >= 6
        ) or (bool(raw_snap.strip()) and not text)
        if need_uia and uia is not None:
            try:
                element, live = _prompt_text(uia, host, hwnd=send_hwnd, snap_typed=snap_prompt)
            except Exception:
                element, live = None, ""
        if live and (not _usable_prompt(live) or _is_symbol_or_json_junk(live)):
            live = ""
        if text and live:
            text = _reconcile_composer_texts(text, live, host=host)
        elif live:
            text = live
        if text and (not _usable_prompt(text) or _is_symbol_or_json_junk(text)):
            text = ""
        # Peek staged files (do not clear yet — Block/Redact full-stop must allow retry
        # without re-predicting Allowed files). Text-only Send: nowait / short wait.
        if files_likely:
            staged = _peek_staged_app_files(host, max_wait_s=1.5)
        else:
            staged = []
        # Drop leftovers no longer in the composer (old invoice after user attached mrd.pdf).
        if staged and _file_dlp_active(host):
            staged = _active_staged_for_send(host, uia, staged)
        # ChatGPT/Claude often attach via Open dialog without a readable filename box —
        # recover from UIA chips + Windows Recent so Prompt Log still gets FILE SEND.
        # Skip on pure text Send (keeps Enter→Send snappy).
        if files_likely and not staged and _file_dlp_active(host):
            live_chips: list[str] = []
            try:
                live_chips = list(_uia_attachment_names(uia, host) or [])
            except Exception:
                live_chips = []
            if live_chips:
                print(f"[Gateway Guard] No staged files on send — recovering attachments | {host}", flush=True)
                staged = _recover_staged_files_from_ui(host, app[1], uia)
                if staged:
                    staged = _active_staged_for_send(host, uia, staged)
            else:
                # Empty chips after a FULL STOP warning ≠ user removed files (UIA flake /
                # MessageBox focus). Keep proxy Blocks for the hold window.
                if _in_hard_stop_hold(host):
                    print(
                        f"[Gateway Guard] No chips on send during hard-stop hold — keep Blocks | {host}",
                        flush=True,
                    )
                else:
                    _clear_staged_app_files(host)
                    # Do NOT clear proxy Blocks when chips unread — that wiped evidence and
                    # let Blocked files reach ChatGPT/Claude UI on Send.
                    if host in _chips_seen_hosts:
                        try:
                            _clear_proxy_upload_verdicts(host)
                        except Exception:
                            pass
        _blocked_app_files.pop(host, None)
        # Send gate: ANY Blocked or Redacted file → NOTHING sent to the app UI.
        # Allowed (+ Warn) only may Send. Show every live file in the warning.
        file_summary = ""
        if staged and _file_dlp_active(host):
            kept, f_blocked, f_redacted, f_warned = _filter_staged_files_for_send(host, app[1], staged)
            if f_blocked or f_redacted:
                # kept here = Allowed+Warned that would have gone — show them as held.
                file_summary = _file_send_summary(f_blocked, f_redacted, f_warned, kept)
                print(
                    f"[Gateway Guard] Desktop file FULL STOP on send | {host} | blocked="
                    f"{len(f_blocked)} redacted={len(f_redacted)} kept_unused={len(kept)}",
                    flush=True,
                )
                # Re-stage LIVE hard files for retry. Never replay Enter/Send.
                # Never wipe Blocks because UIA chips flaked after the warning —
                # that shrunk the stop set one dismiss/Send at a time until bypass.
                chips_now: list[str] = []
                try:
                    chips_now = list(_uia_attachment_names(uia, host) or [])
                except Exception:
                    chips_now = []
                _clear_staged_app_files(host)
                hard_files = list(f_blocked) + list(f_redacted)
                soft_files = list(f_warned) + list(kept)
                if chips_now:
                    hard_live = [
                        f for f in hard_files
                        if any(_staged_name_matches_chip(str(f.get("name") or ""), c) for c in chips_now)
                    ]
                    soft_live = [
                        f for f in soft_files
                        if any(_staged_name_matches_chip(str(f.get("name") or ""), c) for c in chips_now)
                    ]
                    # Chips readable but matched zero hard names → treat as unreliable UIA.
                    live_restage = (hard_live if hard_live else list(hard_files)) + soft_live
                else:
                    # No chips readable — keep the whole stop set for the next Send.
                    live_restage = hard_files + soft_files
                for f in live_restage:
                    try:
                        _stage_app_file(host, f, str(f.get("path") or ""))
                    except Exception:
                        pass
                # Always keep proxy verdicts for every hard file in THIS stop.
                try:
                    keep_n = {
                        str(f.get("name") or "").strip().lower()
                        for f in (hard_files + live_restage)
                        if f.get("name")
                    }
                    keep_s = {
                        str(f.get("sha256") or "").strip().lower()
                        for f in (hard_files + live_restage)
                        if f.get("sha256")
                    }
                    if keep_n or keep_s:
                        _prune_proxy_upload_verdicts(host, keep_names=keep_n, keep_shas=keep_s)
                    # Never _clear_proxy_upload_verdicts on full-stop — empty chips ≠ removed.
                except Exception:
                    pass
                _mark_hard_stop_hold(host)
                _hard0 = (f_blocked[0] if f_blocked else (f_redacted[0] if f_redacted else {})) or {}
                sync_desktop_send_visual_lock(
                    host,
                    file_blocked=True,
                    reason=str(_hard0.get("verdict_rule") or "File Security Policy"),
                )
                _notify(
                    "YP-Raksha - File check on send",
                    file_summary,
                    modal=True,
                    timeout_ms=12000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                clear_typed(host)
                _clear_pending_decision(host)
                return
            if f_warned or kept:
                # Allowed-only / Warn+Allowed → send, then show process summary.
                file_summary = _file_send_summary([], [], f_warned, kept)
                print(
                    f"[Gateway Guard] Desktop file check on send | {host} | warned="
                    f"{len(f_warned)} sent={len(kept)}",
                    flush=True,
                )
            # Memory = only what is allowed to leave (no stray Blocked left for pre-replay).
            _clear_staged_app_files(host)
            for f in kept:
                try:
                    _stage_app_file(host, f, str(f.get("path") or ""))
                except Exception:
                    pass
            staged = kept

        # Live composer chips (for file-vs-text Send decision). Skip on pure text Send.
        chips_live: list[str] = []
        if files_likely or staged:
            try:
                chips_live = list(_uia_attachment_names(uia, host) or [])
            except Exception:
                chips_live = []

        # Pure typed Send (Apps Monitor): Allowed prompt must Enter/Send normally.
        # Stale proxy file Blocks must NOT freeze the keyboard after files were removed.
        pure_text_send = bool(_usable_prompt(text) and not staged and not chips_live)
        if pure_text_send and _file_dlp_active(host):
            dialog_fresh = (time.monotonic() - float(_last_open_dialog_at.get(host) or 0)) < 3.0
            # During hard-stop hold, empty chips after MessageBox dismiss must NOT
            # clear Blocks — files may still be attached and would otherwise Send.
            if _in_hard_stop_hold(host):
                print(
                    f"[Gateway Guard] Pure text Send skipped clearing file Blocks (hard-stop hold) | {host}",
                    flush=True,
                )
            elif host in _chips_seen_hosts or not dialog_fresh:
                try:
                    _clear_proxy_upload_verdicts(host)
                except Exception:
                    pass
                print(
                    f"[Gateway Guard] Pure text Send — clear stale file Blocks so Enter works | {host}",
                    flush=True,
                )

        # Proxy file FULL STOP only when this Send still involves files.
        # Blocked *prompt* still stops below via _check + warning — Enter only dies then.
        file_send_in_play = bool(staged or chips_live) or (
            pure_text_send is False
            and host not in _chips_seen_hosts
            and (time.monotonic() - float(_last_open_dialog_at.get(host) or 0)) < 120.0
            and _host_has_pending_files(host)
        )
        if _file_dlp_active(host) and file_send_in_play:
            pstop = _proxy_upload_stop(host, uia)
            if pstop:
                p_blocked, p_redacted, p_kept = pstop
                file_summary = _file_send_summary(p_blocked, p_redacted, [], p_kept)
                print(
                    f"[Gateway Guard] Upload-verdict FULL STOP on send | {host} | "
                    f"blocked={[f['name'] for f in p_blocked]!r} redacted={[f['name'] for f in p_redacted]!r} "
                    f"held={[f['name'] for f in p_kept]!r}",
                    flush=True,
                )
                # Keep ALL hard names from this stop (do not shrink on flaky chip reads).
                try:
                    live_n = {
                        str(f.get("name") or "").strip().lower()
                        for f in (list(p_blocked) + list(p_redacted) + list(p_kept))
                        if f.get("name")
                    }
                    if live_n:
                        _prune_proxy_upload_verdicts(host, keep_names=live_n, keep_shas=set())
                except Exception:
                    pass
                _mark_hard_stop_hold(host)
                _notify(
                    "YP-Raksha - File check on send",
                    file_summary,
                    modal=True,
                    timeout_ms=12000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                clear_typed(host)
                _clear_pending_decision(host)
                return

        # Target Websites-la intha app/browser domain illana — touch panna koodathu, native send.
        if not _file_dlp_active(host):
            if _still_in_app(host):
                if kind == "key":
                    _replay_enter()
                elif point:
                    _replay_click(point[0], point[1])
            clear_typed(host)
            _clear_pending_decision(host)
            return

        if not _usable_prompt(text) and not staged:
            # One more UIA/typed refresh — Electron often lags behind Enter.
            # Pass snap_typed: hook already cleared the key buffer before the worker ran.
            time.sleep(0.04)
            if element:
                _release(element)
                element = None
            element, text = _prompt_text(uia, host, hwnd=send_hwnd, snap_typed=snap_prompt)
            # Mac parity: wake Chromium a11y + brief re-read + last polled composer text.
            if not _usable_prompt(text) and _is_primary_desktop_chat_host(host):
                rescued, rsrc = _win_rescue_unread_prompt(host, uia, send_hwnd, snap_prompt)
                if _usable_prompt(rescued):
                    text = rescued
                    print(
                        f"[Gateway Guard] Desktop Send rescued unread prompt | {host} | via={rsrc}",
                        flush=True,
                    )
        if not _usable_prompt(text) and not staged:
            # All desktop apps (ChatGPT / Claude / Gemini / Copilot / DeepSeek / …):
            # never replay Enter/Send while a hard upload verdict remains (chips often empty).
            pstop2 = None
            try:
                pstop2 = _proxy_upload_stop(host, uia)
            except Exception:
                pstop2 = None
            if pstop2:
                p_blocked, p_redacted, p_kept = pstop2
                file_summary = _file_send_summary(p_blocked, p_redacted, [], p_kept)
                print(
                    f"[Gateway Guard] Upload-verdict FULL STOP (empty-composer guard) | {host} | "
                    f"blocked={[f['name'] for f in p_blocked]!r}",
                    flush=True,
                )
                try:
                    write_prompt_log(
                        "PROMPT SEND",
                        app[1] if app else host,
                        (snap_prompt or text or "--file send [BLOCKED]").strip() or "--file send [BLOCKED]",
                        action="Blocked",
                    )
                except Exception:
                    pass
                _notify(
                    "YP-Raksha - File check on send",
                    file_summary,
                    modal=True,
                    timeout_ms=12000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                clear_typed(host)
                _clear_pending_decision(host)
                return
            # Sticky text Block from predict — never empty-replay past it (Enter looked like no log).
            try:
                _sticky_empty = _take_pending_decision(host, (snap_prompt or "").strip()) or {}
            except Exception:
                _sticky_empty = {}
            if _is_block_decision(_sticky_empty) and not (_sticky_empty.get("violating_files") or []):
                _url_e = app[1] if app else f"https://{host}/"
                _txt_e = (snap_prompt or "").strip() or str(_sticky_empty.get("prompt") or "blocked")
                try:
                    write_prompt_log("PROMPT SEND", _url_e, _txt_e, action="Blocked")
                    _check(
                        host, _url_e, _txt_e, eval_only=False, is_blocked=True,
                        rule=str(_sticky_empty.get("rule") or "Client Security Rule"),
                        action="Blocked", monitor=_send_mon,
                    )
                except Exception:
                    pass
                clear_typed(host)
                _clear_pending_decision(host)
                return
            # ChatGPT / Claude / Copilot: typed text was unreadable (UIA + buffer miss).
            # Never empty-replay — that leaked prompts without _check (Mac fail-closed parity).
            _typed_evidence = (
                _mac_typed_since_last_send(host)
                or _usable_prompt(snap_prompt or "")
                or (
                    float(_mac_last_input_at.get(host) or 0.0)
                    > float((_mac_just_sent.get(host) or ("", 0.0))[1] or 0.0)
                )
            )
            if _is_primary_desktop_chat_host(host) and _typed_evidence:
                print(
                    f"[Gateway Guard] Desktop Send HELD — prompt unreadable | {host}",
                    flush=True,
                )
                try:
                    _notify(
                        "YP-Raksha",
                        "Your message was not sent — security check is still reading it. Press Enter again.",
                        modal=False,
                        timeout_ms=4000,
                        owner_hwnd=_app_notify_hwnd(host),
                    )
                except Exception:
                    pass
                _clear_pending_decision(host)
                return
            # No live hard stop (and no TTL-wide previous-file haunt) → native empty Send OK.
            # Empty / placeholder composer: allow native Send (nothing to guard).
            if _still_in_app(host):
                if kind == "key":
                    _replay_enter()
                elif point:
                    _replay_click(point[0], point[1])
            clear_typed(host)
            _clear_pending_decision(host)
            return

        host, url = app
        # Domain validation (corporate email) — same Browser Settings as extension.
        corp_blocked, corp_msg = _corporate_block_on_send(host, url, uia)
        if corp_blocked:
            prompt = f"--corporate account [UNAUTHORIZED DOMAIN] {corp_msg[:120]}"
            _clear_composer(uia, element)
            _notify(
                "YP-Raksha - Corporate Account Required",
                _detailed_notice("corporate", host, "Domain Validation", corp_msg),
                modal=True,
                timeout_ms=12000,
                owner_hwnd=_app_notify_hwnd(host),
            )
            try:
                _check(
                    host, url, prompt, eval_only=False,
                    is_blocked=True, rule="Corporate AI Workspace Policy", action="BLOCK", message=corp_msg,
                )
            except Exception:
                pass
            clear_typed(host)
            _clear_pending_decision(host)
            _remember_sent_prompt(host, text)
            return

        sticky = _take_pending_decision(host, text) or {}
        # Previous-file sticky Block must die when composer has no live files.
        if sticky.get("violating_files") and not staged:
            print(
                f"[Gateway Guard] Drop sticky file Block — no live files | {host} | "
                f"{sticky.get('violating_files')!r}",
                flush=True,
            )
            sticky = {}
        decision: dict = {}
        try:
            # Prompt-text sticky Block only (no violating_files). File Blocks need live staged.
            if _is_block_decision(sticky) and not staged and not (sticky.get("violating_files") or []):
                print(f"[Gateway Guard] Desktop send using sticky Block predict | {host}", flush=True)
                decision = _check(
                    host,
                    url,
                    text,
                    eval_only=False,
                    is_blocked=True,
                    rule=str(sticky.get("rule") or "Client Security Rule"),
                    action="Blocked",
                    monitor=_send_mon,
                ) or sticky
                if not _is_block_decision(decision):
                    decision = sticky
            else:
                decision = _check(host, url, text, eval_only=False, files=staged, monitor=_send_mon) or {}
        except Exception as exc:
            print(f"[Gateway Guard] Desktop send check failed ({host}): {exc}", flush=True)
            decision = sticky if (
                _is_block_decision(sticky) and not (sticky.get("violating_files") or [])
            ) else {
                "blocked": True,
                "action": "Blocked",
                "message": "Security check failed. Prompt was blocked before send.",
            }

        write_prompt_log("PROMPT SEND", url, text, action=str(decision.get("action") or "Allowed"))
        action = str(decision.get("action") or "").lower()
        blocked = _is_block_decision(decision)
        print(
            f"[Gateway Guard] Desktop send check | {host} | action={decision.get('action') or 'Allowed'} "
            f"| chars={len(text)}",
            flush=True,
        )

        # Guard mode Block on a TEXT prompt → full mask (613002 → XXXXXX) + send now,
        # with the Block popup. Files / site / corporate blocks stay hard blocks.
        if (
            _block_text_mask_send_enabled()
            and blocked and text and not staged and not (decision.get("violating_files") or [])
        ):
            _bm_rule = str(decision.get("rule") or "Policy Blocked")
            _bm_low = _bm_rule.lower()
            if "site" not in _bm_low and "corporate" not in _bm_low:
                try:
                    from agent_extension import full_mask_block_text

                    _bm_masked, _bm_still = full_mask_block_text(text)
                    _bm_masked = (_bm_masked or "").strip()
                except Exception:
                    _bm_masked, _bm_still = "", True
                if (
                    _bm_masked
                    and not _bm_still
                    and _bm_masked != text.strip()
                    and (_wire_mask_ok(host, _send_mon) or _replace_composer_text(uia, element, _bm_masked))
                ):
                    with _typed_lock:
                        _store_typed(host, _bm_masked, False)
                    text = _bm_masked
                    blocked = False
                    _notify(
                        f"YP-Raksha - Blocked: {_bm_rule}",
                        _detailed_notice("block_masked", host, _bm_rule, "", _bm_masked),
                        modal=False,
                        timeout_ms=8000,
                        owner_hwnd=_app_notify_hwnd(host),
                    )
                    time.sleep(0.08)
                    print(f"[Gateway Guard] Desktop BLOCK→MASKED send | {host} | chars={len(_bm_masked)}", flush=True)

        if blocked:
            msg = str(decision.get("message") or "This prompt was blocked before send.")
            viol_f = decision.get("violating_files") or []
            if viol_f and not any(fn in msg for fn in viol_f):
                f_str = ", ".join(f"'{fn}'" for fn in viol_f)
                f_label = "File" if len(viol_f) == 1 else "Files"
                msg = f"{msg} ({f_label}: {f_str}). Please remove before sending."
            rule_name = str(decision.get("rule") or "Policy Blocked")
            notice_kind = "site" if "entire website" in rule_name.lower() or "site block" in rule_name.lower() else "block"
            # Window FIRST (same second as Enter/Send) — clear composer after.
            _notify(
                f"YP-Raksha - Blocked: {rule_name}",
                _detailed_notice(notice_kind, host, rule_name, msg, text),
                modal=True,
                timeout_ms=12000,
                owner_hwnd=_app_notify_hwnd(host),
            )
            _clear_composer(uia, element)
            clear_typed(host)
            _clear_pending_decision(host)
            _remember_sent_prompt(host, text)
            return

        if action in ("redacted", "redact"):
            masked = str(decision.get("redacted_prompt") or "").strip()
            if not masked or masked == text.strip():
                try:
                    from agent_extension import redact_prompt_text

                    masked = (redact_prompt_text(text, str(decision.get("rule") or "")) or "").strip()
                except Exception:
                    masked = ""
            if not masked or masked == text.strip():
                fail_msg = str(decision.get("message") or "Sensitive text could not be redacted. Prompt blocked.")
                _notify(
                    "YP-Raksha - Blocked",
                    _detailed_notice("redact_fail", host, str(decision.get("rule") or ""), fail_msg, text),
                    modal=True,
                    timeout_ms=12000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                _clear_composer(uia, element)
                clear_typed(host)
                _clear_pending_decision(host)
                _remember_sent_prompt(host, text)
                return
            replaced = _wire_mask_ok(host, _send_mon) or _replace_composer_text(uia, element, masked)
            if not replaced:
                fail_msg = "Could not apply redaction in the app composer. Prompt was not sent."
                _notify(
                    "YP-Raksha - Redaction Failed",
                    _detailed_notice("redact_fail", host, str(decision.get("rule") or ""), fail_msg, text),
                    modal=True,
                    timeout_ms=12000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                _clear_composer(uia, element)
                clear_typed(host)
                _clear_pending_decision(host)
                _remember_sent_prompt(host, text)
                return
            with _typed_lock:
                _store_typed(host, masked, False)
            text = masked
            rule_name = str(decision.get("rule") or "Data Redaction")
            _notify(
                f"YP-Raksha - {'Blocked' if decision.get('block_masked') else 'Redacted'}: {rule_name}",
                _detailed_notice("redact", host, rule_name, str(decision.get("message") or ""), masked),
                modal=False,
                timeout_ms=5000,
                owner_hwnd=_app_notify_hwnd(host),
                send_dialog=True,
            )
            time.sleep(0.08)
            print(f"[Gateway Guard] Desktop redacted in-app | {host} | chars={len(masked)}", flush=True)
        elif action in ("warned", "warn", "alert"):
            msg = str(decision.get("message") or "This prompt triggered a corporate security warning.")
            rule_name = str(decision.get("rule") or "Security Warning")
            print(f"[Gateway Guard] Desktop warning on send | {host} | {msg}", flush=True)
            # Enter/Send Warn → real window same second (Mac banner-only was too easy to miss).
            _notify(
                f"YP-Raksha - Warning: {rule_name}",
                _detailed_notice("warn", host, rule_name, msg, text),
                modal=True,
                timeout_ms=7000,
                owner_hwnd=_app_notify_hwnd(host),
            )

        sent = False
        app_hwnd = _last_app_hwnd.get(host)
        if app_hwnd and windll.user32.IsWindow(app_hwnd):
            cur_fg = windll.user32.GetForegroundWindow()
            if cur_fg != app_hwnd:
                try:
                    windll.user32.SetForegroundWindow(app_hwnd)
                    time.sleep(0.04)
                except Exception:
                    pass
        # Last-chance file gate — only when files are still in play.
        # Allowed typed prompts must always reach _replay_enter() (Apps Monitor).
        _pre_chips: list[str] = []
        _final_staged: list[dict] = []
        if staged or files_likely:
            try:
                _pre_chips = list(_uia_attachment_names(uia, host) or [])
            except Exception:
                _pre_chips = []
            try:
                _final_staged = list(_peek_staged_app_files(host, max_wait_s=0.4) or [])
            except Exception:
                _final_staged = list(staged or [])
        _files_still_in_play = bool(_final_staged or _pre_chips)
        if _files_still_in_play:
            _final_hard = [
                f for f in _final_staged
                if str(f.get("verdict") or "").strip().lower() in ("blocked", "redacted")
            ]
            if _final_hard:
                file_summary = _file_send_summary(
                    [f for f in _final_hard if str(f.get("verdict") or "").lower() == "blocked"],
                    [f for f in _final_hard if str(f.get("verdict") or "").lower() == "redacted"],
                    [],
                    [f for f in _final_staged if f not in _final_hard],
                )
                print(
                    f"[Gateway Guard] Pre-replay FULL STOP | {host} | "
                    f"{[str(f.get('name') or '') for f in _final_hard]!r}",
                    flush=True,
                )
                _notify(
                    "YP-Raksha - File check on send",
                    file_summary,
                    modal=True,
                    timeout_ms=12000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                clear_typed(host)
                _clear_pending_decision(host)
                return
            try:
                _final_pstop = _proxy_upload_stop(host, uia)
            except Exception:
                _final_pstop = None
            if _final_pstop:
                p_blocked, p_redacted, p_kept = _final_pstop
                file_summary = _file_send_summary(p_blocked, p_redacted, [], p_kept)
                print(
                    f"[Gateway Guard] Pre-replay upload FULL STOP | {host} | "
                    f"blocked={[f['name'] for f in p_blocked]!r}",
                    flush=True,
                )
                _notify(
                    "YP-Raksha - File check on send",
                    file_summary,
                    modal=True,
                    timeout_ms=12000,
                    owner_hwnd=_app_notify_hwnd(host),
                )
                clear_typed(host)
                _clear_pending_decision(host)
                return
        if _still_in_app(host) or (app_hwnd and windll.user32.IsWindow(app_hwnd)):
            if kind == "key":
                _replay_enter()
            elif point:
                _replay_click(point[0], point[1])
            sent = True
            _last_host_send_time[host] = time.monotonic()
            _remember_sent_prompt(host, text)
        if file_summary and sent:
            # Same as extension: Allowed / Warn summary on Send (App monitor).
            _notify(
                "YP-Raksha - File check on send",
                file_summary,
                modal=False,
                timeout_ms=8000,
                owner_hwnd=_app_notify_hwnd(host),
            )
        if sent:
            # Successful send only — clear staged so retry of the same attach is intentional.
            _clear_staged_app_files(host)
            try:
                _clear_proxy_upload_verdicts(host)
            except Exception:
                pass
            try:
                sync_desktop_send_visual_lock(host, prompt_blocked=False, file_blocked=False)
            except Exception:
                pass
            try:
                _mac_key_ring_clear()
            except Exception:
                pass
        clear_typed(host)
        _clear_pending_decision(host)
        # Drain any duplicate send jobs that arrived during inspection
        try:
            while not _jobs.empty():
                _jobs.get_nowait()
        except Exception:
            pass
    finally:
        if element:
            _release(element)
        _send_busy = False


def _win_rescue_unread_prompt(
    host: str,
    uia: "_UIAutomation | None",
    hwnd: int,
    snap_prompt: str = "",
) -> tuple[str, str]:
    """Mac `_mac_rescue_unread_prompt` parity for Windows ChatGPT/Claude/Copilot.

    Electron builds the UIA tree lazily — first Send after focus often reads empty.
    Returns (text, source).
    """
    if not (
        _mac_typed_since_last_send(host)
        or _usable_prompt(snap_prompt or "")
        or float(_mac_last_input_at.get(host) or 0.0) > 0.0
    ):
        return "", ""
    try:
        if hwnd and uia is not None:
            _wake_chromium_accessibility(int(hwnd))
    except Exception:
        pass
    deadline = time.monotonic() + 0.35
    while True:
        try:
            el, got = _prompt_text(uia, host, hwnd=int(hwnd or 0), snap_typed=snap_prompt)
            if el:
                _release(el)
            got = (got or "").strip()
        except Exception:
            got = ""
        if _usable_prompt(got):
            return got, "field-retry"
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    if _usable_prompt(snap_prompt or ""):
        return (snap_prompt or "").strip(), "snap"
    polled = _mac_polled_text.get(host)
    if polled and time.monotonic() - float(polled[1]) <= _MAC_POLLED_TEXT_TTL:
        txt = (polled[0] or "").strip()
        if txt and not _mac_recently_sent(host, txt):
            return txt, "polled"
    return "", ""


def _predict_typing(uia: _UIAutomation | None, last: dict) -> None:
    basename, hwnd = _foreground()
    app = desktop_app_for_process(basename, hwnd)
    mode_b = False  # Extension OFF browser Target — Guard typed predict via UIA
    if not app and not _extension_live() and _is_browser_exe(basename):
        try:
            app = _browser_target_for(basename, hwnd)
            mode_b = bool(app)
        except Exception:
            app = None
            mode_b = False
    if not app:
        with _state_lock:
            _composer_cache_set("")
        last.pop("focus_key", None)
        return
    _last_app_hwnd[app[0]] = hwnd
    predict_monitor = "browser" if mode_b else "app"

    # Immediate proactive alert if this desktop app's domain is marked Block Entire Website
    try:
        from agent_extension import blocked_hosts, host_monitored
        clean_h = _normalize_dom(app[0])
        b_hosts = blocked_hosts()
        if host_monitored(clean_h, b_hosts) or host_monitored(app[0], b_hosts):
            now_b = time.monotonic()
            key_b = f"blocked_app|{clean_h}"
            if now_b - _last_notify_time.get(key_b, 0) > 15.0:
                _last_notify_time[key_b] = now_b
                _notify(
                    "Website Blocked by Gateway Guard",
                    f"Access to {clean_h} is blocked by your organization's security policy.",
                    modal=False,
                    timeout_ms=4000,
                )
    except Exception:
        pass
    # Desktop → Apps Monitor ON; Mode B browser → Browser Target ON (extension offline).
    if mode_b:
        if not _browser_site_in_targets(app[0]):
            with _state_lock:
                _composer_cache_set("")
            last["text"] = ""
            last["predicted"] = ""
            return
    elif not _desktop_target_active(app[0]):
        with _state_lock:
            _composer_cache_set("")
        last["text"] = ""
        last["predicted"] = ""
        return
    # Keep Monitor=App sticky while desktop AI app is in the foreground (not Mode B browser).
    if not mode_b:
        try:
            from guard_platform import mark_desktop_monitor_active

            mark_desktop_monitor_active(app[0])
        except Exception:
            pass
    _element, text = _prompt_text(uia, app[0], hwnd=int(hwnd or 0))
    if _element:
        _release(_element)
    with _state_lock:
        _composer_cache_set(text if _usable_prompt(text) else "")
    now = time.monotonic()

    # Never re-predict or re-populate a prompt that was already sent or blocked recently
    host, url = app
    if _usable_prompt(text):
        # Mac parity: last polled composer — Send rescue uses this when UIA is empty.
        _mac_polled_text[host] = (text, now)
    last_sent_text, last_sent_time = _last_sent_prompt.get(host, ("", 0.0))
    if last_sent_text and (now - last_sent_time < 8.0):
        cleaned_text = (text or "").strip()
        # Typed / pasted AFTER the Send ⇒ the same text again is a NEW prompt (re-typed ~1 s
        # later): it must be predicted + logged, not hidden as the leftover of the old one.
        typed_after_send = float(_mac_last_input_at.get(host) or 0.0) > float(last_sent_time or 0.0)
        if (
            cleaned_text
            and not typed_after_send
            and (cleaned_text == last_sent_text or cleaned_text in last_sent_text or last_sent_text in cleaned_text)
        ):
            last["text"] = ""
            last["predicted"] = ""
            return

    # Mac open_baseline parity: app focus/open → don't predict leftover draft as new typing.
    focus_key = f"{basename}|{host}|{int(hwnd or 0)}"
    if focus_key != str(last.get("focus_key") or ""):
        last["focus_key"] = focus_key
        last["open_baseline"] = text or ""
        last["text"] = text or ""
        last["predicted"] = text or ""
        last["since"] = now
        # Warm Send rects immediately so UI button hit-test works on first click.
        if (not mode_b) and uia is not None and hwnd:
            try:
                rects0 = find_send_rects(uia, hwnd)
                with _state_lock:
                    _send_rects.clear()
                    _send_rects.extend(rects0)
                last["rects_at"] = now
            except Exception:
                pass
        return

    # Primary chat hosts: refresh Send button rects often (Mac refreshes every active loop).
    rect_ttl = 0.25 if _is_primary_desktop_chat_host(host) else 1.2
    if (not mode_b) and uia is not None and hwnd and now - float(last.get("rects_at") or 0) > rect_ttl:
        last["rects_at"] = now
        rects = find_send_rects(uia, hwnd)
        with _state_lock:
            _send_rects.clear()
            _send_rects.extend(rects)
        # Keep ChatGPT/Claude Send overlay aligned while locked.
        try:
            refresh_desktop_send_visual_lock(host)
        except Exception:
            pass
    if not _usable_prompt(text):
        last["text"] = ""
        last["predicted"] = ""
        # Empty prompt — unlock Send unless a hard file Block is still live.
        try:
            file_hard = any(
                str(f.get("verdict") or "").lower() in ("blocked", "redacted")
                for f in (_peek_staged_app_files(host) or [])
            )
            if not file_hard:
                rows = _proxy_upload_verdicts(host)
                file_hard = any(str(r.get("verdict") or "") in ("Blocked", "Redacted") for r in rows)
            sync_desktop_send_visual_lock(host, prompt_blocked=False, file_blocked=file_hard)
        except Exception:
            pass
        return
    if text != last.get("text"):
        last["text"] = text
        last["since"] = now
        return
    # Fast predict pause — primary chat hosts fire almost immediately so Block/Warn
    # lands before Enter/Send/Submit. Allowed partials are NOT logged (Send writes the
    # one full-text row), so a short settle does not spam Prompt Logs.
    # Skip leftover draft that was already in the composer when the app gained focus.
    predict_settle = 0.08 if _is_primary_desktop_chat_host(host) else 0.12
    if not text or now - float(last.get("since") or now) < predict_settle:
        return
    if text == last.get("predicted") or text == last.get("open_baseline"):
        return
    # Restore any leading letters UIA/typed still missed before policy runs.
    try:
        repaired = _repair_truncated_with_key_ring(text, host=host)
        if repaired and len(repaired) > len(text):
            text = repaired
    except Exception:
        pass
    last["predicted"] = text
    # Align typed buffer with reconciled composer (fill missed keys only — never merge 2 prompts).
    if _usable_prompt(text) and not _looks_like_transcript(text):
        with _typed_lock:
            cur = (_typed.get(host) or "").strip()
            if now - _last_host_send_time.get(host, 0.0) < 4.0:
                pass
            elif not cur:
                if not last_sent_text or (
                    text.strip() != last_sent_text and last_sent_text not in text.strip()
                ):
                    _store_typed(host, text, False)
            elif text.startswith(cur) and len(text) - len(cur) <= 120:
                # UIA caught characters the key hook missed — extend buffer for accurate redact.
                _store_typed(host, text, False)
            elif (
                _letters_only(cur)
                and _letters_only(text).endswith(_letters_only(cur))
                and len(text) > len(cur)
            ):
                _store_typed(host, text, False)
    # Predict → notify immediately. Allowed partials while typing are not logged (the Send
    # writes the full-text row); Blocked/Redacted/Warned predicts are logged.
    try:
        decision = _check(host, url, text, eval_only=True, monitor=predict_monitor) or {}
    except Exception as exc:
        print(f"[Gateway Guard] Desktop predict failed ({host}): {exc}", flush=True)
        return
    action = str(decision.get("action") or "Allowed")
    # Browser + extension Connected → extension owns predict/warn (no Guard duplicate).
    if mode_b and _extension_live():
        return
    if action.lower() != "allowed":
        write_prompt_log("PROMPT PREDICT", url, text, action=action)
    _remember_pending_decision(host, text, decision)
    # One warn/block toast per composer text — never loop while user keeps focus.
    notice_key = f"{action.lower()}|{text[:120]}"
    already_warned = str(last.get("warned") or "") == notice_key
    # Surface Block/Warn/Redact early so apps feel the same as browser (before Enter/Send).
    if _is_block_decision(decision):
        msg = str(decision.get("message") or "This prompt is blocked by company security policy.")
        print(f"[Gateway Guard] Desktop predict BLOCK | {host} | {msg[:120]}", flush=True)
        if not mode_b:
            sync_desktop_send_visual_lock(
                host,
                prompt_blocked=True,
                reason=str(decision.get("rule") or "Security Policy"),
            )
        if not already_warned:
            last["warned"] = notice_key
            _notify(str(decision.get("rule") or "Blocked"), msg, modal=False, timeout_ms=3000)
    else:
        # Prompt allowed — unlock unless a hard file Block is still live.
        file_hard = False
        try:
            file_hard = any(
                str(f.get("verdict") or "").lower() in ("blocked", "redacted")
                for f in (_peek_staged_app_files(host) or [])
            )
            if not file_hard:
                rows = _proxy_upload_verdicts(host)
                file_hard = any(str(r.get("verdict") or "") in ("Blocked", "Redacted") for r in rows)
        except Exception:
            file_hard = False
        sync_desktop_send_visual_lock(host, prompt_blocked=False, file_blocked=file_hard)
        if action.lower() in ("warned", "warn", "alert"):
            msg = str(decision.get("message") or "Warning: This prompt contains restricted content.")
            print(f"[Gateway Guard] Desktop predict WARN | {host} | {msg[:120]}", flush=True)
            if not already_warned:
                last["warned"] = notice_key
                _notify(str(decision.get("rule") or "Security Warning"), msg, modal=False, timeout_ms=3000)
        elif action.lower() in ("redacted", "redact"):
            msg = str(decision.get("message") or "Notice: Sensitive tokens will be redacted before sending.")
            print(f"[Gateway Guard] Desktop predict REDACT | {host} | {msg[:120]}", flush=True)
            if not already_warned:
                last["warned"] = notice_key
                _notify(str(decision.get("rule") or "Sensitive Data Detected"), msg, modal=False, timeout_ms=3000)
        else:
            last["warned"] = ""
    # Admin predict row only when predict FOUND something (Windows parity with Mac):
    # Allowed partials ("1.ipa nadha", "1.ipa anda", …) flooded Prompt Logs.
    if action.lower() not in ("allowed", "allow", ""):
        try:
            _publish_prompt_predict_log(
                host, url, text, action=action, rule=str(decision.get("rule") or "")
            )
        except Exception:
            pass


def _composer_cache_set(text: str) -> None:
    global _composer_cache
    _composer_cache = text or ""


def _process_image_path(pid: int) -> str:
    if not IS_WIN or not windll or not pid:
        return ""
    handle = windll.kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return ""
    try:
        buf = (wintypes.WCHAR * 1024)()
        size = wintypes.DWORD(1024)
        if windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, byref(size)):
            return buf.value or ""
    finally:
        windll.kernel32.CloseHandle(handle)
    return ""


def _title_for_pid(pid: int) -> str:
    """Best window title for a process (Apps Monitor / WebView2 matching)."""
    if not IS_WIN or not windll or not pid:
        return ""
    best = ""
    try:
        @WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lp):  # type: ignore[misc]
            nonlocal best
            try:
                proc = wintypes.DWORD(0)
                windll.user32.GetWindowThreadProcessId(hwnd, byref(proc))
                if int(proc.value) != int(pid):
                    return True
                if not windll.user32.IsWindowVisible(hwnd):
                    return True
                title = _window_title(int(hwnd))
                if title and len(title) > len(best):
                    best = title
            except Exception:
                pass
            return True

        windll.user32.EnumWindows(_cb, 0)
    except Exception:
        return best
    return best


def _running_desktop_exes() -> dict[str, str]:
    """Running AI desktop EXEs — catalog map + any Apps Monitor Target match."""
    found: dict[str, str] = {}
    if not IS_WIN or not windll:
        return found
    snap = windll.kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == c_void_p(-1).value:
        return found
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = sizeof(PROCESSENTRY32W)
        if not windll.kernel32.Process32FirstW(snap, byref(entry)):
            return found
        while True:
            base = (entry.szExeFile or "").lower()
            pid = int(entry.th32ProcessID or 0)
            want = base in _DESKTOP_APPS
            if not want and base.endswith(".exe"):
                # Dynamic: any Target Websites Apps Monitor match (poe / grok / …)
                stem = base[:-4].replace(".", " ")
                title = _title_for_pid(pid)
                want = _apps_monitor_match_text(f"{stem} {title}") is not None
            if want and base not in found:
                path = _process_image_path(pid)
                if path:
                    found[base] = path
            if not windll.kernel32.Process32NextW(snap, byref(entry)):
                break
    finally:
        windll.kernel32.CloseHandle(snap)
    return found


def _env_join(env_key: str, rel: str) -> str:
    root = os.environ.get(env_key) or ""
    if not root:
        return ""
    return os.path.join(root, *rel.split("\\"))


def _installed_desktop_exes() -> dict[str, str]:
    seeds: list[str] = []
    for env_key, rel in DESKTOP_AI_WIN_PATH_SEEDS:
        p = _env_join(env_key, rel)
        if p:
            seeds.append(p)
    for env_key, rel in DESKTOP_AI_WIN_WALK_ROOTS:
        root = _env_join(env_key, rel)
        if not root or not os.path.isdir(root):
            continue
        # Store packages tree is huge — only walk OpenAI/Anthropic/Gemini-ish folders deep.
        max_depth = 4 if rel.lower().endswith("packages") else 2
        for dirpath, dirs, files in os.walk(root):
            depth = dirpath.count(os.sep) - root.count(os.sep)
            if depth > max_depth:
                dirs.clear()
                continue
            if rel.lower().endswith("packages"):
                low = dirpath.lower()
                if depth >= 1 and not any(
                    tok in low
                    for tok in (
                        "openai",
                        "chatgpt",
                        "codex",
                        "anthropic",
                        "claude",
                        "gemini",
                        "google",
                        "copilot",
                        "deepseek",
                        "perplexity",
                    )
                ):
                    if depth == 1:
                        dirs[:] = [
                            d
                            for d in dirs
                            if any(
                                tok in d.lower()
                                for tok in (
                                    "openai",
                                    "chatgpt",
                                    "codex",
                                    "anthropic",
                                    "claude",
                                    "gemini",
                                    "google",
                                    "copilot",
                                    "deepseek",
                                    "perplexity",
                                )
                            )
                        ]
                    continue
            for filename in files:
                if filename.lower() in _DESKTOP_APPS:
                    seeds.append(os.path.join(dirpath, filename))
    found: dict[str, str] = {}
    for path in seeds:
        if path and os.path.isfile(path):
            found[os.path.basename(path).lower()] = path
    found.update(_running_desktop_exes())
    return found


def _netsh(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["netsh", *args],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        creationflags=_CREATE_NO_WINDOW,
    )


def _rule_name(basename: str, protocol: str) -> str:
    return f"{_RULE_PREFIX}{basename} {protocol}443"


_applied_paths: dict[str, str] = {}


def _installed_mac_desktop_apps() -> dict[str, str]:
    """Map friendly name → MacOS binary path for known AI desktop apps (catalog parity)."""
    home = os.path.expanduser("~")
    seeds: list[tuple[str, str]] = [
        ("ChatGPT", "/Applications/ChatGPT.app/Contents/MacOS/ChatGPT"),
        ("ChatGPT", os.path.join(home, "Applications/ChatGPT.app/Contents/MacOS/ChatGPT")),
        ("Codex", "/Applications/Codex.app/Contents/MacOS/Codex"),
        ("Codex", os.path.join(home, "Applications/Codex.app/Contents/MacOS/Codex")),
        ("Claude", "/Applications/Claude.app/Contents/MacOS/Claude"),
        ("Claude", os.path.join(home, "Applications/Claude.app/Contents/MacOS/Claude")),
        ("Claude", "/Applications/Claude.app/Contents/Frameworks/Claude Helper.app/Contents/MacOS/Claude Helper"),
        ("Claude Code", os.path.join(home, ".local/share/claude/ClaudeCode.app/Contents/MacOS/claude")),
        ("Claude Code", os.path.join(home, ".local/bin/claude")),
        ("Claude Code", "/Applications/Claude Code.app/Contents/MacOS/Claude Code"),
        ("Gemini", "/Applications/Gemini.app/Contents/MacOS/Gemini"),
        ("Gemini", "/Applications/Google Gemini.app/Contents/MacOS/Google Gemini"),
        ("Gemini", "/Applications/Gemini Ask.app/Contents/MacOS/Gemini Ask"),
        ("Gemini", "/Applications/Google Ask.app/Contents/MacOS/Google Ask"),
        ("Gemini", os.path.join(home, "Applications/Gemini.app/Contents/MacOS/Gemini")),
        ("Gemini", os.path.join(home, "Applications/Google Gemini.app/Contents/MacOS/Google Gemini")),
        ("Gemini", os.path.join(home, "Applications/Gemini Ask.app/Contents/MacOS/Gemini Ask")),
        ("Google Ask", "/Applications/Google Ask.app/Contents/MacOS/Google Ask"),
        ("Google Ask", "/Applications/Ask Google.app/Contents/MacOS/Ask Google"),
        ("Google Ask", os.path.join(home, "Applications/Google Ask.app/Contents/MacOS/Google Ask")),
        ("Copilot", "/Applications/Copilot.app/Contents/MacOS/Copilot"),
        ("Copilot", "/Applications/Microsoft Copilot.app/Contents/MacOS/Microsoft Copilot"),
        ("Copilot", os.path.join(home, "Applications/Copilot.app/Contents/MacOS/Copilot")),
        ("Copilot", os.path.join(home, "Applications/Microsoft Copilot.app/Contents/MacOS/Microsoft Copilot")),
        ("DeepSeek", "/Applications/DeepSeek.app/Contents/MacOS/DeepSeek"),
        ("DeepSeek Harness", "/Applications/DeepSeek Harness.app/Contents/MacOS/DeepSeek Harness"),
        ("Perplexity", "/Applications/Perplexity.app/Contents/MacOS/Perplexity"),
        ("Cursor", "/Applications/Cursor.app/Contents/MacOS/Cursor"),
        ("Antigravity", "/Applications/Antigravity.app/Contents/MacOS/Antigravity"),
        ("Antigravity", "/Applications/Antigravity IDE.app/Contents/MacOS/Antigravity IDE"),
        ("Chatbox", "/Applications/Chatbox.app/Contents/MacOS/Chatbox"),
        ("Jan", "/Applications/Jan.app/Contents/MacOS/Jan"),
    ]
    found: dict[str, str] = {}
    for name, path in seeds:
        if name in found:
            continue
        if os.path.isfile(path) and os.access(path, os.X_OK):
            found[name] = path
    return found


def _strip_ide_firewall_rules() -> None:
    """Remove leftover *443 blocks on Cursor/Antigravity/Claude Code (older Guard builds).

    Those IDE EXEs must keep DIRECT 443 for OAuth/Code Assist — otherwise:
    dial tcp …:443 i/o timeout on oauth2.googleapis.com / cloudcode APIs.
    """
    if not IS_WIN:
        return
    for basename in desktop_ai_ide_basenames():
        for protocol in ("TCP", "UDP"):
            name = _rule_name(basename, protocol)
            _netsh(["advfirewall", "firewall", "delete", "rule", f"name={name}"])
            _active_rule_names.discard(name)
        _applied_paths.pop(basename, None)


def enforce_desktop_proxy_path() -> None:
    """Block direct port-443 egress for Apps-Monitor-ON AI chat apps only.

    Connections to the local Guard proxy use port 18103, so they stay open.
    The proxy process itself is a different program and can still reach the sites.

    Rule: Target domain added + Apps Monitor ON → EXE forced through Guard PROXY
    (PAC + 443 block). Apps Monitor OFF → no 443 block (app goes DIRECT, no MitM/cert).

    IDE shells (Antigravity / Cursor / Claude Code) are NEVER 443-blocked — their
    OAuth + product APIs must stay DIRECT; prompts still use Desktop Apps Monitor.
    """
    global _firewall_denied, _coverage_gap_logged
    if _firewall_denied:
        return
    if IS_MAC:
        _enforce_mac_desktop_proxy_path()
        return
    if not IS_WIN:
        return
    # Non-elevated Guard cannot add firewall 443 blocks. System proxy still protects;
    # never popup-scare the employee — log once and latch.
    try:
        if windll is not None and not bool(windll.shell32.IsUserAnAdmin()):
            _firewall_denied = True
            print(
                "[Gateway Guard] Desktop 443 firewall skipped (Guard not elevated). "
                "System proxy still applies for ChatGPT / Claude / Copilot.",
                flush=True,
            )
            return
    except Exception:
        pass
    # Always drop IDE 443 rules first (fixes Antigravity Code Assist timeout from old builds).
    try:
        _strip_ide_firewall_rules()
    except Exception:
        pass
    # Only EXEs whose mapped host has Apps Monitor ON.
    try:
        from agent_extension import apps_monitor_hosts, host_monitored
        from desktop_ai_catalog import DESKTOP_AI_WIN_EXES
    except Exception:
        apps_monitor_hosts = lambda: []  # type: ignore
        host_monitored = lambda h, d: False  # type: ignore
        DESKTOP_AI_WIN_EXES = {}  # type: ignore
    a_hosts = list(apps_monitor_hosts() or [])
    allowed = {b.lower() for b in desktop_ai_firewall_basenames()}
    paths: dict[str, str] = {}
    for basename, path in _installed_desktop_exes().items():
        bl = basename.lower()
        if bl not in allowed or bl in DESKTOP_AI_IDE_EXES:
            continue
        pair = DESKTOP_AI_WIN_EXES.get(bl) or DESKTOP_AI_WIN_EXES.get(basename)
        host = (pair[0] if pair else "") or ""
        if not host or not host_monitored(host, a_hosts):
            # Apps Monitor OFF → clear any leftover 443 block (avoid cert/timeout).
            for protocol in ("TCP", "UDP"):
                name = _rule_name(basename, protocol)
                _netsh(["advfirewall", "firewall", "delete", "rule", f"name={name}"])
                _active_rule_names.discard(name)
            _applied_paths.pop(basename, None)
            continue
        paths[basename] = path
    # Coverage check: every Apps Monitor ON host that has a known desktop app must have an
    # installed EXE with a 443 block. Gaps mean that host can only be protected by system proxy.
    try:
        mapped: dict[str, set[str]] = {}
        for bn, pair in (DESKTOP_AI_WIN_EXES or {}).items():
            bl2 = str(bn).lower()
            host2 = (pair[0] if pair else "") or ""
            if host2 and bl2 in allowed and bl2 not in DESKTOP_AI_IDE_EXES:
                mapped.setdefault(host2, set()).add(bl2)
        covered_hosts = {
            ((DESKTOP_AI_WIN_EXES.get(bn) or DESKTOP_AI_WIN_EXES.get(bn.lower()) or ("",))[0] or "")
            for bn in paths
        }
        gaps = tuple(sorted(h for h in a_hosts if h in mapped and h not in covered_hosts))
        if gaps != _coverage_gap_logged:
            _coverage_gap_logged = gaps
            if gaps:
                print(
                    "[Gateway Guard WARNING] Apps Monitor ON but no installed desktop app to block "
                    "(443 not applied, system proxy only): " + ", ".join(gaps)
                )
    except Exception as exc:
        print(f"[Gateway Guard WARNING] Desktop 443 coverage check failed: {exc}")

    if not paths:
        return
    changed = False
    for basename, path in paths.items():
        if _applied_paths.get(basename) == path:
            continue
        for protocol in ("TCP", "UDP"):
            name = _rule_name(basename, protocol)
            _netsh(["advfirewall", "firewall", "delete", "rule", f"name={name}"])
            result = _netsh(
                [
                    "advfirewall",
                    "firewall",
                    "add",
                    "rule",
                    f"name={name}",
                    "dir=out",
                    "action=block",
                    f'program="{path}"',
                    f"protocol={protocol}",
                    "remoteport=443",
                    "enable=yes",
                    "profile=any",
                ]
            )
            output = f"{result.stdout or ''} {result.stderr or ''}".lower()
            if result.returncode != 0 or "access is denied" in output or "requires elevation" in output:
                _firewall_denied = True
                # No employee popup — system proxy still applies without admin firewall rules.
                print(
                    "[Gateway Guard] Desktop app direct-443 block needs an elevated Guard. "
                    "System proxy still applies; restart ChatGPT and Claude so they use it.",
                    flush=True,
                )
                return
            _active_rule_names.add(name)
        _applied_paths[basename] = path
        changed = True
    if changed:
        print(
            "[Gateway Guard] Apps Monitor ON → desktop apps forced through Guard proxy (443 blocked): "
            + ", ".join(sorted(paths))
            + " | IDE shells keep DIRECT 443 | Apps Monitor OFF apps stay DIRECT (no cert errors)"
        )


_mac_ca_env_armed_at = 0.0
_mac_health_state: tuple = ()
_mac_ca_trust_cache: dict = {"at": 0.0, "ok": False}
# Boot race: MitM comes up a few seconds after desktop health first runs. Never popup
# "Protection Degraded / proxy not listening" during that window — it scared employees
# and looked like Guard was broken while startup was still normal.
_mac_health_boot_at = 0.0
_mac_proxy_seen_up = False
_MAC_PROXY_BOOT_GRACE_S = 90.0


def note_mac_wake_gap() -> None:
    """After laptop sleep/wake: re-arm boot grace so MitM rebind does not popup Degraded.

    Called from heartbeat when a wall-clock/monotonic gap is detected. Never raises.
    """
    global _mac_health_boot_at, _mac_proxy_seen_up, _mac_health_state
    try:
        _mac_health_boot_at = time.monotonic()
        _mac_proxy_seen_up = False
        _mac_health_state = ()
    except Exception:
        pass


def _mac_ca_trusted_cached() -> bool:
    """CA trust check cached for 60 s (it shells out to the keychain)."""
    now = time.monotonic()
    if now - float(_mac_ca_trust_cache.get("at") or 0) < 60.0:
        return bool(_mac_ca_trust_cache.get("ok"))
    ok = False
    try:
        from agent_certs import ca_trusted

        ok = bool(ca_trusted())
    except Exception:
        ok = False
    _mac_ca_trust_cache["at"] = now
    _mac_ca_trust_cache["ok"] = ok
    return ok


def _mac_protection_health() -> None:
    """macOS health: proxy listening, local PAC present, Guard CA trusted.

    Only alerts when the failing set changes (no repeat spam). Target hosts stay fail-closed
    in the PAC itself (no DIRECT), so a failure here means target traffic is refused, not
    sent unchecked. Never raises.

    Startup: do NOT notify for "proxy not listening" until MitM has been up once, or the
    boot grace expires still down — avoids the mid-boot "Protection Degraded" popup.
    """
    global _mac_health_state, _mac_health_boot_at, _mac_proxy_seen_up
    try:
        from agent_pac_content import local_pac_path

        now = time.monotonic()
        if _mac_health_boot_at <= 0.0:
            _mac_health_boot_at = now
        proxy_up = bool(_proxy_listening())
        if proxy_up:
            _mac_proxy_seen_up = True
        # Real proxy failure only: dropped after it was healthy, or still down past boot grace.
        proxy_bad = False
        if not proxy_up:
            if _mac_proxy_seen_up:
                proxy_bad = True
            elif (now - _mac_health_boot_at) >= _MAC_PROXY_BOOT_GRACE_S:
                proxy_bad = True
        checks = {
            "proxy not listening": proxy_bad,
            "local PAC missing": not os.path.isfile(local_pac_path()),
            "Guard CA not trusted": not _mac_ca_trusted_cached(),
        }
        failing = tuple(name for name, bad in checks.items() if bad)
        if failing == _mac_health_state:
            return
        prev = _mac_health_state
        _mac_health_state = failing
        if failing:
            detail = "; ".join(failing)
            print(f"[Gateway Guard WARNING] macOS protection degraded: {detail}")
            _notify(
                "YP-Raksha - Protection Degraded",
                "Target AI sites cannot be checked until Guard is healthy (" + detail + ").",
                modal=False,
                timeout_ms=10000,
            )
        elif prev:
            # Only celebrate recovery when we had actually alerted.
            print("[Gateway Guard] macOS protection healthy again.")
    except Exception as exc:
        print(f"[Gateway Guard WARNING] macOS health check failed: {exc}")


def _enforce_mac_desktop_proxy_path() -> None:
    """macOS: keep system PAC armed + CA env sticky (Windows firewall 443 parity best-effort).

    Enter/Send + predict work via CGEventTap regardless. True per-binary 443 block needs
    a Network Extension; until then we re-arm fail-closed PAC + desktop CA env so
    ChatGPT/Claude/Gemini Electron stay on Guard MitM after relaunch.
    """
    global _firewall_denied, _mac_ca_env_armed_at
    _mac_protection_health()
    apps = _installed_mac_desktop_apps()
    if not apps:
        return
    # Re-assert system Auto Proxy so Electron apps that re-read settings stay on PAC.
    try:
        from agent_config import PAC_HTTP_HOST, PAC_HTTP_PORT
        from guard_platform import set_system_proxy_pac

        host = (PAC_HTTP_HOST or "127.0.0.1").strip() or "127.0.0.1"
        pac_url = f"http://{host}:{int(PAC_HTTP_PORT)}/proxy.pac"
        set_system_proxy_pac(True, pac_url, silent=True)
    except Exception:
        pass
    # Re-arm NODE_EXTRA_CA_CERTS at most every 5 min (avoid launchctl spam every 20s).
    now = time.monotonic()
    if now - float(_mac_ca_env_armed_at or 0) >= 300.0:
        _mac_ca_env_armed_at = now
        try:
            from guard_platform import set_desktop_ai_environment

            pem = os.path.expanduser("~/.mitmproxy/mitmproxy-ca-cert.pem")
            support = os.path.join(
                os.path.expanduser("~/Library/Application Support/Gateway/Guard"),
                "mitmproxy-ca-cert.pem",
            )
            cert = support if os.path.isfile(support) else pem
            if os.path.isfile(cert):
                set_desktop_ai_environment(cert)
        except Exception:
            pass
    # Track discovered apps so Turn Off / clear can log them
    changed = False
    for name, path in apps.items():
        if _applied_paths.get(name) != path:
            _applied_paths[name] = path
            changed = True
    if changed:
        print(
            "[Gateway Guard] macOS desktop AI apps under PAC + CA env + Enter/Send guard: "
            + ", ".join(sorted(apps))
            + " (fail-closed PAC; quit+reopen apps after first trust)."
        )


def clear_desktop_proxy_path() -> None:
    if IS_MAC:
        _applied_paths.clear()
        return
    if not IS_WIN:
        return
    names = set(_active_rule_names)
    for basename in (*desktop_ai_firewall_basenames(), *desktop_ai_ide_basenames()):
        names.add(_rule_name(basename, "TCP"))
        names.add(_rule_name(basename, "UDP"))
    for name in names:
        _netsh(["advfirewall", "firewall", "delete", "rule", f"name={name}"])
    _active_rule_names.clear()
    _applied_paths.clear()


def _hook_loop() -> None:
    global _hook_thread_id, _hooks_installed, _kb_callback, _mouse_callback, _kb_hook, _mouse_hook
    _hook_thread_id = windll.kernel32.GetCurrentThreadId()
    _kb_callback = WINFUNCTYPE(c_longlong, c_int, wintypes.WPARAM, wintypes.LPARAM)(_keyboard_proc)
    _mouse_callback = WINFUNCTYPE(c_longlong, c_int, wintypes.WPARAM, wintypes.LPARAM)(_mouse_proc)
    _kb_hook = windll.user32.SetWindowsHookExW(_WH_KEYBOARD_LL, _kb_callback, None, 0)
    _mouse_hook = windll.user32.SetWindowsHookExW(_WH_MOUSE_LL, _mouse_callback, None, 0)
    _hooks_installed = bool(_kb_hook and _mouse_hook)
    if not _hooks_installed:
        print("[Gateway Guard] Desktop pre-send hook failed to install.")
    msg = MSG()
    while windll.user32.GetMessageW(byref(msg), None, 0, 0) > 0:
        windll.user32.TranslateMessage(byref(msg))
        windll.user32.DispatchMessageW(byref(msg))
    if _kb_hook:
        windll.user32.UnhookWindowsHookEx(_kb_hook)
    if _mouse_hook:
        windll.user32.UnhookWindowsHookEx(_mouse_hook)
    _kb_hook = None
    _mouse_hook = None


_IMPORT_EXT_MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "docm": "application/vnd.ms-word.document.macroEnabled.12",
    "dotx": "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    "doc": "application/msword",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
    "xlsb": "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
    "xls": "application/vnd.ms-excel",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pptm": "application/vnd.ms-powerpoint.presentation.macroEnabled.12",
    "ppsx": "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "ppt": "application/vnd.ms-powerpoint",
    "odt": "application/vnd.oasis.opendocument.text",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "odp": "application/vnd.oasis.opendocument.presentation",
    "rtf": "application/rtf",
    "epub": "application/epub+zip",
    "csv": "text/csv",
    "tsv": "text/tab-separated-values",
    "txt": "text/plain",
    "log": "text/plain",
    "md": "text/markdown",
    "env": "text/plain",
    "ini": "text/plain",
    "cfg": "text/plain",
    "conf": "text/plain",
    "yaml": "application/yaml",
    "yml": "application/yaml",
    "toml": "application/toml",
    "html": "text/html",
    "htm": "text/html",
    "xml": "application/xml",
    "svg": "image/svg+xml",
    "json": "application/json",
    "jsonl": "application/jsonl",
    "sql": "application/sql",
    "py": "text/x-python",
    "js": "text/javascript",
    "ts": "text/x-typescript",
    "tsx": "text/tsx",
    "jsx": "text/jsx",
    "java": "text/x-java",
    "c": "text/x-c",
    "cpp": "text/x-c++",
    "cc": "text/x-c++",
    "cxx": "text/x-c++",
    "h": "text/x-c",
    "hpp": "text/x-c++",
    "cs": "text/x-csharp",
    "go": "text/x-go",
    "rs": "text/x-rust",
    "php": "application/x-php",
    "rb": "text/x-ruby",
    "sh": "application/x-sh",
    "ps1": "text/plain",
    "bat": "text/plain",
    "kt": "text/x-kotlin",
    "kts": "text/x-kotlin",
    "swift": "text/x-swift",
    "scala": "text/x-scala",
    "r": "text/x-r",
    "m": "text/x-objective-c",
    "mm": "text/x-objective-c++",
    "dart": "text/x-dart",
    "lua": "text/x-lua",
    "pl": "text/x-perl",
    "pm": "text/x-perl",
    "vue": "text/x-vue",
    "css": "text/css",
    "scss": "text/x-scss",
    "less": "text/x-less",
    "graphql": "application/graphql",
    "proto": "text/x-protobuf",
    "ipynb": "application/x-ipynb+json",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "bmp": "image/bmp",
    "tif": "image/tiff",
    "tiff": "image/tiff",
    "heic": "image/heic",
    "heif": "image/heif",
    "avif": "image/avif",
    "ico": "image/x-icon",
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "ogg": "audio/ogg",
    "opus": "audio/opus",
    "flac": "audio/flac",
    "wma": "audio/x-ms-wma",
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "avi": "video/x-msvideo",
    "mkv": "video/x-matroska",
    "webm": "video/webm",
    "zip": "application/zip",
    "rar": "application/vnd.rar",
    "7z": "application/x-7z-compressed",
    "gz": "application/gzip",
    "tar": "application/x-tar",
}

# OOXML / ODF / EPUB are ZIPs: the extension says which one when the bytes are PK.
_ZIP_FAMILY_EXTS = {
    "docx", "docm", "dotx", "xlsx", "xlsm", "xlsb", "pptx", "pptm", "ppsx",
    "odt", "ods", "odp", "epub", "zip", "jar", "apk",
}
_OLE_FAMILY_EXTS = {"doc", "xls", "ppt", "msg", "msi", "pub", "vsd"}


def _sniff_import_magic(data: bytes) -> str:
    """Type from the file's own bytes (magic numbers). '' when the bytes do not say."""
    d = data[:32] if data else b""
    if d.startswith(b"%PDF"):
        return "application/pdf"
    if d.startswith(bytes((0x89, 0x50, 0x4E, 0x47))):
        return "image/png"
    if d[:3] == bytes((0xFF, 0xD8, 0xFF)):
        return "image/jpeg"
    if d.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if d[:4] == b"RIFF" and d[8:12] == b"WEBP":
        return "image/webp"
    if d[:4] == b"RIFF" and d[8:12] == b"WAVE":
        return "audio/wav"
    if d[:4] == b"RIFF" and d[8:12] == b"AVI ":
        return "video/x-msvideo"
    if d[:2] == b"BM":
        return "image/bmp"
    if d[:4] in (b"II*\x00", b"MM\x00*"):
        return "image/tiff"
    if d[4:8] == b"ftyp":
        brand = d[8:12]
        if brand in (b"heic", b"heix", b"hevc", b"mif1", b"msf1"):
            return "image/heic"
        if brand in (b"avif", b"avis"):
            return "image/avif"
        if brand in (b"M4A ", b"M4B "):
            return "audio/mp4"
        if brand in (b"qt  ",):
            return "video/quicktime"
        return "video/mp4"
    if d[:3] == b"ID3" or (len(d) > 1 and d[0] == 0xFF and (d[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if d[:4] == b"OggS":
        return "audio/ogg"
    if d[:4] == b"fLaC":
        return "audio/flac"
    if d[:4] == bytes((0x1A, 0x45, 0xDF, 0xA3)):
        return "video/webm"
    if d[:5] == b"{\\rtf":
        return "application/rtf"
    if d[:4] == b"PK\x03\x04" or d[:4] == b"PK\x05\x06":
        return "application/zip"
    if d[:4] == bytes((0xD0, 0xCF, 0x11, 0xE0)):
        return "application/x-ole-storage"
    if d[:6] == bytes((0x37, 0x7A, 0xBC, 0xAF, 0x27, 0x1C)):
        return "application/x-7z-compressed"
    if d[:4] == b"Rar!":
        return "application/vnd.rar"
    if d[:2] == bytes((0x1F, 0x8B)):
        return "application/gzip"
    return ""


def _guess_import_mime(path: str, data: bytes) -> str:
    """Type predict for desktop import: the file's bytes first, then its name (browser parity).

    A renamed file (report.pdf that is really a PNG) is typed by its content, so the right
    extractor and the right Guard Rules run.
    """
    ext = os.path.splitext(path or "")[1].lower().lstrip(".")
    if not ext:
        base = os.path.basename(path or "").lower()
        if base.startswith(".") and "." not in base[1:]:
            ext = base[1:]  # dotfiles: ".env", ".npmrc"
    magic = _sniff_import_magic(data)
    if magic == "application/zip" and ext in _ZIP_FAMILY_EXTS:
        return _IMPORT_EXT_MIME.get(ext, magic)
    if magic == "application/x-ole-storage":
        return _IMPORT_EXT_MIME.get(ext, "application/x-ole-storage") if ext in _OLE_FAMILY_EXTS else "application/x-ole-storage"
    if magic:
        return magic
    if ext in _IMPORT_EXT_MIME:
        return _IMPORT_EXT_MIME[ext]
    try:
        import mimetypes

        guessed = mimetypes.guess_type(path or "")[0]
        if guessed:
            return guessed
    except Exception:
        pass
    head = (data or b"")[:4096]
    if head and b"\x00" not in head:
        try:
            head.decode("utf-8")
            return "text/plain"
        except UnicodeDecodeError:
            pass
    return "application/octet-stream"


# Site decides the real upload limit (ChatGPT/Claude/…). Guard only uses a
# memory safety ceiling so a huge local file cannot OOM the agent.
_IMPORT_READ_MAX = 512 * 1024 * 1024

def _extract_import_text_with_timeout(data: bytes, fname: str, mime: str) -> tuple[str, bool, int]:
    """Wait until extract finishes — never cut mid-extract. No content-hash reuse.

    Returns (text, ok, extract_ms).
    """
    from agent_extension import extract_file_content_timed

    return extract_file_content_timed(data, file_name=fname, content_type=mime, raw_text="")


def _desktop_progress_notify_start(host: str) -> threading.Event:
    """Import must stay silent — no Processing toast (browser parity).

    Extract/rules still run in the background; warnings/% show only on Send.
    """
    stop = threading.Event()
    # Intentionally no UI loop: agent_file_progress still tracks % for Send-time use.
    _ = host
    return stop


def _finish_file_progress(name: str, ok: bool = True) -> None:
    try:
        from agent_file_progress import finish

        finish(name, ok=ok)
    except Exception:
        pass


def _read_import_file(path: str) -> dict:
    import base64

    fname = os.path.basename(path)
    with open(path, "rb") as handle:
        data = handle.read(_IMPORT_READ_MAX)
    if len(data) >= _IMPORT_READ_MAX and os.path.getsize(path) > _IMPORT_READ_MAX:
        print(
            f"[Gateway Guard WARNING] App file over 512 MB safety ceiling — "
            f"only the first 512 MB is checked | {fname}",
            flush=True,
        )
    mime = _guess_import_mime(path, data)

    # Robust text extraction for all file types: PDF, Word, Excel, PPT, CSV, code, images (OCR), audio
    text, extract_ok, extract_ms = _extract_import_text_with_timeout(data, fname, mime)

    if not text and extract_ok and b"\x00" not in data[:1024]:
        text = data.decode("utf-8", errors="ignore").strip()

    # Guard Rules must see the WHOLE file (every ZIP member, every PDF page). The old
    # 100,000-char cut let a rule hit deeper in a ZIP / big file pass as Allowed.
    # Prompt Log uploads cap their own copy; this only guards memory on giant files.
    body = text[:50_000_000]
    return {
        "name": fname,
        "text": body,
        "extracted_text": body,
        "base64": base64.b64encode(data).decode("ascii"),
        "type": mime,
        "size": len(data),
        "extract_ok": extract_ok,
        "extract_ms": int(extract_ms or 0),
        "extract_pct": 100 if extract_ok and body else (100 if extract_ok else 0),
        "extract_chars": len(body),
    }


def _predict_many(host: str, url: str, paths: list[str]) -> None:
    """Parallel extract+rules per file (progressive: each stages its own verdict when done)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    clean = [(p or "").strip() for p in (paths or []) if (p or "").strip() and p != "__UPLOAD_DIALOG_BLOCK__"]
    if not clean:
        return
    workers = min(8, max(1, len(clean)))
    # One batch id for the whole Open-dialog / multi-select so Send keeps ALL of them
    # (never drop an early Blocked file because a later Allowed file finished first).
    attach_batch = time.monotonic()
    print(
        f"[Gateway Guard] Parallel file predict | {host} | n={len(clean)} workers={workers} | "
        f"{', '.join(os.path.basename(p) for p in clean)}",
        flush=True,
    )
    try:
        from agent_file_progress import clear_all as _clear_progress

        _clear_progress()  # Never carry old-attach % into this batch.
    except Exception:
        pass
    prog_stop = _desktop_progress_notify_start(host)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {
                pool.submit(_predict_imported_file, host, url, p, attach_batch=attach_batch): p
                for p in clean
            }
            for fut in as_completed(futs):
                p = futs[fut]
                try:
                    fut.result()
                except Exception as exc:
                    print(
                        f"[Gateway Guard] Parallel predict failed | {host} | {os.path.basename(p)} | {exc}",
                        flush=True,
                    )
                    try:
                        _finish_file_progress(os.path.basename(p), ok=False)
                    except Exception:
                        pass
    finally:
        prog_stop.set()
    # After the FULL batch: drop prior Blocked/Redacted not in this pick (never mid-batch).
    _drop_prior_hard_stops(
        host,
        keep_paths={p.lower() for p in clean},
        keep_names={os.path.basename(p).lower() for p in clean},
    )


_imported_files: dict[str, float] = {}
_open_dialogs: dict[int, tuple[str, str, str]] = {}
# hwnd → Recent .lnk mtimes when the Open dialog first appeared (path recovery on close).
_dialog_recent_snap: dict[int, dict[str, float]] = {}
# host → monotonic time of last Open dialog seen (Send recovery gate).
_last_open_dialog_at: dict[str, float] = {}
# host -> monotonic time of the last Open dialog whose files could not be identified.
_dialog_unresolved_at: dict[str, float] = {}
# hwnd -> paths predicted+staged while that Open dialog was still open (selection may change).
_dialog_predicted: dict[int, set[str]] = {}
# hwnd -> last logged file-name box state (DEBUG multi-file attach; log on change only).
_dialog_box_debug: dict[int, str] = {}
_FILE_CHIP_RE = re.compile(
    # Explicit list (never "any .ext" — "chatgpt.com" / "v1.2" in UI labels would become
    # fake chips and fail-close every Send). Covers docs, data, code, images, archives.
    r"([\w.\-()\[\] ]+\.(?:pdf|docx?|docm|xlsx?|xlsm|pptx?|pptm|odt|ods|odp|rtf|csv|tsv|txt|log|"
    r"md|json|xml|ya?ml|toml|ini|cfg|conf|env|sql|html?|css|js|jsx|ts|tsx|py|ipynb|java|kt|"
    r"c|cpp|cc|h|hpp|cs|go|rs|rb|php|swift|sh|ps1|bat|"
    r"png|jpe?g|gif|webp|bmp|tiff?|svg|heic|heif|avif|"
    r"zip|7z|rar|tar|gz|tgz|eml|msg|epub|"
    r"mp3|wav|m4a|ogg|flac|aac|webm|mp4|mov))(?![\w])",
    re.I,
)


def _proxy_blocked_all_uploads(host: str, names: list[str], window_s: float = 900.0) -> bool:
    """True when the proxy recorded a BLOCKED upload for every given file name (recent)."""
    names = [n.strip().lower() for n in names if n and n.strip()]
    if not names:
        return False
    try:
        import json as _json
        from guard_platform import data_dir

        with open(os.path.join(data_dir(), "recent_extension_evals.json"), "r", encoding="utf-8") as fh:
            evals = _json.load(fh)
    except Exception:
        return False
    now = time.time()
    dom = _normalize_dom(host)
    stopped: set[str] = set()
    for item in evals if isinstance(evals, list) else []:
        if not isinstance(item, dict) or not item.get("is_blocked"):
            continue
        if now - float(item.get("time") or 0) > window_s:
            continue
        ih = _normalize_dom(str(item.get("host") or ""))
        if dom and ih and not (ih == dom or ih.endswith("." + dom) or dom.endswith("." + ih)):
            continue
        for fn in item.get("files") or []:
            stopped.add(str(fn).strip().lower())
    return all(n in stopped for n in names)


def _publish_file_predict_log(host: str, url: str, record: dict, act: str, rule: str, msg: str) -> None:
    """Local attach predict only — Admin Prompt Log rows are written on Send (FILE SEND)."""
    fn = str(record.get("name") or "attachment").strip() or "attachment"
    print(
        f"[Gateway Guard] FILE PREDICT (local only, no Admin row) | {host} | {fn} | "
        f"{(act or 'Allowed').strip()}",
        flush=True,
    )
    return
    try:
        from agent_config import GATEWAY_BACKEND_URL
        from agent_http import _http_json
        from agent_extension import _post_intercept_file
        from agent_identity import get_or_create_agent_id
    except Exception as exc:
        print(f"[Gateway Guard] FILE PREDICT log imports failed: {exc}", flush=True)
        return
    if not GATEWAY_BACKEND_URL:
        return
    fn = str(record.get("name") or "attachment").strip() or "attachment"
    agent_hostname = os.environ.get("GATEWAY_AGENT_HOSTNAME") or os.environ.get("COMPUTERNAME") or ""
    try:
        agent_id = os.environ.get("GATEWAY_AGENT_ID") or get_or_create_agent_id()
    except Exception:
        agent_id = os.environ.get("GATEWAY_AGENT_ID") or ""
    clean_host = _normalize_dom(host)
    parts = clean_host.split(".")
    main_part = parts[0] if parts and parts[0] not in ("www", "chat", "app", "api", "m") else (parts[1] if len(parts) > 1 else clean_host)
    plat_label = main_part.title() if main_part else "Desktop App"
    act_s = (act or "Allowed").strip() or "Allowed"
    rule_s = (rule or "").strip()
    extracted = str(record.get("extracted_text") or record.get("text") or "")[:100000]
    meta = {
        "domain": host,
        "url": url,
        "method": "POST",
        "source": "desktop_app",
        "monitor": "app",
        "desktop_name": agent_hostname,
        "file_name": fn,
        "file_count": 1,
        "upload_scan": True,
        "phase": "predict",
        "is_blocked": act_s.lower().startswith(("block", "redact", "verification")),
        "action": act_s,
        "rule": rule_s,
        "rule_triggered": rule_s,
        "blocked_reason": rule_s if act_s.lower().startswith("block") else "",
        "status": f"{act_s} ({rule_s})" if rule_s else act_s,
        "extracted_text": extracted,
    }
    _mw = record.get("matched_words") or record.get("rule_matched_words")
    if isinstance(_mw, list) and _mw:
        meta["matched_words"] = [str(x) for x in _mw[:20]]
        meta["rule_matched_words"] = ", ".join(meta["matched_words"])
    elif isinstance(_mw, str) and _mw.strip():
        meta["rule_matched_words"] = _mw.strip()
        meta["matched_words"] = [w.strip() for w in _mw.split(",") if w.strip()][:20]
    if act_s.lower().startswith("warn"):
        meta["is_warned"] = True
        meta["warning_message"] = msg or ""
    if act_s.lower().startswith("redact"):
        meta["is_redacted"] = True
    prompt = f"[FILE PREDICT] {fn}" + (f" — {msg[:120]}" if msg else "")
    f_bytes = b""
    fb64 = str(record.get("base64") or "").strip()
    if fb64:
        try:
            import base64 as _b64
            f_bytes = _b64.b64decode(fb64)
        except Exception:
            f_bytes = b""
    if not f_bytes:
        f_path = str(record.get("path") or "").strip()
        if f_path and os.path.isfile(f_path):
            try:
                with open(f_path, "rb") as fp:
                    f_bytes = fp.read(8_000_000)
            except Exception:
                f_bytes = b""
    f_ct = str(record.get("type") or "application/octet-stream")

    def _run() -> None:
        try:
            if f_bytes:
                _post_intercept_file(
                    platform=plat_label,
                    prompt=prompt,
                    file_name=fn,
                    content_type=f_ct,
                    file_payload=f_bytes,
                    metadata=meta,
                    client_ip="127.0.0.1",
                    agent_id=agent_id,
                    agent_hostname=agent_hostname,
                )
            else:
                _http_json(
                    "POST",
                    f"{GATEWAY_BACKEND_URL.rstrip('/')}/api/browser-ai/intercept",
                    {
                        "platform": plat_label,
                        "prompt": prompt,
                        "client_ip": "127.0.0.1",
                        "agent_id": agent_id,
                        "agent_hostname": agent_hostname,
                        "metadata": meta,
                    },
                    timeout=12,
                )
        except Exception as exc:
            print(f"[Gateway Guard] FILE PREDICT Prompt Log post failed: {exc}", flush=True)

    threading.Thread(target=_run, name="desktop-file-predict-log", daemon=True).start()


def _predict_imported_file(host: str, url: str, path: str, attach_batch: float | None = None) -> None:
    """Desktop apps: import → EXE extract by type → Guard Rules (same as browser, no extension).

    Target Websites must include the app host. Upload/drag-drop governance still logs a
    block, but content Guard Rules predict still runs so Prompt Logs show FILE PREDICT.
    """
    path = (path or "").strip()
    if not path or not os.path.isfile(path):
        return
    # Desktop Apps Monitor OR browser Target Website (extension OFF Mode B).
    if not (_desktop_target_active(host) or _browser_site_in_targets(host)):
        print(f"[Gateway Guard] Skip file predict (host not in Target Websites) | {host} | {os.path.basename(path)}", flush=True)
        return
    now = time.monotonic()
    try:
        mtime = float(os.path.getmtime(path))
    except Exception:
        mtime = 0.0
    # Skip only a duplicate poll of the SAME path+mtime still staged. Edited/replaced
    # content at the same path (mtime change) must re-extract — no old-cache bleed.
    # Still stamp attach_batch so multi-select Send keeps this file with siblings.
    prev = _imported_files.get(path)
    if (
        isinstance(prev, tuple)
        and len(prev) == 2
        and abs(float(prev[0]) - mtime) < 0.001
        and now - float(prev[1]) < 30
        and _is_path_staged(host, path)
    ):
        if attach_batch is not None:
            try:
                with _staged_lock:
                    for f in list(_staged_app_files.get(host) or []):
                        if str(f.get("path") or "").strip().lower() == path.lower():
                            f["attach_batch"] = float(attach_batch)
                            break
            except Exception:
                pass
        return
    _imported_files[path] = (mtime, now)
    gov = _desktop_gov()
    fname = os.path.basename(path)

    # Browser Settings: upload / drag-drop / file-type — log governance, then still predict.
    if _upload_policy_applies(host) or _drag_drop_policy_applies(host):
        if _drag_drop_policy_applies(host) and not _upload_policy_applies(host):
            prompt = f"--drag drop [DRAG DROP RESTRICTED] {fname}"
            title = "Drag & Drop Restricted"
            msg = str(gov.get("drag_drop_block_message") or gov.get("governance_block_message") or "")
            msg = msg or "File attach / drag-drop is restricted on this AI app by corporate security policy."
        else:
            prompt = f"[FILE UPLOAD] {fname} — Blocked by File Transfer Policy"
            title = "File Upload Restricted"
            msg = str(gov.get("upload_warning") or gov.get("governance_block_message") or "")
            msg = msg or "File uploads are restricted on this AI app by corporate security policy."
        _log_desktop_governance(host, url, prompt, title, msg)

    ext_blocked, ext_msg = _file_extension_blocked(host, path)
    if ext_blocked:
        _log_desktop_governance(
            host,
            url,
            f"[FILE UPLOAD] {fname} — Blocked by File Type Policy",
            "Restricted File Type",
            ext_msg,
        )
        return

    try:
        from guard_platform import mark_desktop_monitor_active

        mark_desktop_monitor_active(host)
    except Exception:
        pass

    try:
        record = _read_import_file(path)
    except Exception as exc:
        write_prompt_log("FILE", url, f"could not read file: {exc}", file_name=fname)
        # Fail-closed staging so Send still sees the file and Blocks.
        record = {
            "name": fname,
            "path": path,
            "text": "",
            "extracted_text": "",
            "type": "application/octet-stream",
            "size": 0,
            "verdict": "blocked",
            "verdict_rule": "File Verification Failed",
            "verdict_message": f"Security checking failed for '{fname}': could not read file.",
            "pre_action": "Verification Failed",
            "pre_rule": "File Verification Failed",
            "scan_pending": False,
            "staged_at": time.monotonic(),
        }
        if attach_batch is not None:
            record["attach_batch"] = float(attach_batch)
        _stage_app_file(host, record, path)
        _publish_file_predict_log(host, url, record, "Verification Failed", "File Verification Failed", str(exc))
        _finish_file_progress(fname, ok=False)
        return
    ftype = str(record.get("type") or "application/octet-stream")
    extracted_n0 = len(str(record.get("extracted_text") or record.get("text") or ""))
    print(
        f"[Gateway Guard] App file import predict | {fname} | type={ftype} | extracted={extracted_n0}c",
        flush=True,
    )

    record["path"] = path
    if attach_batch is not None:
        record["attach_batch"] = float(attach_batch)
    # Extract miss/empty → Block for user; Prompt Log = Verification Failed.
    # Align with browser: client-readable text or audio placeholder alone is not VF.
    _extracted_only = str(record.get("extracted_text") or "").strip()
    _client_only = str(record.get("text") or "").strip()
    _ext_body = _extracted_only or _client_only
    _client_usable = len(_client_only) > 20 and not _client_only.startswith("[EXTRACT FAILED]")
    _no_extract = (
        (_ext_body.startswith("[EXTRACT FAILED]"))
        or (_ext_body.startswith("[ENCRYPTED FILE]"))
        or (
            (record.get("extract_ok") is False or not _ext_body)
            and not _client_usable
            and not _ext_body.startswith("[AUDIO")
        )
    )
    if _no_extract:
        record["verdict"] = "blocked"
        record["verdict_rule"] = "File Verification Failed"
        record["verdict_message"] = (
            f"Security checking failed for '{fname}'. Not allowed — "
            "remove the file or try a readable copy."
        )
        record["pre_action"] = "Verification Failed"
        record["pre_rule"] = "File Verification Failed"
        record["scan_pending"] = False
        record["staged_at"] = time.monotonic()
        _stage_app_file(host, record, path)
        write_prompt_log(
            "FILE PREDICT",
            url,
            f"{fname} | extract failed",
            action="Verification Failed",
            file_name=fname,
        )
        _publish_file_predict_log(
            host,
            url,
            record,
            "Verification Failed",
            "File Verification Failed",
            str(record.get("verdict_message") or ""),
        )
        _finish_file_progress(fname, ok=False)
        return

    record["scan_pending"] = True
    # Same file picked again → replace the old record (fresh verdict).
    _stage_app_file(host, record, path)

    # Silent predict (same extract + Guard Rules as browser). On Send: any Blocked/Redact
    # file → FULL STOP (nothing sent); Warn+Allowed only may send.
    try:
        preview = _check(host, url, "", eval_only=True, files=[record]) or {}
    except Exception as exc:
        print(f"[Gateway Guard] File predict failed ({host}): {exc}", flush=True)
        preview = {
            "blocked": True,
            "action": "Verification Failed",
            "rule": "File Verification Failed",
            "message": f"Security checking failed for '{fname}'. Not allowed.",
        }
    verdict = _file_verdict(preview, fname)
    act_out = str(preview.get("action") or "Allowed")
    rule_out = str(preview.get("rule") or "")
    msg_out = str(preview.get("message") or "")
    record["verdict"] = verdict
    record["verdict_rule"] = rule_out
    record["verdict_message"] = msg_out
    # Browser-parity fields so Send Prompt Log keeps predict action (Warned/Blocked/…).
    record["pre_action"] = act_out
    record["pre_rule"] = rule_out
    try:
        _meta = (preview.get("file_extract_meta") or {}).get(fname) or {}
        if isinstance(_meta, dict):
            if _meta.get("ms") is not None:
                record["extract_ms"] = int(_meta.get("ms") or 0)
            if "ok" in _meta:
                record["extract_ok"] = bool(_meta.get("ok"))
            if _meta.get("pct") is not None:
                record["extract_pct"] = max(0, min(100, int(_meta.get("pct") or 0)))
            elif "ok" in _meta:
                record["extract_pct"] = 100 if _meta.get("ok") else 0
            if _meta.get("chars") is not None:
                record["extract_chars"] = int(_meta.get("chars") or 0)
        _mw = preview.get("matched_words")
        if isinstance(_mw, list) and _mw:
            record["matched_words"] = [str(x) for x in _mw[:20]]
            record["rule_matched_words"] = ", ".join(record["matched_words"])
        elif preview.get("rule_matched_words"):
            record["rule_matched_words"] = str(preview.get("rule_matched_words") or "").strip()
    except Exception:
        pass
    if not str(record.get("extracted_text") or "").strip():
        record["extracted_text"] = str(record.get("text") or "")
    record["scan_pending"] = False
    if attach_batch is not None:
        record["attach_batch"] = float(attach_batch)
    _stage_app_file(host, record, path)
    # Prior Blocked/Redacted cleanup runs once in _predict_many AFTER the full batch —
    # never here (parallel multi-file would unstage siblings mid-predict → false Allowed).
    extracted_n = len(str(record.get("extracted_text") or ""))
    print(
        f"[Gateway Guard] App file checked on upload | {fname} -> {verdict}"
        f"{(' (' + rule_out + ')') if rule_out else ''}"
        f" | extracted={extracted_n}c",
        flush=True,
    )
    write_prompt_log(
        "FILE PREDICT",
        url,
        f"{fname}" + (f" | rule={rule_out}" if rule_out else "") + (f" | {msg_out[:160]}" if msg_out else ""),
        action=act_out,
        file_name=record["name"],
    )
    # Admin UI Prompt Logs (eval_only predict previously skipped intercept → "log varala").
    _publish_file_predict_log(host, url, record, act_out, rule_out, msg_out)


def _alias_file_key(name: str) -> str:
    """ChatGPT-style rename key: md(5).docx / md_5_.docx → md.docx (browser parity)."""
    key = (name or "").strip().lower()
    return re.sub(r"(?:\s*\(\d[\d-]*\)|_\d[\d-]*_)(?=\.[a-z0-9]{1,8}$)", "", key, flags=re.I)


def _file_verdict(decision: dict | None, fname: str) -> str:
    """blocked | redacted | warned | allowed for ONE file (same mapping as the extension)."""
    dec = decision or {}
    fv = dec.get("file_verdicts")
    if isinstance(fv, dict):
        key = (fname or "").strip().lower()
        aka = _alias_file_key(fname)
        alias_hit = ""
        hard_only = ""
        hard_count = 0
        any_count = 0
        for n, v in fv.items():
            h = str(v or "").lower()
            if h.startswith("block"):
                tok = "blocked"
            elif h.startswith("redact"):
                tok = "redacted"
            elif h.startswith("warn") or h == "alert":
                tok = "warned"
            else:
                continue
            any_count += 1
            if tok in ("blocked", "redacted"):
                hard_count += 1
                hard_only = tok
            nk = str(n).strip().lower()
            if nk == key:
                return tok
            if not alias_hit and _alias_file_key(str(n)) == aka:
                alias_hit = tok
        if alias_hit:
            return alias_hit
        # Filename wrong/renamed but exactly one hard file verdict — honor it.
        if hard_count == 1 and key:
            return hard_only
        if any_count == 1 and key:
            for _n, v in fv.items():
                h = str(v or "").lower()
                if h.startswith("block"):
                    return "blocked"
                if h.startswith("redact"):
                    return "redacted"
                if h.startswith("warn") or h == "alert":
                    return "warned"
    # violating_files may list the original name while the chip was renamed.
    violating = dec.get("violating_files") or []
    if isinstance(violating, list) and violating:
        key = (fname or "").strip().lower()
        aka = _alias_file_key(fname)
        for vn in violating:
            nk = str(vn or "").strip().lower()
            if not nk:
                continue
            if nk == key or _alias_file_key(str(vn)) == aka:
                act_vf = str(dec.get("action") or "").lower()
                if act_vf in ("redacted", "redact"):
                    return "redacted"
                return "blocked"
        if len(violating) == 1 and key:
            act_one = str(dec.get("action") or "").lower()
            if act_one in ("redacted", "redact"):
                return "redacted"
            if bool(dec.get("blocked")) or act_one in (
                "blocked",
                "block",
                "verification failed",
            ):
                return "blocked"
    act = str(dec.get("action") or "").lower()
    if bool(dec.get("blocked")) or act in (
        "blocked",
        "block",
        "verification failed",
        "verification required",
    ):
        msg = str(dec.get("message") or "").lower()
        if "cannot be masked" in msg:
            return "redacted"
        return "blocked"
    if act in ("redacted", "redact"):
        return "redacted"
    if act in ("warned", "warn", "alert"):
        return "warned"
    return "allowed"


def _file_send_summary(blocked: list, redacted: list, warned: list, sent: list) -> str:
    """Clean professional file-check dialog (no emoji noise)."""

    def _extract_tag(f: dict) -> str:
        # Format: — 4.2s (100%) — always show on Send warning
        ms = f.get("extract_ms")
        try:
            ms_i = int(ms) if ms is not None else 0
        except Exception:
            ms_i = 0
        if ms_i < 0:
            ms_i = 0
        ok = f.get("extract_ok")
        body = str(f.get("extracted_text") or f.get("text") or "").strip()
        try:
            pct = int(f.get("extract_pct")) if f.get("extract_pct") is not None else -1
        except Exception:
            pct = -1
        if pct < 0:
            pct = 0 if ok is False else 100
        pct = max(0, min(100, pct))
        if ms_i >= 1000:
            return f" — {ms_i / 1000:.1f}s ({pct}%)"
        return f" — {ms_i}ms ({pct}%)"

    def rows(items: list) -> list[str]:
        out = []
        for f in items:
            name = str(f.get("name") or "attachment").strip() or "attachment"
            r = str(f.get("verdict_rule") or f.get("rule") or "").strip()
            out.append(f"  - {name}" + (f"  [{r}]" if r else "") + _extract_tag(f))
        return out

    # Same structure as browser showFileSendSummary (plain-text native notify).
    lines: list[str] = []
    hard = bool(blocked or redacted)
    if hard:
        lines.append("Nothing was sent. Remove Blocked/Redacted files, then press Send again.")
        lines.append("")
    if blocked:
        lines += ["Blocked — remove, then Send again:"] + rows(blocked)
        lines.append("")
    if redacted:
        lines += ["Redacted — remove, then Send again:"] + rows(redacted)
        lines.append("")
    if warned:
        label = "Warning (held — not sent):" if hard else "Warning (sent):"
        lines += [label] + rows(warned)
        lines.append("")
    if hard and sent:
        lines += ["Allowed (held — not sent):"] + rows(sent)
        lines.append("")
    elif sent and not hard:
        # Same as browser: every Allowed row shows extract time + % (not a flat name list).
        lines += ["Allowed (sent):"] + rows(sent)
        lines.append("")
    # Drop trailing blank lines
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def _filter_staged_files_for_send(host: str, url: str, staged: list) -> tuple[list, list, list, list]:
    """Split staged app files on Send → (kept, blocked, redacted, warned).

    Policy: any Blocked or Redacted file → caller must FULL-STOP the Send (nothing goes).
    Kept = Warned + Allowed only when there is no Block/Redact in the batch.
    """
    # Wait while extract/rules still run — no time ceiling.
    while any(f.get("scan_pending") for f in staged):
        time.sleep(0.1)

    # Unfinished or missing verdicts are re-checked once, then Blocked (Verification Failed).
    # Already-predicted files keep their verdict (no duplicate Prompt Log on retry).
    for f in staged:
        if f.get("verdict") and not f.get("scan_pending"):
            continue
        if f.get("scan_pending") or not f.get("verdict"):
            try:
                preview = _check(host, url, "", eval_only=True, files=[f]) or {}
                f["verdict"] = _file_verdict(preview, str(f.get("name") or ""))
                f["verdict_rule"] = str(preview.get("rule") or f.get("verdict_rule") or "")
                f["verdict_message"] = str(preview.get("message") or f.get("verdict_message") or "")
                f["pre_action"] = str(preview.get("action") or f.get("pre_action") or "")
                f["pre_rule"] = str(preview.get("rule") or f.get("pre_rule") or "")
                f["scan_pending"] = False
                # Persist verdict back into live staging so retry does not re-check.
                try:
                    _stage_app_file(host, f, str(f.get("path") or ""))
                except Exception:
                    pass
            except Exception as exc:
                print(f"[Gateway Guard] Send-time file recheck failed: {exc}", flush=True)
                f["verdict"] = "blocked"
                f["verdict_rule"] = "File Verification Failed"
                f["pre_action"] = "Verification Failed"
                f["scan_pending"] = False
        if not f.get("verdict"):
            f["verdict"] = "blocked"
            f["verdict_rule"] = "File Verification Failed"
            f["pre_action"] = "Verification Failed"

    blocked = [f for f in staged if f.get("verdict") == "blocked"]
    redacted = [f for f in staged if f.get("verdict") == "redacted"]
    warned = [f for f in staged if f.get("verdict") == "warned"]
    kept = [f for f in staged if f.get("verdict") not in ("blocked", "redacted")]

    # Prompt Log once per Send attempt for hard-stop files (Redacted stays Redacted in log).
    _logged = False
    try:
        from agent_extension import record_excluded_send_files

        def _excl_entries(group: list) -> list:
            out = []
            for f in group:
                ent = {"name": str(f.get("name") or "")}
                fp = str(f.get("path") or "").strip()
                if fp:
                    try:
                        import hashlib

                        h = hashlib.sha256()
                        with open(fp, "rb") as fh:
                            for chunk in iter(lambda: fh.read(1 << 20), b""):
                                h.update(chunk)
                        ent["sha256"] = h.hexdigest()
                    except Exception:
                        pass
                out.append(ent)
            return out

        if blocked:
            record_excluded_send_files(host, _excl_entries(blocked), "Blocked")
        if redacted:
            record_excluded_send_files(host, _excl_entries(redacted), "Redacted")
    except Exception as exc:
        print(f"[Gateway Guard] record excluded files failed: {exc}", flush=True)

    def _audit() -> None:
        nonlocal _logged
        if _logged:
            return
        _logged = True
        def _group_action(group: list, default: str) -> str:
            for f in group:
                pre = str(f.get("pre_action") or "").strip().lower()
                rule = str(f.get("verdict_rule") or f.get("pre_rule") or "").lower()
                if "verification fail" in pre or "verification fail" in rule:
                    return "Verification Failed"
                if "verification required" in pre or "verification required" in rule:
                    return "Verification Failed"
            return default

        for group, act, label in (
            (blocked, "Blocked", ""),
            (redacted, "Redacted", " - Redact (file not sent)"),
        ):
            if not group:
                continue
            act = _group_action(group, act)
            rules = ", ".join(dict.fromkeys(str(f.get("verdict_rule") or f.get("pre_rule") or "Guard Rule") for f in group))
            try:
                _check(
                    host,
                    url,
                    "",
                    eval_only=False,
                    files=group,
                    is_blocked=True,
                    rule=f"{rules}{label}",
                    action=act,
                )
            except Exception as exc:
                print(f"[Gateway Guard] Not-sent file audit failed ({host}): {exc}", flush=True)
            for f in group:
                write_prompt_log(
                    "FILE SEND",
                    url,
                    str(f.get("name") or ""),
                    action=f"{act} (not sent)" if act != "Verification Failed" else "Verification Failed",
                    file_name=str(f.get("name") or ""),
                )

    if blocked or redacted:
        threading.Thread(target=_audit, name="desktop-file-fullstop-audit", daemon=True).start()
    return kept, blocked, redacted, warned

_KNOWN_FOLDER_IDS = {
    # display name (any language falls back to these English ones) -> KNOWNFOLDERID
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
}


def _known_folder(name: str) -> str:
    key = (name or "").strip().lower()
    fid = _KNOWN_FOLDER_IDS.get(key)
    if fid:
        try:
            from ctypes import c_wchar_p, windll as _w

            guid = _guid(fid)
            out = c_wchar_p()
            if _w.shell32.SHGetKnownFolderPath(byref(guid), 0, None, byref(out)) == 0 and out.value:
                path = out.value
                _w.ole32.CoTaskMemFree(out)
                return path
        except Exception:
            pass
        guess = os.path.join(os.path.expanduser("~"), key.capitalize())
        if os.path.isdir(guess):
            return guess
    return ""


def _dialog_folder(hwnd: int) -> str:
    """Current folder of an Open dialog, from its address bar ("Address: C:\\...")."""
    found: list[str] = []

    def _child(h, _lp):
        cls = (wintypes.WCHAR * 64)()
        windll.user32.GetClassNameW(h, cls, 64)
        if cls.value == "ToolbarWindow32":
            buf = (wintypes.WCHAR * 1024)()
            windll.user32.GetWindowTextW(h, buf, 1024)
            text = (buf.value or "").strip()
            if ":" in text and not found:
                label, _, rest = text.partition(":")
                rest = rest.strip()
                if rest and len(label) < 30:
                    found.append(rest)
        return True

    try:
        cb = WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_child)
        windll.user32.EnumChildWindows(hwnd, cb, 0)
    except Exception:
        return ""
    if not found:
        return ""
    loc = found[0]
    if os.path.isdir(loc):
        return loc
    # Breadcrumb shows display names ("Downloads", "This PC > Desktop").
    last = re.split(r"\s*[>»›]\s*|\\", loc)[-1].strip()
    return _known_folder(last) or _known_folder(loc)


def _resolve_lnk(link: str) -> str:
    """Resolve a Windows .lnk shortcut to its target path."""
    link = (link or "").strip()
    if not link or not os.path.isfile(link):
        return ""
    try:
        import win32com.client  # type: ignore

        target = str(win32com.client.Dispatch("WScript.Shell").CreateShortCut(link).Targetpath or "")
        if target and os.path.isfile(target):
            return target
    except Exception:
        pass
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if IS_WIN else 0
        safe = link.replace("'", "''")
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(New-Object -ComObject WScript.Shell).CreateShortcut('{safe}').TargetPath",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=flags,
        )
        target = (proc.stdout or "").strip()
        if target and os.path.isfile(target):
            return target
    except Exception:
        pass
    return ""


def _recent_dir() -> str:
    return os.path.join(os.environ.get("APPDATA", "") or "", "Microsoft", "Windows", "Recent")


def _snapshot_recent_mtimes() -> dict[str, float]:
    out: dict[str, float] = {}
    recent = _recent_dir()
    if not os.path.isdir(recent):
        return out
    try:
        for entry in os.listdir(recent):
            if not entry.lower().endswith(".lnk"):
                continue
            path = os.path.join(recent, entry)
            try:
                out[path] = float(os.path.getmtime(path))
            except Exception:
                continue
    except Exception:
        pass
    return out


# Soft safety only (UIA / CF_HDROP runaway) — not a product limit. Every attached
# file in a desktop AI app must be predicted; raise if real apps exceed this.
_MULTI_FILE_ATTACH_SOFT_CAP = 500


def _merge_unique_paths(*groups: list[str] | set[str] | tuple[str, ...]) -> list[str]:
    """Dedupe file paths (case-insensitive) preserving first-seen order."""
    out: list[str] = []
    seen: set[str] = set()
    for group in groups:
        for raw in group or ():
            p = (raw or "").strip()
            if not p or p == "__UPLOAD_DIALOG_BLOCK__":
                continue
            key = p.lower()
            if key in seen:
                continue
            if not os.path.isfile(p):
                continue
            seen.add(key)
            out.append(p)
            if len(out) >= _MULTI_FILE_ATTACH_SOFT_CAP:
                return out
    return out


def _recent_targets_newer_than(snap: dict[str, float], max_age_s: float = 180.0) -> list[str]:
    """File paths newly referenced in Windows Recent since snap (Open dialog picks).

    Multi-select: return the full same-gesture cluster, not only the newest file.
    """
    now = time.time()
    snap = snap or {}
    found: list[tuple[float, str]] = []
    seen: set[str] = set()
    for link, mtime in _snapshot_recent_mtimes().items():
        old = float(snap.get(link) or 0.0)
        if mtime <= old + 0.05 and link in snap:
            continue
        if now - mtime > max_age_s:
            continue
        target = _resolve_lnk(link)
        if not target or not os.path.isfile(target):
            continue
        key = target.lower()
        if key in seen:
            continue
        seen.add(key)
        found.append((float(mtime), target))
    found.sort(key=lambda x: x[0], reverse=True)
    if not found:
        return []
    # Open-dialog multi-select updates several .lnk entries within seconds.
    newest_m = found[0][0]
    cluster: list[str] = []
    for mtime, target in found:
        if newest_m - mtime > 45.0:
            break
        cluster.append(target)
        if len(cluster) >= _MULTI_FILE_ATTACH_SOFT_CAP:
            break
    return cluster


def _find_named_file(name: str, folder: str = "") -> str:
    """Resolve a bare file name against dialog folder + common user folders + Recent shortcuts."""
    name = (name or "").strip().strip('"')
    if not name:
        return ""
    # ChatGPT UI truncates chips: "Python_Code_Gui..." / "Invoice-TK7HBJM…"
    fuzzy = re.sub(r"[\.…]{2,}$", "", name).strip()
    if os.path.isabs(name) and os.path.isfile(name):
        return name
    candidates: list[str] = []
    if folder:
        candidates.append(os.path.join(folder, name))
        if fuzzy and fuzzy != name:
            candidates.append(os.path.join(folder, fuzzy))
    for key in ("downloads", "desktop", "documents", "pictures", "music", "videos"):
        root = _known_folder(key)
        if root:
            candidates.append(os.path.join(root, name))
            if fuzzy and fuzzy != name:
                candidates.append(os.path.join(root, fuzzy))
    for cand in candidates:
        if cand and os.path.isfile(cand):
            return cand
    # Windows Recent .lnk targets often point at the last picked file.
    try:
        recent = _recent_dir()
        if os.path.isdir(recent):
            needle = name.lower()
            fuzzy_l = fuzzy.lower()
            for entry in sorted(
                os.listdir(recent),
                key=lambda n: os.path.getmtime(os.path.join(recent, n)),
                reverse=True,
            )[:120]:
                if not entry.lower().endswith(".lnk"):
                    continue
                el = entry.lower()
                if needle not in el and fuzzy_l not in el and not el.startswith(fuzzy_l[:12]):
                    # Still resolve newest links and match basename prefix (truncated chips).
                    pass
                link = os.path.join(recent, entry)
                target = _resolve_lnk(link)
                if not target or not os.path.isfile(target):
                    continue
                base = os.path.basename(target).lower()
                if base == needle or base == fuzzy_l:
                    return target
                if fuzzy_l and len(fuzzy_l) >= 6 and base.startswith(fuzzy_l[: min(len(fuzzy_l), 24)]):
                    return target
    except Exception:
        pass
    return ""


def _dialog_owner_app(hwnd: int, pid: int) -> tuple[str, str] | None:
    """Map an Open dialog to a desktop AI app OR Target website (dialog PID / owner / FG)."""
    owner = windll.user32.GetWindow(hwnd, 4) or hwnd  # GW_OWNER
    app = desktop_app_for_process(_process_basename(int(pid)), int(owner))
    if app:
        return app
    # Parent / owner chain (Electron sometimes hosts dialog under a helper HWND).
    try:
        parent = windll.user32.GetParent(hwnd) or 0
        for cand in (owner, parent, windll.user32.GetAncestor(hwnd, 2) or 0):
            if not cand:
                continue
            cpid = wintypes.DWORD()
            windll.user32.GetWindowThreadProcessId(int(cand), byref(cpid))
            base = _process_basename(int(cpid.value))
            app = desktop_app_for_process(base, int(cand))
            if app:
                return app
            # Browser Open dialog on a Target Website tab (EXE path, no extension).
            if _is_browser_exe(base):
                tab = _browser_tab_host(int(cand)) or _browser_tab_host(int(owner))
                if tab and (
                    _desktop_target_active(tab)
                    or _browser_site_in_targets(tab)
                ):
                    return (tab, f"https://{tab}/")
    except Exception:
        pass
    # Any visible Open dialog while a Target desktop AI app is foreground.
    try:
        fg_base, fg_hwnd = _foreground()
        app = desktop_app_for_process(fg_base, fg_hwnd)
        if app and _desktop_target_active(app[0]):
            return app
        if _is_browser_exe(fg_base):
            tab = _browser_tab_host(fg_hwnd)
            if tab and (_desktop_target_active(tab) or _browser_site_in_targets(tab)):
                return (tab, f"https://{tab}/")
    except Exception:
        pass
    return None


def _uia_attachment_names(uia: _UIAutomation | None, host: str) -> list[str]:
    """Read attachment chip names from the desktop AI window (truncated PDF/XLS names)."""
    if uia is None:
        return []
    hwnd = int(_last_app_hwnd.get(host) or 0)
    if not hwnd:
        try:
            _, hwnd = _foreground()
        except Exception:
            hwnd = 0
    if not hwnd:
        return []
    root = None
    names: list[str] = []
    seen: set[str] = set()
    try:
        root = uia.from_hwnd(hwnd)
        if not root:
            return []

        def _walk(node, depth: int) -> None:
            # Soft cap only — predict every composer attachment chip the app shows.
            if node is None or depth > 14 or len(names) >= _MULTI_FILE_ATTACH_SOFT_CAP:
                return
            try:
                label = (uia.name_of(node) or "").strip()
            except Exception:
                label = ""
            if label and len(label) < 180:
                for m in _FILE_CHIP_RE.finditer(label):
                    hit = (m.group(1) or "").strip()
                    key = hit.lower()
                    if hit and key not in seen:
                        seen.add(key)
                        names.append(hit)
            child = None
            try:
                child = uia.first_child(node)
                while child is not None and len(names) < _MULTI_FILE_ATTACH_SOFT_CAP:
                    _walk(child, depth + 1)
                    nxt = uia.next_sibling(child)
                    _release(child)
                    child = nxt
            finally:
                if child is not None:
                    _release(child)

        _walk(root, 0)
    except Exception as exc:
        print(f"[Gateway Guard] UIA attachment scan failed: {exc}", flush=True)
    finally:
        if root is not None:
            _release(root)
    return names


def _paths_for_composer_chips(uia: _UIAutomation | None, host: str) -> list[str]:
    """Resolve live composer attachment chip names → real file paths (1–N multi-upload)."""
    chips: list[str] = []
    try:
        chips = list(_uia_attachment_names(uia, host) or [])
    except Exception:
        chips = []
    paths: list[str] = []
    seen: set[str] = set()
    for chip in chips:
        found = _find_named_file(chip)
        if not found or not os.path.isfile(found):
            continue
        key = found.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        paths.append(found)
    # Same-gesture Recent cluster completes multi-select when UIA truncates chips.
    # Prefer dialog-open snap when available so we don't pull unrelated older files.
    try:
        snap: dict[str, float] = {}
        for hwnd, (h, _u, _p) in list(_open_dialogs.items()):
            if h == host and hwnd in _dialog_recent_snap:
                snap = dict(_dialog_recent_snap.get(hwnd) or {})
                break
        recent = _recent_targets_newer_than(snap, max_age_s=120.0)
    except Exception:
        recent = []
    for p in recent:
        key = (p or "").strip().lower()
        if not key or key in seen or not os.path.isfile(p):
            continue
        base = os.path.basename(p)
        # Match truncated chips ("Python_Code_Gui...") via prefix helper.
        if chips and not any(_staged_name_matches_chip(base, c) for c in chips):
            continue
        seen.add(key)
        paths.append(p)
        if len(paths) >= _MULTI_FILE_ATTACH_SOFT_CAP:
            break
    return paths


def _ensure_composer_files_staged(
    host: str,
    url: str,
    uia: _UIAutomation | None,
    staged: list[dict] | None = None,
    only_chips: list[str] | None = None,
) -> list[dict]:
    """Before Send: every live composer file MUST be extract+rule checked (multi-file safe).

    Bug we fix: 4 files attached + 'hey' Send with empty staging → only text Allowed,
    files left the app with ZERO Guard Rules. Never again.
    only_chips: re-check just these chip names (others may be Project Sources ghosts).
    """
    staged = list(staged or [])
    if not _desktop_target_active(host):
        return staged

    chips: list[str] = []
    try:
        chips = list(_uia_attachment_names(uia, host) or [])
    except Exception:
        chips = []
    if only_chips is not None:
        _only = {c.strip().lower() for c in only_chips if c}
        chips = [c for c in chips if c.strip().lower() in _only]

    def _covered(fname: str) -> bool:
        return any(_staged_name_matches_chip(fname, str(f.get("name") or "")) or
                   _staged_name_matches_chip(str(f.get("name") or ""), fname)
                   for f in staged)

    missing_chips = [c for c in chips if c and not _covered(c)]
    need_paths: list[str] = []
    # Never scan Windows Recent when composer has zero chips — that re-attached
    # old Blocked Invoice into an empty Ask ChatGPT box on every Enter.
    if chips and (missing_chips or not staged):
        need_paths = _paths_for_composer_chips(uia, host)

    # Paths already staged → skip; new paths → predict now (same batch).
    staged_paths = {(str(f.get("path") or "").strip().lower()) for f in staged if str(f.get("path") or "").strip()}
    to_predict = [p for p in need_paths if p.strip().lower() not in staged_paths]
    if only_chips is not None:
        to_predict = [
            p for p in to_predict
            if any(_staged_name_matches_chip(os.path.basename(p), c) for c in chips)
        ]
    # DEBUG (multi-file attach): what Send saw in the composer vs what was staged.
    print(
        f"[Gateway Guard] SEND FILES DEBUG | {host} | chips={chips!r} | "
        f"staged={[str(f.get('name') or '') for f in staged]!r} | missing={missing_chips!r} | "
        f"resolved={[os.path.basename(p) for p in need_paths]!r} | "
        f"to_predict={[os.path.basename(p) for p in to_predict]!r}",
        flush=True,
    )
    if to_predict:
        print(
            f"[Gateway Guard] Send-time stage missing composer file(s) | {host} | "
            f"{', '.join(os.path.basename(p) for p in to_predict)}",
            flush=True,
        )
        for p in to_predict:
            _imported_files.pop(p, None)
        try:
            _predict_many(host, url, to_predict)
        except Exception as exc:
            print(f"[Gateway Guard] Send-time predict failed: {exc}", flush=True)
        staged = _peek_staged_app_files(host)

    # Still missing chip coverage after predict → fail-closed placeholder so Send cannot skip.
    staged_names = [str(f.get("name") or "") for f in staged]
    still_missing = [
        c for c in chips
        if c and not any(_staged_name_matches_chip(n, c) or _staged_name_matches_chip(c, n) for n in staged_names)
    ]
    # Fail-closed for every unscanned chip (multi-file: never leave extras unchecked).
    for chip in still_missing[:_MULTI_FILE_ATTACH_SOFT_CAP]:
        print(
            f"[Gateway Guard] Composer file unscanned — Verification Failed placeholder | {host} | {chip}",
            flush=True,
        )
        rec = {
            "name": chip,
            "path": "",
            "text": "",
            "extracted_text": "",
            "type": "application/octet-stream",
            "verdict": "blocked",
            "verdict_rule": "File Verification Failed",
            "verdict_message": (
                f"Security checking failed for '{chip}'. Not allowed — "
                "remove the file or re-attach a readable copy."
            ),
            "pre_action": "Verification Failed",
            "pre_rule": "File Verification Failed",
            "extract_ok": False,
            "extract_pct": 0,
            "scan_pending": False,
            "staged_at": time.monotonic(),
            "attach_batch": time.monotonic(),
        }
        _stage_app_file(host, rec, "")
        staged.append(rec)

    return staged


def _recover_staged_files_from_ui(host: str, url: str, uia: _UIAutomation | None) -> list[dict]:
    """Last-chance on Send: resolve composer chips (+ Recent) and predict every file."""
    try:
        return _ensure_composer_files_staged(host, url, uia, [])
    except Exception as exc:
        print(f"[Gateway Guard] Attach recover failed: {exc}", flush=True)
        return []


def _dialog_chosen_text(hwnd: int) -> str:
    """Filename box text from classic IDs or any child Edit (Win11 Common Item Dialog)."""
    for ctrl_id in (0x047C, 0x0480, 0x3E9):  # File name, alternate, combo edit
        try:
            edit = windll.user32.GetDlgItem(hwnd, ctrl_id)
        except Exception:
            edit = 0
        if not edit:
            continue
        buf = (wintypes.WCHAR * 4096)()
        windll.user32.GetWindowTextW(edit, buf, 4096)
        text = (buf.value or "").strip()
        if text:
            return text
    found: list[str] = []

    def _child(h, _lp):
        cls = (wintypes.WCHAR * 64)()
        windll.user32.GetClassNameW(h, cls, 64)
        name = (cls.value or "").strip()
        if name not in ("Edit", "ComboBox", "ComboBoxEx32"):
            return True
        buf = (wintypes.WCHAR * 4096)()
        windll.user32.GetWindowTextW(h, buf, 4096)
        text = (buf.value or "").strip()
        if not text or len(text) > 900:
            return True
        # Prefer values that look like a file name / path (skip search/filter boxes).
        base = os.path.basename(text.strip('"'))
        if os.path.isabs(text) or ("." in base and "\\" not in text[:2]):
            found.append(text)
        elif text.count('"') >= 2:
            found.append(text)
        return True

    try:
        cb = WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_child)
        windll.user32.EnumChildWindows(hwnd, cb, 0)
    except Exception:
        pass
    return found[-1] if found else ""


def _resolve_dialog_paths(hwnd: int, raw: str = "") -> list[str]:
    """Full paths for the file name box: 'a.pdf', '"a.pdf" "b.docx"', or an absolute path.

    Multi-select without quotes ('a.pdf b.docx c.xlsx') is also split via extension tokens.
    """
    text = (raw or "").strip() or _dialog_chosen_text(hwnd)
    if not text:
        return []
    if text.count('"') >= 2:
        names = re.findall(r'"([^"]+)"', text)
    else:
        names = [text.strip('"')]
        # Unquoted multi-select: extract every filename.ext token from the box.
        if len(names) == 1 and " " in names[0] and not os.path.isabs(names[0]):
            multi = [(m.group(1) or "").strip() for m in _FILE_CHIP_RE.finditer(names[0])]
            if len(multi) > 1:
                names = multi
    folder = _dialog_folder(hwnd)
    out: list[str] = []
    for name in names:
        found = _find_named_file(name, folder)
        if found:
            out.append(found)
    return _merge_unique_paths(out)


def _clipboard_files() -> list[str]:
    """Files copied in Explorer (CF_HDROP) — for Ctrl+V file paste into desktop AI apps."""
    paths: list[str] = []
    CF_HDROP = 15
    try:
        if not windll.user32.IsClipboardFormatAvailable(CF_HDROP):
            return []
        if not windll.user32.OpenClipboard(None):
            return []
        try:
            windll.user32.GetClipboardData.restype = c_void_p
            hdrop = windll.user32.GetClipboardData(CF_HDROP)
            if not hdrop:
                return []
            windll.shell32.DragQueryFileW.argtypes = [c_void_p, wintypes.UINT, c_void_p, wintypes.UINT]
            count = windll.shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
            for i in range(min(int(count), _MULTI_FILE_ATTACH_SOFT_CAP)):
                buf = (wintypes.WCHAR * 1024)()
                windll.shell32.DragQueryFileW(hdrop, i, buf, 1024)
                if buf.value and os.path.isfile(buf.value):
                    paths.append(buf.value)
        finally:
            windll.user32.CloseClipboard()
    except Exception:
        return paths
    return paths


def _predict_clipboard_files(host: str, url: str) -> None:
    """Ctrl+V of files in a desktop AI app → same import predict as the Open dialog."""
    time.sleep(0.05)
    try:
        _predict_many(host, url, _clipboard_files())
    except Exception as exc:
        print(f"[Gateway Guard] Clipboard file predict failed: {exc}", flush=True)


def _poll_file_imports() -> None:
    """Open (upload) + Save As (download) dialogs for desktop AI apps.

    ChatGPT Electron often closes the Open dialog before the filename box is readable.
    We snapshot Windows Recent on dialog open and, on close, predict any newly referenced
    files so App Prompt Logs get real FILE PREDICT / FILE SEND (not just the caption).
    """
    found: dict[int, tuple[str, str, str]] = {}
    save_hwnds: list[tuple[int, str, str]] = []

    def _each(hwnd, _lparam):
        class_name = (wintypes.WCHAR * 64)()
        windll.user32.GetClassNameW(hwnd, class_name, 64)
        if class_name.value != "#32770" or not windll.user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        windll.user32.GetWindowThreadProcessId(hwnd, byref(pid))
        app = _dialog_owner_app(int(hwnd), int(pid.value))
        if not app:
            return True
        title_buf = (wintypes.WCHAR * 256)()
        windll.user32.GetWindowTextW(hwnd, title_buf, 256)
        title = (title_buf.value or "").strip().lower()
        # Guard's own Block/Warn MessageBox is also #32770 — never treat it as a file dialog.
        if "yp-raksha" in title or "yp raksha" in title or title.startswith("blocked"):
            return True
        # Download / Save As — close immediately when download policy is on.
        if any(tok in title for tok in ("save", "export", "download")) and _download_policy_applies(app[0]):
            save_hwnds.append((int(hwnd), app[0], app[1]))
            return True
        # Resolve filename first (even when upload is blocked) so FILE PREDICT can run.
        picked = _resolve_dialog_paths(int(hwnd))
        path = "\n".join(picked)
        # DEBUG (multi-file attach): raw file-name box + folder, logged only on change.
        try:
            _raw_box = _dialog_chosen_text(int(hwnd))
            _dbg_key = f"{_raw_box}|{len(picked)}"
            if _dialog_box_debug.get(int(hwnd)) != _dbg_key:
                _dialog_box_debug[int(hwnd)] = _dbg_key
                print(
                    f"[Gateway Guard] DIALOG BOX DEBUG | {app[0]} | hwnd={hwnd} | title={title!r} | "
                    f"box_text={_raw_box[:300]!r} | folder={_dialog_folder(int(hwnd))!r} | "
                    f"resolved={[os.path.basename(p) for p in picked]!r}",
                    flush=True,
                )
        except Exception:
            pass
        is_openish = (
            (not title)
            or any(tok in title for tok in ("open", "upload", "attach", "choose", "select", "browse"))
            or "file" in title
        )
        if is_openish and int(hwnd) not in _dialog_recent_snap:
            _dialog_recent_snap[int(hwnd)] = _snapshot_recent_mtimes()
            _last_open_dialog_at[app[0]] = time.monotonic()
            print(f"[Gateway Guard] Open dialog tracked | {app[0]} | hwnd={hwnd}", flush=True)
        if is_openish and (_upload_policy_applies(app[0]) or _drag_drop_policy_applies(app[0])):
            if picked:
                found[int(hwnd)] = (app[0], app[1], path)
                _close_window(int(hwnd))
            else:
                save_hwnds.append((int(hwnd), app[0], app[1]))
                found[int(hwnd)] = (app[0], app[1], "__UPLOAD_DIALOG_BLOCK__")
            return True
        if picked:
            ext_blocked = any(_file_extension_blocked(app[0], one)[0] for one in picked)
            found[int(hwnd)] = (app[0], app[1], path)
            if ext_blocked:
                _close_window(int(hwnd))
        elif is_openish:
            # Dialog open but name not chosen yet — keep tracking hwnd with empty path.
            found[int(hwnd)] = (app[0], app[1], "")
        return True

    callback = WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_each)
    windll.user32.EnumWindows(callback, 0)
    for hwnd, host, url in save_hwnds:
        gov = _desktop_gov()
        if _download_policy_applies(host):
            msg = str(gov.get("download_block_message") or gov.get("governance_block_message") or "")
            _log_desktop_governance(
                host,
                url,
                "--download [DOWNLOAD RESTRICTED] Save Dialog Blocked",
                "Download Restricted",
                msg or "Downloading / saving from this AI app is restricted by corporate security policy.",
            )
        elif _upload_policy_applies(host) or _drag_drop_policy_applies(host):
            if _drag_drop_policy_applies(host) and not _upload_policy_applies(host):
                msg = str(gov.get("drag_drop_block_message") or gov.get("governance_block_message") or "")
                _log_desktop_governance(
                    host,
                    url,
                    "--drag drop [DRAG DROP RESTRICTED] File Dialog Blocked",
                    "Drag & Drop Restricted",
                    msg or "File attach / drag-drop is restricted on this AI app by corporate security policy.",
                )
            else:
                msg = str(gov.get("upload_warning") or gov.get("governance_block_message") or "")
                _log_desktop_governance(
                    host,
                    url,
                    "[FILE UPLOAD] — Blocked by File Transfer Policy",
                    "File Upload Restricted",
                    msg or "File uploads are restricted on this AI app by corporate security policy.",
                )
        _close_window(hwnd)
        _dialog_recent_snap.pop(int(hwnd), None)

    def _predict_paths(host: str, url: str, paths: list[str]) -> None:
        clean = [(p or "").strip() for p in paths if (p or "").strip() and p != "__UPLOAD_DIALOG_BLOCK__"]
        # Parallel extract + per-file rules; _predict_many drops prior hard-stops once.
        _predict_many(host, url, clean)

    # Dialog closed → union of filename-box paths + Recent same-gesture cluster
    # (ChatGPT Electron often closes before the box lists every multi-selected name).
    for hwnd, (host, url, path) in list(_open_dialogs.items()):
        if hwnd in found:
            continue
        box_paths = [p for p in (path or "").split("\n") if p.strip() and p != "__UPLOAD_DIALOG_BLOCK__"]
        early_set = set(_dialog_predicted.pop(hwnd, set()) or ())
        snap = _dialog_recent_snap.pop(hwnd, {})
        recent: list[str] = []
        if snap:
            try:
                recent = _recent_targets_newer_than(snap, max_age_s=180.0)
            except Exception:
                recent = []
        # Keep early-predicted files that still appear in Recent / final box.
        box_l = {p.strip().lower() for p in box_paths}
        recent_l = {p.lower() for p in recent}
        early_keep = [
            p for p in early_set
            if p.strip().lower() in recent_l or p.strip().lower() in box_l
        ]
        paths = _merge_unique_paths(box_paths, recent, early_keep)
        # Last resort: Electron closed with empty box + empty Recent → keep mid-dialog picks.
        if not paths and early_set:
            paths = _merge_unique_paths(list(early_set))
        final_l = {p.strip().lower() for p in paths}
        for early in early_set:
            if early.strip().lower() not in final_l and _unstage_app_file(host, early):
                print(
                    f"[Gateway Guard] Dialog selection changed - unstaged | {host} | "
                    f"{os.path.basename(early)}",
                    flush=True,
                )
        if paths and (recent or len(paths) > len(box_paths) or (not box_paths and early_set)):
            print(
                f"[Gateway Guard] Open dialog closed → multi-file recover | {host} | "
                f"n={len(paths)} | {', '.join(os.path.basename(p) for p in paths)}",
                flush=True,
            )
        # DEBUG (multi-file attach): every dialog close says what each source found.
        try:
            _dbg_chips: list[str] = []
            try:
                _dbg_chips = list(_uia_attachment_names(_UIAutomation(), host) or [])
            except Exception as _ce:
                _dbg_chips = [f"<uia error: {_ce}>"]
            print(
                f"[Gateway Guard] DIALOG CLOSE DEBUG | {host} | hwnd={hwnd} | "
                f"box={[os.path.basename(p) for p in box_paths]!r} | "
                f"recent_snap={len(snap)} recent={[os.path.basename(p) for p in recent]!r} | "
                f"early={[os.path.basename(p) for p in early_set]!r} | "
                f"chips={_dbg_chips!r} | final_n={len(paths)} "
                f"{[os.path.basename(p) for p in paths]!r}",
                flush=True,
            )
            if not paths:
                print(
                    f"[Gateway Guard] DIALOG CLOSE DEBUG | {host} | NO FILE PATHS — nothing predicted on close",
                    flush=True,
                )
        except Exception as _de:
            print(f"[Gateway Guard] DIALOG CLOSE DEBUG failed: {_de}", flush=True)
        _predict_paths(host, url, paths)
        # Multi-select: Recent / chips for the other files often land after close.
        try:
            _schedule_dialog_late_recover(host, url, dict(snap or {}), list(paths))
        except Exception as _le:
            print(f"[Gateway Guard] Dialog late recover schedule failed: {_le}", flush=True)
    # Dialog still open / just appeared with paths → predict ALL selected immediately.
    for hwnd, (host, url, path) in found.items():
        if path and path != "__UPLOAD_DIALOG_BLOCK__":
            one_paths = [p for p in path.split("\n") if p.strip()]
            # Merge live Recent delta so multi-select is complete even mid-dialog.
            snap = _dialog_recent_snap.get(hwnd) or {}
            extra: list[str] = []
            if snap:
                try:
                    extra = _recent_targets_newer_than(snap, max_age_s=90.0)
                except Exception:
                    extra = []
            one_paths = _merge_unique_paths(one_paths, extra)
            _dialog_predicted.setdefault(hwnd, set()).update(one_paths)
            _predict_paths(host, url, one_paths)
    # Drop snaps for dialogs that vanished without _open_dialogs entry.
    for hwnd in list(_dialog_predicted.keys()):
        if hwnd not in found and hwnd not in _open_dialogs:
            _dialog_predicted.pop(hwnd, None)
    for hwnd in list(_dialog_recent_snap.keys()):
        if hwnd not in found and hwnd not in _open_dialogs:
            _dialog_recent_snap.pop(hwnd, None)
    for hwnd in list(_dialog_box_debug.keys()):
        if hwnd not in found:
            _dialog_box_debug.pop(hwnd, None)
    _open_dialogs.clear()
    _open_dialogs.update({h: v for h, v in found.items() if v[2] != "__UPLOAD_DIALOG_BLOCK__"})

def _desktop_guard_fg_active() -> bool:
    """True when a monitored desktop AI app (or Mode B browser Target) is foreground.

    Used to run a fast poll only when needed; idle desktop stays light on CPU.
    """
    try:
        basename, hwnd = _foreground()
        if not basename:
            return False
        if desktop_app_for_process(basename, hwnd):
            return True
        if not _extension_live() and _is_browser_exe(basename):
            return bool(_browser_target_for(basename, hwnd))
    except Exception:
        return False
    return False


def _worker(stop_event: threading.Event) -> None:
    global _send_busy
    try:
        uia = _UIAutomation()
    except Exception as exc:
        print(f"[Gateway Guard] Desktop composer reader unavailable: {exc}")
        uia = None
    last = {
        "text": "",
        "since": 0.0,
        "predicted": "",
        "warned": "",
        "rects_at": 0.0,
        "firewall": 0.0,
        "files": 0.0,
        "fg_active": False,
        "fg_at": 0.0,
    }
    print("[Gateway Guard] Desktop AI guard watching ChatGPT/Claude/Gemini/Copilot/DeepSeek/Perplexity before Send.")
    while not stop_event.is_set():
        now = time.monotonic()
        # Cache foreground active ~0.4s so idle loops don't re-resolve EXE every tick.
        if now - float(last.get("fg_at") or 0) >= 0.4:
            last["fg_at"] = now
            try:
                last["fg_active"] = bool(_desktop_guard_fg_active())
            except Exception:
                last["fg_active"] = False
        active = bool(last.get("fg_active"))
        # Fast when AI app focused (predict ≤1s); idle → light CPU.
        poll_timeout = 0.08 if active else 0.75
        try:
            job = _jobs.get(timeout=poll_timeout)
        except queue.Empty:
            job = None

        # Enter/Send FIRST — never run file/clip/firewall work ahead of a queued Send.
        if job is not None:
            if _send_busy:
                try:
                    _jobs.put_nowait(job)
                except Exception:
                    pass
                time.sleep(0.02)
                continue
            _send_busy = True
            kind = job[0]
            if kind == "click":
                point = (int(job[1]), int(job[2]))
                host = str(job[3])
                snap_prompt = str(job[4]) if len(job) > 4 else ""
            else:
                point = None
                host = str(job[1])
                snap_prompt = str(job[2]) if len(job) > 2 else ""
            try:
                _decide_and_replay(uia, kind, point, host, snap_prompt)
            except Exception as exc:
                _send_busy = False
                print(f"[Gateway Guard] Desktop send handling failed (fail-closed): {exc}")
                # Fail-closed: do NOT replay Enter/click — sensitive prompt must not send.
                try:
                    _notify(
                        "YP-Raksha",
                        "Security check failed. Prompt was blocked before send.",
                        modal=True,
                    )
                except Exception:
                    pass
            continue

        now = time.monotonic()
        # Faster while an Open dialog may be up — Electron closes it in <1s.
        if _open_dialogs or _dialog_recent_snap:
            file_gap = 0.25
        else:
            file_gap = 0.45 if active else 1.0
        if now - float(last.get("files") or 0) > file_gap:
            last["files"] = now
            try:
                _poll_file_imports()
            except Exception as exc:
                print(f"[Gateway Guard] File import watch: {exc}", flush=True)
        # ChatGPT/Claude UI "Copy" buttons put text on the clipboard without Ctrl+C.
        clip_gap = 0.3 if active else 1.2
        if now - float(last.get("clip_scrub") or 0) > clip_gap:
            last["clip_scrub"] = now
            try:
                _scrub_ui_clipboard_copies()
            except Exception as exc:
                print(f"[Gateway Guard] Clipboard scrub: {exc}", flush=True)
        # Snipping Tool can still launch even when PrtScn/Win+Shift+S is hooked.
        snip_gap = 0.5 if active else 1.5
        if now - float(last.get("snip_watch") or 0) > snip_gap:
            last["snip_watch"] = now
            try:
                _watch_snip_tools_while_restricted()
            except Exception as exc:
                print(f"[Gateway Guard] Snip watch: {exc}", flush=True)
        if now - float(last.get("firewall") or 0) > 60:
            last["firewall"] = now
            try:
                enforce_desktop_proxy_path()
            except Exception as exc:
                print(f"[Gateway Guard] Desktop proxy path: {exc}")
        tab_gap = 0.6 if active else 2.0
        if now - float(last.get("browser_tab") or 0) > tab_gap:
            last["browser_tab"] = now
            try:
                if not _extension_live():
                    _refresh_browser_tab(uia)
            except Exception as exc:
                print(f"[Gateway Guard] Browser tab read: {exc}", flush=True)
        # Idle desktop: skip UIA composer scan (biggest CPU saver).
        if not active:
            continue
        try:
            _predict_typing(uia, last)
        except Exception as exc:
            print(f"[Gateway Guard] Desktop predict loop: {exc}")


def _mac_frontmost_app() -> str:
    """Return the macOS frontmost application name, or ''."""
    name, _bid = _mac_frontmost_info()
    return name


def _mac_frontmost_info() -> tuple[str, str]:
    """Return (localized_name, bundle_id) for the frontmost macOS app."""
    name, bid, _pid = _mac_frontmost_app_state()
    return name, bid


def _mac_focused_app_via_ax() -> tuple[str, str, int]:
    """Live keyboard-focus owner via Accessibility (system-wide AXFocusedApplication).

    NSWorkspace.frontmostApplication() is only refreshed by AppKit notifications on
    the MAIN run loop. Guard never pumps it, so the value froze at whatever app was in
    front when Guard started — every ChatGPT Enter got logged as claude.ai (Claude was
    frontmost at launch). AX is queried live and is exactly "who gets this keystroke".
    """
    from ApplicationServices import (  # type: ignore
        AXUIElementCopyAttributeValue,
        AXUIElementCreateSystemWide,
        AXUIElementGetPid,
    )
    from AppKit import NSRunningApplication  # type: ignore

    err, app_el = AXUIElementCopyAttributeValue(
        AXUIElementCreateSystemWide(), "AXFocusedApplication", None
    )
    if err or app_el is None:
        return "", "", 0
    err, pid = AXUIElementGetPid(app_el, None)
    if err or not pid:
        return "", "", 0
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
    if app is None:
        return "", "", int(pid)
    return (
        str(app.localizedName() or "").strip(),
        str(app.bundleIdentifier() or "").strip(),
        int(pid),
    )


def _mac_front_window_owner() -> tuple[str, str, int]:
    """Live owner of the top on-screen normal window (no permission needed for owner PID)."""
    from Quartz import (  # type: ignore
        CGWindowListCopyWindowInfo,
        kCGNullWindowID,
        kCGWindowListExcludeDesktopElements,
        kCGWindowListOptionOnScreenOnly,
    )
    from AppKit import NSRunningApplication  # type: ignore

    wins = CGWindowListCopyWindowInfo(
        kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID
    ) or []
    for w in wins:  # front-to-back order
        if int(w.get("kCGWindowLayer", 1) or 0) != 0:
            continue  # menu bar, Dock, overlays
        pid = int(w.get("kCGWindowOwnerPID", 0) or 0)
        if not pid:
            continue
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None or int(app.activationPolicy()) != 0:  # regular apps only
            continue
        return (
            str(app.localizedName() or "").strip(),
            str(app.bundleIdentifier() or "").strip(),
            pid,
        )
    return "", "", 0


def _mac_frontmost_app_state() -> tuple[str, str, int]:
    """Return (localized_name, bundle_id, pid) for the frontmost macOS app.

    Live sources first (AX keyboard focus, then top window owner). NSWorkspace's
    frontmostApplication is stale in Guard (no AppKit main run loop) — last resort.
    """
    for live in (_mac_focused_app_via_ax, _mac_front_window_owner):
        try:
            name, bid, pid = live()
            if name or bid:
                return name, bid, pid
        except Exception:
            pass
    try:
        from AppKit import NSWorkspace  # type: ignore

        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is not None:
            name = str(app.localizedName() or "").strip()
            bid = str(app.bundleIdentifier() or "").strip()
            try:
                pid = int(app.processIdentifier() or 0)
            except Exception:
                pid = 0
            if name or bid:
                return name, bid, pid
    except Exception:
        pass
    try:
        r = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to get name of first application process whose frontmost is true',
            ],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        return (r.stdout or "").strip(), "", 0
    except Exception:
        return "", "", 0


_mac_a11y_armed_at: dict[int, float] = {}
_MAC_A11Y_ARM_TTL = 20.0
_mac_tree_at = 0.0
_mac_tree_cache = ""
_mac_tree_cache_host = ""
_MAC_TREE_TTL = 1.2
_mac_send_rects_at = 0.0
_MAC_SEND_RECTS_TTL = 1.2


_mac_a11y_enhanced_pids: set[int] = set()
# Worker's latest AX attachment-chip scan (refreshed every ~0.12 s while an AI app is
# focused). Send reuses it instead of a fresh tree walk on the Enter critical path.
_mac_files_cache: dict = {"at": 0.0, "host": "", "labels": []}
_mac_send_t: dict = {}


def _mac_arm_electron_a11y(pid: int) -> None:
    """Wake Electron/Chromium AX tree (AXManualAccessibility) for ChatGPT/Claude/Gemini/…. Never raises."""
    if not pid:
        return
    try:
        now = time.monotonic()
        last = _mac_a11y_armed_at.get(int(pid))
        if last is not None and now - last < _MAC_A11Y_ARM_TTL:
            return
        from ApplicationServices import (  # type: ignore
            AXUIElementCreateApplication,
            AXUIElementSetAttributeValue,
        )

        app_el = AXUIElementCreateApplication(int(pid))
        err = AXUIElementSetAttributeValue(app_el, "AXManualAccessibility", True)
        if err != 0:
            # Some Electron builds (ChatGPT/Codex desktop) reject AXManualAccessibility
            # (-25205 unsupported) → AX tree stays off and the composer reads empty.
            # Chromium also wakes its tree on AXEnhancedUserInterface.
            try:
                AXUIElementSetAttributeValue(app_el, "AXEnhancedUserInterface", True)
                _mac_a11y_enhanced_pids.add(int(pid))
            except Exception:
                pass
        _mac_a11y_armed_at[int(pid)] = now
        if len(_mac_a11y_armed_at) > 64:
            _mac_disarm_electron_a11y_except(int(pid))
            _mac_a11y_armed_at[int(pid)] = now
    except Exception:
        pass


def _mac_disarm_electron_a11y_except(keep_pid: int = 0) -> None:
    """Turn AXManualAccessibility back OFF for every armed pid except keep_pid.

    While armed, Chromium/Electron mirrors every DOM change into the AX tree —
    ChatGPT/Claude/Gemini stay noticeably slower (streaming replies, scrolling)
    even in the background. We only need it while the app is frontmost, so the
    focus poll disarms apps that lost focus. Never raises.
    """
    stale = [p for p in list(_mac_a11y_armed_at) if p != int(keep_pid or 0)]
    if not stale:
        return
    try:
        from ApplicationServices import (  # type: ignore
            AXUIElementCreateApplication,
            AXUIElementSetAttributeValue,
        )
    except Exception:
        for p in stale:
            _mac_a11y_armed_at.pop(p, None)
        return
    for p in stale:
        try:
            AXUIElementSetAttributeValue(
                AXUIElementCreateApplication(int(p)), "AXManualAccessibility", False
            )
        except Exception:
            pass
        if int(p) in _mac_a11y_enhanced_pids:
            try:
                AXUIElementSetAttributeValue(
                    AXUIElementCreateApplication(int(p)), "AXEnhancedUserInterface", False
                )
            except Exception:
                pass
            _mac_a11y_enhanced_pids.discard(int(p))
        _mac_a11y_armed_at.pop(p, None)


def _mac_composer_title_tokens(host: str) -> tuple[str, ...]:
    """AX title tokens that boost composer score for a Target host."""
    h = (host or "").lower()
    base = ("message", "prompt", "composer", "chat", "reply", "ask", "type")
    if "claude" in h:
        return base + ("claude",)
    if "chatgpt" in h or "openai" in h:
        return base + ("chatgpt", "openai", "gpt")
    if "gemini" in h or "google" in h:
        return base + ("gemini", "google", "bard")
    if "copilot" in h or "microsoft" in h:
        return base + ("copilot", "microsoft")
    if "deepseek" in h:
        return base + ("deepseek",)
    if "perplexity" in h:
        return base + ("perplexity", "ask")
    return base


def _mac_clipboard_text() -> str:
    try:
        r = subprocess.run(
            ["pbpaste"],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        return r.stdout or ""
    except Exception:
        return ""


def _mac_ax_element_text(el) -> str:
    """Value then SelectedText from one AX node. Never raises."""
    if el is None:
        return ""
    try:
        from ApplicationServices import AXUIElementCopyAttributeValue, kAXValueAttribute  # type: ignore

        err, value = AXUIElementCopyAttributeValue(el, kAXValueAttribute, None)
        if err == 0 and value is not None:
            text = str(value).strip()
            if text:
                return text
        err2, selected = AXUIElementCopyAttributeValue(el, "AXSelectedText", None)
        if err2 == 0 and selected is not None:
            text = str(selected).strip()
            if text:
                return text
    except Exception:
        pass
    return ""


_ADDRESS_BAR_HINTS = (
    "address and search", "address bar", "smart search", "search or enter address",
    "enter address", "location bar", "omnibox", "urlbar",
    "browser_address", "kbrowserurlfield", "url field",
)


def _mac_focused_is_address_bar(pid: int = 0) -> bool:
    """True when the focused AX element is a browser address/search bar (not a chat composer)."""
    try:
        from ApplicationServices import (  # type: ignore
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            AXUIElementCreateSystemWide,
            kAXFocusedUIElementAttribute,
            kAXTitleAttribute,
        )

        focused = None
        if pid:
            err, focused = AXUIElementCopyAttributeValue(
                AXUIElementCreateApplication(int(pid)), kAXFocusedUIElementAttribute, None
            )
            if err != 0:
                focused = None
        if focused is None:
            err, focused = AXUIElementCopyAttributeValue(
                AXUIElementCreateSystemWide(), kAXFocusedUIElementAttribute, None
            )
            if err != 0 or focused is None:
                return False
        parts: list[str] = []
        for attr in ("AXDescription", "AXIdentifier", kAXTitleAttribute, "AXPlaceholderValue", "AXHelp"):
            try:
                e, v = AXUIElementCopyAttributeValue(focused, attr, None)
                if e == 0 and v:
                    parts.append(str(v))
            except Exception:
                pass
        hay = " ".join(parts).lower()
        return bool(hay) and any(h in hay for h in _ADDRESS_BAR_HINTS)
    except Exception:
        return False


def _mac_ax_focused_text(pid: int = 0) -> str:
    """Read focused AX value via ApplicationServices (preferred) or System Events.

    ChatGPT Mac (Electron): the web composer is not reliably exposed as the
    AXFocusedUIElement value.  When the focused element is empty we do a
    broader search through the window's text areas / editable groups so the
    key buffer has a cross-check path.
    Claude Desktop: AXManualAccessibility wake + app-scoped focused element.
    """
    try:
        if pid:
            _mac_arm_electron_a11y(pid)
        from ApplicationServices import (  # type: ignore
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            AXUIElementCreateSystemWide,
            kAXFocusedUIElementAttribute,
            kAXRoleAttribute,
            kAXValueAttribute,
        )

        focused = None
        if pid:
            err, focused = AXUIElementCopyAttributeValue(
                AXUIElementCreateApplication(int(pid)), kAXFocusedUIElementAttribute, None
            )
            if err != 0:
                focused = None
        if focused is None:
            err, focused = AXUIElementCopyAttributeValue(
                AXUIElementCreateSystemWide(), kAXFocusedUIElementAttribute, None
            )
            if err != 0:
                focused = None
        if focused is not None:
            text = _mac_ax_element_text(focused)
            if text and _usable_prompt(text) and not _is_placeholder_prompt(text):
                return text
            try:
                err_c, kids = AXUIElementCopyAttributeValue(focused, "AXChildren", None)
                if err_c == 0 and kids:
                    for kid in list(kids)[:12]:
                        try:
                            _er, role = AXUIElementCopyAttributeValue(kid, kAXRoleAttribute, None)
                            role_s = str(role or "")
                        except Exception:
                            role_s = ""
                        if role_s in ("AXTextArea", "AXTextField", "AXComboBox", "AXGroup"):
                            child = _mac_ax_element_text(kid)
                            if child and _usable_prompt(child) and not _is_placeholder_prompt(child):
                                return child
            except Exception:
                pass
            # Keep prior ChatGPT path: raw focused AXValue even if placeholder filter skipped.
            try:
                err2, value = AXUIElementCopyAttributeValue(focused, kAXValueAttribute, None)
                if err2 == 0 and value is not None:
                    v = str(value).strip()
                    if v and _usable_prompt(v) and not _is_placeholder_prompt(v):
                        return v
            except Exception:
                pass
    except Exception:
        pass

    # --- Wider AppleScript scan: focused → parent → grandparent text areas ---
    script = """
    tell application "System Events"
      set frontApp to first application process whose frontmost is true
      try
        try
          set value of attribute "AXManualAccessibility" of frontApp to true
        end try
        set focusedEl to value of attribute "AXFocusedUIElement" of frontApp
        try
          set v to value of focusedEl
          if v is not missing value and v is not "" then return v
        end try
        try
          set v to value of text area 1 of focusedEl
          if v is not missing value and v is not "" then return v
        end try
        try
          set par to value of attribute "AXParent" of focusedEl
          try
            set v to value of text area 1 of par
            if v is not missing value and v is not "" then return v
          end try
          try
            set gpar to value of attribute "AXParent" of par
            try
              set v to value of text area 1 of gpar
              if v is not missing value and v is not "" then return v
            end try
          end try
        end try
      end try
      try
        set wins to windows of frontApp
        if length of wins > 0 then
          set win to item 1 of wins
          try
            set v to value of text area 1 of win
            if v is not missing value and v is not "" then return v
          end try
        end if
      end try
      return ""
    end tell
    """
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _mac_tree_composer(pid: int, host: str = "") -> str:
    """Throttled window composer scan after AX wake (ChatGPT/Claude/Gemini/…). Never raises."""
    global _mac_tree_at, _mac_tree_cache, _mac_tree_cache_host
    if not pid:
        return ""
    now = time.monotonic()
    host_key = (host or "").strip().lower()
    if (
        now - float(_mac_tree_at or 0) < _MAC_TREE_TTL
        and _mac_tree_cache_host == host_key
    ):
        return _mac_tree_cache or ""
    _mac_tree_at = now
    _mac_tree_cache_host = host_key
    try:
        _mac_arm_electron_a11y(pid)
        from ApplicationServices import (  # type: ignore
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            kAXRoleAttribute,
            kAXTitleAttribute,
            kAXWindowsAttribute,
        )

        err, windows = AXUIElementCopyAttributeValue(
            AXUIElementCreateApplication(int(pid)), kAXWindowsAttribute, None
        )
        if err != 0 or not windows:
            _mac_tree_cache = ""
            return ""
        tokens = _mac_composer_title_tokens(host)
        best = ""
        best_score = -1
        stack: list[tuple[object, int]] = [(w, 0) for w in list(windows)[:3]]
        seen = 0
        while stack and seen < 400:
            node, depth = stack.pop()
            seen += 1
            try:
                _er, role = AXUIElementCopyAttributeValue(node, kAXRoleAttribute, None)
                role_s = str(role or "")
            except Exception:
                role_s = ""
            if role_s in ("AXTextArea", "AXTextField", "AXComboBox"):
                text = _mac_ax_element_text(node)
                if (
                    text
                    and _usable_prompt(text)
                    and not _is_placeholder_prompt(text)
                    and not _looks_like_transcript(text)
                ):
                    # Prefer compact composer boxes over long chat history (avoids 2-prompt merge).
                    score = 500 - min(len(text), 400)
                    try:
                        _et, title = AXUIElementCopyAttributeValue(node, kAXTitleAttribute, None)
                        low = str(title or "").lower()
                    except Exception:
                        low = ""
                    if any(tok in low for tok in tokens):
                        score += 400
                    if text.count("\n") > 8 or len(text) > 2000:
                        score -= 800
                    if score > best_score:
                        best, best_score = text, score
            if depth < 12:
                try:
                    _ec, kids = AXUIElementCopyAttributeValue(node, "AXChildren", None)
                    if _ec == 0 and kids:
                        for kid in list(kids)[:28]:
                            stack.append((kid, depth + 1))
                except Exception:
                    pass
        _mac_tree_cache = best or ""
        return _mac_tree_cache
    except Exception:
        _mac_tree_cache = ""
        return ""


def _mac_claude_tree_composer(pid: int) -> str:
    """Back-compat wrapper — prefer `_mac_tree_composer(pid, host)`."""
    return _mac_tree_composer(pid, "claude.ai")


def _mac_refresh_send_rects(pid: int = 0) -> list[tuple[int, int, int, int]]:
    """Cache Send button screen rects via AX (Windows find_send_rects parity). Never raises."""
    global _send_rects, _mac_send_rects_at
    now = time.monotonic()
    if now - float(_mac_send_rects_at or 0) < _MAC_SEND_RECTS_TTL and _send_rects:
        return list(_send_rects)
    _mac_send_rects_at = now
    rects: list[tuple[int, int, int, int]] = []
    if not pid:
        try:
            _n, _b, pid = _mac_frontmost_app_state()
        except Exception:
            pid = 0
    if not pid:
        with _state_lock:
            _send_rects = []
        return []
    try:
        _mac_arm_electron_a11y(pid)
        from ApplicationServices import (  # type: ignore
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            kAXRoleAttribute,
            kAXSizeAttribute,
            kAXTitleAttribute,
            kAXWindowsAttribute,
            kAXPositionAttribute,
        )

        err, windows = AXUIElementCopyAttributeValue(
            AXUIElementCreateApplication(int(pid)), kAXWindowsAttribute, None
        )
        if err != 0 or not windows:
            with _state_lock:
                _send_rects = []
            return []
        stack: list[tuple[object, int]] = [(w, 0) for w in list(windows)[:2]]
        seen = 0
        while stack and seen < 280 and len(rects) < 8:
            node, depth = stack.pop()
            seen += 1
            try:
                _er, role = AXUIElementCopyAttributeValue(node, kAXRoleAttribute, None)
                role_s = str(role or "")
            except Exception:
                role_s = ""
            name = ""
            desc = ""
            try:
                _et, title = AXUIElementCopyAttributeValue(node, kAXTitleAttribute, None)
                name = str(title or "")
            except Exception:
                pass
            try:
                _ed, d = AXUIElementCopyAttributeValue(node, "AXDescription", None)
                if _ed == 0 and d is not None:
                    desc = str(d)
            except Exception:
                pass
            looks_send = is_send_button_name(name) or is_send_button_name(desc)
            if not looks_send and role_s in ("AXButton", "AXLink", "AXGroup", "AXImage"):
                hay = f"{name} {desc}".lower()
                looks_send = any(tok in hay for tok in ("send", "submit", "ask", "arrow up"))
            if looks_send and role_s in ("AXButton", "AXLink", "AXGroup", "AXImage", "AXUnknown"):
                try:
                    _ep, pos = AXUIElementCopyAttributeValue(node, kAXPositionAttribute, None)
                    _es, size = AXUIElementCopyAttributeValue(node, kAXSizeAttribute, None)
                    if _ep == 0 and _es == 0 and pos is not None and size is not None:
                        # AXValue CGPoint / CGSize via pyobjc — store LTRB (Windows parity).
                        x = int(getattr(pos, "x", pos[0] if hasattr(pos, "__getitem__") else 0))
                        y = int(getattr(pos, "y", pos[1] if hasattr(pos, "__getitem__") else 0))
                        w = int(getattr(size, "width", size[0] if hasattr(size, "__getitem__") else 0))
                        h = int(getattr(size, "height", size[1] if hasattr(size, "__getitem__") else 0))
                        if w > 4 and h > 4:
                            rects.append((x, y, x + w, y + h))
                except Exception:
                    pass
            if depth < 10:
                try:
                    _ec, kids = AXUIElementCopyAttributeValue(node, "AXChildren", None)
                    if _ec == 0 and kids:
                        for kid in list(kids)[:24]:
                            stack.append((kid, depth + 1))
                except Exception:
                    pass
    except Exception:
        rects = []
    with _state_lock:
        _send_rects = list(rects)
    return list(rects)


def _mac_focused_text(pid: int = 0) -> str:
    """Best-effort focused text field value (requires Accessibility permission)."""
    try:
        return _mac_ax_focused_text(pid=pid) or ""
    except Exception:
        return ""


def _mac_composer_text(host: str) -> str:
    """Prefer typed key buffer; reconcile AX to fill missed letters (never join 2 prompts).

    IMPORTANT: `_usable_prompt` returns bool — never assign it as the prompt string.
    Never raises. Same contract as Windows `_prompt_text` for redact/send accuracy.
    """
    try:
        typed = (typed_prompt(host) or "").strip()
        if _is_placeholder_prompt(typed):
            typed = ""
        pid = 0
        try:
            _n, _b, pid = _mac_frontmost_app_state()
        except Exception:
            pid = 0
        if pid:
            try:
                _mac_arm_electron_a11y(pid)
            except Exception:
                pass
        # Browser address/search bar focused: Enter there navigates, it is not a chat send.
        if _mac_focused_is_address_bar(pid):
            return ""
        ax = (_mac_focused_text(pid=pid) or "").strip()
        if not ax or not _usable_prompt(ax) or _is_placeholder_prompt(ax) or _looks_like_transcript(ax):
            ax = (_mac_tree_composer(pid, host) or "").strip()
        if ax and (_looks_like_transcript(ax) or _is_placeholder_prompt(ax) or not _usable_prompt(ax)):
            ax = ""
        merged = _reconcile_composer_texts(typed, ax, host=host)
        try:
            repaired = _repair_truncated_with_key_ring(merged, host=host)
            if repaired and len(repaired) > len(merged or ""):
                merged = repaired
        except Exception:
            pass
        if merged and _mac_recently_sent(host, merged):
            return ""  # composer not cleared by the app yet — not a new prompt
        if merged and _usable_prompt(merged):
            try:
                with _typed_lock:
                    cur = (_typed.get(host) or "").strip()
                    # Seed / extend buffer from AX when it clearly has the fuller prompt
                    # (fills missed first keys + spaces). Never shrink a longer typed buffer.
                    if merged != cur and (
                        not cur
                        or merged.startswith(cur)
                        or (
                            _letters_only(merged) == _letters_only(cur)
                            and (
                                len(merged) >= len(cur)
                                or merged.count(" ") > cur.count(" ")
                            )
                        )
                        or (
                            _letters_only(cur)
                            and _letters_only(merged).endswith(_letters_only(cur))
                            and len(merged) > len(cur)
                        )
                    ):
                        if not _looks_like_transcript(merged):
                            _store_typed(host, merged, False)
            except Exception:
                pass
            return merged
        return ""
    except Exception:
        return ""


def _mac_note_key(host: str, keycode: int, flags: int, chars: str) -> None:
    """Mirror Windows note_composer_key for macOS CGEventTap unicode input. Never raises."""
    try:
        try:
            import Quartz  # type: ignore

            cmd = bool(flags & Quartz.kCGEventFlagMaskCommand)
            alt = bool(flags & Quartz.kCGEventFlagMaskAlternate)
            shift = bool(flags & Quartz.kCGEventFlagMaskShift)
        except Exception:
            cmd = alt = shift = False

        # keycode 49 = Space. CGEventKeyboardGetUnicodeString often returns "" for Space
        # (same class of bug as Windows LL-hook ToUnicode) → prompts logged without spaces.
        payload = chars or ""
        if not cmd and not alt and keycode == 49 and not payload:
            payload = " "

        if (cmd and keycode == 9) or keycode == 51 or keycode == 49 or (
            not cmd and not alt and payload and keycode not in (36, 76)
            and all(ch.isprintable() for ch in payload)
        ):
            _mac_last_text_input_at[host] = time.monotonic()
        # keycode 51 = delete/backspace, 36/76 = return/enter
        with _typed_lock:
            current = _typed.get(host, "")
            selected = _typed_selected.get(host, False)
            if cmd and keycode == 0:  # Cmd+A
                _store_typed(host, *apply_edit(current, selected, "select_all"))
                return
            if cmd and keycode == 9:  # Cmd+V paste
                pasted = _mac_clipboard_text()
                if _clipboard_policy_applies(host):
                    return
                _store_typed(host, *apply_edit(current, selected, "insert", pasted))
                return
            if cmd and keycode == 7 and selected:  # Cmd+X
                _store_typed(host, *apply_edit(current, selected, "clear"))
                return
            if cmd or alt:
                return
            if keycode == 51:  # backspace
                _store_typed(host, *apply_edit(current, selected, "backspace"))
                return
            if keycode in (36, 76) and shift:
                _store_typed(host, *apply_edit(current, selected, "insert", "\n"))
                return
            if keycode in (36, 76):
                return
            if not payload or any(not (ch.isprintable() or ch in "\n\t") for ch in payload):
                return
            _store_typed(host, *apply_edit(current, selected, "insert", payload))
    except Exception:
        pass


def _mac_focused_files() -> list[str]:
    """Best-effort file paths/names visible near the focused composer (AX description).

    ChatGPT Mac (Electron): file chips are siblings of the composer inside the
    window, not children of the focused text field. We do a wider AX scan:
    focused element siblings + parent's children + window-level group children.
    """
    # Wide AX scan via AppleScript — covers ChatGPT chip row (sibling of composer).
    # NOTE: nested `on … end` handlers inside `tell` do not compile — keep inline only.
    script = r'''
    tell application "System Events"
      set frontApp to first application process whose frontmost is true
      set outList to {}

      try
        set focusedEl to value of attribute "AXFocusedUIElement" of frontApp

        -- 1. Focused element itself
        try
          set desc to description of focusedEl
          if desc is not missing value and desc is not "" then set end of outList to desc
        end try

        -- 2. Direct children of focused element
        try
          set kids to UI elements of focusedEl
          repeat with k in kids
            try
              set kn to name of k
              if kn is not missing value and kn is not "" then set end of outList to kn
            end try
            try
              set kt to title of k
              if kt is not missing value and kt is not "" then set end of outList to kt
            end try
            try
              set kd to description of k
              if kd is not missing value and kd is not "" then set end of outList to kd
            end try
            try
              set kv to value of k
              if kv is not missing value and kv is not "" then set end of outList to kv
            end try
          end repeat
        end try

        -- 3. Parent container's children (siblings = ChatGPT / Claude chip row)
        try
          set par to value of attribute "AXParent" of focusedEl
          set siblings to UI elements of par
          repeat with s in siblings
            try
              set sn to name of s
              if sn is not missing value and sn is not "" then set end of outList to sn
            end try
            try
              set st to title of s
              if st is not missing value and st is not "" then set end of outList to st
            end try
            try
              set sd to description of s
              if sd is not missing value and sd is not "" then set end of outList to sd
            end try
            try
              set sv to value of s
              if sv is not missing value and sv is not "" then set end of outList to sv
            end try
            -- grandchildren (chip labels live one level deeper in ChatGPT / Claude)
            try
              set gkids to UI elements of s
              repeat with g in gkids
                try
                  set gn to name of g
                  if gn is not missing value and gn is not "" then set end of outList to gn
                end try
                try
                  set gt to title of g
                  if gt is not missing value and gt is not "" then set end of outList to gt
                end try
                try
                  set gd to description of g
                  if gd is not missing value and gd is not "" then set end of outList to gd
                end try
                try
                  set gv to value of g
                  if gv is not missing value and gv is not "" then set end of outList to gv
                end try
              end repeat
            end try
          end repeat
        end try

        -- 4. Grandparent scan (ChatGPT / Claude nests composer even deeper)
        try
          set par to value of attribute "AXParent" of focusedEl
          set gpar to value of attribute "AXParent" of par
          set cousins to UI elements of gpar
          repeat with c in cousins
            try
              set cn to name of c
              if cn is not missing value and cn is not "" then set end of outList to cn
            end try
            try
              set ct to title of c
              if ct is not missing value and ct is not "" then set end of outList to ct
            end try
            try
              set cd to description of c
              if cd is not missing value and cd is not "" then set end of outList to cd
            end try
            try
              set ckids to UI elements of c
              repeat with ck in ckids
                try
                  set ckn to name of ck
                  if ckn is not missing value and ckn is not "" then set end of outList to ckn
                end try
                try
                  set ckt to title of ck
                  if ckt is not missing value and ckt is not "" then set end of outList to ckt
                end try
                try
                  set ckd to description of ck
                  if ckd is not missing value and ckd is not "" then set end of outList to ckd
                end try
                try
                  set ckv to value of ck
                  if ckv is not missing value and ckv is not "" then set end of outList to ckv
                end try
              end repeat
            end try
          end repeat
        end try

        -- 5. Window level scan fallback if focused element has no chips yet
        if length of outList is 0 then
          try
            set wins to windows of frontApp
            if length of wins > 0 then
              set win to item 1 of wins
              repeat with wEl in (UI elements of win)
                try
                  set wn to name of wEl
                  if wn is not missing value and wn is not "" then set end of outList to wn
                end try
                try
                  set wt to title of wEl
                  if wt is not missing value and wt is not "" then set end of outList to wt
                end try
                try
                  set wd to description of wEl
                  if wd is not missing value and wd is not "" then set end of outList to wd
                end try
              end repeat
            end if
          end try
        end if

      end try
      set AppleScript's text item delimiters to linefeed
      return outList as text
    end tell
    '''
    _FILE_EXTS = (
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".txt", ".csv", ".png", ".jpg", ".jpeg", ".gif", ".webp",
        ".zip", ".tar", ".gz", ".json", ".xml", ".py", ".js", ".ts",
        ".c", ".cpp", ".h", ".java", ".rb", ".go", ".rs", ".swift",
        ".mp4", ".mov", ".mp3", ".wav", ".m4a",
    )
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=3.5,
            check=False,
        )
        lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
        seen: set[str] = set()
        out: list[str] = []
        for ln in lines:
            low = ln.lower()
            if (
                any(low.endswith(ext) for ext in _FILE_EXTS)
                or "/" in ln
            ):
                resolved = _mac_resolve_file_path(ln)
                candidate = resolved if (resolved and os.path.isfile(resolved)) else ln
                if candidate not in seen:
                    seen.add(candidate)
                    out.append(candidate)
        return out[:20]
    except Exception:
        return []


# AX roles that positively mean "keyboard focus is NOT in a text input". Cmd+A there
# selects the whole page (and Cmd+V/Delete act on the page), which the user sees as the
# page being "copied/selected" for no reason. Unknown focus keeps the legacy behaviour so
# Electron composers that do not expose AXFocusedUIElement reliably still work.
_NON_TEXT_AX_ROLES = frozenset({
    "AXWebArea", "AXButton", "AXLink", "AXStaticText", "AXImage", "AXScrollArea",
    "AXToolbar", "AXMenuItem", "AXMenuBarItem", "AXRadioButton", "AXCheckBox",
    "AXPopUpButton", "AXTabGroup", "AXList", "AXTable", "AXOutline", "AXRow",
    "AXCell", "AXSplitGroup", "AXWindow", "AXApplication",
})


def _mac_focus_is_non_text(pid: int = 0) -> bool:
    """True only when AX says the focused element is clearly not a text input."""
    try:
        from ApplicationServices import (  # type: ignore
            AXUIElementCopyAttributeValue,
            AXUIElementCreateApplication,
            AXUIElementCreateSystemWide,
            kAXFocusedUIElementAttribute,
            kAXRoleAttribute,
        )

        focused = None
        if pid:
            err, focused = AXUIElementCopyAttributeValue(
                AXUIElementCreateApplication(int(pid)), kAXFocusedUIElementAttribute, None
            )
            if err != 0:
                focused = None
        if focused is None:
            err, focused = AXUIElementCopyAttributeValue(
                AXUIElementCreateSystemWide(), kAXFocusedUIElementAttribute, None
            )
            if err != 0 or focused is None:
                return False  # unknown focus → legacy behaviour
        err, role = AXUIElementCopyAttributeValue(focused, kAXRoleAttribute, None)
        if err != 0 or not role or str(role) not in _NON_TEXT_AX_ROLES:
            return False
        # An editable element can report a generic role; a caret range proves it is text.
        err2, rng = AXUIElementCopyAttributeValue(focused, "AXSelectedTextRange", None)
        return not (err2 == 0 and rng is not None)
    except Exception:
        return False


def _mac_clear_composer() -> None:
    """Select-all + delete in the focused field so a Blocked prompt cannot be sent."""
    if not _mac_target_still_focused("composer clear"):
        return  # would wipe another app's text; the blocked prompt was never sent anyway
    if _mac_focus_is_non_text(int(_mac_send_target_pid or 0)):
        print("[Gateway Guard] macOS composer clear skipped — focus is not a text field", flush=True)
        return  # Cmd+A here would select the whole page
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "System Events" to keystroke "a" using command down',
                "-e",
                "delay 0.05",
                "-e",
                "tell application \"System Events\" to key code 51",
            ],
            capture_output=True,
            timeout=3,
            check=False,
        )
    except Exception:
        pass


def _mac_fast_replace_composer_text(text: str, timeout_s: float = 0.6) -> bool:
    """In-process replace (~50–150 ms): NSPasteboard + CGEvent Cmd+A / Cmd+V, then poll AX.

    The old path spawned osascript/System Events with fixed delays (0.7 s+ per try,
    retries up to ~3 s) — users could watch the text change. Restores the user's
    clipboard afterwards. Returns True only when AX confirms the masked text.
    """
    global _mac_injecting
    body_s = (text or "").strip()
    if not body_s:
        return False
    try:
        import Quartz  # type: ignore
        from AppKit import NSPasteboard, NSPasteboardTypeString  # type: ignore
    except Exception:
        return False
    pb = NSPasteboard.generalPasteboard()
    prev_inject = _mac_injecting
    ok = False
    live = ""
    try:
        _fn, _fb, fg_pid = _mac_frontmost_app_state()
    except Exception:
        fg_pid = 0
    if not _mac_target_still_focused("composer paste"):
        return False
    if _mac_focus_is_non_text(int(fg_pid or 0)):
        print("[Gateway Guard] macOS composer paste skipped — focus is not a text field", flush=True)
        return False  # no Cmd+A/Cmd+V into the page; caller fails closed (Block)
    try:
        pb.clearContents()
        pb.setString_forType_(text, NSPasteboardTypeString)
        _mac_injecting = True
        src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        cmd = Quartz.kCGEventFlagMaskCommand
        for keycode in (0, 9):  # a, v
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(src, keycode, down)
                Quartz.CGEventSetFlags(ev, cmd)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.012)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            time.sleep(0.015)
            try:
                # pid-scoped AX only — the no-pid path falls back to a 1.5 s osascript scan.
                live = (_mac_focused_text(pid=fg_pid) or "").strip() if fg_pid else ""
            except Exception:
                live = ""
            if live and (live == body_s or (body_s in live and len(live) <= len(body_s) + 2)):
                ok = True
                break
        if not ok:
            print(
                f"[Gateway Guard] macOS fast replace verify miss | pid={fg_pid} "
                f"| live_chars={len(live)} want_chars={len(body_s)}",
                flush=True,
            )
    except Exception as exc:
        print(f"[Gateway Guard] macOS fast replace failed: {exc}", flush=True)
        ok = False
    finally:
        _mac_injecting = prev_inject
    return ok


def _mac_replace_composer_text(text: str) -> bool:
    """Replace composer: fast in-process paste (2 tries), osascript path as last resort.

    True ONLY when the composer is confirmed (AX) to hold `text` — callers send right
    after, so an unverified replace must never count (the original would go out).
    The user's clipboard is restored once, after every attempt is finished.
    """
    t0 = time.monotonic()
    pb = None
    prev_clip = None
    try:
        from AppKit import NSPasteboard, NSPasteboardTypeString  # type: ignore

        pb = NSPasteboard.generalPasteboard()
        prev_clip = pb.stringForType_(NSPasteboardTypeString)
    except Exception:
        pb = None
    ok = False
    try:
        for _try in range(2):
            if _mac_fast_replace_composer_text(text):
                ok = True
                print(
                    f"[Gateway Guard] macOS composer replaced (fast#{_try + 1}) in "
                    f"{int((time.monotonic() - t0) * 1000)} ms",
                    flush=True,
                )
                break
        if not ok:
            print("[Gateway Guard] macOS fast replace unverified — slow path", flush=True)
            ok = _mac_replace_composer_text_slow(text)
    finally:
        if pb is not None:
            def _restore(prev=prev_clip):
                time.sleep(0.5)
                try:
                    from AppKit import NSPasteboardTypeString as _T  # type: ignore

                    pb.clearContents()
                    if prev is not None:
                        pb.setString_forType_(prev, _T)
                except Exception:
                    pass

            threading.Thread(target=_restore, daemon=True).start()
    return ok


def _mac_replace_composer_text_slow(text: str) -> bool:
    """Replace composer via clipboard Cmd+A/V (Windows redact-in-composer parity).

    Retries + AX verify so sensitive tokens are actually replaced before Send
    (browser-style Redact must not fail open with the original prompt).
    """
    body = text or ""
    body_s = body.strip()
    if not body_s:
        return False
    global _mac_injecting
    for _attempt in range(4):
        if not _mac_target_still_focused("composer paste (slow)"):
            return False
        if _mac_focus_is_non_text(int(_mac_send_target_pid or 0)):
            print("[Gateway Guard] macOS composer paste (slow) skipped — focus is not a text field", flush=True)
            return False
        try:
            prev = _mac_injecting
            _mac_injecting = True
            p = subprocess.run(
                ["pbcopy"],
                input=body.encode("utf-8"),
                capture_output=True,
                timeout=2,
                check=False,
            )
            if p.returncode != 0:
                _mac_injecting = prev
                continue
            time.sleep(0.08 + (0.05 * _attempt))
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    'tell application "System Events" to keystroke "a" using command down',
                    "-e",
                    "delay 0.10",
                    "-e",
                    'tell application "System Events" to keystroke "v" using command down',
                    "-e",
                    "delay 0.12",
                ],
                capture_output=True,
                timeout=4,
                check=False,
            )
            time.sleep(0.15)
            _mac_injecting = prev
            clipped = (_mac_clipboard_text() or "").strip()
            clip_ok = clipped == body_s or (body_s and body_s in clipped)
            # Confirm composer shows redacted text (browser redact parity).
            # Prefer AX; clipboard-alone is not enough when AX can read the field.
            ax_ok = False
            ax_readable = False
            try:
                live = (_mac_focused_text() or "").strip()
                if live:
                    ax_readable = True
                    if live == body_s or body_s in live:
                        ax_ok = True
            except Exception:
                pass
            if ax_ok:
                return True
            # Clipboard match alone is NOT proof the composer changed (the app may still
            # hold the original) — never report success without AX confirmation.
        except Exception:
            _mac_injecting = False
    return False


def _mac_point_is_stop_control(x: int, y: int) -> bool:
    """True when the AX element at (x, y) is a Stop / Cancel-generation button.

    Worker-only (AX IPC). ChatGPT/Codex/Claude swap Send → Stop while replying; clicks on
    it were evaluated as sends and logged a junk "Allowed" PROMPT SEND row.
    """
    try:
        from ApplicationServices import (  # type: ignore
            AXUIElementCopyAttributeValue,
            AXUIElementCopyElementAtPosition,
            AXUIElementCreateSystemWide,
        )

        err, el = AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), float(x), float(y), None)
        if err != 0 or el is None:
            return False
        node = el
        for _ in range(3):  # icon → button → group
            hay = ""
            for attr in ("AXTitle", "AXDescription", "AXHelp", "AXIdentifier"):
                try:
                    _e, v = AXUIElementCopyAttributeValue(node, attr, None)
                    if _e == 0 and v:
                        hay += " " + str(v)
                except Exception:
                    pass
            low = hay.lower()
            if any(t in low for t in ("stop", "cancel", "interrupt", "abort")) and not any(
                t in low for t in ("send", "submit")
            ):
                return True
            try:
                _ep, parent = AXUIElementCopyAttributeValue(node, "AXParent", None)
                if _ep != 0 or parent is None:
                    break
                node = parent
            except Exception:
                break
    except Exception:
        return False
    return False


def _mac_front_window_bounds_for_pid(pid: int) -> tuple[int, int, int, int] | None:
    """Frontmost on-screen window LTRB for pid — Win GetWindowRect parity for Send zone."""
    if not pid:
        return None
    try:
        from Quartz import (  # type: ignore
            CGWindowListCopyWindowInfo,
            kCGNullWindowID,
            kCGWindowListExcludeDesktopElements,
            kCGWindowListOptionOnScreenOnly,
        )

        wins = CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID
        ) or []
        for w in wins:
            if int(w.get("kCGWindowLayer", 1) or 0) != 0:
                continue
            if int(w.get("kCGWindowOwnerPID", 0) or 0) != int(pid):
                continue
            b = w.get("kCGWindowBounds") or {}
            try:
                left = int(float(b.get("X", 0)))
                top = int(float(b.get("Y", 0)))
                width = int(float(b.get("Width", 0)))
                height = int(float(b.get("Height", 0)))
            except Exception:
                continue
            if width < 80 or height < 80:
                continue
            return left, top, left + width, top + height
    except Exception:
        return None
    return None


def _mac_click_is_send_fast() -> bool:
    """True when mouse is over Send — rect cache first, then Win `_send_zone_hit` parity.

    Never runs osascript (safe inside CGEventTap). Zone uses the front app WINDOW
    bounds (not the whole main display) so windowed / multi-monitor ChatGPT /
    Claude / Copilot Send clicks are not missed or false-hit.
    """
    try:
        import Quartz  # type: ignore

        loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        x, y = int(loc.x), int(loc.y)
        with _state_lock:
            rects = list(_send_rects)
        if rects and _point_in_rects(x, y, rects):
            return True
        # Zone fallback (Electron hides Send from AX) — ALWAYS for monitored desktop AI
        # apps (ChatGPT/Claude/Copilot/Gemini). Requiring typed/files let Send clicks
        # bypass Guard when the key buffer was empty (same Win bug).
        host = ""
        pid = 0
        try:
            an, bi, pid = _mac_frontmost_app_state()
            pair = _mac_app_for_name(an, bi, pid)
            if pair and _desktop_target_active(pair[0]):
                host = pair[0]
        except Exception:
            host = ""
            pid = 0
        if not host:
            return False
        pending = False
        try:
            pending = bool(_host_has_pending_files(host))
        except Exception:
            pending = False
        bounds = _mac_front_window_bounds_for_pid(int(pid or 0))
        if bounds:
            left, top, right, bottom = bounds
        else:
            main = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
            left, top = int(main.origin.x), int(main.origin.y)
            right = left + int(main.size.width)
            bottom = top + int(main.size.height)
        w = max(1, right - left)
        h = max(1, bottom - top)
        if not (left <= x <= right and top <= y <= bottom):
            return False
        # Match Windows `_send_zone_hit`: bottom-right composer band of THIS window.
        band = max(260, int(h * 0.42)) if pending else max(200, int(h * 0.38))
        x_min = left + int(w * (0.45 if pending else 0.50))
        return y >= bottom - band and x >= x_min
    except Exception:
        return False


def _mac_click_is_send() -> bool:
    """True when click is on a Send control (AX rect cache first, Hover AppleScript fallback)."""
    if _mac_click_is_send_fast():
        return True
    # Worker-only fallback (never call from CGEventTap — freezes input).
    script = r'''
    tell application "System Events"
      set frontApp to first application process whose frontmost is true
      try
        set p to value of attribute "AXHoveredUIElement" of frontApp
        try
          set n to name of p
          if n is missing value then set n to ""
        on error
          set n to ""
        end try
        try
          set d to description of p
          if d is missing value then set d to ""
        on error
          set d to ""
        end try
        try
          set r to role of p
          if r is missing value then set r to ""
        on error
          set r to ""
        end try
        return n & "||" & d & "||" & r
      on error
        return ""
      end try
    end tell
    '''
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        blob = (r.stdout or "").strip().lower()
        if not blob:
            return False
        name, _, rest = blob.partition("||")
        desc, _, role = rest.partition("||")
        hay = f"{name} {desc}"
        if is_send_button_name(name) or is_send_button_name(desc):
            return True
        if "button" in role and any(tok in hay for tok in ("send", "submit", "ask", "arrow up")):
            return True
        return False
    except Exception:
        return False


def _mac_block_mask_and_send(host: str, prompt: str, rule_name: str, kind: str, monitor: str = "app") -> bool:
    """Guard mode Block on a TEXT prompt: hide every sensitive value (613002 → XXXXXX),
    put the masked text in the composer and let it send now — with the same Block popup.

    True  → masked text is in the composer; caller replays Enter/click (send).
    False → could not mask/verify → caller hard-blocks (fail-closed, never sends original).
    """
    if not _block_text_mask_send_enabled():
        return False
    if not prompt or "site" in (rule_name or "").lower() or "corporate" in (rule_name or "").lower():
        return False
    _bt0 = time.monotonic()
    try:
        from agent_extension import full_mask_block_text

        masked, still = full_mask_block_text(prompt)
    except Exception as exc:
        print(f"[Gateway Guard] block-mask failed: {exc}", flush=True)
        return False
    masked = (masked or "").strip()
    if still or not masked or masked == prompt.strip():
        return False
    _bt_mask = time.monotonic()
    wire = _wire_mask_ok(host, monitor)
    if wire:
        # Proxy masks on the wire (fail-closed). Composer untouched → nothing visible.
        pass
    elif not _mac_replace_composer_text(masked):
        # _mac_replace_composer_text returns True ONLY after AX confirms the masked
        # text is in the composer — no second read needed (that cost ~200 ms).
        return False
    _bt_rep = time.monotonic()
    try:
        if not wire:
            with _typed_lock:
                _store_typed(host, masked, False)
        _remember_sent_prompt(host, masked)
        _last_host_send_time[host] = time.monotonic()
        _mac_just_sent[host] = ((prompt.strip() if wire else masked), time.monotonic())
    except Exception:
        pass
    _notify(
        f"YP-Raksha - Blocked: {rule_name or 'Policy'}",
        _detailed_notice("block_masked", host, rule_name or "Policy", "", masked),
        modal=True,
        # Browser (extension OFF): one quick toast, gone in ~1 s. Desktop apps keep 8 s.
        timeout_ms=1000 if monitor == "browser" else 8000,
    )
    # Send-lock UI refresh is cosmetic — off the critical path.
    threading.Thread(
        target=lambda: sync_desktop_send_visual_lock(host, prompt_blocked=False, file_blocked=False),
        daemon=True,
    ).start()
    print(
        f"[Gateway Guard] macOS {kind} BLOCK→MASKED send ({'wire' if wire else 'composer'}) "
        f"| {host} | chars={len(masked)} | mask={int((_bt_mask - _bt0) * 1000)} ms "
        f"replace={int((_bt_rep - _bt_mask) * 1000)} ms total={int((time.monotonic() - _bt0) * 1000)} ms",
        flush=True,
    )
    if not wire:
        time.sleep(0.03)
    return True


_MASK_RESIDUE_WINDOW = 120.0


def _strip_masked_residue(host: str, raw: str) -> str:
    """Drop a leading Guard-masked string left in the composer from the previous send."""
    try:
        got = _last_sent_prompt.get(host)
        if not got or not raw:
            return raw
        prev, at = got
        prev = (prev or "").strip()
        if (
            prev
            and "XXX" in prev
            and time.monotonic() - float(at) < _MASK_RESIDUE_WINDOW
            and raw.startswith(prev)
            and raw != prev
        ):
            rest = raw[len(prev):].strip()
            if rest:
                return rest
    except Exception:
        pass
    return raw


def _mac_typed_since_last_send(host: str) -> bool:
    """True when a real text key/paste/delete happened after the last evaluated Send."""
    typed_at = float(_mac_last_text_input_at.get(host) or 0.0)
    if not typed_at:
        return False
    sent = _mac_just_sent.get(host)
    return not sent or typed_at > float(sent[1])


def _mac_rescue_unread_prompt(host: str) -> tuple[str, str]:
    """Composer read empty at Send: wake AX and re-read briefly, then fall back to the last polled text.

    Electron / freshly-focused apps build their accessibility tree lazily, so the first read right
    after focus (often the FIRST prompt of a session) comes back empty. Returns (text, source).
    """
    if not _mac_typed_since_last_send(host):
        return "", ""
    pid = 0
    try:
        pid = int(_mac_frontmost_app_state()[2] or 0)
    except Exception:
        pid = 0
    if pid:
        _mac_a11y_armed_at.pop(pid, None)  # force a fresh AXManualAccessibility wake
    deadline = time.monotonic() + 0.35
    while True:
        try:
            if pid:
                _mac_arm_electron_a11y(pid)
            got = (_mac_composer_text(host) or "").strip()
        except Exception:
            got = ""
        if got:
            return got, "field-retry"
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    polled = _mac_polled_text.get(host)
    if polled and time.monotonic() - float(polled[1]) <= _MAC_POLLED_TEXT_TTL:
        txt = (polled[0] or "").strip()
        if txt and not _mac_recently_sent(host, txt):
            return txt, "polled"
    return "", ""


def _mac_evaluate_send(
    host: str, url: str, text: str, *, kind: str = "enter", monitor: str | None = None
) -> bool:
    """Run prompt (+ best-effort file) policy on Send/Enter. Return True to allow native send.

    A NOT-sent (Blocked) prompt must never be remembered as "just sent": the next Enter
    would read it as a stale duplicate, treat the composer as empty and replay Return —
    the blocked message then went out on the 2nd/3rd Enter.
    """
    t0 = time.monotonic()
    allow = _mac_evaluate_send_inner(host, url, text, kind=kind, monitor=monitor)
    if not allow:
        _mac_just_sent.pop(host, None)
    _t = dict(_mac_send_t)

    def _ms(a: str, b: str) -> str:
        return str(int((_t[b] - _t[a]) * 1000)) if a in _t and b in _t else "-"

    print(
        f"[Gateway Guard] macOS {kind} decided in {int((time.monotonic() - t0) * 1000)} ms "
        f"| {host} | send={'yes' if allow else 'no'} | read={_ms('t0', 'read')} "
        f"files={_ms('read', 'files')} check={_ms('files', 'check')}",
        flush=True,
    )
    return allow


def _mac_resolve_monitor_label(host: str, hinted: str | None = None) -> str:
    """Browser vs App from the FOREGROUND process — never from host alone.

    chatgpt.com / claude.ai / copilot hosts are shared by the website AND the desktop
    app. Forcing monitor=app for those hosts made Chrome ChatGPT rows show as App.
    Desktop ChatGPT/Claude/Copilot still stay app (in-composer redact, never wire-only).
    """
    hint = (hinted or "").strip().lower()
    if hint in ("browser", "app"):
        mon = hint
    else:
        mon = "app"
        try:
            fan, fbi, fpid = _mac_focused_app_via_ax()
            if not (fan or fbi):
                fan, fbi, fpid = _mac_frontmost_app_state()
            if (fan or fbi) and _mac_browser_kind(fbi, fan):
                mon = "browser"
            elif fan or fbi:
                pair_f = _mac_app_for_name(fan, fbi, fpid)
                if pair_f:
                    mon = "app"
                else:
                    mon = "browser" if _browser_site_in_targets(host) else "app"
            else:
                mon = "browser" if _browser_site_in_targets(host) else "app"
        except Exception:
            mon = "browser" if _browser_site_in_targets(host) else "app"
    try:
        if mon == "browser":
            from guard_platform import clear_desktop_monitor_active

            clear_desktop_monitor_active(host)
        else:
            from guard_platform import mark_desktop_monitor_active

            mark_desktop_monitor_active(host)
    except Exception:
        pass
    return mon


def _mac_evaluate_send_inner(
    host: str, url: str, text: str, *, kind: str = "enter", monitor: str | None = None
) -> bool:
    # Decide Browser vs App from frontmost process (tap hint wins when present).
    monitor = _mac_resolve_monitor_label(host, monitor)
    # The composer field (AX) reconciled with the key buffer — NOT the raw buffer.
    # The raw buffer can't replay mid-text edits / autocorrect, so Prompt Logs showed
    # "onlly" for a sent "only" and dropped whole corrected chunks.
    # `text` is the key-buffer SNAP taken by the tap at Enter — same lossy source.
    # Enter is swallowed while we decide, so the composer still holds what will be
    # sent: always reconcile the snap against the live field.
    snap = (text or "").strip()
    try:
        buf = snap or (typed_prompt(host) or "").strip()
    except Exception:
        buf = snap
    _mac_send_t.clear()
    _mac_send_t["t0"] = time.monotonic()
    try:
        field = (_mac_composer_text(host) or "").strip()
    except Exception:
        field = ""
    _mac_send_t["read"] = time.monotonic()
    raw = _reconcile_composer_texts(buf, field, host=host) if (buf and field) else (field or buf)
    raw = _strip_stale_sent_prefix(host, (raw or "").strip())
    # Prefer recent polled composer when the key buffer is a truncated / spaceless slice
    # of the same message (e.g. "iii" vs "hiii", "howareu" vs "how are u").
    try:
        polled_t, polled_at = _mac_polled_text.get(host, ("", 0.0))
        polled_t = _strip_stale_sent_prefix(host, (polled_t or "").strip())
        if (
            polled_t
            and _usable_prompt(polled_t)
            and time.monotonic() - float(polled_at or 0.0) < 8.0
        ):
            if not raw:
                raw = polled_t
            else:
                lr, lp = _letters_only(raw), _letters_only(polled_t)
                if lp and (
                    lr == lp
                    or (lr and lp.endswith(lr) and len(polled_t) >= len(raw))
                    or (lr and lr in lp and len(polled_t) > len(raw) + 1)
                ):
                    if (
                        len(polled_t) > len(raw)
                        or polled_t.count(" ") > raw.count(" ")
                        or (" " in polled_t and " " not in raw)
                    ):
                        raw = polled_t
    except Exception:
        pass
    # Global key ring: restore leading letters both AX and per-host buffer missed
    # (Prompt Log "iiiii" / "u" while the site actually sent "hiiiii" / "w are u").
    try:
        repaired = _repair_truncated_with_key_ring(raw, host=host)
        if repaired and len(repaired) > len(raw or ""):
            raw = repaired
            src_rescue = "key-ring"
        elif not raw and repaired:
            raw = repaired
            src_rescue = "key-ring"
        else:
            src_rescue = ""
    except Exception:
        src_rescue = ""
    if not raw:
        raw, src_rescue2 = _mac_rescue_unread_prompt(host)
        if raw:
            raw = _strip_stale_sent_prefix(host, raw)
            src_rescue = src_rescue or src_rescue2
    if src_rescue == "key-ring":
        src = "key-ring"
    elif src_rescue:
        src = src_rescue
    elif not raw:
        src = "none"
    elif raw == buf and raw != field:
        src = "buffer"
    elif raw == buf:
        src = "buffer=field"
    else:
        src = "field"
    # Only drop as stale-duplicate when composer is empty AND user has not typed again
    # (same bug as Windows: ChatGPT/Claude/Copilot resend wiped predict).
    typed_after_send = False
    try:
        _ls, _sent_at = _latest_sent_for_host(host)
        for _h in _alias_hosts_for_prompt(host):
            if float(_mac_last_input_at.get(_h) or 0.0) > float(_sent_at or 0.0):
                typed_after_send = True
                break
    except Exception:
        typed_after_send = False
    if raw and not field and _mac_recently_sent(host, raw) and not typed_after_send:
        # Stale buffer + empty composer = a click after the real send, not a new prompt.
        try:
            clear_typed(host)
        except Exception:
            pass
        raw, src = "", "stale-duplicate"
    # Masked residue: the app did not clear the composer after a Guard-masked send, so the new
    # text is appended to the old "XXXXXX". Evaluate/log only the new part ("XXXXXX613002" → "613002").
    if raw:
        _stripped = _strip_masked_residue(host, raw)
        if _stripped != raw:
            raw, src = _stripped, src + "+residue-stripped"
    print(
        f"[Gateway Guard] macOS send text source={src} | {host} | chars={len(raw)} "
        f"buffer_chars={len(buf)} field_chars={len(field)}",
        flush=True,
    )
    if raw:
        _mac_just_sent[host] = (raw, time.monotonic())
    prompt = raw if (raw and _usable_prompt(raw) and not _is_placeholder_prompt(raw)) else ""

    # Staged files are cheap (in-memory). AX chip scan is slower — defer unless needed.
    files_meta: list[dict] = []
    seen_names: set[str] = set()
    try:
        for f in list(_peek_staged_app_files(host) or []):
            name = str(f.get("name") or os.path.basename(str(f.get("path") or "")) or "").strip()
            if not name or name in seen_names:
                continue
            seen_names.add(name)
            path = str(f.get("path") or "").strip()
            size = int(f.get("size") or 0)
            if not size and path:
                try:
                    if os.path.isfile(path):
                        size = os.path.getsize(path)
                except Exception:
                    size = 0
            files_meta.append({"name": name, "path": path, "size": size})
    except Exception:
        pass

    # Sticky prompt Block from predict → window same second (skip slow AX before notify).
    sticky: dict = {}
    if prompt:
        try:
            sticky = _take_pending_decision(host, prompt) or {}
        except Exception:
            sticky = {}
        if sticky.get("violating_files") and not files_meta:
            sticky = {}
    if _is_block_decision(sticky) and not files_meta and not (sticky.get("violating_files") or []):
        rule_name = str(sticky.get("rule") or "Policy Blocked")
        msg = str(sticky.get("message") or "This prompt was blocked before send.")
        # Prompt Logs: every Send attempt is a Blocked row (original text), in background.
        threading.Thread(
            target=lambda: _check(
                host, url, prompt, eval_only=False, is_blocked=True,
                rule=rule_name, action="Blocked", monitor=monitor,
            ),
            daemon=True,
        ).start()
        if _mac_block_mask_and_send(host, prompt, rule_name, kind, monitor):
            return True
        notice_kind = (
            "site"
            if "entire website" in rule_name.lower() or "site block" in rule_name.lower()
            else "block"
        )
        _notify(
            f"YP-Raksha - Blocked: {rule_name}",
            _detailed_notice(notice_kind, host, rule_name, msg, prompt or ""),
            modal=True,
            timeout_ms=12000,
        )
        try:
            write_prompt_log("PROMPT SEND", url, prompt, action="Blocked")
        except Exception:
            pass
        try:
            clear_typed(host)
        except Exception:
            pass
        _mac_clear_composer()
        try:
            sync_desktop_send_visual_lock(host, prompt_blocked=True, reason=rule_name)
        except Exception:
            pass
        print(f"[Gateway Guard] macOS {kind} sticky BLOCK | {host}", flush=True)
        return False

    # AX chips only when we still need file context (no staged + DLP on).
    if not files_meta and _file_dlp_active(host):
        try:
            _fc = _mac_files_cache
            if _fc.get("host") == host and time.monotonic() - float(_fc.get("at") or 0) < 1.5:
                _labels = list(_fc.get("labels") or [])
            else:
                _labels = _mac_focused_files()
            for label in _labels:
                name = os.path.basename(label) if label else label
                if not name or name in seen_names:
                    continue
                seen_names.add(name)
                size = 0
                resolved = _mac_resolve_file_path(label)
                try:
                    if resolved and os.path.isfile(resolved):
                        size = os.path.getsize(resolved)
                except Exception:
                    size = 0
                files_meta.append({"name": name, "path": resolved or label, "size": size})
        except Exception:
            pass

    # monitor already resolved in _mac_resolve_monitor_label (frontmost process).
    if not prompt and not files_meta:
        # Copilot/ChatGPT/Claude desktop first Send often races AX (msg1 "huuu" went out
        # with only a wire PROMPT, zero PROMPT SEND/PREDICT). Hold when we have ANY
        # evidence of typing OR a recent polled composer value.
        recent_type = False
        try:
            recent_type = bool(_mac_typed_since_last_send(host))
        except Exception:
            recent_type = False
        if not recent_type:
            try:
                for _h in _alias_hosts_for_prompt(host):
                    if time.monotonic() - float(_mac_last_text_input_at.get(_h) or 0.0) < 6.0:
                        recent_type = True
                        break
            except Exception:
                pass
        polled_keep = ""
        try:
            _pt, _pa = _mac_polled_text.get(host, ("", 0.0))
            if (
                _pt
                and _usable_prompt(_pt)
                and time.monotonic() - float(_pa or 0.0) < 8.0
                and not _mac_recently_sent(host, _pt)
            ):
                polled_keep = _pt
        except Exception:
            polled_keep = ""
        if polled_keep and not prompt:
            prompt = polled_keep
            src = "polled-rescue"
            print(
                f"[Gateway Guard] macOS {kind} rescued unread via polled | {host} | chars={len(prompt)}",
                flush=True,
            )
        if not prompt and not files_meta and (
            (src == "none" and recent_type)
            or (_is_primary_desktop_chat_host(host) and recent_type)
        ):
            # Text was typed/pasted but neither AX nor the key buffer could read it. Never let it
            # leave unchecked (that was the "first prompt missing from Prompt Logs" leak):
            # hold the Send; the next Enter reads the now-warm AX tree.
            print(f"[Gateway Guard] macOS {kind} HELD — prompt unreadable | {host}", flush=True)
            now_n = time.monotonic()
            if now_n - float(_mac_unread_notice_at.get(host) or 0.0) > 6.0:
                _mac_unread_notice_at[host] = now_n
                _notify(
                    "YP-Raksha",
                    "Your message was not sent — security check is still reading it. Press Enter again.",
                    modal=False,
                    timeout_ms=4000,
                )
            return False
        if not prompt and not files_meta:
            return True

    _mac_send_t["files"] = time.monotonic()
    # Single PROMPT SEND row after the decision (below) — avoid a pre-check row without action.
    # Always persist Prompt Log on Enter/Send (Mac browser Mode B + desktop). Proxy may
    # also log Allowed; skipping allowed_log made UI Enter look like "no log".
    allowed_log = True
    try:
        if _is_block_decision(sticky) and not files_meta and not (sticky.get("violating_files") or []):
            decision = _check(
                host,
                url,
                prompt,
                eval_only=False,
                is_blocked=True,
                rule=str(sticky.get("rule") or "Client Security Rule"),
                action="Blocked",
                monitor=monitor,
            ) or sticky
            if not _is_block_decision(decision):
                decision = sticky
        else:
            decision = _check(
                host, url, prompt or "(file attachment)", eval_only=False, files=files_meta,
                monitor=monitor, allowed_log=allowed_log,
            ) or {}
    except Exception as exc:
        print(f"[Gateway Guard] macOS send check failed: {exc}", flush=True)
        decision = {
            "blocked": True,
            "action": "Blocked",
            "message": "Security check failed. Prompt was blocked before send.",
        }

    action = str(decision.get("action") or "Allowed")
    _mac_send_t["check"] = time.monotonic()
    if prompt:
        write_prompt_log("PROMPT SEND", url, prompt, action=action)
    if files_meta:
        try:
            write_prompt_log(
                "FILE SEND",
                url,
                ", ".join(f.get("name") or "?" for f in files_meta),
                action=action,
            )
        except Exception:
            pass

    act_l = action.lower()
    if _is_block_decision(decision):
        msg = str(decision.get("message") or "This prompt was blocked before send.")
        rule_name = str(decision.get("rule") or "Policy Blocked")
        if (
            prompt
            and not files_meta
            and not (decision.get("violating_files") or [])
            and _mac_block_mask_and_send(host, prompt, rule_name, kind, monitor)
        ):
            return True
        notice_kind = (
            "site"
            if "entire website" in rule_name.lower() or "site block" in rule_name.lower()
            else "block"
        )
        # Window FIRST on Enter/Send — same second; clear/lock after.
        _notify(
            f"YP-Raksha - Blocked: {rule_name}",
            _detailed_notice(notice_kind, host, rule_name, msg, prompt or ""),
            modal=True,
            timeout_ms=12000,
        )
        try:
            clear_typed(host)
        except Exception:
            pass
        _mac_clear_composer()
        try:
            sync_desktop_send_visual_lock(
                host, prompt_blocked=True, reason=rule_name
            )
        except Exception:
            pass
        print(f"[Gateway Guard] macOS {kind} BLOCKED | {host}", flush=True)
        return False

    if act_l in ("redacted", "redact"):
        # Browser parity: replace sensitive tokens in-composer, then allow Send once.
        masked = str(decision.get("redacted_prompt") or "").strip()
        if not masked or masked == (prompt or "").strip():
            try:
                from agent_extension import redact_prompt_text

                masked = (redact_prompt_text(prompt, str(decision.get("rule") or "")) or "").strip()
            except Exception:
                masked = ""
        if not masked or masked == (prompt or "").strip():
            fail_msg = str(
                decision.get("message") or "Sensitive text could not be redacted. Prompt blocked."
            )
            _notify(
                "YP-Raksha - Blocked",
                _detailed_notice(
                    "redact_fail", host, str(decision.get("rule") or ""), fail_msg, prompt or ""
                ),
                modal=True,
                timeout_ms=12000,
            )
            try:
                clear_typed(host)
            except Exception:
                pass
            _mac_clear_composer()
            try:
                sync_desktop_send_visual_lock(
                    host,
                    prompt_blocked=True,
                    reason=str(decision.get("rule") or "Redaction Failed"),
                )
            except Exception:
                pass
            print(f"[Gateway Guard] macOS {kind} REDACT FAIL → BLOCK | {host}", flush=True)
            return False
        _wire_r = _wire_mask_ok(host, monitor)
        if not _wire_r and not _mac_replace_composer_text(masked):
            fail_msg = "Could not apply redaction in the app composer. Prompt was not sent."
            _notify(
                "YP-Raksha - Redaction Failed",
                _detailed_notice(
                    "redact_fail", host, str(decision.get("rule") or ""), fail_msg, prompt or ""
                ),
                modal=True,
                timeout_ms=12000,
            )
            try:
                clear_typed(host)
            except Exception:
                pass
            _mac_clear_composer()
            try:
                sync_desktop_send_visual_lock(
                    host,
                    prompt_blocked=True,
                    reason=str(decision.get("rule") or "Redaction Failed"),
                )
            except Exception:
                pass
            print(f"[Gateway Guard] macOS {kind} REDACT APPLY FAIL | {host}", flush=True)
            return False
        try:
            if not _wire_r:
                with _typed_lock:
                    _store_typed(host, masked, False)
            _remember_sent_prompt(host, masked)
            _last_host_send_time[host] = time.monotonic()
            # Composer holds the masked text (or, wire mask, still the original) —
            # either way not a "changed" prompt for the pre-send re-check.
            _mac_just_sent[host] = ((prompt or "").strip() if _wire_r else masked, time.monotonic())
        except Exception:
            pass
        rule_name = str(decision.get("rule") or "Data Redaction")
        _notify(
            f"YP-Raksha - {'Blocked' if decision.get('block_masked') else 'Redacted'}: {rule_name}",
            _detailed_notice(
                "block_masked" if decision.get("block_masked") else "redact",
                host,
                rule_name,
                "" if decision.get("block_masked") else str(decision.get("message") or ""),
                masked,
            ),
            modal=False,
            # Browser (extension OFF): one quick toast, gone in ~1 s. Desktop apps keep 5 s.
            timeout_ms=1000 if monitor == "browser" else 5000,
            send_dialog=True,
        )
        print(
            f"[Gateway Guard] macOS {kind} redacted ({'wire' if _wire_r else 'composer'}) | {host} | chars={len(masked)}",
            flush=True,
        )
        if not _wire_r:
            # Brief settle so Electron commits paste before native Enter/click (browser parity).
            time.sleep(0.03)
        # Keep masked text in buffer until after send; clear on next allowed path.
        return True

    if act_l in ("warned", "warn", "alert"):
        msg = str(decision.get("message") or "This prompt triggered a corporate security warning.")
        rule_name = str(decision.get("rule") or "Security Warning")
        # Enter/Send Warn → real dialog same second (not banner-only).
        _notify(
            f"YP-Raksha - Warning: {rule_name}",
            _detailed_notice("warn", host, rule_name, msg, prompt or ""),
            modal=True,
            timeout_ms=7000,
        )
    try:
        clear_typed(host)
    except Exception:
        pass
    try:
        _clear_staged_app_files(host)
    except Exception:
        pass
    try:
        sync_desktop_send_visual_lock(host, prompt_blocked=False, file_blocked=False)
    except Exception:
        pass
    print(f"[Gateway Guard] macOS {kind} allowed | {host}", flush=True)
    return True


_mac_exec_path_cache: dict[int, str] = {}


def _mac_pid_exec_path(pid: int) -> str:
    """Absolute path of the running binary for pid (best-effort).

    Cached per pid: a pid's binary never changes, and this runs from the
    CGEventTap callback (every keypress) and the 0.4s focus poll — spawning
    `ps` there made typing lag system-wide.
    """
    if not pid:
        return ""
    pid = int(pid)
    hit = _mac_exec_path_cache.get(pid)
    if hit is not None:
        return hit
    path = ""
    try:
        r = subprocess.run(
            ["ps", "-p", str(pid), "-o", "comm="],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        path = (r.stdout or "").strip()
    except Exception:
        return ""  # transient (timeout) — don't cache, retry next time
    if len(_mac_exec_path_cache) > 256:
        _mac_exec_path_cache.clear()
    _mac_exec_path_cache[pid] = path
    return path


def _mac_looks_like_claude_code(name: str = "", bundle_id: str = "", pid: int = 0) -> bool:
    """Claude Code CLI/app: stable bundle, or versioned binary under ~/.local/share/claude/."""
    bid = (bundle_id or "").strip().lower()
    if bid in ("com.anthropic.claude-code", "com.anthropic.claudecode"):
        return True
    low = (name or "").strip().lower()
    if "claude code" in low or low in ("claudecode", "claude-code"):
        return True
    path = _mac_pid_exec_path(pid).lower()
    if not path:
        return False
    if "claudecode.app" in path or "/.local/share/claude/" in path:
        return True
    if path.endswith("/claude") and ("anthropic" in path or "/.local/" in path):
        return True
    return False


def _mac_app_for_name(name: str, bundle_id: str = "", pid: int = 0) -> tuple[str, str] | None:
    """Resolve macOS front app → (host, url). Apps Monitor OFF ⇒ None.

    Claude / ChatGPT / Gemini Ask must resolve even when macOS reports Helper
    process names or new Anthropic/Google bundle IDs.
    """
    bid = (bundle_id or "").strip()
    # A real browser is NEVER a desktop AI app (it has its own extension / browser
    # governance path). The loose name match below turned "Google Chrome" into the
    # Gemini Ask app ("google" ⊂ "google chrome"), so Chrome omnibox typing was logged
    # as Gemini / ChatGPT prompts with Monitor=App.
    try:
        if _mac_browser_kind(bid, name):
            return None
    except Exception:
        pass
    if bid and bid in _DESKTOP_MAC_BUNDLES:
        hit = _require_apps_monitor(_DESKTOP_MAC_BUNDLES[bid])
        if hit:
            return hit
        # Alias fallback (cursor.com Target vs legacy catalog host).
        hit = _require_apps_monitor(_apps_monitor_match_text(name or bid))
        if hit:
            return hit
    if bid:
        low_bid = bid.lower()
        for key, pair in _DESKTOP_MAC_BUNDLES.items():
            if key.lower() == low_bid:
                hit = _require_apps_monitor(pair)
                if hit:
                    return hit
                return _require_apps_monitor(_apps_monitor_match_text(name or bid))
        # Prefix match: com.anthropic.claude.* / com.openai.* helpers
        if "anthropic" in low_bid and "claude" in low_bid:
            return _require_apps_monitor(("claude.ai", "https://claude.ai/"))
        if "openai" in low_bid and ("chatgpt" in low_bid or "codex" in low_bid or "chat" in low_bid):
            return _require_apps_monitor(("chatgpt.com", "https://chatgpt.com/"))
        if "gemini" in low_bid or ("google" in low_bid and "ask" in low_bid):
            return _require_apps_monitor(("gemini.google.com", "https://gemini.google.com/"))
    if _mac_looks_like_claude_code(name, bid, pid):
        return _require_apps_monitor(("claude.ai", "https://claude.ai/"))
    raw = (name or "").strip()
    if not raw:
        return None
    if raw in _DESKTOP_MAC_APPS:
        hit = _require_apps_monitor(_DESKTOP_MAC_APPS[raw])
        if hit:
            return hit
        hit = _require_apps_monitor(_apps_monitor_match_text(raw))
        if hit:
            return hit
    low = raw.lower()
    # Claude Helper / Claude (Renderer) / Anthropic Claude
    if "claude" in low or "anthropic" in low:
        return _require_apps_monitor(("claude.ai", "https://claude.ai/"))
    if "chatgpt" in low or low == "codex" or low.startswith("codex "):
        return _require_apps_monitor(("chatgpt.com", "https://chatgpt.com/"))
    if "gemini" in low or "google ask" in low or "ask google" in low:
        return _require_apps_monitor(("gemini.google.com", "https://gemini.google.com/"))
    if "cursor" in low:
        hit = _require_apps_monitor(("cursor.com", "https://cursor.com/"))
        if hit:
            return hit
        return _require_apps_monitor(_apps_monitor_match_text(raw))
    if "antigravity" in low:
        return _require_apps_monitor(("antigravity.google", "https://antigravity.google/"))
    for key, pair in _DESKTOP_MAC_APPS.items():
        if key.lower() == low or key.lower() in low or low in key.lower():
            hit = _require_apps_monitor(pair)
            if hit:
                return hit
            return _require_apps_monitor(_apps_monitor_match_text(raw))
    # Path-based: /Applications/Claude.app / …
    path = _mac_pid_exec_path(pid).lower()
    if path:
        if "/claude.app/" in path or ("/claude/" in path and "anthropic" in path):
            return _require_apps_monitor(("claude.ai", "https://claude.ai/"))
        if "/chatgpt.app/" in path or "/codex.app/" in path:
            return _require_apps_monitor(("chatgpt.com", "https://chatgpt.com/"))
        if "/gemini.app/" in path or "/google gemini.app/" in path:
            return _require_apps_monitor(("gemini.google.com", "https://gemini.google.com/"))
        if "/cursor.app/" in path:
            hit = _require_apps_monitor(("cursor.com", "https://cursor.com/"))
            if hit:
                return hit
        if "/antigravity.app/" in path or "antigravity" in path:
            return _require_apps_monitor(("antigravity.google", "https://antigravity.google/"))
    return _require_apps_monitor(_apps_monitor_match_text(raw))


_mac_privacy_panes_opened_at = 0.0


def _mac_open_privacy_panes(force: bool = False) -> None:
    """Open Accessibility + Input Monitoring so employee can enable YP_Raksha. Never raises."""
    global _mac_privacy_panes_opened_at
    now = time.monotonic()
    # Avoid spamming System Settings on the 12s event-tap retry loop.
    if not force and _mac_privacy_panes_opened_at and now - _mac_privacy_panes_opened_at < 90.0:
        return
    _mac_privacy_panes_opened_at = now
    for url in (
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
        "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
    ):
        try:
            subprocess.Popen(
                ["open", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass


def _mac_request_input_access() -> None:
    """Ask macOS for Accessibility + Input Monitoring (needed for CGEventTap)."""
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt  # type: ignore
        from Foundation import NSDictionary  # type: ignore

        opts = NSDictionary.dictionaryWithObject_forKey_(True, kAXTrustedCheckOptionPrompt)
        AXIsProcessTrustedWithOptions(opts)
    except Exception:
        pass
    try:
        from Quartz import CGRequestListenEventAccess, CGPreflightListenEventAccess  # type: ignore

        if not CGPreflightListenEventAccess():
            CGRequestListenEventAccess()
    except Exception:
        pass
    # Always surface both Privacy panes — tap fails silently without Input Monitoring.
    try:
        _mac_open_privacy_panes()
    except Exception:
        pass


# Mac browsers — Extension OFF fallback (Windows _browser_target_for parity).
_MAC_BROWSER_KIND = {
    "com.apple.Safari": "safari",
    "com.apple.SafariTechnologyPreview": "safari",
    "com.google.Chrome": "chrome",
    "com.google.Chrome.canary": "chrome",
    "com.google.Chrome.beta": "chrome",
    "com.google.Chrome.dev": "chrome",
    "com.microsoft.edgemac": "edge",
    "com.microsoft.edgemac.canary": "edge",
    "com.microsoft.edgemac.beta": "edge",
    "com.brave.Browser": "brave",
    "com.brave.Browser.beta": "brave",
    "com.brave.Browser.nightly": "brave",
    "com.operasoftware.Opera": "opera",
    "com.operasoftware.OperaGX": "opera",
    "com.opera.OperaAir": "opera",
    "com.operasoftware.OperaMini": "opera",
    "company.thebrowser.Browser": "arc",
    "company.thebrowser.dia": "arc",
    "org.mozilla.firefox": "firefox",
    "org.mozilla.firefoxdeveloperedition": "firefox",
    "org.mozilla.nightly": "firefox",
    "com.vivaldi.Vivaldi": "vivaldi",
    "com.kagi.kagimacOS": "orion",  # Orion
    "com.duckduckgo.macos.browser": "duckduckgo",
    "org.torproject.torbrowser": "tor",
}
_mac_browser_tab_cache: tuple[float, str, str] = (0.0, "", "")  # at, cache_key, host


def _mac_browser_kind(bundle_id: str, name: str = "") -> str:
    bid = (bundle_id or "").strip()
    if bid in _MAC_BROWSER_KIND:
        return _MAC_BROWSER_KIND[bid]
    low = (name or "").strip().lower()
    for token, kind in (
        ("safari", "safari"),
        ("chrome", "chrome"),
        ("edge", "edge"),
        ("brave", "brave"),
        ("firefox", "firefox"),
        ("opera mini", "opera"),
        ("opera gx", "opera"),
        ("opera", "opera"),
        ("vivaldi", "vivaldi"),
        ("arc", "arc"),
        ("duckduckgo", "duckduckgo"),
        ("tor", "tor"),
        ("orion", "orion"),
    ):
        if token in low:
            return kind
    return ""


def _mac_browser_url_osascript(kind: str) -> str:
    """Active-tab URL via Automation (best-effort). Never raises."""
    scripts = {
        "safari": 'tell application "Safari" to get URL of front document',
        "chrome": 'tell application "Google Chrome" to get URL of active tab of front window',
        "edge": 'tell application "Microsoft Edge" to get URL of active tab of front window',
        "brave": 'tell application "Brave Browser" to get URL of active tab of front window',
        "opera": 'tell application "Opera" to get URL of active tab of front window',
        "arc": 'tell application "Arc" to get URL of active tab of front window',
        "firefox": 'tell application "Firefox" to get URL of active tab of front window',
    }
    script = scripts.get(kind or "")
    if not script:
        return ""
    try:
        r = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True,
            text=True,
            timeout=1.5,
            check=False,
        )
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _mac_browser_host_peek(bundle_id: str, name: str = "") -> str:
    """Cached host only — never osascript (safe inside CGEventTap)."""
    kind = _mac_browser_kind(bundle_id, name)
    if not kind:
        return ""
    key = f"{kind}|{(bundle_id or '').strip()}"
    at, ck, host = _mac_browser_tab_cache
    if ck == key and host and (time.monotonic() - at) < 8.0:
        return host
    return ""


def _mac_browser_host_cached(bundle_id: str, name: str = "", *, allow_osascript: bool = True) -> str:
    """Cached active-tab host for Mac browsers. Empty when unknown."""
    global _mac_browser_tab_cache
    kind = _mac_browser_kind(bundle_id, name)
    if not kind:
        return ""
    key = f"{kind}|{(bundle_id or '').strip()}"
    now = time.monotonic()
    at, ck, host = _mac_browser_tab_cache
    if ck == key and now - at < 1.5 and host:
        return host
    if not allow_osascript:
        return host if ck == key else ""
    url = _mac_browser_url_osascript(kind)
    host = _host_from_omnibox(url) if url else ""
    if not host and url:
        try:
            from urllib.parse import urlparse

            host = _normalize_dom(urlparse(url).hostname or "")
        except Exception:
            host = ""
    _mac_browser_note_url(key, url, host)
    _mac_browser_tab_cache = (now, key, host)
    return host


# browser key -> (url without fragment, host) of the last seen active tab.
_mac_browser_last_page: dict[str, tuple[str, str]] = {}


def _mac_browser_note_url(key: str, url: str, host: str) -> None:
    """A different page / tab / chat in the browser drops the typed-key buffer.

    Without it text typed on the previous page stayed in the per-host buffer and was merged
    into (and logged with) the next prompt on the re-opened site. Never raises.
    """
    try:
        page = (url or "").split("#", 1)[0].strip()
        if not page:
            return
        prev = _mac_browser_last_page.get(key)
        _mac_browser_last_page[key] = (page, host or "")
        if prev and prev[0] != page:
            for h in {prev[1], host or ""}:
                if h:
                    clear_typed(h)
    except Exception:
        pass


_mac_warm_lock = threading.Lock()
_mac_warm_at = 0.0
# Keys typed in Chrome/Safari before the active-tab host cache is warm. Without this the
# first letter(s) of a ChatGPT/Claude prompt never enter the typed buffer → Prompt Log
# showed "iiii" while the site actually sent "hiiii".
_mac_browser_pending_typed: str = ""
_mac_browser_pending_at: float = 0.0
_mac_browser_pending_lock = threading.Lock()
# Host-agnostic keystroke ring (Mac CGEventTap + Windows LL-hook Mode B / desktop).
# First letters often land before the active-tab host cache is warm, so per-host `_typed`
# / AX/UIA miss them ("hiiiii"→"iiiii", "how are u"→"u"). Same ring on both OSes — no
# platform-specific hardcoding; repair truncated Send/predict text from it.
_mac_key_ring: list[tuple[float, str]] = []
_mac_key_ring_lock = threading.Lock()
_MAC_KEY_RING_TTL = 8.0
_MAC_KEY_RING_MAX = 500
_MAC_KEY_RING_GAP = 0.85


def _mac_key_ring_clear() -> None:
    try:
        with _mac_key_ring_lock:
            _mac_key_ring.clear()
    except Exception:
        pass


def _mac_key_ring_push(payload: str) -> None:
    """Append printable keystroke(s) to the global ring. Must stay CGEventTap-safe (no I/O)."""
    if not payload:
        return
    try:
        now = time.monotonic()
        with _mac_key_ring_lock:
            for ch in payload:
                if ch == "\b":
                    if _mac_key_ring:
                        _mac_key_ring.pop()
                    continue
                if ch.isprintable() or ch in "\n\t":
                    _mac_key_ring.append((now, ch))
            if len(_mac_key_ring) > _MAC_KEY_RING_MAX:
                del _mac_key_ring[: len(_mac_key_ring) - _MAC_KEY_RING_MAX]
            # Drop stale entries opportunistically.
            cutoff = now - _MAC_KEY_RING_TTL
            while _mac_key_ring and _mac_key_ring[0][0] < cutoff:
                _mac_key_ring.pop(0)
    except Exception:
        pass


def _mac_key_ring_note_event(keycode: int, flags: int, chars: str) -> None:
    """Tap-fast: record Space / backspace / printable unicode into the global ring."""
    try:
        try:
            import Quartz  # type: ignore

            cmd = bool(flags & Quartz.kCGEventFlagMaskCommand)
            alt = bool(flags & Quartz.kCGEventFlagMaskAlternate)
        except Exception:
            cmd = alt = False
        if cmd or alt:
            return
        if keycode == 51:  # delete/backspace
            _mac_key_ring_push("\b")
            return
        payload = chars or ""
        if keycode == 49 and not payload:  # Space — unicode often blank on macOS
            payload = " "
        if not payload or any(not (ch.isprintable() or ch in "\n\t") for ch in payload):
            return
        if keycode in (36, 76):  # Return — end of prompt; keep ring until Send clears it
            return
        _mac_key_ring_push(payload)
    except Exception:
        pass


def _mac_key_ring_prompt_slice() -> str:
    """Recent keystrokes after the last typing pause (one composer prompt)."""
    try:
        now = time.monotonic()
        with _mac_key_ring_lock:
            items = [(t, c) for t, c in _mac_key_ring if now - t <= _MAC_KEY_RING_TTL]
        if not items:
            return ""
        start = 0
        for i in range(1, len(items)):
            if items[i][0] - items[i - 1][0] > _MAC_KEY_RING_GAP:
                start = i
        return "".join(c for _, c in items[start:]).strip()
    except Exception:
        return ""


def _repair_truncated_with_key_ring(text: str, host: str = "") -> str:
    """Restore leading letters AX/buffer dropped (iiiii←hiiiii, u←w are u). Never raises."""
    t = (text or "").strip()
    ring = _mac_key_ring_prompt_slice()
    if not ring:
        return t
    if host:
        try:
            ring = _strip_stale_sent_prefix(host, ring) or ring
        except Exception:
            pass
    ring = (ring or "").strip()
    if not ring:
        return t
    if not t:
        return ring if _usable_prompt(ring) and len(ring) <= 500 else t
    if t == ring:
        return t
    lt, lr = _letters_only(t), _letters_only(ring)
    # Truncated buffer/AX is a suffix of what was actually typed.
    if lt and lr.endswith(lt) and len(lr) > len(lt) and (len(lr) - len(lt)) <= 48:
        if ring.endswith(t) or _letters_only(ring).endswith(lt):
            if _usable_prompt(ring) and len(ring) <= 500:
                return ring
    # Spaceless buffer vs spaced ring (howareu vs how are u) — same letters.
    if lt and lt == lr and (" " in ring and " " not in t) and len(ring) >= len(t):
        return ring
    # Ring is only slightly longer and same message — prefer ring.
    if lt and lr and _same_message(t, ring) and len(ring) > len(t) and len(ring) - len(t) <= 24:
        if lr.endswith(lt) or lt in lr:
            return ring
    return t


def _mac_browser_pending_note(keycode: int, flags: int, chars: str) -> None:
    """Buffer Mode B keystrokes when the tab host is not known yet. Never raises."""
    global _mac_browser_pending_typed, _mac_browser_pending_at
    try:
        # Always land in the global ring first (first-letter rescue).
        _mac_key_ring_note_event(keycode, flags, chars)
        # Reuse the same edit rules as the per-host buffer via a synthetic host key.
        host = "__browser_pending__"
        _mac_note_key(host, keycode, flags, chars)
        with _typed_lock:
            snap = (_typed.get(host) or "") or ""
        with _mac_browser_pending_lock:
            _mac_browser_pending_typed = snap
            _mac_browser_pending_at = time.monotonic()
    except Exception:
        pass


def _mac_browser_pending_flush(host: str) -> None:
    """Move pending browser keys onto the real Target host once the tab is known."""
    global _mac_browser_pending_typed, _mac_browser_pending_at
    if not host:
        return
    try:
        # Cheap empty check — was running clear_typed on EVERY keystroke (tap lag → dropped keys).
        with _mac_browser_pending_lock:
            if not (_mac_browser_pending_typed or "").strip():
                return
            pending = (_mac_browser_pending_typed or "").strip()
            at = float(_mac_browser_pending_at or 0.0)
            _mac_browser_pending_typed = ""
            _mac_browser_pending_at = 0.0
        try:
            clear_typed("__browser_pending__")
        except Exception:
            pass
        if not pending or time.monotonic() - at > 8.0:
            return
        with _typed_lock:
            cur = (_typed.get(host) or "") or ""
        # Prefer the longer / fuller text; never wipe a longer host buffer.
        if not cur:
            _store_typed(host, pending, False)
        elif pending.startswith(cur) and len(pending) > len(cur):
            _store_typed(host, pending, False)
        elif cur.startswith(pending):
            pass
        elif _letters_only(pending) and _letters_only(cur).endswith(_letters_only(pending)):
            # Host buffer already has leading letters pending missed — keep host.
            pass
        elif _letters_only(cur) and _letters_only(pending).endswith(_letters_only(cur)):
            _store_typed(host, pending, False)
        # Key ring often has the true leading letter(s) pending/host both missed.
        try:
            ring = _mac_key_ring_prompt_slice()
            if ring:
                with _typed_lock:
                    cur2 = (_typed.get(host) or "") or ""
                fixed = _repair_truncated_with_key_ring(cur2 or pending, host=host)
                if fixed and len(fixed) > len(cur2 or ""):
                    _store_typed(host, fixed, False)
        except Exception:
            pass
        try:
            _mac_last_text_input_at[host] = time.monotonic()
            _mac_note_input(host)
        except Exception:
            pass
    except Exception:
        pass


def _mac_warm_browser_host(app_name: str, bundle_id: str) -> None:
    """Refresh the active-tab host in a thread (osascript is never safe inside the event tap).

    Cheap per call: returns at once while the cached host is fresh; otherwise at most one
    refresh per 0.4 s. By the time Enter arrives the host is known, so the Enter gate (and
    the BLOCK warning) applies instead of the event passing through unchecked.
    """
    global _mac_warm_at
    try:
        if _extension_live():
            return
        kind = _mac_browser_kind(bundle_id, app_name)
        if not kind:
            return
        now = time.monotonic()
        at, ck, host = _mac_browser_tab_cache
        if ck == f"{kind}|{(bundle_id or '').strip()}" and host and now - at < 1.5:
            return
        with _mac_warm_lock:
            if now - _mac_warm_at < 0.4:
                return
            _mac_warm_at = now
        threading.Thread(
            target=lambda: _mac_browser_host_cached(bundle_id, app_name, allow_osascript=True),
            daemon=True,
        ).start()
    except Exception:
        pass


def _mac_browser_target_for(
    app_name: str, bundle_id: str, *, allow_osascript: bool = True
) -> tuple[str, str] | None:
    """(host, url) when frontmost is a browser tab and the extension is NOT live."""
    if _extension_live():
        return None
    if not _mac_browser_kind(bundle_id, app_name):
        return None
    host = (
        _mac_browser_host_peek(bundle_id, app_name)
        if not allow_osascript
        else _mac_browser_host_cached(bundle_id, app_name, allow_osascript=True)
    )
    if not host:
        return None
    return host, f"https://{host}/"


# PID of the app whose Enter/Send is being decided (AX keyboard focus at Send time).
# Cmd+A / Cmd+V / Return are synthesized as global HID events — they land in whatever
# app holds focus *now*. If focus moved during the decision (another app activated),
# the masked text was pasted and sent into THAT app. Never inject into a different app.
_mac_send_target_pid = 0


def _mac_target_still_focused(what: str = "inject") -> bool:
    """False when keyboard focus is now a different app than the Send target."""
    target = int(_mac_send_target_pid or 0)
    if not target:
        return True
    try:
        _n, _b, cur = _mac_focused_app_via_ax()
    except Exception:
        cur = 0
    if cur and int(cur) != target:
        print(
            f"[Gateway Guard] macOS {what} skipped — focus moved (target pid={target}, now pid={cur})",
            flush=True,
        )
        return False
    return True


def _mac_post_return_key() -> None:
    """Synthesize Return after worker allows Send (Windows _replay_enter parity)."""
    global _mac_injecting
    try:
        import Quartz  # type: ignore

        prev = _mac_injecting
        _mac_injecting = True
        try:
            src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(src, 36, down)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
                time.sleep(0.01)
        finally:
            _mac_injecting = prev
    except Exception as exc:
        print(f"[Gateway Guard] macOS Return inject failed: {exc}", flush=True)


def _mac_post_click(x: int, y: int) -> None:
    """Synthesize left-click after worker allows Send (Windows _replay_click parity)."""
    global _mac_injecting
    try:
        import Quartz  # type: ignore

        prev = _mac_injecting
        _mac_injecting = True
        try:
            point = Quartz.CGPointMake(float(x), float(y))
            for etype in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
                ev = Quartz.CGEventCreateMouseEvent(None, etype, point, Quartz.kCGMouseButtonLeft)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
                time.sleep(0.01)
        finally:
            _mac_injecting = prev
    except Exception as exc:
        print(f"[Gateway Guard] macOS click inject failed: {exc}", flush=True)


def _mac_queue_send(kind: str, host: str, url: str, text: str = "", monitor: str = "") -> None:
    """Swallow Enter/Send in the tap; worker runs policy + optional Return/click inject."""
    try:
        snap = (text or "").strip()
        if not snap:
            with _typed_lock:
                snap = (_typed.get(host) or "").strip()
        point = None
        if kind == "send-click":
            try:
                import Quartz  # type: ignore

                loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
                point = (int(loc.x), int(loc.y))
            except Exception:
                point = None
        mon = (monitor or "").strip().lower()
        _mac_jobs.put_nowait((kind, host, url, snap, point, mon))
    except Exception:
        pass


def _mac_event_tap_loop(stop_event: threading.Event) -> None:
    """Keystroke buffer + Enter/Send + Extension-OFF browser governance (Quartz tap)."""
    try:
        import Quartz  # type: ignore
        from Quartz import (  # type: ignore
            CFMachPortCreateRunLoopSource,
            CFRunLoopAddSource,
            CFRunLoopGetCurrent,
            CFRunLoopRunInMode,
            CGEventGetFlags,
            CGEventGetIntegerValueField,
            CGEventKeyboardGetUnicodeString,
            CGEventTapCreate,
            CGEventTapEnable,
            kCFRunLoopDefaultMode,
            kCGEventKeyDown,
            kCGEventLeftMouseDown,
            kCGEventTapOptionDefault,
            kCGHeadInsertEventTap,
            kCGKeyboardEventKeycode,
            kCGSessionEventTap,
        )
    except Exception as exc:
        print(f"[Gateway Guard] macOS Enter/Send tap unavailable ({exc}) — AX predict-only mode.", flush=True)
        return

    _RETURN_KEYS = {36, 76}
    _notified_perm = False

    # Front-app → (kind, pair) cache. The tap runs on EVERY keypress system-wide;
    # re-resolving the app (bundle maps, Apps Monitor targets, exec path) per key
    # made typing lag everywhere. Same app/pid within 1s ⇒ reuse the answer.
    _resolve_cache: dict = {"key": None, "at": 0.0, "val": ("none", None)}
    _RESOLVE_TTL = 1.0

    def _resolve_front() -> tuple[str, object]:
        app_name, bundle_id, fg_pid = _mac_frontmost_app_state()
        key = (app_name, bundle_id, fg_pid)
        now = time.monotonic()
        if _resolve_cache["key"] == key and now - _resolve_cache["at"] < _RESOLVE_TTL:
            return _resolve_cache["val"]
        pair = _mac_app_for_name(app_name, bundle_id, fg_pid)
        if pair:
            val = ("app", pair) if _desktop_target_active(pair[0]) else ("off", None)
        else:
            val = ("browser", (app_name, bundle_id))
        _resolve_cache.update(key=key, at=now, val=val)
        return val

    _tap_ref: dict = {"tap": None}
    _TAP_DISABLED_TYPES = (
        int(getattr(Quartz, "kCGEventTapDisabledByTimeout", 0xFFFFFFFE)) & 0xFFFFFFFF,
        int(getattr(Quartz, "kCGEventTapDisabledByUserInput", 0xFFFFFFFF)) & 0xFFFFFFFF,
    )

    def _callback(proxy, type_, event, refcon):  # noqa: ANN001
        global _mac_injecting, _mac_pending_block_enter
        # macOS disables a tap whose callback was too slow and tells us here.
        # Re-enable in place (Apple's documented recovery) — never drop typing guard.
        if (int(type_) & 0xFFFFFFFF) in _TAP_DISABLED_TYPES:
            try:
                if _tap_ref["tap"] is not None:
                    CGEventTapEnable(_tap_ref["tap"], True)
            except Exception:
                pass
            return event
        try:
            if _mac_injecting or stop_event.is_set():
                return event
            # Mouse: only a Send-zone click matters (rect cache, no AX) — check first.
            if type_ == kCGEventLeftMouseDown and not _mac_click_is_send_fast():
                return event
            kind_front, front = _resolve_front()
            if kind_front == "off":
                return event
            pair = front if kind_front == "app" else None
            is_desktop = bool(pair)
            where = "AI app"
            monitor = "app"
            if pair:
                host, url = pair

                def _pol(kind: str, h: str = "") -> bool:
                    return _app_policy(kind, h or host)
            else:
                app_name, bundle_id = front
                # Extension OFF → Guard enforces Browser Settings on Chrome/Safari/Edge/…
                # Tap must NOT osascript (freezes keyboard). Cache miss → pass event through.
                # (cache-only lookup: a dict read, safe per keystroke)
                # Keep the active-tab host warm off the tap so an Enter right after a tab
                # switch / idle gap is not passed through unchecked (cache miss leak).
                _mac_warm_browser_host(app_name, bundle_id)
                bt = _mac_browser_target_for(app_name, bundle_id, allow_osascript=False)
                if not bt:
                    # Tab host not warm yet — still capture keys so the first letter is
                    # not lost when chatgpt.com resolves a moment later.
                    if type_ == kCGEventKeyDown:
                        try:
                            keycode = int(CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode))
                            flags = int(CGEventGetFlags(event))
                            chars = ""
                            try:
                                uni = CGEventKeyboardGetUnicodeString(event, 8, None, None)
                                if isinstance(uni, tuple):
                                    for part in reversed(uni):
                                        if isinstance(part, str) and part:
                                            chars = part
                                            break
                                elif isinstance(uni, str):
                                    chars = uni
                            except Exception:
                                chars = ""
                            cmd = bool(flags & Quartz.kCGEventFlagMaskCommand)
                            if not cmd and keycode not in _RETURN_KEYS:
                                _mac_browser_pending_note(keycode, flags, chars)
                        except Exception:
                            pass
                    return event
                host, url = bt
                where = "website"
                monitor = "browser"
                try:
                    _mac_browser_pending_flush(host)
                except Exception:
                    pass

                def _pol(kind: str, h: str = "") -> bool:
                    return _browser_policy(kind, h or host)

            if type_ == kCGEventKeyDown:
                keycode = int(CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode))
                flags = int(CGEventGetFlags(event))
                chars = ""
                try:
                    uni = CGEventKeyboardGetUnicodeString(event, 8, None, None)
                    # pyobjc may return (length, str), str, or (err, length, str)
                    if isinstance(uni, tuple):
                        for part in reversed(uni):
                            if isinstance(part, str) and part:
                                chars = part
                                break
                    elif isinstance(uni, str):
                        chars = uni
                except Exception:
                    chars = ""
                cmd = bool(flags & Quartz.kCGEventFlagMaskCommand)
                shift = bool(flags & Quartz.kCGEventFlagMaskShift)
                # Global ring FIRST (before host buffer) — recovers leading letters when
                # AX/per-host typed lag ("hiiiii"→"iiiii"). Must stay cheaper than note_key.
                try:
                    _mac_key_ring_note_event(keycode, flags, chars)
                except Exception:
                    pass
                # Any key except a plain Enter = the composer may hold a NEW prompt now.
                if keycode not in _RETURN_KEYS or shift:
                    _mac_note_input(host)
                # New tab / new chat / reload / tab switch: the composer is empty or belongs to
                # another page now — text typed before it must never be read as the next prompt.
                if (
                    (cmd and keycode in _MAC_PAGE_CHANGE_KEYS)
                    or keycode == 96  # F5 reload
                    or (keycode == 48 and bool(flags & Quartz.kCGEventFlagMaskControl))  # Ctrl+Tab
                ):
                    try:
                        clear_typed(host)
                    except Exception:
                        pass
                # Cmd+Shift+3/4/5 = macOS screenshot (Windows PrtScn / Win+Shift+S parity)
                if cmd and shift and keycode in (20, 21, 23) and _pol("screenshot"):
                    gov = _desktop_gov()
                    msg = str(gov.get("screenshot_block_message") or gov.get("governance_block_message") or "")
                    _enforce_screenshot_block()
                    try:
                        _log_desktop_governance(
                            host,
                            url,
                            "--screenshot [SCREEN CAPTURE RESTRICTED] Capture Shortcut Detected",
                            "Screenshot Restricted",
                            msg or f"Screenshot capture is restricted on this {where} by corporate security policy.",
                            monitor=monitor,
                        )
                    except Exception:
                        pass
                    return None
                # Cmd+S download / save (Windows Ctrl+S parity) — apps + Extension-OFF browsers
                if cmd and not shift and keycode == 1 and _pol("download"):
                    gov = _desktop_gov()
                    msg = str(gov.get("download_block_message") or gov.get("governance_block_message") or "")
                    try:
                        _log_desktop_governance(
                            host,
                            url,
                            "--download [DOWNLOAD RESTRICTED] Save Shortcut Detected",
                            "Download Restricted",
                            msg or f"Downloading / saving from this {where} is restricted by corporate security policy.",
                            monitor=monitor,
                        )
                    except Exception:
                        pass
                    return None
                # Cmd+C / Cmd+X clipboard governance (Windows Ctrl+C/X parity)
                if cmd and keycode in (8, 7) and _pol("clipboard"):
                    _empty_clipboard()
                    try:
                        gov = _desktop_gov()
                        msg = str(gov.get("clipboard_block_message") or gov.get("governance_block_message") or "")
                        _log_desktop_governance(
                            host,
                            url,
                            "--copy paste [CLIPBOARD COPY]",
                            "Clipboard Copy Restricted",
                            msg or f"Clipboard copying from this {where} is restricted by corporate security policy.",
                            monitor=monitor,
                        )
                    except Exception:
                        pass
                    return None
                # Cmd+V paste — must swallow (was only skipped in typed buffer before)
                if cmd and keycode == 9 and _pol("clipboard"):
                    try:
                        gov = _desktop_gov()
                        msg = str(gov.get("clipboard_block_message") or gov.get("governance_block_message") or "")
                        _log_desktop_governance(
                            host,
                            url,
                            "--copy paste [CLIPBOARD PASTE]",
                            "Clipboard Paste Restricted",
                            msg or f"Clipboard pasting into this {where} is restricted by corporate security policy.",
                            monitor=monitor,
                        )
                    except Exception:
                        pass
                    return None
                # Mode B browser (extension OFF): Cmd+V file paste → Guard extract+rules.
                if (
                    not is_desktop
                    and cmd
                    and keycode == 9
                    and not _pol("clipboard")
                    and _file_dlp_active(host)
                ):
                    threading.Thread(
                        target=_predict_clipboard_files,
                        args=(host, url),
                        daemon=True,
                    ).start()
                    return event
                # Desktop apps: buffer typing + queue Enter (Windows _jobs parity).
                # Extension OFF browser: queue Enter when staged files need Guard enforce.
                if not is_desktop:
                    # Extension OFF: an AI Target Website gets the SAME Enter gate as the
                    # desktop apps — swallow, read the composer, check rules, then
                    # Block (never sent) / Redact / Warn / Allow + notify. Previously only
                    # file sends were held, so text prompts left before the proxy saw them.
                    prompt_target = _browser_prompt_target(host)
                    if prompt_target and not cmd:
                        try:
                            _mac_note_key(host, keycode, flags, chars)
                        except Exception:
                            pass
                    if keycode in _RETURN_KEYS and not (flags & Quartz.kCGEventFlagMaskShift) and not cmd:
                        if prompt_target or (
                            _file_dlp_active(host)
                            and (_host_has_pending_files(host) or _has_staged_app_files_nowait(host))
                        ):
                            _mac_queue_send("enter", host, url, "", monitor=monitor)
                            return None  # swallow — worker may re-inject Return
                    return event
                try:
                    _mac_note_key(host, keycode, flags, chars)
                except Exception:
                    pass
                if keycode not in _RETURN_KEYS:
                    return event
                # Shift+Enter = newline — allow (already buffered as \n)
                if flags & Quartz.kCGEventFlagMaskShift:
                    return event
                _mac_queue_send("enter", host, url, "", monitor=monitor)
                return None

            if type_ == kCGEventLeftMouseDown:
                # Rect-cache only in the tap — never AX hover osascript (input freeze).
                if not _mac_click_is_send_fast():
                    return event
                if not is_desktop:
                    # Mode B (extension OFF): text Send click same as Enter → Prompt Log.
                    if _browser_prompt_target(host) or (
                        _file_dlp_active(host)
                        and (_host_has_pending_files(host) or _has_staged_app_files_nowait(host))
                    ):
                        _mac_queue_send("send-click", host, url, "", monitor=monitor)
                        return None
                    return event
                _mac_queue_send("send-click", host, url, "", monitor=monitor)
                return None
        except Exception as exc:
            print(f"[Gateway Guard] macOS event tap error: {exc}", flush=True)
        return event

    mask = (1 << kCGEventKeyDown) | (1 << kCGEventLeftMouseDown)

    # Request permissions once upfront — do NOT call inside the retry loop so
    # macOS does not re-show the system prompt every 12 s while the user has
    # already dismissed it.
    _mac_request_input_access()

    # Retry: employee may grant Accessibility / Input Monitoring after first failure.
    while not stop_event.is_set():
        tap = CGEventTapCreate(
            kCGSessionEventTap,
            kCGHeadInsertEventTap,
            kCGEventTapOptionDefault,
            mask,
            _callback,
            None,
        )
        if not tap:
            if not _notified_perm:
                _notified_perm = True
                # Say exactly which grant is missing (ad-hoc rebuilds silently lose TCC).
                _diag = []
                try:
                    from ApplicationServices import AXIsProcessTrusted  # type: ignore

                    _diag.append(f"accessibility={bool(AXIsProcessTrusted())}")
                except Exception as _e:
                    _diag.append(f"accessibility=? ({_e})")
                for _fn in ("CGPreflightListenEventAccess", "CGPreflightPostEventAccess"):
                    try:
                        _diag.append(f"{_fn[11:]}={bool(getattr(Quartz, _fn)())}")
                    except Exception as _e:
                        _diag.append(f"{_fn[11:]}=? ({_e})")
                _diag.append(f"exe={sys.executable}")
                print(
                    "[Gateway Guard] macOS event tap create failed — enable Accessibility + Input Monitoring "
                    "for YP Raksha (System Settings → Privacy & Security). " + " ".join(_diag),
                    flush=True,
                )
                try:
                    # Open BOTH panes (Accessibility + Input Monitoring). No dialog.
                    _mac_open_privacy_panes(force=True)
                except Exception:
                    pass
            stop_event.wait(12.0)
            continue

        _tap_ref["tap"] = tap
        src = CFMachPortCreateRunLoopSource(None, tap, 0)
        CFRunLoopAddSource(CFRunLoopGetCurrent(), src, kCFRunLoopDefaultMode)
        CGEventTapEnable(tap, True)
        print(
            "[Gateway Guard] macOS keystroke buffer + Enter/Send + Extension-OFF browser "
            "governance armed (apps + Chrome/Safari/Edge when extension is off).",
            flush=True,
        )
        while not stop_event.is_set():
            CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.25, False)
            # Disabled by a slow callback → just re-enable. Only if that fails
            # (permission revoked) tear down and recreate.
            try:
                if not Quartz.CGEventTapIsEnabled(tap):
                    CGEventTapEnable(tap, True)
                    if Quartz.CGEventTapIsEnabled(tap):
                        continue
                    print("[Gateway Guard] macOS event tap disabled — retrying permissions…", flush=True)
                    break
            except Exception:
                pass
        _tap_ref["tap"] = None
        try:
            CGEventTapEnable(tap, False)
        except Exception:
            pass
        # Remove the dead source — recreate used to stack one per retry on this run loop.
        try:
            Quartz.CFRunLoopRemoveSource(CFRunLoopGetCurrent(), src, kCFRunLoopDefaultMode)
            Quartz.CFMachPortInvalidate(tap)
        except Exception:
            pass


def _mac_scrub_ui_clipboard_copies() -> None:
    """Block Copy buttons on Mac desktop AI apps + Extension-OFF browsers."""
    global _clip_ui_block_log_at
    if time.monotonic() < _screenshot_block_until:
        return
    try:
        app_name, bundle_id, fg_pid = _mac_frontmost_app_state()
        pair = _mac_app_for_name(app_name, bundle_id, fg_pid)
        monitor = "app"
        where = "AI app"
        if pair:
            host, url = pair
            if not (_desktop_target_active(host) and _clipboard_policy_applies(host)):
                return
        else:
            bt = _mac_browser_target_for(app_name, bundle_id)
            if not bt:
                return
            host, url = bt
            if not _browser_policy("clipboard", host):
                return
            monitor = "browser"
            where = "website"
        if not _clipboard_has_user_content():
            return
        _empty_clipboard()
        now = time.monotonic()
        if now - _clip_ui_block_log_at < 4.0:
            return
        _clip_ui_block_log_at = now
        gov = _desktop_gov()
        msg = str(gov.get("clipboard_block_message") or gov.get("governance_block_message") or "")
        _log_desktop_governance(
            host,
            url,
            "--copy paste [CLIPBOARD COPY]",
            "Clipboard Copy Restricted",
            msg or f"Clipboard copying from this {where} is restricted by corporate security policy.",
            monitor=monitor,
        )
    except Exception:
        pass


def _mac_worker(stop_event: threading.Event) -> None:
    """macOS: prompt/file predict + Enter/Send queue + Mode B tab cache + PAC reinforce."""
    global _mac_send_busy
    print(
        "[Gateway Guard] macOS Desktop AI guard watching "
        "ChatGPT/Claude/Gemini Ask/Copilot/DeepSeek/Cursor/Antigravity/Perplexity "
        "(predict + Enter/Send + clipboard/screenshot + Notification Center).",
        flush=True,
    )
    threading.Thread(
        target=_mac_event_tap_loop,
        args=(stop_event,),
        name="desktop-ai-mac-tap",
        daemon=True,
    ).start()

    def _mac_warmup() -> None:
        """Load AppKit / pasteboard / AX bindings now, not on the first Enter.

        The first masked send paid ~0.5–0.7 s for these imports (1.2 s total)."""
        t0 = time.monotonic()
        try:
            from AppKit import NSPasteboard, NSPasteboardTypeString  # type: ignore  # noqa: F401

            NSPasteboard.generalPasteboard().stringForType_(NSPasteboardTypeString)
        except Exception:
            pass
        try:
            import Quartz  # type: ignore

            Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        except Exception:
            pass
        try:
            from ApplicationServices import (  # type: ignore  # noqa: F401
                AXUIElementCopyAttributeValue,
                AXUIElementCopyElementAtPosition,
                AXUIElementCreateSystemWide,
            )
        except Exception:
            pass
        try:
            from agent_extension import full_mask_block_text, redact_prompt_text  # noqa: F401

            full_mask_block_text("warmup 000000")
        except Exception:
            pass
        print(f"[Gateway Guard] macOS send path warmed in {int((time.monotonic() - t0) * 1000)} ms", flush=True)

    threading.Thread(target=_mac_warmup, name="desktop-ai-mac-warmup", daemon=True).start()

    last = {
        "text": "",
        "predicted": "",
        "files": "",
        "app": "",
        "since": 0.0,
        "fw_at": 0.0,
        "fg_at": 0.0,
        "fg_desktop": False,
        "tab_at": 0.0,
        "clip_at": 0.0,
        "snip_at": 0.0,
        "app_name": "",
        "bundle_id": "",
        "fg_pid": 0,
        "pair": None,
        # Suppress Prompt PREDICT of leftover composer text when Claude/ChatGPT app is merely opened.
        "focus_key": "",
        "open_baseline": "",
    }
    while not stop_event.is_set():
        try:
            now = time.monotonic()
            if now - float(last.get("fg_at") or 0.0) >= 0.4:
                last["fg_at"] = now
                try:
                    app_name, bundle_id, fg_pid = _mac_frontmost_app_state()
                    pair = _mac_app_for_name(app_name, bundle_id, fg_pid)
                    last["app_name"] = app_name
                    last["bundle_id"] = bundle_id
                    last["fg_pid"] = fg_pid
                    last["pair"] = pair
                    last["fg_desktop"] = bool(
                        pair and _desktop_target_active(pair[0])
                    )
                except Exception:
                    last["fg_desktop"] = False
                    last["pair"] = None
                # AX tree only for the focused monitored AI app — others go back to normal speed.
                # Extension OFF browser on an AI Target Website also needs it (composer read at Enter).
                keep_pid = int(last.get("fg_pid") or 0) if last.get("fg_desktop") else 0
                if not keep_pid and not pair:
                    try:
                        bt_w = _mac_browser_target_for(
                            str(last.get("app_name") or ""),
                            str(last.get("bundle_id") or ""),
                            allow_osascript=False,
                        )
                        if bt_w and _browser_prompt_target(bt_w[0]):
                            keep_pid = int(last.get("fg_pid") or 0)
                            _mac_arm_electron_a11y(keep_pid)
                    except Exception:
                        pass
                try:
                    _mac_disarm_electron_a11y_except(keep_pid)
                except Exception:
                    pass
            active = bool(last.get("fg_desktop"))
            # Active AI app → snappy Enter/Send job + predict; idle → light CPU.
            poll_timeout = 0.08 if active else 0.75
            try:
                job = _mac_jobs.get(timeout=poll_timeout)
            except queue.Empty:
                job = None

            now = time.monotonic()
            if now - float(last.get("fw_at") or 0.0) >= 60.0:
                last["fw_at"] = now
                try:
                    enforce_desktop_proxy_path()
                except Exception:
                    pass

            # Mode B (extension OFF): refresh browser tab host cache via osascript in worker only.
            tab_gap = 0.6 if (not active and not _extension_live()) else 2.0
            if now - float(last.get("tab_at") or 0.0) >= tab_gap:
                last["tab_at"] = now
                try:
                    if not active and not _extension_live():
                        _mac_browser_host_cached(
                            str(last.get("bundle_id") or ""),
                            str(last.get("app_name") or ""),
                            allow_osascript=True,
                        )
                except Exception:
                    pass

            snip_gap = 0.5 if active else 1.5
            if now - float(last.get("snip_at") or 0.0) >= snip_gap:
                last["snip_at"] = now
                try:
                    pair_chk = last.get("pair")
                    if (
                        pair_chk
                        and _desktop_target_active(pair_chk[0])
                        and _screenshot_policy_applies(pair_chk[0])
                    ):
                        _close_snip_tools()
                except Exception:
                    pass

            if job is not None:
                if _mac_send_busy:
                    try:
                        _mac_jobs.put_nowait(job)
                    except Exception:
                        pass
                    time.sleep(0.05)
                    continue
                _mac_send_busy = True
                try:
                    kind = str(job[0] or "enter")
                    host = str(job[1] or "")
                    url = str(job[2] or "")
                    snap = str(job[3] or "") if len(job) > 3 else ""
                    point = job[4] if len(job) > 4 else None
                    job_mon = str(job[5] or "") if len(job) > 5 else ""
                    if not host:
                        continue
                    if kind == "send-click" and point and _mac_point_is_stop_control(int(point[0]), int(point[1])):
                        # Stop / Cancel generating sits where Send was — not a send.
                        _mac_post_click(int(point[0]), int(point[1]))
                        print(f"[Gateway Guard] macOS stop-click passed (not a send) | {host}", flush=True)
                        continue
                    global _mac_send_target_pid
                    try:
                        _mac_send_target_pid = int(_mac_focused_app_via_ax()[2] or 0)
                    except Exception:
                        _mac_send_target_pid = 0
                    allow = False
                    try:
                        allow = bool(
                            _mac_evaluate_send(host, url, snap, kind=kind, monitor=job_mon or None)
                        )
                    except Exception as exc:
                        print(
                            f"[Gateway Guard] macOS send handling failed (fail-closed): {exc}",
                            flush=True,
                        )
                        allow = False
                        try:
                            _notify(
                                "YP-Raksha",
                                "Security check failed. Prompt was blocked before send.",
                                modal=True,
                            )
                        except Exception:
                            pass
                    # Re-check right before replay: text typed/pasted after the policy
                    # check (or a partial first read) must never ride out unchecked.
                    for _recheck in range(2):
                        if not allow:
                            break
                        try:
                            live_now = (_mac_composer_text(host) or "").strip()
                        except Exception:
                            live_now = ""
                        if not live_now or not _usable_prompt(live_now):
                            break  # empty / same text as just evaluated (recently-sent guard)
                        print(
                            f"[Gateway Guard] macOS composer changed before send — re-check | {host} | chars={len(live_now)}",
                            flush=True,
                        )
                        try:
                            allow = bool(
                                _mac_evaluate_send(
                                    host, url, live_now, kind=kind, monitor=job_mon or None
                                )
                            )
                        except Exception:
                            allow = False
                    if allow and not _mac_target_still_focused("send replay"):
                        allow = False  # fail-closed: never press Send/Return in another app
                    if allow:
                        try:
                            _mac_key_ring_clear()
                        except Exception:
                            pass
                        if kind == "send-click":
                            if point and len(point) >= 2:
                                _mac_post_click(int(point[0]), int(point[1]))
                        else:
                            _mac_post_return_key()
                finally:
                    _mac_send_busy = False
                    _mac_send_target_pid = 0
                continue

            if not active:
                last["text"] = ""
                last["predicted"] = ""
                last["files"] = ""
                last["app"] = ""
                last["focus_key"] = ""
                last["open_baseline"] = ""
                continue

            app_name = str(last.get("app_name") or "")
            fg_pid = int(last.get("fg_pid") or 0)
            pair = last.get("pair")
            if not pair:
                continue
            host, url = pair

            clip_gap = 0.3 if active else 1.2
            if now - float(last.get("clip_at") or 0.0) >= clip_gap:
                last["clip_at"] = now
                try:
                    _mac_scrub_ui_clipboard_copies()
                except Exception:
                    pass

            try:
                from agent_extension import blocked_hosts, host_monitored

                clean_h = _normalize_dom(host)
                b_hosts = blocked_hosts()
                if host_monitored(clean_h, b_hosts) or host_monitored(host, b_hosts):
                    now_b = time.monotonic()
                    key_b = f"mac_blocked_app|{clean_h}"
                    if now_b - float(last.get(key_b) or 0.0) > 15.0:
                        last[key_b] = now_b
                        _notify(
                            "Application Blocked by YP-Raksha",
                            f"Access to {clean_h} is blocked by your organization's security policy.",
                            modal=True,
                            timeout_ms=4000,
                        )
                    continue
            except Exception:
                pass

            # Wake Electron AX for every desktop AI host (ChatGPT/Claude/Gemini/…).
            try:
                _mac_arm_electron_a11y(fg_pid)
                _mac_refresh_send_rects(fg_pid)
            except Exception:
                pass
            # Sticky Monitor=App while desktop AI is focused.
            try:
                from guard_platform import mark_desktop_monitor_active

                mark_desktop_monitor_active(host)
            except Exception:
                pass
            try:
                text = _mac_composer_text(host) or ""
            except Exception:
                text = ""
            # Prefer live typed buffer when AX is still empty (Copilot/ChatGPT first focus).
            if not text:
                try:
                    typed_only = (typed_prompt(host) or "").strip()
                    if typed_only and _usable_prompt(typed_only) and not _is_placeholder_prompt(typed_only):
                        text = typed_only
                except Exception:
                    pass
            if text:
                _mac_polled_text[host] = (text, time.monotonic())
            try:
                file_labels = _mac_focused_files()
                _mac_files_cache["at"] = time.monotonic()
                _mac_files_cache["host"] = host
                _mac_files_cache["labels"] = list(file_labels or [])
            except Exception:
                file_labels = []
            files_key = "|".join(file_labels)
            now = time.monotonic()
            focus_key = f"{app_name}|{host}|{fg_pid}"
            if focus_key != str(last.get("focus_key") or ""):
                # Warm the send path for this app (AX + rect cache) before the first Enter.
                try:
                    _mac_refresh_send_rects(fg_pid)
                except Exception:
                    pass
                # App just focused / opened: snapshot composer. Do NOT predict leftover draft.
                # Empty baseline must NOT block msg1 — user typing after open is a new prompt.
                last["focus_key"] = focus_key
                last["open_baseline"] = text if text else ""
                last["text"] = text
                last["predicted"] = text if text else ""
                last["since"] = now
                last["app"] = app_name
            elif text and text != last.get("text"):
                last["text"] = text
                last["since"] = now
                last["app"] = app_name
            # Predict after a short typing pause. Allowed partials are NOT logged (Send
            # writes the one full-text row), so a tight settle is safe and keeps Block/Warn
            # ahead of Enter / Send / Submit on ChatGPT / Copilot / Claude / Gemini.
            # Skip text that was already in the composer when the app gained focus.
            predict_settle = 0.08 if _is_primary_desktop_chat_host(host) else 0.18
            # Text Guard itself just masked/sent (XXXXXX) is not a new user prompt — no
            # predict row / popup for it (was logging "XXXXXX Allowed" noise).
            if text and _mac_recently_sent(host, text):
                last["predicted"] = text
            if text:
                # Leftover Guard mask ("XXXXXX") still in the composer, or old mask + new typing.
                try:
                    _got_ls = _last_sent_prompt.get(host)
                    if (
                        _got_ls
                        and "XXX" in (_got_ls[0] or "")
                        and time.monotonic() - float(_got_ls[1]) < _MASK_RESIDUE_WINDOW
                        and text.strip() == (_got_ls[0] or "").strip()
                    ):
                        last["predicted"] = text
                except Exception:
                    pass
                text = _strip_masked_residue(host, text)
                try:
                    repaired = _repair_truncated_with_key_ring(text, host=host)
                    if repaired and len(repaired) > len(text or ""):
                        text = repaired
                except Exception:
                    pass
            if (
                text
                and text != last.get("open_baseline")
                and text != last.get("predicted")
                and now - float(last.get("since") or 0) >= predict_settle
            ):
                last["predicted"] = text
                try:
                    from guard_platform import mark_desktop_monitor_active

                    mark_desktop_monitor_active(host)
                except Exception:
                    pass
                try:
                    decision = _check(host, url, text, eval_only=True) or {}
                    action = str(decision.get("action") or "Allowed")
                    notice_key = f"{action.lower()}|{text[:120]}"
                    already_warned = str(last.get("warned") or "") == notice_key
                    # Allowed partials (typing pauses) are NOT logged: the Send itself writes
                    # the one full-text row. Only Blocked/Redacted/Warned early rows are kept.
                    if action.lower() != "allowed":
                        try:
                            write_prompt_log("PROMPT PREDICT", url, text, action=action)
                        except Exception:
                            pass
                    if _is_block_decision(decision):
                        msg = str(
                            decision.get("message")
                            or "This prompt is blocked by company security policy."
                        )
                        try:
                            sync_desktop_send_visual_lock(
                                host,
                                prompt_blocked=True,
                                reason=str(decision.get("rule") or "Security Policy"),
                            )
                        except Exception:
                            pass
                        if not already_warned:
                            last["warned"] = notice_key
                            try:
                                _notify(
                                    str(decision.get("rule") or "Blocked"),
                                    msg,
                                    modal=False,
                                    timeout_ms=3000,
                                )
                            except Exception:
                                pass
                    else:
                        try:
                            sync_desktop_send_visual_lock(
                                host, prompt_blocked=False, file_blocked=False
                            )
                        except Exception:
                            pass
                        if action.lower() in ("warned", "warn", "alert"):
                            msg = str(
                                decision.get("message")
                                or "Warning: This prompt contains restricted content."
                            )
                            if not already_warned:
                                last["warned"] = notice_key
                                try:
                                    _notify(
                                        str(decision.get("rule") or "Security Warning"),
                                        msg,
                                        modal=False,
                                        timeout_ms=3000,
                                        send_dialog=True,
                                    )
                                except Exception:
                                    pass
                        elif action.lower() in ("redacted", "redact"):
                            msg = str(
                                decision.get("message")
                                or "Sensitive details will be hidden before send."
                            )
                            if not already_warned:
                                last["warned"] = notice_key
                                try:
                                    _notify(
                                        str(decision.get("rule") or "Sensitive Data Detected"),
                                        msg,
                                        modal=False,
                                        send_dialog=True,
                                        timeout_ms=3000,
                                    )
                                except Exception:
                                    pass
                        else:
                            last["warned"] = ""
                    # Admin row only when predict FOUND something; Allowed text is logged
                    # once, in full, by the Send row.
                    if action.lower() not in ("allowed", "allow", ""):
                        try:
                            _publish_prompt_predict_log(
                                host,
                                url,
                                text,
                                action=action,
                                rule=str(decision.get("rule") or ""),
                            )
                        except Exception:
                            pass
                except Exception as exc:
                    print(f"[Gateway Guard] macOS desktop predict failed: {exc}", flush=True)
            try:
                refresh_desktop_send_visual_lock(host)
            except Exception:
                pass
            if files_key and files_key != last.get("files"):
                last["files"] = files_key
                for label in file_labels:
                    try:
                        name = os.path.basename(label) if label else label
                        if not name:
                            continue
                        size = 0
                        try:
                            if label and os.path.isfile(label):
                                size = os.path.getsize(label)
                        except Exception:
                            size = 0
                        write_prompt_log("FILE PREDICT", url, name)
                        meta = [{"name": name, "path": label, "size": size}]
                        decision = _check(host, url, f"(file) {name}", eval_only=True, files=meta) or {}
                        action = str(decision.get("action") or "Allowed")
                        write_prompt_log("FILE PREDICT", url, name, action=action)
                        if _is_block_decision(decision):
                            sync_desktop_send_visual_lock(
                                host,
                                file_blocked=True,
                                reason=str(decision.get("rule") or "File Security Policy"),
                            )
                            _notify(
                                str(decision.get("rule") or "File Blocked"),
                                str(decision.get("message") or f"File blocked: {name}"),
                                modal=True,
                                timeout_ms=5000,
                            )
                        elif action.lower() in ("warned", "warn", "alert"):
                            _notify(
                                str(decision.get("rule") or "File Warning"),
                                str(decision.get("message") or f"Warning: {name}"),
                                modal=True,
                                timeout_ms=5000,
                            )
                    except Exception as exc:
                        print(f"[Gateway Guard] macOS file predict failed: {exc}", flush=True)
            if not files_key and last.get("files"):
                last["files"] = ""
                try:
                    sync_desktop_send_visual_lock(host, prompt_blocked=False, file_blocked=False)
                except Exception:
                    pass
        except Exception as exc:
            print(f"[Gateway Guard] macOS desktop guard loop: {exc}", flush=True)
    # Guard stopping → leave no Electron app with the AX tree forced on.
    try:
        _mac_disarm_electron_a11y_except(0)
    except Exception:
        pass


def start_desktop_ai_guard(stop_event: threading.Event) -> None:
    """Start ChatGPT/Claude/… pre-send watcher (Windows hooks) or macOS Accessibility + event tap."""
    global _stop_event
    if _stop_event is not None:
        return
    if IS_WIN:
        if not windll:
            print("[Gateway Guard] Desktop AI guard unavailable (no windll).")
            return
        _stop_event = stop_event
        threading.Thread(target=_hook_loop, name="desktop-ai-hook", daemon=True).start()
        threading.Thread(target=_worker, args=(stop_event,), name="desktop-ai-worker", daemon=True).start()

        def _join() -> None:
            stop_event.wait()
            if _hook_thread_id and windll:
                windll.user32.PostThreadMessageW(_hook_thread_id, _WM_QUIT, 0, 0)
            clear_desktop_proxy_path()

        threading.Thread(target=_join, name="desktop-ai-stop", daemon=True).start()
        return
    if IS_MAC:
        _stop_event = stop_event
        threading.Thread(target=_mac_worker, args=(stop_event,), name="desktop-ai-mac", daemon=True).start()

        def _join_mac() -> None:
            stop_event.wait()
            clear_desktop_proxy_path()

        threading.Thread(target=_join_mac, name="desktop-ai-mac-stop", daemon=True).start()
        return


def stop_desktop_ai_guard() -> None:
    """Remove the desktop-app firewall / PAC reinforce state. Watcher exits with the agent."""
    try:
        clear_desktop_proxy_path()
    except Exception as exc:
        print(f"[Gateway Guard] Desktop proxy path cleanup: {exc}")


def _configure_ctypes() -> None:
    if not IS_WIN or not windll:
        return
    windll.ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, POINTER(GUID)]
    windll.ole32.CLSIDFromString.restype = HRESULT
    windll.ole32.CoInitializeEx.argtypes = [c_void_p, wintypes.DWORD]
    windll.ole32.CoInitializeEx.restype = HRESULT
    windll.ole32.CoCreateInstance.argtypes = [
        POINTER(GUID),
        c_void_p,
        wintypes.DWORD,
        POINTER(GUID),
        POINTER(c_void_p),
    ]
    windll.ole32.CoCreateInstance.restype = HRESULT
    windll.oleaut32.VariantInit.argtypes = [POINTER(VARIANT)]
    windll.oleaut32.VariantClear.argtypes = [POINTER(VARIANT)]
    windll.oleaut32.SysFreeString.argtypes = [c_void_p]
    windll.oleaut32.SysAllocString.argtypes = [wintypes.LPCWSTR]
    windll.oleaut32.SysAllocString.restype = c_void_p
    windll.kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    windll.kernel32.OpenProcess.restype = wintypes.HANDLE
    windll.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    windll.kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        POINTER(wintypes.DWORD),
    ]
    windll.kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    windll.kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    windll.kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
    windll.kernel32.Process32NextW.argtypes = [wintypes.HANDLE, POINTER(PROCESSENTRY32W)]
    windll.user32.GetForegroundWindow.restype = wintypes.HWND
    windll.user32.GetDlgItem.argtypes = [wintypes.HWND, c_int]
    windll.user32.GetDlgItem.restype = wintypes.HWND
    windll.user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, c_int]
    windll.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, c_int]
    windll.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]
    windll.user32.CallNextHookEx.argtypes = [c_void_p, c_int, wintypes.WPARAM, wintypes.LPARAM]
    windll.user32.CallNextHookEx.restype = c_longlong
    windll.user32.SetWindowsHookExW.restype = c_void_p
    windll.user32.UnhookWindowsHookEx.argtypes = [c_void_p]
    windll.user32.GetMessageW.argtypes = [POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    windll.user32.SendInput.argtypes = [wintypes.UINT, POINTER(INPUT), c_int]
    windll.user32.OpenClipboard.argtypes = [wintypes.HWND]
    windll.user32.OpenClipboard.restype = wintypes.BOOL
    windll.user32.GetClipboardData.argtypes = [wintypes.UINT]
    windll.user32.GetClipboardData.restype = wintypes.HANDLE
    windll.user32.CloseClipboard.restype = wintypes.BOOL
    windll.kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
    windll.kernel32.GlobalLock.restype = c_void_p
    windll.kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    windll.user32.GetKeyboardState.argtypes = [POINTER(wintypes.BYTE)]
    windll.user32.ToUnicode.argtypes = [
        wintypes.UINT,
        wintypes.UINT,
        POINTER(wintypes.BYTE),
        wintypes.LPWSTR,
        c_int,
        wintypes.UINT,
    ]
    windll.user32.ToUnicode.restype = c_int
    windll.kernel32.Process32FirstW.restype = wintypes.BOOL
    windll.kernel32.Process32NextW.restype = wintypes.BOOL
    windll.user32.GetSystemMetrics.argtypes = [c_int]


if IS_WIN:
    _configure_ctypes()

if __name__ == "__main__":
    import signal
    stop = threading.Event()
    def sig_handler(s, f):
        stop.set()
    signal.signal(signal.SIGINT, sig_handler)
    signal.signal(signal.SIGTERM, sig_handler)
    print("=" * 60)
    print(" [YP Raksha] Desktop App AI Guard Standalone Monitor")
    print(" Watching ChatGPT/Claude/Gemini/Copilot/DeepSeek/Perplexity desktop apps...")
    print("=" * 60)
    start_desktop_ai_guard(stop)
    try:
        while not stop.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        stop.set()
    stop_desktop_ai_guard()

