"""Desktop AI apps: proxy-path enforcement only.

ChatGPT / Claude / Gemini / Copilot desktop prompts and files are predicted ONLY by
the Guard MitM proxy. There is no keyboard hook, event tap, Accessibility/UIA
composer reading or keystroke prediction here. This module only:

- keeps those apps on the Guard proxy (Windows direct-443 firewall, macOS PAC + CA)
- shows Guard notices (used by the proxy / PAC server)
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
    desktop_ai_windows_apps,
    desktop_ai_mac_bundles,
    desktop_ai_host_aliases,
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

if IS_WIN:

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
    PROCESSENTRY32W = object  # type: ignore

# NOTE: never re-assign the ctypes names above to None here — that silently
# disabled every Windows desktop-app check (foreground window, titles, popups).
_DESKTOP_APPS = dict(DESKTOP_AI_WIN_EXES)


_RULE_PREFIX = "YP-Raksha desktop "


_CREATE_NO_WINDOW = 0x08000000


_firewall_denied = False


_coverage_gap_logged: tuple = ()


_active_rule_names: set[str] = set()


_DESKTOP_HOST_ALIAS_GROUPS: tuple[frozenset[str], ...] = (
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
        "my.microsoftpersonalcontent.com",
        "microsoftpersonalcontent.com",
        "sharepoint.com",
    }),
)


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


_TH32CS_SNAPPROCESS = 0x00000002


_pid_names: dict[int, str] = {}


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
    """Meaningful labels from a Target host (e.g. chat.example.com → example, chat.example.com)."""
    tn = _normalize_dom(host)
    if not tn:
        return []
    labels = [tn]
    for p in tn.split("."):
        if p and p not in _GENERIC_DOMAIN_LABELS and len(p) >= 3 and p not in labels:
            labels.append(p)
    return labels


def _desktop_host_candidates(host: str) -> set[str]:
    """Expand catalog/API hosts to admin Target aliases (www + family groups)."""
    primary = _normalize_dom(host)
    out: set[str] = set()
    if primary:
        out.add(primary)
        out.update(desktop_ai_host_aliases(primary))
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
    return None


def _apps_monitor_match_text(text: str) -> tuple[str, str] | None:
    """Map window title / exe stem / platform label → Apps Monitor Target (host, url).

    Any URL added under Target Websites with Apps Monitor ON is eligible — not only
    the hardcoded ChatGPT/Claude/Gemini/Copilot list.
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
    dynamic_pair = desktop_ai_windows_apps().get(base)
    if dynamic_pair:
        hit = _require_apps_monitor(dynamic_pair)
        if hit:
            return hit
    h = 0
    title = ""
    try:
        h = hwnd or (windll.user32.GetForegroundWindow() if IS_WIN else 0)
        title = _window_title(h) if h else ""
    except Exception:
        title = ""

    # 1. Exact map in _DESKTOP_APPS (still requires Apps Monitor ON for that host).
    # If catalog host ≠ Target URL, fall through to title/stem match.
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


_last_notify_time: dict[str, float] = {}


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


_mac_hud_lock = threading.Lock()


def _notice_kind(title: str, message: str) -> str:
    """block=red | redact=blue | warn=yellow — one colour per outcome, every app/site."""
    try:
        from guard_platform import guard_popup_color_kind

        return guard_popup_color_kind(title, message)
    except Exception:
        t = (title or "").lower()
        if "redact" in t and "fail" not in t:
            return "redact"
        if "warn" in t:
            return "warn"
        return "block"


