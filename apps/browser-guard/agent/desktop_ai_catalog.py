"""Canonical desktop AI app identities (Windows EXE + macOS .app).

Shared by agent_desktop_apps, failsafe cleanup, and uninstall so firewall /
proxy rules never leave orphans when the catalog grows.

Chat desktops (full MitM + Win 443 when Apps Monitor ON):
  ChatGPT, Claude, Gemini App / Ask, Copilot

Claude Code remains an IDE shell (Apps Monitor identity YES, direct-443
firewall NO) under the Claude desktop family.
"""

from __future__ import annotations

# Windows process basenames → (primary host, canonical URL).
# Match is case-insensitive and exact on the basename.
DESKTOP_AI_WIN_EXES: dict[str, tuple[str, str]] = {
    # ChatGPT / OpenAI (Store + classic + Codex rebrand sibling)
    "chatgpt.exe": ("chatgpt.com", "https://chatgpt.com/"),
    "codex.exe": ("chatgpt.com", "https://chatgpt.com/"),
    # Claude / Anthropic (desktop chat + Claude Code)
    "claude.exe": ("claude.ai", "https://claude.ai/"),
    "claude-code.exe": ("claude.ai", "https://claude.ai/"),
    "claudecode.exe": ("claude.ai", "https://claude.ai/"),
    # Google Gemini desktop app (gemini.google/desktop) + legacy Gemini Ask names.
    # Live Mac app: /Applications/Gemini.app (bundle com.google.GeminiMacOS).
    "gemini.exe": ("gemini.google.com", "https://gemini.google.com/"),
    "googlegemini.exe": ("gemini.google.com", "https://gemini.google.com/"),
    "google gemini.exe": ("gemini.google.com", "https://gemini.google.com/"),
    "geminiapplauncher.exe": ("gemini.google.com", "https://gemini.google.com/"),
    "geminimacos.exe": ("gemini.google.com", "https://gemini.google.com/"),
    # Microsoft Copilot (Win32 + Store / WebView2 shell names)
    "copilot.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "copilotapp.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "copilotapphost.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "microsoftcopilot.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "windowscopilot.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
}

# macOS frontmost application names / bundle display names → (host, url).
DESKTOP_AI_MAC_APPS: dict[str, tuple[str, str]] = {
    "ChatGPT": ("chatgpt.com", "https://chatgpt.com/"),
    "Codex": ("chatgpt.com", "https://chatgpt.com/"),
    "Claude": ("claude.ai", "https://claude.ai/"),
    "Claude Helper": ("claude.ai", "https://claude.ai/"),
    "Claude Code": ("claude.ai", "https://claude.ai/"),
    "ClaudeCode": ("claude.ai", "https://claude.ai/"),
    "Anthropic Claude": ("claude.ai", "https://claude.ai/"),
    # Official desktop product name is "Gemini" (/Applications/Gemini.app).
    "Gemini": ("gemini.google.com", "https://gemini.google.com/"),
    "Google Gemini": ("gemini.google.com", "https://gemini.google.com/"),
    "Gemini Desktop": ("gemini.google.com", "https://gemini.google.com/"),
    # Legacy / overlay names (still map to same Apps Monitor host).
    "Google Ask": ("gemini.google.com", "https://gemini.google.com/"),
    "Ask Google": ("gemini.google.com", "https://gemini.google.com/"),
    "Gemini Ask": ("gemini.google.com", "https://gemini.google.com/"),
    "Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "CopilotApp": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "Microsoft Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "Windows Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
}

