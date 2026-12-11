"""PAC file content: fetch, build, normalize, and persist local proxy.pac."""

from __future__ import annotations

import json
import os
import re
import threading
import time

import agent_config
from agent_config import PAC_URL, PROXY_ADDR, GATEWAY_BACKEND_URL
from agent_http import _http_get_text
from agent_identity import append_agent_governance_query
from guard_platform import data_dir


def local_pac_path() -> str:
    return os.path.join(data_dir(), "proxy.pac")


# MitM healthy → search engines PROXY-only (no sticky DIRECT bypass).
# MitM down → soft PROXY; DIRECT (availability). Set by pac orchestration.
_SEARCH_MITM_HEALTHY = True
_SEARCH_MITM_LOCK = threading.Lock()

_SERP_SOFT_TTL_SEC = 60.0
_SERP_SOFT_HOSTS_MAX = 80
_SERP_SOFT_MARKER = "// SERP result soft-proxy (Guard Search Logs)"
_serp_soft_lock = threading.Lock()


def set_search_mitm_healthy(healthy: bool) -> None:
    """Flip search PAC fail-closed vs fail-open when MitM comes up / goes down."""
    global _SEARCH_MITM_HEALTHY
    with _SEARCH_MITM_LOCK:
        _SEARCH_MITM_HEALTHY = bool(healthy)


def search_mitm_healthy() -> bool:
    with _SEARCH_MITM_LOCK:
        return bool(_SEARCH_MITM_HEALTHY)


def serp_soft_hosts_path() -> str:
    return os.path.join(data_dir(), "serp_soft_hosts.json")


def check_backend() -> bool:
    """Return True only when Browser AI API is reachable (not just /health)."""
    targets = _http_get_text(
        append_agent_governance_query(f"{GATEWAY_BACKEND_URL}/api/browser-ai/targets"),
        "application/json",
        timeout=15,
    )
    if not (targets and ("targets" in targets or targets.strip().startswith("{"))):
        targets = _http_get_text(
            f"{GATEWAY_BACKEND_URL}/api/browser-ai/targets",
            "application/json",
            timeout=15,
        )
    if targets and ("targets" in targets or targets.strip().startswith("{")):
        print(f"[Gateway Guard] Backend Browser AI API OK: {GATEWAY_BACKEND_URL}")
        return True
    health = _http_get_text(f"{GATEWAY_BACKEND_URL}/health", "application/json", timeout=10)
    if health and '"status"' in health:
        print("[Gateway Guard WARNING] /health OK but /api/browser-ai/targets failed — Browser AI may be missing on this deploy.")
    print(f"[Gateway Guard ERROR] Cannot reach Browser AI API at {GATEWAY_BACKEND_URL}")
    print("[Gateway Guard ERROR] Deploy latest Gateway with /api/browser-ai/* routes, then restart Guard.")
    return False


def _normalize_domain(raw: str) -> str:
    domain = (raw or "").strip().lower()
    if not domain:
        return ""
    if "://" in domain:
        domain = domain.split("://", 1)[1]
    domain = domain.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if domain.startswith("[") and "]" in domain:
        domain = domain[1:domain.index("]")]
    elif domain.count(":") == 1:
        host, port = domain.rsplit(":", 1)
        if port.isdigit():
            domain = host
    domain = re.sub(r"^[*@.]+", "", domain)
    if domain.startswith("www."):
        domain = domain[4:]
    domain = re.sub(r"^[*@.]+", "", domain).rstrip(".")
    return domain


def _pac_route_mode() -> str:
    """Env-based PAC mode — never product-hardcoded.

    targets = only admin Target Websites + search engines through EXE
    all     = all browser traffic through EXE; DLP still Target-only in proxy
    """
    raw = (
        os.environ.get("GATEWAY_PAC_ROUTE_MODE")
        or os.environ.get("PAC_ROUTE_MODE")
        or "targets"  # default: only AI Targets + search — never MitM unrelated sites/apps
    ).strip().lower()
    return "targets" if raw in ("targets", "target", "monitored") else "all"


