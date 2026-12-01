"""PAC file content: fetch, build, normalize, and persist local proxy.pac."""

from __future__ import annotations

import json
import os
import re

import agent_config
from agent_config import PAC_URL, PROXY_ADDR, GATEWAY_BACKEND_URL
from agent_http import _http_get_text
from agent_identity import append_agent_governance_query
from guard_platform import data_dir


def local_pac_path() -> str:
    return os.path.join(data_dir(), "proxy.pac")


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


def _is_pac_search_engine_host(domain: str) -> bool:
    """Search engines must never be fail-closed (no DIRECT) — that kills Search Logs
    whenever MitM restarts. They still MitM via _search_engine_pac_lines (PROXY; DIRECT).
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
    return False


def _strict_target_pac_lines(hosts: list[str], proxy_addr: str) -> list[str]:
    """aiMap lookup returning a STRICT route held in a variable — ensure_pac_strict_proxy()
    only rewrites literal `return "PROXY ..."` strings, so this one keeps no DIRECT.

    Do NOT fold api.anthropic.com into this map. Claude Code / Node cannot trust
    Guard's MitM CA → UNABLE_TO_VERIFY_LEAF_SIGNATURE. Those API hosts stay in
    _local_bypass_pac_lines() as DIRECT; Prompt Log for Claude is via Desktop
    Apps Monitor (+ browser claude.ai MitM when targeted).

    Search engines (google.com etc.) are omitted here so they use soft Search Log
    routing (PROXY; DIRECT) — Windows used to lose Search Logs on every MitM blip.
    """
    strict = _targets_fail_closed()
    route = f"PROXY {proxy_addr}" if strict else f"PROXY {proxy_addr}; DIRECT"
    lines = [
        "    // Target AI hosts (admin Target Websites)"
        + (" — fail-closed: no DIRECT fallback, desktop AI apps cannot bypass Guard." if strict else "."),
        "    // Claude Code API (api.anthropic.com) is a soft companion below; other Anthropic hosts DIRECT.",
        "    // Search engines are NOT in aiMap — see Search Logs soft PROXY below.",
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
# Prompts from these apps are still covered by Desktop Apps Monitor (process-level).
PAC_DIRECT_ALLOWLIST: dict[str, str] = {
    "cursor.com": "Cursor IDE product API (Electron leaf-signature)",
    "cursor.sh": "Cursor IDE product API (Electron leaf-signature)",
    "cursorapi.com": "Cursor IDE product API (Electron leaf-signature)",
    "anysphere.co": "Cursor IDE product API (Electron leaf-signature)",
    "anysphere.com": "Cursor IDE product API (Electron leaf-signature)",
    "anthropic.com": "Claude Code / Node (except api.anthropic.com, which is soft PROXY)",
    "claude.com": "Claude product site (Desktop Apps Monitor covers prompts)",
    "cloudcode-pa.googleapis.com": "Antigravity IDE Code Assist (leaf-signature)",
    "daily-cloudcode-pa.googleapis.com": "Antigravity IDE Code Assist (leaf-signature)",
    "teams.microsoft.com": "Microsoft Teams (pinned TLS / own cert path)",
    "teams.live.com": "Microsoft Teams (pinned TLS / own cert path)",
    "skype.com": "Teams/Skype signaling (pinned TLS)",
    "office.net": "Teams/Office CDN + NEL (pinned TLS)",
}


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
        # Cursor / IDE product APIs must never go through Guard MITM (PAC mode=all
        # would otherwise PROXY them → UNABLE_TO_VERIFY_LEAF_SIGNATURE in Electron).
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
        '    if ((host === "anthropic.com" || shExpMatch(host, "*.anthropic.com")) && host !== "api.anthropic.com"',
        '        || host === "claude.com" || shExpMatch(host, "*.claude.com")) {',
        '        return "DIRECT";',
        "    }",
        "",
        # Antigravity IDE Code Assist APIs — same leaf-signature risk as Cursor (Mac fail-closed).
        # Desktop Apps Monitor covers prompts; do not MitM cloudcode for the IDE binary.
        '    if (host === "cloudcode-pa.googleapis.com"',
        '        || host === "daily-cloudcode-pa.googleapis.com"',
        '        || shExpMatch(host, "*.cloudcode-pa.googleapis.com")) {',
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


def _expand_ai_companion_hosts(hosts: list[str]) -> list[str]:
    """When a Target AI chat host is monitored, also PROXY its product API siblings.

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
            # graph.microsoft.com stays DIRECT — MitM breaks Teams/Office (certificate unknown)
            # and cuts connections. Copilot prompts stay covered by Desktop Apps Monitor.
        ):
            _add(h)

    # File BYTES go to a separate upload CDN, not the chat host. Without these the
    # desktop apps (no extension) upload straight past Guard: the proxy only saw the
    # file name ("FILE/VOICE SEND (cache miss)") and a PIN-code .txt was allowed.
    # helpers_prompts already extracts + rule-checks uploads on these hosts.
    if _has("chatgpt.com", "chat.openai.com", "openai.com"):
        for h in ("oaiusercontent.com", "files.oaiusercontent.com"):
            _add(h)
    # Claude Code (Claude app "Code" / CLI) → Anthropic Messages API. Soft route:
    # proxy only inspects the newest user turn (see responses_addon), DIRECT if Guard is down.
    if _has("claude.ai"):
        _add("api.anthropic.com")
    # Claude uploads go to claude.ai/api/…/upload (already a Target). Do NOT add
    # claudeusercontent.com: it also carries bridge.claudeusercontent.com, the Claude
    # app's device WebSocket — MitM there broke it (ABNORMAL_CLOSURE).

    # Gemini Ask chat + OAuth — Guard PROXY (EXE 443 firewall needs MitM path).
    # Do NOT add Antigravity cloudcode hosts here (Gemini Ask ON must not MitM AG IDE).
    if _has("gemini.google.com", "bard.google.com"):
        for h in (
            "gemini.google.com",
            "bard.google.com",
            "generativelanguage.googleapis.com",
            "alkalimakersuite-pa.clients6.google.com",
            "content-alkalicore-pa.googleapis.com",
            "aitk.googleapis.com",
            "www.googleapis.com",
            "googleapis.com",
            "clients6.google.com",
            "ogads-pa.clients6.google.com",
            "oauth2.googleapis.com",
            "accounts.google.com",
        ):
            _add(h)

    # Antigravity Code Assist product APIs — PROXY for DLP path; OAuth stays DIRECT.
    if _has("antigravity.google"):
        for h in (
            "antigravity.google",
            "daily-cloudcode-pa.googleapis.com",
            "cloudcode-pa.googleapis.com",
            "generativelanguage.googleapis.com",
            "aitk.googleapis.com",
        ):
            _add(h)

    out.sort()
    return out