# macOS bundle IDs → (host, url). ChatGPT desktop ships as com.openai.codex.
DESKTOP_AI_MAC_BUNDLE_IDS: dict[str, tuple[str, str]] = {
    "com.openai.chat": ("chatgpt.com", "https://chatgpt.com/"),
    "com.openai.chatgpt": ("chatgpt.com", "https://chatgpt.com/"),
    "com.openai.codex": ("chatgpt.com", "https://chatgpt.com/"),
    "com.anthropic.claudefordesktop": ("claude.ai", "https://claude.ai/"),
    "com.anthropic.claude": ("claude.ai", "https://claude.ai/"),
    "com.anthropic.claude.desktop": ("claude.ai", "https://claude.ai/"),
    "com.anthropic.Claude": ("claude.ai", "https://claude.ai/"),
    "com.anthropic.claude-code": ("claude.ai", "https://claude.ai/"),
    "com.anthropic.claudecode": ("claude.ai", "https://claude.ai/"),
    # Live Gemini for desktop (Mac App Store / Google download) — verified on device.
    "com.google.GeminiMacOS": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.GeminiMacOS.launcher": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.gemini": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.GeminiDesktop": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.gemini.desktop": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.Gemini": ("gemini.google.com", "https://gemini.google.com/"),
    # Legacy Gemini Ask overlay / older builds
    "com.google.geminiask": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.GeminiAsk": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.ask": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.GoogleAsk": ("gemini.google.com", "https://gemini.google.com/"),
    "com.microsoft.copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "com.microsoft.MicrosoftCopilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "com.microsoft.Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    # Microsoft 365 Copilot desktop (/Applications/Copilot.app) — verified on device.
    "com.microsoft.m365copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
}

# Known install path seeds under %LOCALAPPDATA% / %APPDATA% (Windows).
DESKTOP_AI_WIN_PATH_SEEDS: tuple[tuple[str, str], ...] = (
    ("LOCALAPPDATA", r"Programs\ChatGPT\ChatGPT.exe"),
    ("LOCALAPPDATA", r"Programs\ChatGPT\Codex.exe"),
    ("LOCALAPPDATA", r"Programs\Claude\Claude.exe"),
    ("LOCALAPPDATA", r"AnthropicClaude\claude.exe"),
    ("APPDATA", r"Claude\Claude.exe"),
    ("LOCALAPPDATA", r"Programs\Gemini\Gemini.exe"),
    ("LOCALAPPDATA", r"Programs\Google Gemini\GoogleGemini.exe"),
    ("LOCALAPPDATA", r"Programs\Google Gemini\Gemini.exe"),
    # Official Gemini Ask desktop (winget Google.GeminiDesktop)
    ("LOCALAPPDATA", r"Google\Gemini\Gemini.exe"),
    ("LOCALAPPDATA", r"Google\Gemini\GeminiAppLauncher.exe"),
    ("LOCALAPPDATA", r"Programs\Copilot\Copilot.exe"),
    ("LOCALAPPDATA", r"Programs\Microsoft Copilot\Copilot.exe"),
)

DESKTOP_AI_WIN_WALK_ROOTS: tuple[tuple[str, str], ...] = (
    ("LOCALAPPDATA", r"AnthropicClaude"),
    ("LOCALAPPDATA", r"Programs\Claude"),
    ("LOCALAPPDATA", r"Programs\ChatGPT"),
    ("LOCALAPPDATA", r"Programs\Gemini"),
    ("LOCALAPPDATA", r"Programs\Google Gemini"),
    ("LOCALAPPDATA", r"Google\Gemini"),
    ("LOCALAPPDATA", r"Programs\Copilot"),
    ("LOCALAPPDATA", r"Programs\Microsoft Copilot"),
    ("LOCALAPPDATA", r"Packages"),  # Store/MSIX (OpenAI.Codex_*, etc.)
)


# IDE / Code Assist shells: Apps Monitor (identity / Send gate) YES, direct-443 firewall NO.
# Blocking their 443 breaks OAuth + product APIs with dial tcp …:443
# i/o timeout / UNABLE_TO_VERIFY_LEAF_SIGNATURE.
# Chat desktops (ChatGPT/Claude/Gemini/Copilot) still get the Windows 443 force-through-proxy.
DESKTOP_AI_IDE_EXES: frozenset[str] = frozenset(
    {
        "claude-code.exe",
        "claudecode.exe",
    }
)