def _mac_show_hud(title: str, message: str, kind: str, t_ms: int = 0) -> bool:
    """YP-Raksha toast (Mac + Windows) — same format/colours/OK+✕ for every app/site.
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
    host: str = "",
) -> None:
    """Native alert — same model on Windows and macOS.

    Windows: MessageBoxTimeoutW (icon + timeout + optional owner HWND).
    macOS: timed display dialog (same title/body/timeout/icon rules).

    Only show when the Target site tab or matching desktop AI app is frontmost —
    background MitM traffic must not toast.
    """
    try:
        from guard_platform import guard_popups_enabled

        if not guard_popups_enabled():
            return
    except Exception:
        pass
    try:
        if not should_show_guard_notice(host):
            return
    except Exception:
        # Fail closed on notice (no toast) if focus check fails.
        return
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

    # Colour from title (Redacted=blue, Warning=yellow, Blocked=red) — never body keywords.
    tone = _notice_kind(safe_title, message)
    is_block = tone == "block"
    try:
        from guard_platform import GUARD_POPUP_SECONDS

        _default_ms = int(max(1.0, float(GUARD_POPUP_SECONDS)) * 1000)
    except Exception:
        _default_ms = 4000
    try:
        t_ms = int(timeout_ms) if timeout_ms and int(timeout_ms) > 0 else _default_ms
    except Exception:
        t_ms = _default_ms

    # Shared Mac+Windows toast: same title/body/OK+✕/4s/colours.
    if _mac_show_hud(safe_title, message, tone, t_ms):
        return

    if IS_MAC:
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

    # Fallback MessageBox only if WinForms HUD failed: error / warning / info by tone.
    icon_flag = {"block": 0x10, "warn": 0x30, "redact": 0x40}.get(tone, 0x10)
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
    Includes catalog↔Target family aliases (www + sticky groups).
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
    """True when Guard must extract+rule-check files for a **browser tab** on this host.

    Browser Monitor (Target Website) only — Apps Monitor does not arm browser tabs.
    Desktop apps use ``_desktop_target_active`` separately.
    """
    return bool(_browser_site_in_targets(host))


_BROWSER_EXES = frozenset({
    "chrome.exe", "msedge.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
    "firefox.exe", "chromium.exe", "arc.exe", "yandex.exe", "browser.exe", "iexplore.exe",
})


_GA_ROOT = 2


_browser_tab: dict[int, tuple[str, float]] = {}  # root hwnd -> (host, monotonic ts)


_browser_tab_lock = threading.Lock()


_ext_live_cache: tuple[float, bool] = (0.0, False)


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


def _browser_tab_host(hwnd: int) -> str:
    with _browser_tab_lock:
        ent = _browser_tab.get(_root_hwnd(hwnd))
    return ent[0] if ent else ""


_proxy_listen_cache: dict = {"at": 0.0, "ok": False}


def _proxy_listening() -> bool:
    """True when the Guard MitM proxy accepts connections (3 s cache, never raises)."""
    now = time.monotonic()
    if now - float(_proxy_listen_cache.get("at") or 0) < 3.0:
        return bool(_proxy_listen_cache.get("ok"))
    ok = False
    try:
        import socket

        # Must match GATEWAY_PROXY_ADDR from .env / synced config — never a baked-in default port.
        # A wrong port makes policy refresh think MitM is down and PAC fail-opens
        # forever (Prompt Logs + Search Logs stay empty).
        try:
            from agent_config import proxy_listen_port

            port = int(proxy_listen_port())
        except Exception:
            try:
                from agent_config import PROXY_ADDR

                port = int(str(PROXY_ADDR or "").rsplit(":", 1)[-1])
            except Exception:
                port = 0
        if not (1 <= int(port or 0) <= 65535):
            _proxy_listen_cache["at"] = now
            _proxy_listen_cache["ok"] = False
            return False
        with socket.create_connection(("127.0.0.1", port), timeout=0.35):
            ok = True
    except Exception:
        ok = False
    _proxy_listen_cache["at"] = now
    _proxy_listen_cache["ok"] = ok
    return ok


def _browser_site_in_targets(host: str) -> bool:
    """Admin Target Website only (no 'any DLP rule → every site' shortcut used for apps)."""
    try:
        from agent_extension import host_monitored, monitored_hosts

        return bool(host_monitored(_normalize_dom(host), list(monitored_hosts() or [])))
    except Exception:
        return False


def _browser_target_for(basename: str, hwnd: int) -> tuple[str, str] | None:
    """(host, url) when extension OFF and the tab is a Target (Browser Monitor OR Apps Monitor)."""
    if not _is_browser_exe(basename) or _extension_live():
        return None
    host = _browser_tab_host(hwnd)
    if not host or not _file_dlp_active(host):
        return None
    return host, f"https://{host}/"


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
            want = base in desktop_ai_windows_apps()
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
    # Custom apps can register their executable under Windows App Paths.
    if IS_WIN:
        try:
            import winreg

            for exe in desktop_ai_windows_apps():
                for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                    for view in (0, winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                        try:
                            with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}", 0, winreg.KEY_READ | view) as key:
                                candidate = str(winreg.QueryValueEx(key, "")[0]).strip().strip('"')
                            if os.path.basename(candidate).lower() == exe and os.path.isfile(candidate):
                                seeds.append(candidate)
                        except OSError:
                            continue
        except ImportError:
            pass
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
                                )
                            )
                        ]
                    continue
            for filename in files:
                if filename.lower() in desktop_ai_windows_apps():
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
        # Official Gemini desktop (gemini.google/desktop): /Applications/Gemini.app
        ("Gemini", "/Applications/Gemini.app/Contents/MacOS/Gemini"),
        ("Gemini", os.path.join(home, "Applications/Gemini.app/Contents/MacOS/Gemini")),
        ("Gemini", "/Applications/Google Gemini.app/Contents/MacOS/Google Gemini"),
        ("Gemini", os.path.join(home, "Applications/Google Gemini.app/Contents/MacOS/Google Gemini")),
        # Legacy Gemini Ask / Google Ask names (older builds)
        ("Gemini", "/Applications/Gemini Ask.app/Contents/MacOS/Gemini Ask"),
        ("Gemini", "/Applications/Google Ask.app/Contents/MacOS/Google Ask"),
        ("Gemini", os.path.join(home, "Applications/Gemini Ask.app/Contents/MacOS/Gemini Ask")),
        ("Google Ask", "/Applications/Google Ask.app/Contents/MacOS/Google Ask"),
        ("Google Ask", "/Applications/Ask Google.app/Contents/MacOS/Ask Google"),
        ("Google Ask", os.path.join(home, "Applications/Google Ask.app/Contents/MacOS/Google Ask")),
        ("Copilot", "/Applications/Copilot.app/Contents/MacOS/Copilot"),
        ("Copilot", "/Applications/Microsoft Copilot.app/Contents/MacOS/Microsoft Copilot"),
        ("Copilot", os.path.join(home, "Applications/Copilot.app/Contents/MacOS/Copilot")),
        ("Copilot", os.path.join(home, "Applications/Microsoft Copilot.app/Contents/MacOS/Microsoft Copilot")),
    ]
    found: dict[str, str] = {}
    for name, path in seeds:
        if name in found:
            continue
        if os.path.isfile(path) and os.access(path, os.X_OK):
            found[name] = path
    return found


def _strip_ide_firewall_rules() -> None:
    """Remove leftover *443 blocks on Claude Code (older Guard builds).

    Claude Code must keep DIRECT 443 for OAuth/API — otherwise dial tcp …:443
    i/o timeout / certificate errors.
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

    Connections to the local Guard proxy (GATEWAY_PROXY_ADDR, e.g. 18104) stay open.
    The proxy process itself is a different program and can still reach the sites.

    Rule: Target domain added + Apps Monitor ON → EXE forced through Guard PROXY
    (PAC + 443 block). Apps Monitor OFF → no 443 block (app goes DIRECT, no MitM/cert).

    IDE shells (Claude Code) are NEVER 443-blocked —
    their OAuth + product APIs must stay DIRECT; Apps Monitor still recognizes them.
    """
    global _firewall_denied, _coverage_gap_logged
    # Target Apps ON → arm HTTPS_PROXY (apps that ignore PAC); all OFF → clear it. No-op when unchanged.
    try:
        from guard_platform import set_desktop_http_proxy_env

        set_desktop_http_proxy_env(True)
    except Exception:
        pass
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
    # Always drop IDE 443 rules first (fixes leftover Code Assist timeouts from old builds).
    try:
        _strip_ide_firewall_rules()
    except Exception:
        pass
    # EXEs whose mapped host has Apps Monitor ON **or** Target Apps Block (block_app) ON.
    # Block alone must still kill direct 443 egress (full block via MitM 403).
    try:
        from agent_extension import apps_monitor_hosts, host_monitored
        from agent_extension import blocked_app_hosts as blocked_hosts  # app lock only, not website Block
        DESKTOP_AI_WIN_EXES = desktop_ai_windows_apps()
    except Exception:
        apps_monitor_hosts = lambda: []  # type: ignore
        blocked_hosts = lambda: []  # type: ignore
        host_monitored = lambda h, d: False  # type: ignore
        DESKTOP_AI_WIN_EXES = {}  # type: ignore
    a_hosts = list(apps_monitor_hosts() or [])
    b_hosts = list(blocked_hosts() or [])
    allowed = {b.lower() for b in desktop_ai_firewall_basenames()}
    paths: dict[str, str] = {}
    for basename, path in _installed_desktop_exes().items():
        bl = basename.lower()
        if bl not in allowed or bl in DESKTOP_AI_IDE_EXES:
            continue
        pair = DESKTOP_AI_WIN_EXES.get(bl) or DESKTOP_AI_WIN_EXES.get(basename)
        host = (pair[0] if pair else "") or ""
        monitored = bool(host) and (
            host_monitored(host, a_hosts) or host_monitored(host, b_hosts)
        )
        if not monitored:
            # Apps Monitor OFF + not Blocked → clear leftover 443 block.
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
        watched = set(a_hosts) | set(b_hosts)
        gaps = tuple(sorted(h for h in watched if h in mapped and h not in covered_hosts))
        if gaps != _coverage_gap_logged:
            _coverage_gap_logged = gaps
            if gaps:
                print(
                    "[Gateway Guard WARNING] Apps Monitor/Block ON but no installed desktop app to block "
                    "(443 not applied, system proxy only): " + ", ".join(gaps)
                )
    except Exception as exc:
        print(f"[Gateway Guard WARNING] Desktop 443 coverage check failed: {exc}")

    for basename in list(_applied_paths):
        if basename not in paths:
            for protocol in ("TCP", "UDP"):
                name = _rule_name(basename, protocol)
                _netsh(["advfirewall", "firewall", "delete", "rule", f"name={name}"])
                _active_rule_names.discard(name)
            _applied_paths.pop(basename, None)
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
            "[Gateway Guard] Apps Monitor/Block ON → desktop apps forced through Guard proxy (443 blocked): "
            + ", ".join(sorted(paths))
            + " | IDE shells keep DIRECT 443 | OFF apps stay DIRECT (no cert errors)"
        )


_mac_ca_env_armed_at = 0.0


_mac_health_state: tuple = ()


_mac_ca_trust_cache: dict = {"at": 0.0, "ok": False}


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

    Prompt + file predict run only in the Guard proxy. True per-binary 443 block needs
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
        from agent_pac_orchestration import ensure_pac_still_on

        # The URL in use, with its ?v=. A URL of its own here made this check and the heartbeat
        # overwrite each other, and browsers re-read the proxy every time.
        ensure_pac_still_on(silent=True)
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
            "[Gateway Guard] macOS desktop AI apps under PAC + CA env (proxy-only predict): "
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


# Wire hosts that belong to one desktop app (prompt goes to a different host than the app).
_NOTICE_HOST_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("chatgpt.com", "chat.openai.com", "openai.com", "oaiusercontent.com"),
    ("claude.ai", "anthropic.com", "claude.com"),
    ("gemini.google.com", "bard.google.com", "generativelanguage.googleapis.com",
     "clients6.google.com", "googleapis.com"),
    ("copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com", "sydney.bing.com",
     "substrate.office.com", "edgeservices.bing.com", "bing.com", "m365copilotapp.svc.cloud.microsoft",
     "svc.cloud.microsoft", "cloud.microsoft"),
)


def _host_in(h: str, base: str) -> bool:
    return h == base or h.endswith("." + base)


def _same_app_family(host: str, app_host: str) -> bool:
    h = _normalize_dom(host)
    a = _normalize_dom(app_host)
    if not h or not a:
        return True
    if _host_in(h, a) or _host_in(a, h):
        return True
    for fam in _NOTICE_HOST_FAMILIES:
        if any(_host_in(h, d) for d in fam) and any(_host_in(a, d) for d in fam):
            return True
    return False


def _mac_front_app() -> tuple[str, str, int]:
    """(name, bundle_id, pid) of the app owning the top on-screen window. Never raises.

    Quartz window list needs no Accessibility / Automation permission.
    """
    if not IS_MAC:
        return "", "", 0
    pid = 0
    name = ""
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
            owner = str(w.get("kCGWindowOwnerName") or "")
            if owner in ("YP_Raksha", "YP-Raksha", "Window Server", "Dock"):
                continue
            pid = int(w.get("kCGWindowOwnerPID") or 0)
            name = owner
            break
    except Exception:
        pass
    bid = ""
    if pid:
        try:
            from AppKit import NSRunningApplication  # type: ignore

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if app is not None:
                bid = str(app.bundleIdentifier() or "")
                name = str(app.localizedName() or name)
        except Exception:
            pass
    return name, bid, pid


_DESKTOP_MAC_APPS = dict(DESKTOP_AI_MAC_APPS)
_DESKTOP_MAC_BUNDLES = dict(DESKTOP_AI_MAC_BUNDLE_IDS)
_MAC_BROWSER_TOKENS = ("safari", "chrome", "edge", "brave", "firefox", "opera", "vivaldi", "arc", "orion")


def _mac_desktop_app_host(name: str, bid: str) -> str:
    """Catalog host for a macOS desktop AI / IDE app, else ''."""
    low_n = (name or "").lower()
    bundles = desktop_ai_mac_bundles()
    if (bid or "").strip().lower() in bundles:
        return str(bundles[(bid or "").strip().lower()][0])
    if any(re.search(r"\b" + re.escape(t) + r"\b", low_n) for t in _MAC_BROWSER_TOKENS):
        return ""
    if name in _DESKTOP_MAC_APPS:
        return str(_DESKTOP_MAC_APPS[name][0])
    low_b = (bid or "").lower()
    if "anthropic" in low_b or low_n.startswith("claude"):
        return "claude.ai"
    if "openai" in low_b or low_n.startswith("chatgpt") or low_n == "codex":
        return "chatgpt.com"
    if "copilot" in low_b or "copilot" in low_n:
        return "copilot.microsoft.com"
    if "gemini" in low_b or "gemini" in low_n:
        return "gemini.google.com"
    return ""


def should_show_guard_notice(host: str = "") -> bool:
    """True only when the Target site tab OR matching desktop AI app is frontmost.

    Notifications must not appear for background traffic / unfocused apps.
    """
    try:
        if IS_MAC:
            name, bid, _pid = _mac_front_app()
            if not (name or bid):
                return False
            app_host = _mac_desktop_app_host(name, bid)
            if app_host:
                return _same_app_family(host or "", app_host)
            if any(t in (name or "").lower() for t in _MAC_BROWSER_TOKENS):
                # Extension ON: in-page UI owns alerts. OFF: proxy toast is the only warning.
                return not _extension_live()
            return False
        basename, hwnd = _foreground()
        if not basename:
            return False
        pair = desktop_app_for_process(basename, hwnd)
        if pair:
            if not (host or "").strip():
                return True
            return _same_app_family(host, str(pair[0] or ""))
        if _is_browser_exe(basename):
            th = _browser_target_for(basename, hwnd) if not _extension_live() else None
            # Extension ON: in-page UI owns alerts — MitM toast should not fire.
            if _extension_live():
                return False
            if not th:
                return False
            if not (host or "").strip():
                return True
            h = _normalize_dom(host)
            t = _normalize_dom(str(th))
            return bool(h and t and (h == t or h.endswith("." + t) or t.endswith("." + h)))
    except Exception:
        return False
    return False


_stop_event: threading.Event | None = None


def _proxy_path_loop(stop_event: threading.Event) -> None:
    """Re-arm the desktop proxy path every 60 s (firewall / PAC / CA)."""
    while not stop_event.is_set():
        try:
            enforce_desktop_proxy_path()
        except Exception as exc:
            print(f"[Gateway Guard] Desktop proxy path: {exc}", flush=True)
        stop_event.wait(60.0)
    clear_desktop_proxy_path()


def _running_desktop_hosts() -> set[str]:
    """Hosts for AI desktop apps that are running right now (Win + Mac)."""
    hosts: set[str] = set()
    try:
        if IS_WIN:
            for exe in (_running_desktop_exes() or {}):
                pair = desktop_ai_windows_apps().get(str(exe).lower())
                if pair and pair[0]:
                    hosts.add(str(pair[0]).strip().lower())
        elif IS_MAC:
            import subprocess
            import plistlib

            out = subprocess.run(
                ["ps", "-axo", "comm="],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            names = {(ln or "").strip().lower() for ln in (out.stdout or "").splitlines() if ln.strip()}
            # Resolve running custom apps by their bundle ID as well as their name.
            for line in (out.stdout or "").splitlines():
                if ".app/Contents/" not in line:
                    continue
                bundle = line.split(".app/Contents/", 1)[0] + ".app"
                try:
                    with open(os.path.join(bundle, "Contents", "Info.plist"), "rb") as f:
                        bid = str(plistlib.load(f).get("CFBundleIdentifier") or "")
                    pair = desktop_ai_mac_bundles().get(bid.lower())
                    if pair:
                        hosts.add(pair[0].lower())
                except (OSError, ValueError, plistlib.InvalidFileException):
                    continue
            for app_name, pair in (_DESKTOP_MAC_APPS or {}).items():
                key = str(app_name or "").strip().lower()
                if key and any(key in n or n.endswith(key) for n in names):
                    if pair and pair[0]:
                        hosts.add(str(pair[0]).strip().lower())
            for _bid, pair in (_DESKTOP_MAC_BUNDLES or {}).items():
                if pair and pair[0]:
                    # Bundle presence is checked via app name map above; skip extras.
                    pass
    except Exception:
        return hosts
    return hosts


def _desktop_app_cache_loop(stop_event: threading.Event) -> None:
    """When a desktop AI app exits, wipe its leftover prompt/file caches."""
    prev: set[str] = set()
    while not stop_event.is_set():
        try:
            cur = _running_desktop_hosts()
            for host in sorted(prev - cur):
                try:
                    from agent_site_cache import note_app_closed

                    note_app_closed(host)
                except Exception:
                    pass
            prev = cur
        except Exception:
            pass
        stop_event.wait(3.0)


def start_desktop_ai_guard(stop_event: threading.Event) -> None:
    """Keep desktop AI apps on the Guard proxy. Prediction happens only in the proxy."""
    global _stop_event
    if _stop_event is not None:
        return
    if not (IS_WIN or IS_MAC):
        return
    _stop_event = stop_event
    threading.Thread(target=_proxy_path_loop, args=(stop_event,), name="desktop-ai-proxy-path", daemon=True).start()
    threading.Thread(
        target=_desktop_app_cache_loop, args=(stop_event,), name="desktop-ai-cache-clear", daemon=True
    ).start()


def stop_desktop_ai_guard() -> None:
    """Remove the desktop-app firewall / PAC reinforce state."""
    try:
        clear_desktop_proxy_path()
    except Exception as exc:
        print(f"[Gateway Guard] Desktop proxy path cleanup: {exc}")


def _configure_ctypes() -> None:
    if not IS_WIN or not windll:
        return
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
    windll.kernel32.Process32FirstW.restype = wintypes.BOOL
    windll.kernel32.Process32NextW.restype = wintypes.BOOL
    windll.user32.GetForegroundWindow.restype = wintypes.HWND
    windll.user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, c_int]
    windll.user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, POINTER(wintypes.DWORD)]


if IS_WIN:
    _configure_ctypes()
