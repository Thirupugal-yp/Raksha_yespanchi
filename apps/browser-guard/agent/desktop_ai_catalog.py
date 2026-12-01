"""Canonical desktop AI app identities (Windows EXE + macOS .app).

Shared by agent_desktop_apps, failsafe cleanup, and uninstall so firewall /
proxy rules never leave orphans when the catalog grows.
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
    # Google Gemini / Gemini Ask desktop (real path: %LOCALAPPDATA%\Google\Gemini\)
    "gemini.exe": ("gemini.google.com", "https://gemini.google.com/"),
    "googlegemini.exe": ("gemini.google.com", "https://gemini.google.com/"),
    "google gemini.exe": ("gemini.google.com", "https://gemini.google.com/"),
    "geminiapplauncher.exe": ("gemini.google.com", "https://gemini.google.com/"),
    # Google app for desktop search launcher (separate from Gemini Ask)
    "google.exe": ("www.google.com", "https://www.google.com/"),
    # Microsoft Copilot (Win32 + Store / WebView2 shell names)
    "copilot.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "copilotapp.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "copilotapphost.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "microsoftcopilot.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "windowscopilot.exe": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    # DeepSeek (web chat + Harness desktop)
    "deepseek.exe": ("chat.deepseek.com", "https://chat.deepseek.com/"),
    "deepseek harness.exe": ("chat.deepseek.com", "https://chat.deepseek.com/"),
    "deepseek-harness.exe": ("chat.deepseek.com", "https://chat.deepseek.com/"),
    # Perplexity
    "perplexity.exe": ("www.perplexity.ai", "https://www.perplexity.ai/"),
    # Extra AI shells often used beside the big six
    # Primary host = Target URL admins add (cursor.com). api2.cursor.sh is API sibling alias.
    "cursor.exe": ("cursor.com", "https://cursor.com/"),
    # Google Antigravity IDE (Electron) — product host antigravity.google
    "antigravity.exe": ("antigravity.google", "https://antigravity.google/"),
    "antigravity ide.exe": ("antigravity.google", "https://antigravity.google/"),
    "chatbox.exe": ("chatboxai.app", "https://chatboxai.app/"),
    "jan.exe": ("jan.ai", "https://jan.ai/"),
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
    "Gemini": ("gemini.google.com", "https://gemini.google.com/"),
    "Google Gemini": ("gemini.google.com", "https://gemini.google.com/"),
    "Google Ask": ("gemini.google.com", "https://gemini.google.com/"),
    "Ask Google": ("gemini.google.com", "https://gemini.google.com/"),
    "Gemini Ask": ("gemini.google.com", "https://gemini.google.com/"),
    "Google": ("www.google.com", "https://www.google.com/"),
    "Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "CopilotApp": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "Microsoft Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "Windows Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "DeepSeek": ("chat.deepseek.com", "https://chat.deepseek.com/"),
    "DeepSeek Harness": ("chat.deepseek.com", "https://chat.deepseek.com/"),
    "Perplexity": ("www.perplexity.ai", "https://www.perplexity.ai/"),
    "Cursor": ("cursor.com", "https://cursor.com/"),
    "Antigravity": ("antigravity.google", "https://antigravity.google/"),
    "Antigravity IDE": ("antigravity.google", "https://antigravity.google/"),
    "Chatbox": ("chatboxai.app", "https://chatboxai.app/"),
    "Jan": ("jan.ai", "https://jan.ai/"),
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
    "com.google.gemini": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.GeminiDesktop": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.gemini.desktop": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.Gemini": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.geminiask": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.GeminiAsk": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.ask": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.GoogleAsk": ("gemini.google.com", "https://gemini.google.com/"),
    "com.google.antigravity": ("antigravity.google", "https://antigravity.google/"),
    "com.google.antigravity-ide": ("antigravity.google", "https://antigravity.google/"),
    "com.microsoft.copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "com.microsoft.MicrosoftCopilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "com.microsoft.Copilot": ("copilot.microsoft.com", "https://copilot.microsoft.com/"),
    "com.deepseek.chat": ("chat.deepseek.com", "https://chat.deepseek.com/"),
    "ai.perplexity.mac": ("www.perplexity.ai", "https://www.perplexity.ai/"),
    "com.perplexity.app": ("www.perplexity.ai", "https://www.perplexity.ai/"),
    "com.todesktop.230313mzl4w4u92": ("cursor.com", "https://cursor.com/"),  # Cursor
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
    # Google search launcher (Google.GoogleAppForDesktop) — not Gemini
    ("LOCALAPPDATA", r"Google\Google\google.exe"),
    ("LOCALAPPDATA", r"Google\Google\Application\google.exe"),
    ("LOCALAPPDATA", r"Programs\Copilot\Copilot.exe"),
    ("LOCALAPPDATA", r"Programs\Microsoft Copilot\Copilot.exe"),
    ("LOCALAPPDATA", r"Programs\DeepSeek\DeepSeek.exe"),
    ("LOCALAPPDATA", r"Programs\DeepSeek Harness\DeepSeek Harness.exe"),
    ("LOCALAPPDATA", r"Programs\Perplexity\Perplexity.exe"),
    ("LOCALAPPDATA", r"Perplexity\Perplexity.exe"),
    ("LOCALAPPDATA", r"Programs\Antigravity\Antigravity.exe"),
    ("LOCALAPPDATA", r"Programs\Antigravity IDE\Antigravity IDE.exe"),
    ("LOCALAPPDATA", r"Antigravity\Antigravity.exe"),
)

DESKTOP_AI_WIN_WALK_ROOTS: tuple[tuple[str, str], ...] = (
    ("LOCALAPPDATA", r"AnthropicClaude"),
    ("LOCALAPPDATA", r"Programs\Claude"),
    ("LOCALAPPDATA", r"Programs\ChatGPT"),
    ("LOCALAPPDATA", r"Programs\Gemini"),
    ("LOCALAPPDATA", r"Programs\Google Gemini"),
    ("LOCALAPPDATA", r"Google\Gemini"),
    ("LOCALAPPDATA", r"Google\Google"),
    ("LOCALAPPDATA", r"Programs\Copilot"),
    ("LOCALAPPDATA", r"Programs\Microsoft Copilot"),
    ("LOCALAPPDATA", r"Programs\DeepSeek"),
    ("LOCALAPPDATA", r"Programs\DeepSeek Harness"),
    ("LOCALAPPDATA", r"Programs\Perplexity"),
    ("LOCALAPPDATA", r"Perplexity"),
    ("LOCALAPPDATA", r"Programs\Antigravity"),
    ("LOCALAPPDATA", r"Programs\Antigravity IDE"),
    ("LOCALAPPDATA", r"Antigravity"),
    ("LOCALAPPDATA", r"Packages"),  # Store/MSIX (OpenAI.Codex_*, etc.)
)


# IDE / Code Assist shells: Apps Monitor (predict/Send) YES, direct-443 firewall NO.
# Blocking their 443 breaks OAuth + product APIs (Antigravity Code Assist, Cursor,
# Claude Code) with dial tcp …:443 i/o timeout / UNABLE_TO_VERIFY_LEAF_SIGNATURE.
# Chat desktops (ChatGPT/Claude/Gemini/…) still get the Windows 443 force-through-proxy.
DESKTOP_AI_IDE_EXES: frozenset[str] = frozenset(
    {
        "cursor.exe",
        "antigravity.exe",
        "antigravity ide.exe",
        "claude-code.exe",
        "claudecode.exe",
    }
)


def desktop_ai_firewall_basenames() -> tuple[str, ...]:
    """Windows EXE basenames that receive YP-Raksha desktop *443 block rules.

    Excludes IDE shells — those keep DIRECT 443 for OAuth/API; prompts still go
    through Desktop Apps Monitor.
    """
    return tuple(
        sorted(name for name in DESKTOP_AI_WIN_EXES if name.lower() not in DESKTOP_AI_IDE_EXES)
    )


def desktop_ai_ide_basenames() -> tuple[str, ...]:
    """IDE EXEs that must never keep a leftover YP-Raksha *443 firewall rule."""
    return tuple(sorted(DESKTOP_AI_IDE_EXES))
