"""Canonical desktop AI app identities (Windows EXE + macOS .app).

Shared by agent_desktop_apps, failsafe cleanup, and uninstall so firewall /
proxy rules never leave orphans when the catalog grows.

Chat desktops (full MitM + Win 443 when Apps Monitor ON):
  ChatGPT, Claude, Gemini Ask, Copilot, Perplexity

IDE / Code Assist shells (Apps Monitor identity YES, direct-443 firewall NO,
PAC product hosts stay DIRECT to avoid Electron/Node leaf-signature errors):
  Claude Code, Cursor, Antigravity, VS Code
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
    # Perplexity desktop
    "perplexity.exe": ("perplexity.ai", "https://www.perplexity.ai/"),
    # IDE / Code Assist — Apps Monitor identity only (see DESKTOP_AI_IDE_EXES)
    "cursor.exe": ("cursor.com", "https://cursor.com/"),
    "cursor helper.exe": ("cursor.com", "https://cursor.com/"),
    "antigravity.exe": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    "antigravity ide.exe": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    "antigravityide.exe": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    "code.exe": ("vscode.dev", "https://code.visualstudio.com/"),
    "code - insiders.exe": ("vscode.dev", "https://code.visualstudio.com/"),
    "code helper (plugin).exe": ("vscode.dev", "https://code.visualstudio.com/"),
    "code helper (renderer).exe": ("vscode.dev", "https://code.visualstudio.com/"),
    "code helper (gpu).exe": ("vscode.dev", "https://code.visualstudio.com/"),
    "code - oss.exe": ("vscode.dev", "https://code.visualstudio.com/"),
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
    "Perplexity": ("perplexity.ai", "https://www.perplexity.ai/"),
    # IDE shells
    "Cursor": ("cursor.com", "https://cursor.com/"),
    "Cursor Helper": ("cursor.com", "https://cursor.com/"),
    "Antigravity": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    "Antigravity IDE": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    "Code": ("vscode.dev", "https://code.visualstudio.com/"),
    "Code - Insiders": ("vscode.dev", "https://code.visualstudio.com/"),
    "Code - OSS": ("vscode.dev", "https://code.visualstudio.com/"),
    "Visual Studio Code": ("vscode.dev", "https://code.visualstudio.com/"),
    "Visual Studio Code - Insiders": ("vscode.dev", "https://code.visualstudio.com/"),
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
    "ai.perplexity.mac": ("perplexity.ai", "https://www.perplexity.ai/"),
    "ai.perplexity.Perplexity": ("perplexity.ai", "https://www.perplexity.ai/"),
    # Cursor (Electron / ToDesktop)
    "com.todesktop.230313mzl4w4u92": ("cursor.com", "https://cursor.com/"),
    "com.anysphere.cursor": ("cursor.com", "https://cursor.com/"),
    "com.cursor.Cursor": ("cursor.com", "https://cursor.com/"),
    # Antigravity
    "com.google.antigravity": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    "com.google.Antigravity": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    "com.google.antigravity.ide": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    # /Applications/Antigravity IDE.app (Electron) — verified on device.
    "com.google.antigravity-ide": ("cloudcode-pa.googleapis.com", "https://antigravity.google/"),
    # VS Code
    "com.microsoft.VSCode": ("vscode.dev", "https://code.visualstudio.com/"),
    "com.microsoft.VSCodeInsiders": ("vscode.dev", "https://code.visualstudio.com/"),
    "com.microsoft.VSCodeExploration": ("vscode.dev", "https://code.visualstudio.com/"),
    "com.visualstudio.code.oss": ("vscode.dev", "https://code.visualstudio.com/"),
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
    ("LOCALAPPDATA", r"Programs\Perplexity\Perplexity.exe"),
    ("LOCALAPPDATA", r"Programs\cursor\Cursor.exe"),
    ("LOCALAPPDATA", r"Programs\Cursor\Cursor.exe"),
    ("LOCALAPPDATA", r"Programs\Antigravity\Antigravity.exe"),
    ("LOCALAPPDATA", r"Programs\Antigravity IDE\Antigravity.exe"),
    ("LOCALAPPDATA", r"Programs\Microsoft VS Code\Code.exe"),
    ("LOCALAPPDATA", r"Programs\Microsoft VS Code Insiders\Code - Insiders.exe"),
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
    ("LOCALAPPDATA", r"Programs\Perplexity"),
    ("LOCALAPPDATA", r"Programs\cursor"),
    ("LOCALAPPDATA", r"Programs\Cursor"),
    ("LOCALAPPDATA", r"Programs\Antigravity"),
    ("LOCALAPPDATA", r"Programs\Microsoft VS Code"),
    ("LOCALAPPDATA", r"Programs\Microsoft VS Code Insiders"),
    ("LOCALAPPDATA", r"Packages"),  # Store/MSIX (OpenAI.Codex_*, etc.)
)


# IDE / Code Assist shells: Apps Monitor (identity / Send gate) YES, direct-443 firewall NO.
# Blocking their 443 breaks OAuth + product APIs with dial tcp …:443
# i/o timeout / UNABLE_TO_VERIFY_LEAF_SIGNATURE.
# Chat desktops (ChatGPT/Claude/Gemini/Copilot/Perplexity) still get the Windows 443 force-through-proxy.
DESKTOP_AI_IDE_EXES: frozenset[str] = frozenset(
    {
        "claude-code.exe",
        "claudecode.exe",
        "cursor.exe",
        "cursor helper.exe",
        "antigravity.exe",
        "antigravity ide.exe",
        "antigravityide.exe",
        "code.exe",
        "code - insiders.exe",
        "code helper (plugin).exe",
        "code helper (renderer).exe",
        "code helper (gpu).exe",
        "code - oss.exe",
    }
)


def desktop_ai_firewall_basenames() -> tuple[str, ...]:
    """Windows EXE basenames that receive YP-Raksha desktop *443 block rules.

    Excludes IDE shells — those keep DIRECT 443 for OAuth/API; Apps Monitor
    still recognizes the process when the admin Target App is enabled.
    """
    return tuple(
        sorted(name for name in DESKTOP_AI_WIN_EXES if name.lower() not in DESKTOP_AI_IDE_EXES)
    )


def desktop_ai_ide_basenames() -> tuple[str, ...]:
    """IDE EXEs that must never keep a leftover YP-Raksha *443 firewall rule."""
    return tuple(sorted(DESKTOP_AI_IDE_EXES))


# Runtime overlay from GET /api/browser-ai/target-apps?for=agent so UI DB catalog
# and agent domain aliases stay aligned (EXE→host maps remain local).
_GATEWAY_TARGET_APP_HOSTS: dict[str, str] = {}


def apply_gateway_target_apps_catalog(apps: list | None) -> None:
    """Merge admin Target Apps catalog domains/aliases into the runtime host map."""
    global _GATEWAY_TARGET_APP_HOSTS
    merged: dict[str, str] = {}
    if not isinstance(apps, list):
        _GATEWAY_TARGET_APP_HOSTS = merged
        return
    for row in apps:
        if not isinstance(row, dict):
            continue
        platform = str(row.get("platform") or row.get("app_key") or "").strip() or "custom"
        hosts = [str(row.get("domain") or "")]
        aliases = row.get("aliases") or []
        if isinstance(aliases, list):
            hosts.extend(str(a) for a in aliases)
        for h in hosts:
            host = h.strip().lower().lstrip("*.")
            if not host:
                continue
            merged[host] = platform
    _GATEWAY_TARGET_APP_HOSTS = merged


def gateway_target_app_hosts() -> dict[str, str]:
    """host → platform from the last gateway Target Apps catalog refresh."""
    return dict(_GATEWAY_TARGET_APP_HOSTS)