def desktop_ai_firewall_basenames() -> tuple[str, ...]:
    """Windows EXE basenames that receive YP-Raksha desktop *443 block rules.

    Excludes IDE shells — those keep DIRECT 443 for OAuth/API; Apps Monitor
    still recognizes the process when the admin Target App is enabled.
    """
    return tuple(
        sorted(name for name in desktop_ai_windows_apps() if name.lower() not in DESKTOP_AI_IDE_EXES)
    )


def desktop_ai_ide_basenames() -> tuple[str, ...]:
    """IDE EXEs that must never keep a leftover YP-Raksha *443 firewall rule."""
    return tuple(sorted(DESKTOP_AI_IDE_EXES))


# Runtime overlay from GET /api/browser-ai/target-apps?for=agent so UI DB catalog
# and agent domain aliases stay aligned (EXE→host maps remain local).
_GATEWAY_TARGET_APP_HOSTS: dict[str, str] = {}
_GATEWAY_WINDOWS_APPS: dict[str, tuple[str, str]] = {}
_GATEWAY_MAC_APPS: dict[str, tuple[str, str]] = {}
_GATEWAY_APP_ALIASES: dict[str, set[str]] = {}


def apply_gateway_target_apps_catalog(apps: list | None) -> None:
    """Merge admin Target Apps catalog domains/aliases into the runtime host map."""
    global _GATEWAY_TARGET_APP_HOSTS, _GATEWAY_WINDOWS_APPS, _GATEWAY_MAC_APPS, _GATEWAY_APP_ALIASES
    merged: dict[str, str] = {}
    windows: dict[str, tuple[str, str]] = {}
    mac: dict[str, tuple[str, str]] = {}
    groups: dict[str, set[str]] = {}
    if not isinstance(apps, list):
        _GATEWAY_TARGET_APP_HOSTS = merged
        _GATEWAY_WINDOWS_APPS, _GATEWAY_MAC_APPS = windows, mac
        _GATEWAY_APP_ALIASES = groups
        return
    for row in apps:
        if not isinstance(row, dict):
            continue
        platform = str(row.get("platform") or row.get("app_key") or "").strip() or "custom"
        hosts = [str(row.get("domain") or "")]
        primary = hosts[0].strip().lower().lstrip("*.")
        if primary:
            pair = (primary, f"https://{primary}/")
            for field, dest, suffix in (("windows_exes", windows, ".exe"), ("mac_bundle_ids", mac, "")):
                values = row.get(field) or []
                if isinstance(values, list):
                    for value in values:
                        key = str(value or "").strip().lower()
                        if key and (not suffix or key.endswith(suffix)):
                            dest.setdefault(key, pair)
        aliases = row.get("aliases") or []
        if isinstance(aliases, list):
            hosts.extend(str(a) for a in aliases)
        group = {h.strip().lower().lstrip("*.") for h in hosts if h.strip()}
        for h in hosts:
            host = h.strip().lower().lstrip("*.")
            if not host:
                continue
            merged[host] = platform
            groups[host] = group
    _GATEWAY_TARGET_APP_HOSTS = merged
    _GATEWAY_WINDOWS_APPS, _GATEWAY_MAC_APPS = windows, mac
    _GATEWAY_APP_ALIASES = groups


def desktop_ai_host_aliases(host: str) -> set[str]:
    return set(_GATEWAY_APP_ALIASES.get((host or "").strip().lower(), set()))


def desktop_ai_windows_apps() -> dict[str, tuple[str, str]]:
    return {**DESKTOP_AI_WIN_EXES, **_GATEWAY_WINDOWS_APPS}


def desktop_ai_mac_bundles() -> dict[str, tuple[str, str]]:
    return {**{k.lower(): v for k, v in DESKTOP_AI_MAC_BUNDLE_IDS.items()}, **_GATEWAY_MAC_APPS}


def gateway_target_app_hosts() -> dict[str, str]:
    """host → platform from the last gateway Target Apps catalog refresh."""
    return dict(_GATEWAY_TARGET_APP_HOSTS)