def _targets_fail_closed() -> bool:
    """Target AI hosts: PROXY only (no ; DIRECT) so desktop AI apps cannot route around Guard.

    "PROXY x; DIRECT" let Claude/ChatGPT desktop (Chromium/Electron/URLSession) fall back to
    DIRECT during any Guard restart and then keep those long-lived HTTP/2 connections
    direct — prompts skipped DLP until the app was restarted. Windows has the direct-443
    firewall for this; macOS (no admin Network Extension) needs it in the PAC.
    Non-target sites always keep the fail-open DIRECT fallback.
    """
    raw = (os.environ.get("GATEWAY_PAC_TARGETS_FAIL_CLOSED") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        # Explicit opt-out (availability over DLP coverage). Logged so it is never silent.
        print("[Gateway Guard WARNING] GATEWAY_PAC_TARGETS_FAIL_CLOSED=off: target hosts may fall back DIRECT.")
        return False
    # Default ON on every OS: a Target host must never fall back DIRECT.
    # Windows also has the per-EXE direct-443 firewall; macOS relies on the PAC alone.
    return True


# Extra Search-Log engines (label, host suffixes). Keep in sync with
# proxy/gateway_proxy_parts/responses_addon.py::_EXTRA_SEARCH_ENGINES.
EXTRA_SEARCH_ENGINES = (
    ("Kagi", ("kagi.com",)),
    ("Qwant", ("qwant.com",)),
    ("Naver", ("search.naver.com",)),
    ("Seznam", ("search.seznam.cz",)),
    ("Sogou", ("sogou.com",)),
    ("Mojeek", ("mojeek.com",)),
    ("AOL", ("search.aol.com",)),
    ("Swisscows", ("swisscows.com",)),
    ("Yahoo Japan", ("search.yahoo.co.jp",)),
)


def _is_pac_search_engine_host(domain: str) -> bool:
    """True for Search-Log engines (google/bing/…).

    While MitM is healthy these use PROXY-only via ``guardSearchRoute`` (no DIRECT sticky
    bypass). While MitM is down, orchestration flips them to soft ``PROXY; DIRECT``.
    """
    h = (domain or "").lower().strip(".")
    if h.startswith("www."):
        h = h[4:]
    if not h:
        return False
    # Prompt Targets that share a Google/Bing parent stay fail-closed.
    if any(
        x in h
        for x in (
            "gemini.",
            "aistudio.",
            "bard.",
            "notebooklm.",
            "clients6.google",
            "googleapis.com",
            "gstatic.com",
            "edgeservices.bing",
            "sydney.bing",
        )
    ):
        return False
    if h in (
        "google.com",
        "bing.com",
        "duckduckgo.com",
        "brave.com",
        "search.brave.com",
        "ecosia.org",
        "yahoo.com",
        "search.yahoo.com",
        "baidu.com",
        "yandex.com",
        "yandex.ru",
        "ya.ru",
        "ask.com",
        "startpage.com",
        "msn.com",
    ):
        return True
    if h.startswith("google.") or ".google.co." in h or h.endswith(".google.com"):
        return True
    if h.endswith(".bing.com") or h.endswith(".duckduckgo.com") or h.endswith(".brave.com"):
        return True
    for _lbl, _hs in EXTRA_SEARCH_ENGINES:
        if any(h == x or h.endswith("." + x) for x in _hs):
            return True
    return False


def _normalize_serp_soft_host(raw: str) -> str:
    h = _normalize_domain(str(raw or ""))
    if not h or "." not in h:
        return ""
    # Never soft-proxy search engines / localhost via this map.
    if _is_pac_search_engine_host(h):
        return ""
    if h in ("localhost", "127.0.0.1") or h.endswith(".local"):
        return ""
    return h


def active_serp_soft_hosts() -> list[str]:
    """Hosts from recent SERPs that should soft-PROXY for click capture (TTL pruned)."""
    path = serp_soft_hosts_path()
    now = time.time()
    with _serp_soft_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return []
        hosts_map = data.get("hosts") if isinstance(data, dict) else None
        if not isinstance(hosts_map, dict):
            return []
        alive: dict[str, float] = {}
        for host, exp in hosts_map.items():
            h = _normalize_serp_soft_host(str(host))
            try:
                expiry = float(exp)
            except Exception:
                continue
            if not h or expiry <= now:
                continue
            alive[h] = max(alive.get(h, 0.0), expiry)
        if len(alive) != len(hosts_map):
            try:
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump({"hosts": alive}, f, ensure_ascii=False)
                os.replace(tmp, path)
            except Exception:
                pass
        return sorted(alive.keys())


def update_serp_soft_hosts(hosts: list[str], ttl_sec: float = _SERP_SOFT_TTL_SEC) -> list[str]:
    """Merge SERP destination hosts into the soft-proxy allowlist. Returns active list."""
    path = serp_soft_hosts_path()
    now = time.time()
    ttl = max(15.0, float(ttl_sec or _SERP_SOFT_TTL_SEC))
    expiry = now + ttl
    incoming = {_normalize_serp_soft_host(h) for h in (hosts or [])}
    incoming.discard("")
    with _serp_soft_lock:
        hosts_map: dict[str, float] = {}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            prev = data.get("hosts") if isinstance(data, dict) else None
            if isinstance(prev, dict):
                for host, exp in prev.items():
                    h = _normalize_serp_soft_host(str(host))
                    try:
                        e = float(exp)
                    except Exception:
                        continue
                    if h and e > now:
                        hosts_map[h] = max(hosts_map.get(h, 0.0), e)
        except Exception:
            hosts_map = {}
        for h in incoming:
            hosts_map[h] = max(hosts_map.get(h, 0.0), expiry)
        if len(hosts_map) > _SERP_SOFT_HOSTS_MAX:
            ordered = sorted(hosts_map.items(), key=lambda kv: kv[1], reverse=True)
            hosts_map = dict(ordered[:_SERP_SOFT_HOSTS_MAX])
        try:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"hosts": hosts_map}, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception as e:
            print(f"[Gateway Guard WARNING] serp soft-hosts write failed: {e}")
        return sorted(hosts_map.keys())


def _strict_target_pac_lines(hosts: list[str], proxy_addr: str) -> list[str]:
    """aiMap lookup returning a STRICT route held in a variable — ensure_pac_strict_proxy()
    only rewrites literal `return "PROXY ..."` strings, so this one keeps no DIRECT.

    Do NOT fold api.anthropic.com into this map. Claude Code / Node cannot trust
    Guard's MitM CA → UNABLE_TO_VERIFY_LEAF_SIGNATURE. Those API hosts stay in
    _local_bypass_pac_lines() as DIRECT; Prompt Log for Claude is via Desktop
    Apps Monitor (+ browser claude.ai MitM when targeted).

    Search engines (google.com etc.) are omitted here — they use dedicated
    ``guardSearchRoute`` (PROXY-only while MitM healthy; soft when down).
    """
    strict = _targets_fail_closed()
    route = f"PROXY {proxy_addr}" if strict else f"PROXY {proxy_addr}; DIRECT"
    lines = [
        "    // Target AI hosts (admin Target Websites)"
        + (" — fail-closed: no DIRECT fallback, desktop AI apps cannot bypass Guard." if strict else "."),
        "    // Claude Code API (api.anthropic.com) is a soft companion below; other Anthropic hosts DIRECT.",
        "    // Search engines are NOT in aiMap — see Search Logs guardSearchRoute below.",
        f'    var guardTargetRoute = "{route}";',
        "    var aiMap = {",
    ]
    for d in hosts:
        if _is_pac_search_engine_host(d):
            continue
        lines.append(f'        "{d}": 1,')
    lines += [
        "    };",
        "    if (aiMap[host]) return guardTargetRoute;",
        '    var dot = host.indexOf(".");',
        "    while (dot !== -1) {",
        "        var parent = host.substring(dot + 1);",
        "        if (aiMap[parent]) return guardTargetRoute;",
        '        dot = host.indexOf(".", dot + 1);',
        "    }",
    ]
    return lines