_OWN_SEARCH_MARKER = "// Search Logs only (Guard)"


def _search_engine_pac_lines(proxy_addr: str) -> list[str]:
    """Always proxy search engines so Search Logs capture every browser search/click.

    Does not apply DLP. Other websites stay DIRECT in targets mode so they are
    never slowed or broken by Guard. PROXY includes DIRECT fail-open.
    """
    return [
        f"    {_OWN_SEARCH_MARKER} — every browser search + result click on this laptop",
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
        '        || host === "msn.com" || shExpMatch(host, "*.msn.com")) {',
        f'        return "PROXY {proxy_addr}; DIRECT";',
        "    }",
        "",
    ]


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
        cached_apps = data.get("apps_monitor_hosts") or data.get("cached_apps_monitor_sites")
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

    hosts: list[str] = []
    seen: set[str] = set()
    for t in targets:
        if not isinstance(t, dict):
            continue
        monitored = bool(t.get("monitored")) or str(t.get("status") or "").upper() in ("MONITORED", "BLOCKED")
        block_site = bool(t.get("block_site")) or str(t.get("status") or "").upper() == "BLOCKED"
        # Apps Monitor ON alone must PROXY that domain (desktop ChatGPT/Claude/Gemini Ask).
        apps_on = bool(t.get("apps_monitor_enabled")) if "apps_monitor_enabled" in t else False
        if not monitored and not block_site and not apps_on:
            continue
        d = _normalize_domain(str(t.get("domain") or ""))
        if not d or d in seen:
            continue
        seen.add(d)
        hosts.append(d)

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
    # Copilot / Gemini Ask API siblings — soft PROXY on Mac (never fail-closed OAuth).
    expanded = _expand_ai_companion_hosts(list(primary_hosts))
    primary_set = {h.lower().strip(".") for h in primary_hosts}
    companion_hosts = [h for h in expanded if h.lower().strip(".") not in primary_set]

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
    # Primary Targets fail-closed (Mac); companions soft. Search engines ALWAYS
    # soft-PROXY so Windows/Mac Search Logs stay on even if route mode changes.
    lines += _strict_target_pac_lines(primary_hosts, proxy_addr)
    lines += _soft_companion_pac_lines(companion_hosts, proxy_addr)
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
    """Normalize PROXY returns to include DIRECT fallback.

    strip_legacy_search: only for PAC bodies fetched from an OLDER server build.
    Guard's own PAC (build_pac_from_targets) carries _search_engine_pac_lines(),
    which this regex also matches — stripping it there routed every search engine
    DIRECT and Search Logs silently stopped.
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
    # Ensure every PROXY return has ; DIRECT fallback so cutting connection doesn't block websites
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