def _soft_companion_pac_lines(hosts: list[str], proxy_addr: str) -> list[str]:
    """OAuth / API siblings — always PROXY; DIRECT (never Mac fail-closed).

    Primary chat UI hosts stay fail-closed; login.microsoftonline / oauth2 / etc.
    must not hard-break when Guard restarts (Win has DIRECT firewall fallback).
    """
    if not hosts:
        return []
    route = f"PROXY {proxy_addr}; DIRECT"
    lines = [
        "    // AI companion / OAuth hosts — soft PROXY (fail-open DIRECT).",
        f'    var guardSoftRoute = "{route}";',
        "    var softMap = {",
    ]
    for d in hosts:
        lines.append(f'        "{d}": 1,')
    lines += [
        "    };",
        "    if (softMap[host]) return guardSoftRoute;",
        '    var sdot = host.indexOf(".");',
        "    while (sdot !== -1) {",
        "        var sparent = host.substring(sdot + 1);",
        "        if (softMap[sparent]) return guardSoftRoute;",
        '        sdot = host.indexOf(".", sdot + 1);',
        "    }",
    ]
    return lines


def _is_internal_host(host: str) -> bool:
    """Host the LAN bypass below would send DIRECT (plain name, .local/.lan, private IP)."""
    h = (host or "").strip().lower().strip(".")
    if not h:
        return False
    if "." not in h and ":" not in h:
        return True
    if h.endswith(".local") or h.endswith(".lan"):
        return True
    try:
        import ipaddress

        return ipaddress.ip_address(h).is_private
    except ValueError:
        return False


def _internal_target_pac_lines(hosts: list[str], proxy_addr: str) -> list[str]:
    """Explicit admin Targets on internal hosts (intranet AI) win over the LAN bypass.
    Loopback and the Raksha server itself are never routed through Guard."""
    server = _normalize_domain(GATEWAY_BACKEND_URL or "")
    picked = [
        h for h in hosts
        if _is_internal_host(h) and h not in ("localhost", "127.0.0.1", "::1") and h != server
        and not h.startswith("127.")
    ]
    if not picked:
        return []
    lines = [
        "    // Admin Targets on internal hosts — explicit Target wins over the LAN bypass.",
        "    var internalTargets = {",
    ]
    for d in picked:
        lines.append(f'        "{d}": 1,')
    lines += [
        "    };",
        f'    if (internalTargets[host]) return "PROXY {proxy_addr}; DIRECT";',
        '    var idot = host.indexOf(".");',
        "    while (idot !== -1) {",
        "        if (internalTargets[host.substring(idot + 1)]) return " + f'"PROXY {proxy_addr}; DIRECT";',
        '        idot = host.indexOf(".", idot + 1);',
        "    }",
        "",
    ]
    return lines


# Hosts that are ALWAYS DIRECT, even when an admin adds them as a Target. Each one fails TLS
# (Electron / Node leaf-signature) if Guard MITMs it, so they are an explicit, reviewed list.
# Cursor / Antigravity / VS Code stay in Desktop Apps Monitor for process identity, but their
# product control-plane hosts must remain DIRECT so Apps Monitor ON never breaks the IDE.
PAC_DIRECT_ALLOWLIST: dict[str, str] = {
    "cursor.com": "Cursor IDE — Apps Monitor identity; no MitM (Electron leaf-signature)",
    "cursor.sh": "Cursor IDE — Apps Monitor identity; no MitM (Electron leaf-signature)",
    "cursorapi.com": "Cursor IDE — Apps Monitor identity; no MitM (Electron leaf-signature)",
    "anysphere.co": "Cursor IDE — Apps Monitor identity; no MitM (Electron leaf-signature)",
    "anysphere.com": "Cursor IDE — Apps Monitor identity; no MitM (Electron leaf-signature)",
    "anthropic.com": "Claude Code / Node (except api.anthropic.com, which is soft PROXY)",
    "claude.com": "Claude product site (Desktop Apps Monitor covers prompts)",
    "cloudcode-pa.googleapis.com": "Antigravity IDE — Apps Monitor identity; no MitM (leaf-signature)",
    "daily-cloudcode-pa.googleapis.com": "Antigravity IDE — Apps Monitor identity; no MitM (leaf-signature)",
    "update.code.visualstudio.com": "VS Code updates — Apps Monitor identity; no MitM",
    "marketplace.visualstudio.com": "VS Code marketplace — Apps Monitor identity; no MitM",
    "vscode-cdn.net": "VS Code CDN — Apps Monitor identity; no MitM",
    "teams.microsoft.com": "Microsoft Teams (pinned TLS / own cert path)",
    "teams.live.com": "Microsoft Teams (pinned TLS / own cert path)",
    "skype.com": "Teams/Skype signaling (pinned TLS)",
    "office.net": "Teams/Office CDN + NEL (pinned TLS)",
}


def _desktop_full_proxy_enabled() -> bool:
    """Default ON: Claude.app / anthropic.com go through Guard MitM (no keyboard predict exists).

    GATEWAY_DESKTOP_FULL_PROXY=0 puts anthropic.com / claude.com back on DIRECT.
    """
    raw = (os.environ.get("GATEWAY_DESKTOP_FULL_PROXY") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _anthropic_direct_pac_lines() -> list[str]:
    if _desktop_full_proxy_enabled():
        return ["    // Full-proxy desktop mode: anthropic.com / claude.com stay on Guard.", ""]
    return [
        '    if ((host === "anthropic.com" || shExpMatch(host, "*.anthropic.com")) && host !== "api.anthropic.com"',
        '        || host === "claude.com" || shExpMatch(host, "*.claude.com")) {',
        '        return "DIRECT";',
        "    }",
        "",
    ]


def _local_bypass_pac_lines() -> list[str]:
    return [
        '    if (isPlainHostName(host) || host === "127.0.0.1" || host === "localhost"',
        '        || host === "::1" || shExpMatch(host, "10.*")',
        '        || shExpMatch(host, "192.168.*") || shExpMatch(host, "172.16.*")',
        '        || shExpMatch(host, "172.17.*") || shExpMatch(host, "172.18.*")',
        '        || shExpMatch(host, "172.19.*") || shExpMatch(host, "172.2*.*")',
        '        || shExpMatch(host, "172.30.*") || shExpMatch(host, "172.31.*")',
        '        || shExpMatch(host, "*.local") || shExpMatch(host, "*.lan")) {',
        '        return "DIRECT";',
        "    }",
        "",
        # Apple OS services (Spotlight / push / updates) — never MitM. Guard must not
        # break macOS itself; AI Targets stay on the Target list below.
        '    if (host === "apple.com" || shExpMatch(host, "*.apple.com")',
        '        || host === "icloud.com" || shExpMatch(host, "*.icloud.com")',
        '        || host === "mzstatic.com" || shExpMatch(host, "*.mzstatic.com")',
        '        || shExpMatch(host, "*.smoot.apple.com")',
        '        || shExpMatch(host, "*.push.apple.com")) {',
        '        return "DIRECT";',
        "    }",
        "",
        # Cursor IDE — Apps Monitor identity yes; never MitM product hosts (leaf-signature).
        '    if (host === "cursor.com" || shExpMatch(host, "*.cursor.com")',
        '        || host === "cursor.sh" || shExpMatch(host, "*.cursor.sh")',
        '        || host === "cursorapi.com" || shExpMatch(host, "*.cursorapi.com")',
        '        || host === "anysphere.co" || shExpMatch(host, "*.anysphere.co")',
        '        || host === "anysphere.com" || shExpMatch(host, "*.anysphere.com")) {',
        '        return "DIRECT";',
        "    }",
        "",
        # Claude Code / Anthropic API (Node) — same leaf-signature failure as Cursor.
        # Browser claude.ai stays on Target MitM; prompts from Claude.app / Claude Code
        # are captured by Desktop Apps Monitor instead of TLS intercept.
        # api.anthropic.com is NOT here any more: Claude Code /v1/messages goes through
        # Guard (soft PROXY; DIRECT) so typed prompts + @file attachments are checked.
        # Node now trusts Guard's CA (NODE_EXTRA_CA_CERTS / system store) — verified.
    ] + _anthropic_direct_pac_lines() + [
        # Antigravity IDE — Apps Monitor identity yes; never MitM cloudcode (leaf-signature).
        '    if (host === "cloudcode-pa.googleapis.com"',
        '        || host === "daily-cloudcode-pa.googleapis.com"',
        '        || shExpMatch(host, "*.cloudcode-pa.googleapis.com")) {',
        '        return "DIRECT";',
        "    }",
        "",
        # VS Code updates / marketplace — Apps Monitor identity yes; never MitM control plane.
        '    if (host === "update.code.visualstudio.com"',
        '        || shExpMatch(host, "*.update.code.visualstudio.com")',
        '        || host === "marketplace.visualstudio.com"',
        '        || shExpMatch(host, "*.marketplace.visualstudio.com")',
        '        || host === "vscode-cdn.net" || shExpMatch(host, "*.vscode-cdn.net")) {',
        '        return "DIRECT";',
        "    }",
        "",
        # Microsoft Teams / Skype / Teams CDN — native clients pin TLS and reject Guard MitM
        # (tls alert certificate unknown) even when mitmproxy CA is in Windows Root.
        # Keep this ahead of any soft Copilot companions so Teams never breaks.
        '    if (host === "teams.microsoft.com" || shExpMatch(host, "*.teams.microsoft.com")',
        '        || host === "teams.live.com" || shExpMatch(host, "*.teams.live.com")',
        '        || host === "skype.com" || shExpMatch(host, "*.skype.com")',
        '        || host === "teams.events.data.microsoft.com"',
        '        || shExpMatch(host, "*.teams.events.data.microsoft.com")',
        '        || (host.indexOf("teams") !== -1 && (shExpMatch(host, "*.microsoft.com")',
        '            || shExpMatch(host, "*.microsoftonline.com")',
        '            || shExpMatch(host, "*.office.com")',
        '            || shExpMatch(host, "*.office.net")',
        '            || shExpMatch(host, "*.office365.com")))',
        '        || host === "statics.teams.cdn.office.net"',
        '        || shExpMatch(host, "*.teams.cdn.office.net")',
        '        || ((shExpMatch(host, "*.onecdn.static.microsoft") || host === "onecdn.static.microsoft")',
        '            && host.indexOf("teams") !== -1)',
        '        || host === "nel.measure.office.net" || shExpMatch(host, "*.nel.measure.office.net")',
        '        || host === "measure.office.net" || shExpMatch(host, "*.measure.office.net")) {',
        '        return "DIRECT";',
        "    }",
        "",
        # NOTE: Copilot M365 + Gemini Ask chat APIs stay Guard PROXY via soft companions
        # (PROXY; DIRECT) — never fail-closed OAuth/login on Mac.
    ]


def _expand_ai_companion_hosts(hosts: list[str], *, desktop_apps: bool = False) -> list[str]:
    """When a Target AI chat host is monitored, also PROXY its product API siblings.

    Target Websites hardcode: Gemini + Copilot only. ChatGPT / Claude API siblings
    are added only when desktop_apps=True (Apps Monitor path), never for browser
    Target Website expansion — admin must add those domains explicitly if needed.

    Copilot.exe / Gemini.exe have Windows direct-443 firewall → PAC DIRECT to
    API hosts fails (timeout / MitM 502). Companions stay on Guard path; prompt
    DLP still only inspects real chat sends (ignore patterns for serverFn etc.).
    """
    seen = {h.lower().strip(".") for h in hosts if h}
    out = list(hosts)
    def _add(h: str) -> None:
        d = (h or "").lower().strip(".")
        if not d or d in seen:
            return
        seen.add(d)
        out.append(d)

    def _has(*needles: str) -> bool:
        for h in list(seen):
            for n in needles:
                if h == n or h.endswith("." + n) or n.endswith("." + h):
                    return True
        return False

    if _has("copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com", "bing.com"):
        for h in (
            "copilot.microsoft.com",
            "copilot.cloud.microsoft",
            "copilot.com",
            "sydney.bing.com",
            "edgeservices.bing.com",
            "substrate.office.com",
            "www.bing.com",
            "bing.com",
            # M365 Copilot app actions / serverFn (HTTP 502 when not on Guard path)
            "cr.m365copilotapp.svc.cloud.microsoft",
            "m365copilotapp.svc.cloud.microsoft",
            "svc.cloud.microsoft",
            "cloud.microsoft",
            "res.public.onecdn.static.microsoft",
            "onecdn.static.microsoft",
            "login.microsoftonline.com",
            "login.live.com",
            # Copilot file attach → OneDrive upload session bytes (PUT). Without this the
            # PDF/DOCX bytes went DIRECT and every Copilot file Send was "Verify Fail".
            "my.microsoftpersonalcontent.com",
            "microsoftpersonalcontent.com",
            # graph.microsoft.com stays DIRECT — MitM breaks Teams/Office (certificate unknown)
            # and cuts connections. Copilot prompts stay covered by Desktop Apps Monitor.
        ):
            _add(h)

    # Gemini Ask chat + OAuth — Guard PROXY (EXE 443 firewall needs MitM path).
    # Do NOT add Antigravity cloudcode hosts here (AG is excluded from Guard desktop).
    if _has("gemini.google.com", "bard.google.com"):
        for h in (
            "gemini.google.com",
            "bard.google.com",
            "generativelanguage.googleapis.com",
            "alkalimakersuite-pa.clients6.google.com",
            "content-alkalicore-pa.googleapis.com",
            "aitk.googleapis.com",
            "www.googleapis.com",
            # No bare "googleapis.com": it pulled EVERY Google API host (play., cloudcode-pa.,
            # aicode. …) through MitM and apps that do not trust the Guard CA failed TLS.
            "clients6.google.com",
            "ogads-pa.clients6.google.com",
            "oauth2.googleapis.com",
            "accounts.google.com",
        ):
            _add(h)

    # Desktop Apps Monitor only — not Target Website browser expansion.
    # File BYTES go to a separate upload CDN; without these the desktop apps
    # (no extension) upload past Guard. Claude Code → api.anthropic.com.
    if desktop_apps:
        if _has("chatgpt.com", "chat.openai.com", "openai.com"):
            for h in (
                "oaiusercontent.com",
                "files.oaiusercontent.com",
                "api.openai.com",
            ):
                _add(h)
        if _has("claude.ai"):
            _add("api.anthropic.com")
        # Claude uploads go to claude.ai/api/…/upload (already a Target). Do NOT add
        # claudeusercontent.com: bridge.claudeusercontent.com MitM broke the app WS.

    out.sort()
    return out


_OWN_SEARCH_MARKER = "// Search Logs only (Guard)"


def _search_engine_pac_lines(proxy_addr: str, *, mitm_healthy: bool | None = None) -> list[str]:
    """Always proxy search engines so Search Logs capture every browser search/click.

    Does not apply DLP. Other websites stay DIRECT in targets mode so they are
    never slowed or broken by Guard.

    While MitM is healthy: PROXY-only via ``guardSearchRoute`` (variable return so
    ``ensure_pac_strict_proxy`` cannot force ``; DIRECT`` and sticky-bypass Search Logs).
    While MitM is down: soft ``PROXY; DIRECT`` for availability.
    """
    healthy = search_mitm_healthy() if mitm_healthy is None else bool(mitm_healthy)
    route = f"PROXY {proxy_addr}" if healthy else f"PROXY {proxy_addr}; DIRECT"
    mode_note = "PROXY-only (MitM up)" if healthy else "PROXY; DIRECT (MitM down)"
    return [
        f"    {_OWN_SEARCH_MARKER} — every browser search + result click ({mode_note})",
        f'    var guardSearchRoute = "{route}";',
        '    if (shExpMatch(host, "google.*") || shExpMatch(host, "www.google.*")',
        '        || shExpMatch(host, "*.google.com") || shExpMatch(host, "*.google.co.*") || shExpMatch(host, "*.google.*")',
        '        || host === "bing.com" || shExpMatch(host, "*.bing.com")',
        '        || host === "duckduckgo.com" || shExpMatch(host, "*.duckduckgo.com")',
        '        || host === "search.brave.com" || shExpMatch(host, "*.search.brave.com") || host === "brave.com" || shExpMatch(host, "*.brave.com")',
        '        || host === "search.yahoo.com" || shExpMatch(host, "*.search.yahoo.com") || host === "yahoo.com" || shExpMatch(host, "*.yahoo.com")',
        '        || host === "ecosia.org" || shExpMatch(host, "*.ecosia.org")',
        '        || host === "baidu.com" || shExpMatch(host, "*.baidu.com")',
        '        || host === "yandex.com" || shExpMatch(host, "*.yandex.com") || host === "yandex.ru" || shExpMatch(host, "*.yandex.ru") || host === "ya.ru" || shExpMatch(host, "*.ya.ru")',
        '        || host === "ask.com" || shExpMatch(host, "*.ask.com")',
        '        || host === "startpage.com" || shExpMatch(host, "*.startpage.com")',
        '        || host === "msn.com" || shExpMatch(host, "*.msn.com")',
        *[
            f'        || host === "{h}" || shExpMatch(host, "*.{h}")'
            for _lbl, _hs in EXTRA_SEARCH_ENGINES
            for h in _hs
        ],
        "    ) {",
        "        return guardSearchRoute;",
        "    }",
        "",
    ]


def _serp_soft_proxy_pac_lines(proxy_addr: str, hosts: list[str] | None = None) -> list[str]:
    """Short-TTL soft PROXY for recent SERP result destinations (click capture, no DLP)."""
    dests = list(hosts) if hosts is not None else active_serp_soft_hosts()
    if not dests:
        return []
    lines = [
        f"    {_SERP_SOFT_MARKER} — result-click hosts (~{_SERP_SOFT_TTL_SEC:.0f}s TTL)",
        f'    var guardSerpSoftRoute = "PROXY {proxy_addr}; DIRECT";',
        "    var serpSoftMap = {",
    ]
    for d in dests:
        lines.append(f'        "{d}": 1,')
    lines += [
        "    };",
        "    if (serpSoftMap[host]) return guardSerpSoftRoute;",
        '    var serpDot = host.indexOf(".");',
        "    while (serpDot !== -1) {",
        "        var serpParent = host.substring(serpDot + 1);",
        "        if (serpSoftMap[serpParent]) return guardSerpSoftRoute;",
        '        serpDot = host.indexOf(".", serpDot + 1);',
        "    }",
        "",
    ]
    return lines


def inject_live_serp_soft_hosts_into_pac(pac: str, proxy_addr: str | None = None) -> str:
    """Replace or append the SERP soft-proxy block with the current TTL host set.

    Used by the PAC HTTP server so browsers re-fetching the same AutoConfigURL
    pick up new click destinations without a ?v= bust (avoids dropping AI tunnels).
    """
    if not pac or "FindProxyForURL" not in pac:
        return pac
    addr = (proxy_addr or PROXY_ADDR or "").strip()
    if not addr:
        return pac
    block_lines = _serp_soft_proxy_pac_lines(addr)
    block = "\n".join(block_lines)
    if _SERP_SOFT_MARKER in pac:
        # Drop previous soft block through the blank line after its while-loop.
        pac = re.sub(
            rf"[ \t]*{re.escape(_SERP_SOFT_MARKER)}[\s\S]*?"
            r"while\s*\(\s*serpDot\s*!==\s*-1\s*\)\s*\{[\s\S]*?\}\s*\n?",
            "",
            pac,
            count=1,
        )
    if not block:
        return pac
    # Insert before search-engine block when present; else before final return.
    if _OWN_SEARCH_MARKER in pac:
        return pac.replace(
            f"    {_OWN_SEARCH_MARKER}",
            block + f"    {_OWN_SEARCH_MARKER}",
            1,
        )
    return re.sub(
        r'(\n[ \t]*return\s+(?:"DIRECT"|guardTargetRoute|"PROXY)[^;]*;\s*\n\}\s*)$',
        "\n" + block + r"\1",
        pac,
        count=1,
    )


def build_pac_from_targets(proxy_addr: str) -> str | None:
    candidates = [GATEWAY_BACKEND_URL.rstrip("/")] if GATEWAY_BACKEND_URL else []
    body = None
    for base in candidates:
        body = _http_get_text(
            append_agent_governance_query(f"{base}/api/browser-ai/targets"),
            "application/json",
            timeout=10,
        )
        if not body:
            body = _http_get_text(
                f"{base}/api/browser-ai/targets",
                "application/json",
                timeout=10,
            )
        if body and ("targets" in body or body.strip().startswith("{")):
            break

    if not body:
        for cname in ("targets_cache.json", "chrome_storage_cache.json"):
            cache_file = os.path.join(data_dir(), cname)
            if os.path.isfile(cache_file):
                try:
                    with open(cache_file, "r", encoding="utf-8") as f:
                        body = f.read()
                    if body and ("targets" in body or "hosts" in body or "cached_sites" in body):
                        break
                except Exception:
                    body = None

    if not body:
        return None
    try:
        data = json.loads(body)
    except Exception as e:
        print(f"[Gateway Guard WARNING] targets JSON parse failed: {e}")
        return None

    targets = data.get("targets") if isinstance(data, dict) else None
    if not isinstance(targets, list) and isinstance(data, dict):
        # agent_extension.monitored_hosts or chrome_storage_cache persists this cache shape while offline.
        cached_hosts = data.get("hosts") or data.get("cached_sites")
        cached_blocked = data.get("blocked_hosts") or data.get("cached_blocked_sites")
        cached_apps = list(data.get("apps_monitor_hosts") or data.get("cached_apps_monitor_sites") or []) + list(
            data.get("blocked_app_hosts") or []
        )
        if isinstance(cached_hosts, list) or isinstance(cached_blocked, list) or isinstance(cached_apps, list):
            blocked = {
                _normalize_domain(str(host))
                for host in (cached_blocked if isinstance(cached_blocked, list) else [])
                if _normalize_domain(str(host))
            }
            apps = {
                _normalize_domain(str(host))
                for host in (cached_apps if isinstance(cached_apps, list) else [])
                if _normalize_domain(str(host))
            }
            browser_hosts = {
                _normalize_domain(str(host))
                for host in (cached_hosts if isinstance(cached_hosts, list) else [])
                if _normalize_domain(str(host))
            }
            domains = set(browser_hosts) | set(blocked) | set(apps)
            targets = [
                {
                    "domain": host,
                    "monitored": host in browser_hosts,
                    "apps_monitor_enabled": host in apps,
                    "block_site": host in blocked,
                }
                for host in sorted(domains)
            ]
    if not isinstance(targets, list):
        return None
    # Auto-learned API/upload hosts of Monitored Targets (monitor-only rows).
    try:
        from companion_hosts import merge_into_targets

        targets = merge_into_targets(targets)
    except Exception as e:
        print(f"[Gateway Guard WARNING] companion hosts merge (PAC) failed: {e}")

    # Browser Target Monitored / Block → fail-closed primary PAC hosts.
    # Apps Monitor ON alone must NOT add the UI host (gemini.google.com tabs stayed
    # MitM'd after Browser Monitor OFF). Desktop uses API companions + EXE firewall.
    hosts: list[str] = []
    apps_only_hosts: list[str] = []
    seen: set[str] = set()
    apps_seen: set[str] = set()
    for t in targets:
        if not isinstance(t, dict):
            continue
        monitored = bool(t.get("monitored")) or str(t.get("status") or "").upper() in ("MONITORED", "BLOCKED")
        block_site = bool(t.get("block_site")) or str(t.get("status") or "").upper() == "BLOCKED"
        apps_on = bool(t.get("apps_monitor_enabled")) if "apps_monitor_enabled" in t else False
        # Target Apps Block must reach Guard too (proxy then locks only the app client).
        apps_on = apps_on or bool(t.get("block_app"))
        d = _normalize_domain(str(t.get("domain") or ""))
        if not d:
            continue
        # Gemini Ask (Chrome side panel) runs in the browser → needs the browser PAC route.
        ask_on = bool(t.get("ask_monitor_enabled")) or bool(t.get("block_ask"))
        if monitored or block_site or ask_on:
            if d not in seen:
                seen.add(d)
                hosts.append(d)
        elif apps_on:
            if d not in apps_seen:
                apps_seen.add(d)
                apps_only_hosts.append(d)

    hosts.sort()
    # Collapse children covered by a parent already in the list (no product hardcoding).
    host_set = set(hosts)
    minimized: list[str] = []
    for d in hosts:
        parts = d.split(".")
        covered = False
        for i in range(1, len(parts)):
            parent = ".".join(parts[i:])
            if parent in host_set:
                covered = True
                break
        if not covered:
            minimized.append(d)
    primary_hosts = list(minimized)
    # Site Block vs App Block — website hard companions = Gemini/Copilot only.
    # ChatGPT/Claude hard companions only when Target Apps Block is ON (desktop).
    site_blocked_primaries: set[str] = set()
    apps_blocked_primaries: set[str] = set()
    for t in targets:
        if not isinstance(t, dict):
            continue
        d = _normalize_domain(str(t.get("domain") or ""))
        if not d:
            continue
        block_site = bool(t.get("block_site")) or str(t.get("status") or "").upper() == "BLOCKED"
        block_app = bool(t.get("block_app"))
        if block_site:
            site_blocked_primaries.add(d)
        if block_app:
            apps_blocked_primaries.add(d)

    def _family_in(primaries: set[str], *needles: str) -> bool:
        for b in primaries:
            for n in needles:
                if b == n or b.endswith("." + n) or n.endswith("." + b):
                    return True
        return False

    # Chat companions of a Blocked Target must fail-closed (MitM 403), not soft DIRECT.
    hard_companions: list[str] = []
    # Website Target Block: Gemini + Copilot companions only (no ChatGPT/Claude hardcode).
    gem_copilot_blocked = site_blocked_primaries | apps_blocked_primaries
    if _family_in(gem_copilot_blocked, "copilot.microsoft.com", "copilot.cloud.microsoft", "copilot.com", "bing.com"):
        hard_companions.extend(
            (
                "sydney.bing.com",
                "edgeservices.bing.com",
                "substrate.office.com",
                "copilot.cloud.microsoft",
                "cr.m365copilotapp.svc.cloud.microsoft",
                "m365copilotapp.svc.cloud.microsoft",
            )
        )
    if _family_in(gem_copilot_blocked, "gemini.google.com", "bard.google.com"):
        hard_companions.extend(
            (
                "generativelanguage.googleapis.com",
                "alkalimakersuite-pa.clients6.google.com",
                "content-alkalicore-pa.googleapis.com",
                "aitk.googleapis.com",
            )
        )
    # Desktop Apps Block only — ChatGPT / Claude API egress must not soft-DIRECT.
    if _family_in(apps_blocked_primaries, "chatgpt.com", "chat.openai.com", "openai.com"):
        hard_companions.extend(
            (
                "api.openai.com",
                "oaiusercontent.com",
                "files.oaiusercontent.com",
            )
        )
    if _family_in(apps_blocked_primaries, "claude.ai"):
        hard_companions.append("api.anthropic.com")
    # Copilot / Gemini Ask API siblings — soft PROXY on Mac (never fail-closed OAuth)
    # unless the parent Target is Blocked (then chat APIs join the strict map).
    # Website path: Gemini + Copilot only (desktop_apps=False).
    expanded = _expand_ai_companion_hosts(list(primary_hosts), desktop_apps=False)
    primary_set = {h.lower().strip(".") for h in primary_hosts}
    hard_set = {h.lower().strip(".") for h in hard_companions}
    for h in hard_companions:
        hl = h.lower().strip(".")
        if hl and hl not in primary_set:
            primary_hosts.append(hl)
            primary_set.add(hl)
    companion_hosts = [
        h
        for h in expanded
        if h.lower().strip(".") not in primary_set and h.lower().strip(".") not in hard_set
    ]
    # Apps Monitor ON + Browser Monitor OFF: soft-PROXY chat API siblings only.
    # Never add the UI host (gemini.google.com / chatgpt.com) — that made browser
    # tabs keep MitM after Target Monitored was turned OFF.
    # desktop_apps=True includes ChatGPT/Claude upload + Messages API hosts.
    ui_block = {
        "gemini.google.com",
        "bard.google.com",
        "chatgpt.com",
        "chat.openai.com",
        "claude.ai",
        "copilot.microsoft.com",
        "copilot.com",
        "www.chatgpt.com",
        "www.claude.ai",
    }
    if apps_only_hosts:
        apps_expanded = _expand_ai_companion_hosts(list(apps_only_hosts), desktop_apps=True)
        for h in apps_expanded:
            hl = h.lower().strip(".")
            if not hl or hl in primary_set or hl in hard_set or hl in ui_block:
                continue
            if hl not in {c.lower().strip(".") for c in companion_hosts}:
                companion_hosts.append(hl)

    mode = _pac_route_mode()
    lines = [
        "// Gateway Browser AI Guard — PAC from env + admin Target Websites (no product hardcode).",
        f"// GATEWAY_PAC_ROUTE_MODE={mode}",
        "// DLP/Prompt Logs: Target Websites only. Search Logs: search engines only.",
        "// Non-target sites/apps must never be blocked — PROXY always ends with ; DIRECT.",
        "function FindProxyForURL(url, host) {",
        "    host = host.toLowerCase();",
        '    if (host.charAt(0) === "[" && host.charAt(host.length - 1) === "]") host = host.slice(1, -1);',
        "",
        *_internal_target_pac_lines(primary_hosts, proxy_addr),
        *_local_bypass_pac_lines(),
    ]
    # Primary Targets (+ Blocked chat companions) fail-closed; remaining OAuth soft.
    # Search engines: PROXY-only while MitM healthy; soft when down.
    # SERP soft hosts: short-TTL click destinations (extension-independent).
    lines += _strict_target_pac_lines(primary_hosts, proxy_addr)
    lines += _soft_companion_pac_lines(companion_hosts, proxy_addr)
    lines += _serp_soft_proxy_pac_lines(proxy_addr)
    lines += _search_engine_pac_lines(proxy_addr)
    if mode == "all":
        # All remaining browser traffic through EXE (fail-open DIRECT if proxy down).
        lines += [
            f'    return "PROXY {proxy_addr}; DIRECT";',
            "}",
            "",
        ]
        return "\n".join(lines)

    # targets mode: everything else DIRECT (search engines already routed above).
    lines += [
        '    return "DIRECT";',
        "}",
        "",
    ]
    return "\n".join(lines)


def ensure_pac_strict_proxy(pac: str, *, strip_legacy_search: bool = True) -> str:
    """Normalize literal ``return "PROXY …"`` strings to include DIRECT fallback.

    Variable returns (``guardTargetRoute``, ``guardSearchRoute``, ``guardSerpSoftRoute``)
    are intentionally left alone — search uses PROXY-only while MitM is healthy.

    strip_legacy_search: only for PAC bodies fetched from an OLDER server build.
    Guard's own PAC carries ``_OWN_SEARCH_MARKER`` + ``guardSearchRoute``.
    """
    if not pac or "FindProxyForURL" not in pac:
        return pac
    if not strip_legacy_search or _OWN_SEARCH_MARKER in pac:
        return re.sub(r'return\s*"PROXY\s+([^";]+)(?:;\s*DIRECT)?\s*";', r'return "PROXY \1; DIRECT";', pac)
    # Strip legacy hardcoded search-engine PAC blocks if present in older server PAC.
    pac = re.sub(
        r'if\s*\(\s*shExpMatch\(host,\s*"google\.\*"\)[\s\S]*?return\s*"PROXY\s+[^"]+";\s*\}',
        "",
        pac,
        flags=re.IGNORECASE,
    )
    # Ensure every literal PROXY return has ; DIRECT fallback so cutting connection doesn't block websites
    pac = re.sub(r'return\s*"PROXY\s+([^";]+)(?:;\s*DIRECT)?\s*";', r'return "PROXY \1; DIRECT";', pac)
    return pac


def fetch_proxy_pac() -> str | None:
    advertise = (agent_config.PAC_ADVERTISE_ADDR or PROXY_ADDR or "").strip()
    # Always prefer the locally built PAC (current admin targets + strict target routes).
    # An older server PAC can still carry `; DIRECT` on target hosts or hardcoded search rules,
    # so it is only a fallback when the local build fails.
    built = build_pac_from_targets(advertise or PROXY_ADDR)
    if built:
        return built
    urls = [
        f"{PAC_URL}?proxy={advertise}",
        f"{GATEWAY_BACKEND_URL}/api/browser-ai/pac?proxy={advertise}",
        f"{GATEWAY_BACKEND_URL}/api/browser-ai/proxy.pac?proxy={advertise}",
    ]
    seen = set()
    for url in urls:
        if url in seen:
            continue
        seen.add(url)
        body = _http_get_text(url, "application/x-ns-proxy-autoconfig,*/*")
        if body and "FindProxyForURL" in body:
            return ensure_pac_strict_proxy(body)
    print("[Gateway Guard] Server PAC unavailable — building PAC from /api/browser-ai/targets")
    return build_pac_from_targets(advertise or PROXY_ADDR)


def write_local_pac(content: str) -> None:
    path = local_pac_path()
    try:
        # Persist PAC with safe fail-open DIRECT fallback.
        if content and "PROXY " in content.upper():
            content = ensure_pac_strict_proxy(content)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
        print(f"[Gateway Guard] Wrote local proxy.pac ({path})")
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not write local proxy.pac: {e}")
