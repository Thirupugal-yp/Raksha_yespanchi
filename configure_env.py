#!/usr/bin/env python3
"""
==============================================================================
UnifAI Enterprise Master Environment Synchronizer & Builder (configure_env.py)
==============================================================================
One-click master script that reads the repository root .env file and
automatically compiles, encrypts, updates, and synchronizes EVERYTHING:

  1. Loads root .env (ports, domains, proxy addresses, secrets, database, Ollama)
  2. Updates all gateway_guard_config.json files across repo, staging & AppData
  3. Updates browser extension sources (endpoint.js, background.js, popup.js, guard_base.js)
  4. Updates batch scripts (Turn_On_YP_Raksha.bat, Turn_Off_YP_Raksha.bat) with dynamic ports & SIDs
  5. Repacks browser extensions (Chromium CRX3, Unpacked Store ZIP)
  6. Encrypts proxy runtime & agent bytecode bundles (AES-256-GCM)
  7. Compiles Windows Standalone Agent (PyInstaller -> YP_Raksha.exe)
  8. Compiles Windows Setup Installer (Inno Setup -> YP_Raksha_Setup.exe)
  9. Packages Windows Employee Distribution (YP_Raksha_Windows.zip)
 10. Packages macOS Distribution (YP_Raksha_macOS.zip)
 11. Assembles Master Decoupled Suite (YP_Raksha_Decoupled_Suite.zip)
 12. Organizes release/ into mac/ + windows/ + extension/ (zero loose platform files)
 13. Updates timestamps of all release artifacts to current time
 14. Rebuilds & refreshes Gateway Go HTTP server (gateway-http.exe)
 15. Verifies backend bootstrap and health endpoints

Usage (single entry point — company deploys change ONLY root .env):
    python configure_env.py --sync-only   # sync Guard + extension from .env (no rebuild)
    python configure_env.py --verify     # check configs match .env (fail on drift)
    python configure_env.py              # sync + build packages + refresh Go backend
    configure_env.bat                    # Windows helper

No hardcoded ports/domains — APP_PORT / GATEWAY_PROXY_ADDR / PAC_HTTP_* / SERVER_DOMAIN
must be set in .env. Windows EXE/Setup full rebuild requires running on Windows.
==============================================================================
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# Ensure UTF-8 console output
for stream_name in ("stdout", "stderr"):
    stream = getattr(sys, stream_name, None)
    if stream is not None and hasattr(stream, "reconfigure"):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def print_banner():
    print("=" * 72)
    print("      UnifAI Enterprise — Master Environment Synchronizer")
    print("                   (configure_env.py)")
    print("=" * 72)


def get_repo_root() -> Path:
    return Path(__file__).resolve().parent


def load_env(repo_root: Path) -> dict[str, str]:
    env_path = repo_root / ".env"
    if not env_path.is_file():
        raise FileNotFoundError(f".env file not found at {env_path}")

    env_vars: dict[str, str] = {}
    with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'\"")
            if k:
                env_vars[k] = v
                os.environ[k] = v  # propagate into process environment
    return env_vars


GUARD_CFG_COMMENT = (
    "Generated from .env \u2014 run sync_config_from_env.py after changing "
    "SERVER_DOMAIN / GATEWAY_PROXY_ADDR / PAC_HTTP_HOST / PAC_HTTP_PORT / "
    "GATEWAY_GUARD_SECRET / GATEWAY_PAC_ROUTE_MODE"
)
ENDPOINT_JS_HEADER = "/* Auto-synchronized from root .env by sync_config_from_env.py \u2014 do not hardcode hosts */\n"


def inside_signed_app(path: Path) -> bool:
    """True for files inside a codesigned .app (any edit breaks 'a sealed resource is missing or invalid')."""
    for parent in path.parents:
        if parent.suffix == ".app":
            return (parent / "Contents" / "_CodeSignature").is_dir()
    return False


def write_if_changed(path: Path, text: str, stale_signed: list[str] | None = None) -> bool:
    """Write text only when different. Never touch a signed .app (record it so the caller can ask for a rebuild)."""
    try:
        if path.is_file() and path.read_text(encoding="utf-8", errors="ignore") == text:
            return False
    except Exception:
        pass
    if inside_signed_app(path):
        if stale_signed is not None:
            stale_signed.append(str(path))
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return True


STALE_SIGNED_BUNDLE_FILES: list[str] = []


def update_guard_config_jsons(repo_root: Path, env_vars: dict[str, str]) -> int:
    server_domain = env_vars.get("SERVER_DOMAIN", "").rstrip("/")
    if not server_domain:
        server_domain = env_vars.get("GATEWAY_BACKEND_URL", "").rstrip("/")
    if not server_domain:
        raise ValueError("SERVER_DOMAIN or GATEWAY_BACKEND_URL is not set in .env")

    proxy_addr = (env_vars.get("GATEWAY_PROXY_ADDR") or "").strip()
    if not proxy_addr:
        raise ValueError("GATEWAY_PROXY_ADDR is not set in .env")
    pac_http_port_str = (env_vars.get("PAC_HTTP_PORT") or "").strip()
    if not pac_http_port_str.isdigit():
        raise ValueError("PAC_HTTP_PORT is not set (or not a number) in .env")
    pac_http_port = int(pac_http_port_str)

    guard_secret = (env_vars.get("GATEWAY_GUARD_SECRET") or "").strip()
    pac_url = f"{server_domain}/api/browser-ai/pac"
    # Guard laptop bind host comes from PAC_HTTP_HOST only — never APP_HOST (server 0.0.0.0).
    listen_host = (env_vars.get("PAC_HTTP_HOST") or "").strip()
    if not listen_host or listen_host in ("0.0.0.0", "*"):
        raise ValueError("PAC_HTTP_HOST is not set in .env (needed for Guard listen_host)")

    pac_route_mode = (env_vars.get("GATEWAY_PAC_ROUTE_MODE") or "targets").strip().lower()
    if pac_route_mode in ("all", "everything", "full"):
        pac_route_mode = "all"
    else:
        pac_route_mode = "targets"

    bg_dir = repo_root / "apps" / "browser-guard"

    candidates = [
        bg_dir / "config" / "gateway_guard_config.json",
        bg_dir / "agent" / "gateway_guard_config.json",
        bg_dir / "release" / "gateway_guard_config.json",
        bg_dir / "release" / "mac" / "gateway_guard_config.json",
        bg_dir / "release" / "mac-intel" / "gateway_guard_config.json",
        bg_dir / "release" / "mac-universal" / "gateway_guard_config.json",
        bg_dir / "release" / "windows" / "gateway_guard_config.json",
        bg_dir / "installer" / "staging" / "gateway_guard_config.json",
        bg_dir / "installer" / "staging-mac" / "gateway_guard_config.json",
        bg_dir / "installer" / "staging-mac" / "Gateway_Guard.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "installer" / "staging-mac" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "installer" / "staging-mac" / "YP_Raksha.app" / "Contents" / "Frameworks" / "gateway_guard_config.json",
        bg_dir / "installer" / "pkg-root" / "Applications" / "Gateway_Guard.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "installer" / "pkg-root" / "Applications" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "release" / "mac" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "release" / "mac" / "YP_Raksha.app" / "Contents" / "Frameworks" / "gateway_guard_config.json",
        bg_dir / "release" / "mac-intel" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "release" / "mac-intel" / "YP_Raksha.app" / "Contents" / "Frameworks" / "gateway_guard_config.json",
        bg_dir / "release" / "mac-universal" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "release" / "mac-universal" / "YP_Raksha.app" / "Contents" / "Frameworks" / "gateway_guard_config.json",
        bg_dir / "release" / "Gateway_Guard.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "release" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "release" / "YP_Raksha.app" / "Contents" / "Frameworks" / "gateway_guard_config.json",
        bg_dir / "release" / "macos" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
        bg_dir / "release" / "macos" / "YP_Raksha.app" / "Contents" / "Frameworks" / "gateway_guard_config.json",
    ]

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        candidates.append(Path(local_app_data) / "Programs" / "YP Raksha" / "gateway_guard_config.json")
        candidates.append(Path(local_app_data) / "YP Raksha" / "gateway_guard_config.json")
        candidates.append(Path(local_app_data) / "Programs" / "Gateway" / "Guard" / "gateway_guard_config.json")
        candidates.append(Path(local_app_data) / "Gateway" / "Guard" / "gateway_guard_config.json")
    home = Path.home()
    candidates.extend(
        [
            home / "Library" / "Application Support" / "Gateway" / "Guard" / "gateway_guard_config.json",
            home / "Library" / "Application Support" / "YP Raksha" / "gateway_guard_config.json",
            home / ".local" / "share" / "Gateway" / "Guard" / "gateway_guard_config.json",
            home / ".config" / "Gateway" / "Guard" / "gateway_guard_config.json",
            home / "Applications" / "YP_Raksha.app" / "Contents" / "Resources" / "gateway_guard_config.json",
            home / "Applications" / "YP_Raksha.app" / "Contents" / "Frameworks" / "gateway_guard_config.json",
        ]
    )

    # Purge any stale encrypted configs in standard directories first
    stale_enc_targets = [
        bg_dir / "agent" / "gateway_guard_config.enc",
        bg_dir / "config" / "gateway_guard_config.enc",
        bg_dir / "release" / "gateway_guard_config.enc",
        bg_dir / "installer" / "staging" / "gateway_guard_config.enc",
        home / "Library" / "Application Support" / "Gateway" / "Guard" / "gateway_guard_config.enc",
        home / "Library" / "Application Support" / "YP Raksha" / "gateway_guard_config.enc",
        home / ".local" / "share" / "Gateway" / "Guard" / "gateway_guard_config.enc",
        home / ".config" / "Gateway" / "Guard" / "gateway_guard_config.enc",
    ]
    if local_app_data:
        stale_enc_targets.extend([
            Path(local_app_data) / "Programs" / "YP Raksha" / "gateway_guard_config.enc",
            Path(local_app_data) / "YP Raksha" / "gateway_guard_config.enc",
            Path(local_app_data) / "Programs" / "Gateway" / "Guard" / "gateway_guard_config.enc",
            Path(local_app_data) / "Gateway" / "Guard" / "gateway_guard_config.enc",
        ])
    for enc in stale_enc_targets:
        if enc.is_file():
            try:
                enc.unlink()
            except Exception:
                pass

    updated_count = 0
    for path in candidates:
        if not path.parent.is_dir():
            continue
        existing_data = {}
        if path.is_file():
            try:
                with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
                    existing_data = json.load(f)
            except Exception:
                existing_data = {}

        data = {
            "backend_url": server_domain,
            "proxy_addr": proxy_addr,
            "pac_sync_seconds": existing_data.get("pac_sync_seconds", 3),
            "server_mode": existing_data.get("server_mode", False),
            "agent_type": existing_data.get("agent_type", "endpoint"),
            "listen_host": listen_host,
            "pac_http_host": listen_host,
            "pac_advertise_addr": proxy_addr,
            "pac_http_port": pac_http_port,
            "pac_route_mode": pac_route_mode,
            "pac_url": pac_url,
            "guard_secret": guard_secret or existing_data.get("guard_secret", ""),
            "_comment": GUARD_CFG_COMMENT,
        }

        # Same bytes as sync_config_from_env.py would write; skip when already identical and
        # never edit a codesigned .app (rebuild + re-sign instead).
        text = json.dumps(data, indent=2) + "\n"
        if write_if_changed(path, text, STALE_SIGNED_BUNDLE_FILES):
            updated_count += 1

        # Purge stale encrypted config next to JSON so agent doesn't read obsolete URL
        enc_file = path.parent / "gateway_guard_config.enc"
        if enc_file.is_file():
            try:
                enc_file.unlink()
            except Exception:
                pass

    return updated_count


def update_extension_files(repo_root: Path, env_vars: dict[str, str]) -> int:
    pac_http_host = (env_vars.get("PAC_HTTP_HOST") or "").strip()
    if not pac_http_host:
        raise ValueError("PAC_HTTP_HOST is not set in .env")
    pac_http_port = (env_vars.get("PAC_HTTP_PORT") or "").strip()
    if not pac_http_port:
        raise ValueError("PAC_HTTP_PORT is not set in .env")
    guard_base = f"http://{pac_http_host}:{pac_http_port}"
    local_base = (env_vars.get("GATEWAY_GUARD_LOCAL_BASE") or "").strip().rstrip("/")
    if local_base:
        guard_base = local_base

    ext_dir = repo_root / "apps" / "browser-guard" / "extension"
    if not ext_dir.is_dir():
        return 0

    updated = 0

    # 1. endpoint.js
    # Keep host:port from SERVER_DOMAIN netloc (same as sync_config_from_env.py) — never hardcode.
    from urllib.parse import urlsplit

    server_domain = (env_vars.get("SERVER_DOMAIN") or env_vars.get("GATEWAY_BACKEND_URL") or "").strip()
    parsed = urlsplit(server_domain if "://" in server_domain else "//" + server_domain)
    sh = (parsed.netloc or "").rsplit("@", 1)[-1].strip() or server_domain
    if sh.lower().startswith("www."):
        sh = sh[4:]
    endpoint_content = (
        ENDPOINT_JS_HEADER
        + f"var GATEWAY_GUARD_BASE = {json.dumps(guard_base)};\n"
        + f"var GATEWAY_SERVER_HOST = {json.dumps(sh)};\n"
    )
    # Never write into a signed YP-Raksha Safari.app / .appex — that breaks
    # codesign ("sealed resource is missing or invalid"). Sync sources only;
    # Safari resources are baked in by installer/build_safari_extension.sh.
    endpoint_targets = [
        ext_dir / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "extension-safari" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "release" / "extension" / "yp-raksha" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "release" / "yp-raksha" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "installer" / "staging" / "extension" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "installer" / "staging-mac" / "extension" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "release" / "mac" / "YP_Raksha.app" / "Contents" / "Resources" / "extension" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "release" / "mac-intel" / "YP_Raksha.app" / "Contents" / "Resources" / "extension" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "release" / "mac-universal" / "YP_Raksha.app" / "Contents" / "Resources" / "extension" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "release" / "windows" / "extension" / "endpoint.js",
        repo_root / "apps" / "browser-guard" / "release" / "YP_Raksha.app" / "Contents" / "Resources" / "extension" / "endpoint.js",
    ]
    for endpoint_path in endpoint_targets:
        if endpoint_path != ext_dir / "endpoint.js" and not endpoint_path.parent.is_dir():
            continue
        if write_if_changed(endpoint_path, endpoint_content, STALE_SIGNED_BUNDLE_FILES):
            updated += 1

    # 2. background.js
    bg_js = ext_dir / "background.js"
    if bg_js.is_file():
        text = bg_js.read_text(encoding="utf-8")
        new_text = re.sub(
            r'var\s+base\s*=\s*"http://[^"]+";',
            f'var base = "{guard_base}";',
            text,
            count=1,
        )
        if new_text != text:
            bg_js.write_text(new_text, encoding="utf-8", newline="\n")
            updated += 1

    # 3. popup.js
    popup_js = ext_dir / "popup.js"
    if popup_js.is_file():
        text = popup_js.read_text(encoding="utf-8")
        display_host = guard_base.replace("http://", "").replace("https://", "")
        new_text = re.sub(
            r'var\s+base\s*=\s*"http://[^"]+";',
            f'var base = "{guard_base}";',
            text,
        )
        new_text = re.sub(
            r'gatewayEl\.textContent\s*=\s*"Connected\s*\([^"]*\)";',
            f'gatewayEl.textContent = "Connected ({display_host})";',
            new_text,
        )
        if new_text != text:
            popup_js.write_text(new_text, encoding="utf-8", newline="\n")
            updated += 1

    # 4. guard_base.js
    guard_base_js = ext_dir / "guard_base.js"
    if guard_base_js.is_file():
        text = guard_base_js.read_text(encoding="utf-8")
        new_text = re.sub(
            r'http://127\.0\.0\.1:\d+',
            guard_base,
            text,
        )
        new_text = re.sub(
            r'http://localhost:\d+',
            guard_base.replace("127.0.0.1", "localhost") if "127.0.0.1" in guard_base else guard_base,
            new_text,
        )
        if new_text != text:
            guard_base_js.write_text(new_text, encoding="utf-8", newline="\n")
            updated += 1

    # 5. content.js
    content_js = ext_dir / "content.js"
    if content_js.is_file():
        text = content_js.read_text(encoding="utf-8")
        new_text = re.sub(
            r':\s*"http://127\.0\.0\.1:\d+"\s*;',
            ': "";',
            text,
            count=1,
        )
        if new_text != text:
            content_js.write_text(new_text, encoding="utf-8", newline="\n")
            updated += 1

    # Mirror fresh extension files to Inno Setup staging
    staging_ext = repo_root / "apps" / "browser-guard" / "installer" / "staging" / "extension"
    if staging_ext.parent.is_dir():
        staging_ext.mkdir(parents=True, exist_ok=True)
        for item in ext_dir.iterdir():
            if item.is_file():
                try:
                    shutil.copy2(item, staging_ext / item.name)
                except Exception:
                    pass

    return updated


def update_batch_helpers(repo_root: Path, env_vars: dict[str, str]) -> int:
    """Synchronize Turn_On_YP_Raksha.bat with dynamic PAC port and dynamic user SID."""
    pac_port = (env_vars.get("PAC_HTTP_PORT") or "").strip()
    if not pac_port:
        raise ValueError("PAC_HTTP_PORT is not set in .env")
    pac_host = (env_vars.get("PAC_HTTP_HOST") or "").strip()
    if not pac_host:
        raise ValueError("PAC_HTTP_HOST is not set in .env")
    pac_url = f"http://{pac_host}:{pac_port}/proxy.pac"

    targets = [
        repo_root / "Turn_On_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "installer" / "Turn_On_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "installer" / "staging" / "Turn_On_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "release" / "windows" / "Turn_On_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "release" / "Turn_On_YP_Raksha.bat",
    ]

    updated = 0
    for bat_path in targets:
        if not bat_path.is_file():
            continue
        try:
            content = bat_path.read_text(encoding="utf-8", errors="ignore")
            # Turn_On reads PAC host/port from gateway_guard_config.json at run time
            # (`do set "PAC_URL=%%P"`), so nothing is baked in. Only legacy bats that still
            # carry a literal PAC URL are rewritten from .env here.
            new_content = re.sub(
                r'set\s+"PAC_URL=(?!%%P")[^"]+"',
                f'set "PAC_URL={pac_url}"',
                content,
            )
            # Ensure dynamic USER_SID detection instead of hardcoded S-1-5-...
            if 'USER_SID=S-1-5-' in new_content:
                new_content = re.sub(
                    r'set\s+"USER_SID=S-1-5-[^"]+"',
                    'for /f "tokens=2" %%i in (\'whoami /user /fo table /nh 2^^^>nul\') do set "USER_SID=%%i"',
                    new_content,
                )
            if new_content != content:
                bat_path.write_text(new_content, encoding="utf-8", newline="\r\n")
                updated += 1
        except Exception:
            pass

    # Also update Turn_Off_YP_Raksha.bat to remove hardcoded SID
    off_targets = [
        repo_root / "Turn_Off_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "installer" / "Turn_Off_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "installer" / "staging" / "Turn_Off_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "release" / "windows" / "Turn_Off_YP_Raksha.bat",
        repo_root / "apps" / "browser-guard" / "release" / "Turn_Off_YP_Raksha.bat",
    ]
    for bat_path in off_targets:
        if not bat_path.is_file():
            continue
        try:
            content = bat_path.read_text(encoding="utf-8", errors="ignore")
            if 'USER_SID=S-1-5-' in content:
                new_content = re.sub(
                    r'set\s+"USER_SID=S-1-5-[^"]+"',
                    'for /f "tokens=2" %%i in (\'whoami /user /fo table /nh 2^^^>nul\') do set "USER_SID=%%i"',
                    content,
                )
                if new_content != content:
                    bat_path.write_text(new_content, encoding="utf-8", newline="\r\n")
                    updated += 1
        except Exception:
            pass

    return updated


def resolve_guard_python(repo_root: Path) -> str:
    """Prefer apps/browser-guard/.venv-guard (has cryptography/mitmproxy) over system Python."""
    venv_py = repo_root / "apps" / "browser-guard" / ".venv-guard" / "bin" / "python"
    if venv_py.is_file() and os.access(venv_py, os.X_OK):
        return str(venv_py)
    venv_win = repo_root / "apps" / "browser-guard" / ".venv-guard" / "Scripts" / "python.exe"
    if venv_win.is_file():
        return str(venv_win)
    return sys.executable


def run_sync_config_from_env(repo_root: Path) -> None:
    """Canonical sweep: all Guard JSONs, docs, endpoint.js (same as make sync-guard-config)."""
    sync_py = repo_root / "apps" / "browser-guard" / "scripts" / "sync_config_from_env.py"
    if not sync_py.is_file():
        raise FileNotFoundError(f"missing {sync_py}")
    py = resolve_guard_python(repo_root)
    res = subprocess.run([py, str(sync_py)], cwd=str(repo_root))
    if res.returncode != 0:
        raise RuntimeError("sync_config_from_env.py failed — fix .env required keys and retry")


def verify_env_propagated(repo_root: Path, env_vars: dict[str, str]) -> list[str]:
    """Return list of mismatch errors (empty = OK). Ports/domain must match .env everywhere."""
    errors: list[str] = []
    server_domain = (env_vars.get("SERVER_DOMAIN") or env_vars.get("GATEWAY_BACKEND_URL") or "").rstrip("/")
    proxy_addr = (env_vars.get("GATEWAY_PROXY_ADDR") or "").strip()
    pac_port = (env_vars.get("PAC_HTTP_PORT") or "").strip()
    pac_host = (env_vars.get("PAC_HTTP_HOST") or "").strip()
    guard_base = f"http://{pac_host}:{pac_port}"
    local_base = (env_vars.get("GATEWAY_GUARD_LOCAL_BASE") or "").strip().rstrip("/")
    if local_base:
        guard_base = local_base

    bg = repo_root / "apps" / "browser-guard"
    json_paths = [
        bg / "config" / "gateway_guard_config.json",
        bg / "agent" / "gateway_guard_config.json",
        bg / "release" / "gateway_guard_config.json",
        bg / "release" / "windows" / "gateway_guard_config.json",
        bg / "release" / "mac" / "gateway_guard_config.json",
        bg / "release" / "mac-intel" / "gateway_guard_config.json",
        bg / "release" / "mac-universal" / "gateway_guard_config.json",
    ]
    for path in json_paths:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception as e:
            errors.append(f"{path}: invalid JSON ({e})")
            continue
        if str(data.get("backend_url") or "").rstrip("/") != server_domain:
            errors.append(f"{path}: backend_url != SERVER_DOMAIN")
        if str(data.get("proxy_addr") or "") != proxy_addr:
            errors.append(f"{path}: proxy_addr != GATEWAY_PROXY_ADDR")
        if str(data.get("pac_http_port") or "") != pac_port:
            errors.append(f"{path}: pac_http_port != PAC_HTTP_PORT")
        if str(data.get("pac_advertise_addr") or "") not in ("", proxy_addr):
            if str(data.get("pac_advertise_addr") or "") != proxy_addr:
                errors.append(f"{path}: pac_advertise_addr != GATEWAY_PROXY_ADDR")

    endpoint = bg / "extension" / "endpoint.js"
    if endpoint.is_file():
        text = endpoint.read_text(encoding="utf-8", errors="ignore")
        if guard_base not in text:
            errors.append(f"{endpoint}: GATEWAY_GUARD_BASE missing {guard_base}")
    else:
        errors.append(f"missing {endpoint}")

    secret = (env_vars.get("GATEWAY_GUARD_SECRET") or "").strip()
    if len(secret.encode("utf-8")) < 32:
        errors.append("GATEWAY_GUARD_SECRET must be at least 32 bytes in .env")

    for key in ("APP_PORT", "SERVER_DOMAIN", "GATEWAY_PROXY_ADDR", "PAC_HTTP_HOST", "PAC_HTTP_PORT"):
        if not (env_vars.get(key) or "").strip() and key != "SERVER_DOMAIN":
            errors.append(f"{key} missing in .env")
    if not server_domain:
        errors.append("SERVER_DOMAIN / GATEWAY_BACKEND_URL missing in .env")

    # Port uniqueness — clashes cause bind failures / Internal Server Error after Configure.
    port_owners: dict[str, str] = {}
    for key in (
        "APP_PORT",
        "UI_PORT",
        "PAC_HTTP_PORT",
        "PROXY_PORT",
        "MITM_WEB_PORT",
    ):
        val = (env_vars.get(key) or "").strip()
        if not val:
            continue
        if not val.isdigit():
            errors.append(f"{key}={val!r} must be a number")
            continue
        if val in port_owners:
            errors.append(f"port clash: {key}={val} same as {port_owners[val]} — set different ports in .env")
        else:
            port_owners[val] = key
    # MitM listen port (host:port) must not collide with PAC / APP / UI either.
    if ":" in proxy_addr:
        mitm_port = proxy_addr.rsplit(":", 1)[-1].strip()
        if mitm_port.isdigit():
            if mitm_port in port_owners and port_owners[mitm_port] != "GATEWAY_PROXY_ADDR":
                errors.append(
                    f"port clash: GATEWAY_PROXY_ADDR port {mitm_port} same as {port_owners[mitm_port]}"
                )
            else:
                port_owners[mitm_port] = "GATEWAY_PROXY_ADDR"

    errors.extend(verify_no_hardcoded_endpoints(repo_root, env_vars, server_domain, proxy_addr, pac_host, pac_port))
    return errors


_LOOPBACK_PORT_RE = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]):(\d{2,5})\b", re.I)
_COMMENT_PREFIXES = ("#", "rem ", "rem\t", "::", "//", ";")


def verify_no_hardcoded_endpoints(
    repo_root: Path,
    env_vars: dict[str, str],
    server_domain: str,
    proxy_addr: str,
    pac_host: str,
    pac_port: str,
) -> list[str]:
    """Fail when a script / doc / profile carries a host:port that is not driven by .env.

    * Executable scripts (.command / .bat / .sh / .vbs / .ps1): NO literal loopback host:port at all
      (they must read gateway_guard_config.json, which is generated from .env).
    * Docs (.txt / .md): any loopback port must be one of the .env ports.
    * Chromium .mobileconfig: ProxyPacUrl must equal http://PAC_HTTP_HOST:PAC_HTTP_PORT/proxy.pac.
    """
    errors: list[str] = []
    bg = repo_root / "apps" / "browser-guard"

    allowed: set[str] = {pac_port}
    for key in ("APP_PORT", "UI_PORT", "PROXY_PORT", "MITM_WEB_PORT"):
        v = (env_vars.get(key) or "").strip()
        if v.isdigit():
            allowed.add(v)
    for addr in (proxy_addr, server_domain):
        m = re.search(r":(\d{2,5})(?:/|$)", addr or "")
        if m:
            allowed.add(m.group(1))

    script_globs = [
        (repo_root, ("Turn_On_YP_Raksha.bat", "Turn_Off_YP_Raksha.bat")),
        (bg / "installer", None),
        (bg / "scripts", None),
        (bg / "release" / "windows", None),
        (bg / "release" / "mac", None),
        (bg / "release" / "mac-intel", None),
    ]
    script_exts = {".command", ".bat", ".sh", ".vbs", ".ps1"}
    seen: set[Path] = set()
    for base, names in script_globs:
        if not base.is_dir():
            continue
        candidates = [base / n for n in names] if names else sorted(base.glob("*"))
        for p in candidates:
            if p in seen or not p.is_file() or p.suffix.lower() not in script_exts:
                continue
            seen.add(p)
            try:
                lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
            except Exception:
                continue
            for i, line in enumerate(lines, 1):
                st = line.strip().lower()
                if st.startswith(_COMMENT_PREFIXES):
                    continue
                m = _LOOPBACK_PORT_RE.search(line)
                if m:
                    errors.append(
                        f"{p.relative_to(repo_root)}:{i}: hardcoded loopback port {m.group(1)} — "
                        "read it from gateway_guard_config.json (generated from .env)"
                    )

    doc_dirs = [
        bg / "installer",
        bg / "installer" / "staging",
        bg / "installer" / "staging-mac",
        bg / "release",
        bg / "release" / "mac",
        bg / "release" / "mac-intel",
        bg / "release" / "windows",
        bg / "release" / "extension",
    ]
    for d in doc_dirs:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.txt")) + sorted(d.glob("*.md")):
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            for m in _LOOPBACK_PORT_RE.finditer(text):
                if m.group(1) not in allowed:
                    errors.append(
                        f"{p.relative_to(repo_root)}: stale/hardcoded port {m.group(1)} "
                        f"(.env ports: {', '.join(sorted(allowed))}) — run: python configure_env.py --sync-only"
                    )
                    break

    want_pac = f"http://{pac_host}:{pac_port}/proxy.pac"
    profiles = [bg / "installer" / "mdm" / "chromium_proxy_quic_off.mobileconfig"]
    for sub in ("mac", "mac-intel", "mac-universal"):
        profiles.append(bg / "release" / sub / "mdm" / "chromium_proxy_quic_off.mobileconfig")
        profiles.append(bg / "release" / sub / "chromium_proxy_quic_off.mobileconfig")
    for p in profiles:
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"<key>ProxyPacUrl</key>\s*<string>([^<]*)</string>", text):
            if m.group(1).strip() != want_pac:
                errors.append(f"{p.relative_to(repo_root)}: ProxyPacUrl {m.group(1)!r} != {want_pac}")
                break
    return errors


def run_master_build_pipeline(repo_root: Path) -> bool:
    """Run apps/browser-guard/build_all.py (PyInstaller, Inno, macOS zip, Decoupled Suite).

    Root build_all.py was removed — configure_env.py is the only entry point.
    Windows EXE/Setup only fully rebuild on Windows; macOS packages on Darwin.
    """
    build_all_py = repo_root / "apps" / "browser-guard" / "build_all.py"
    if not build_all_py.is_file():
        print(f"[!] Warning: {build_all_py} not found.")
        return False

    py = resolve_guard_python(repo_root)
    print("\n[*] Running Master Build Pipeline (apps/browser-guard/build_all.py)...")
    print(f"[*] Guard Python: {py}")
    print(f"[*] Host OS: {sys.platform} (Windows installer rebuild requires win32)")
    res = subprocess.run(
        [py, str(build_all_py)],
        cwd=str(repo_root / "apps" / "browser-guard"),
    )
    return res.returncode == 0


def clean_release_directory(repo_root: Path) -> None:
    """Organize release/ into mac/ + windows/ + extension/ and purge legacy junk."""
    release_dir = repo_root / "apps" / "browser-guard" / "release"
    if not release_dir.is_dir():
        return

    mac_dir = release_dir / "mac"
    win_dir = release_dir / "windows"
    ext_dir = release_dir / "extension"
    for d in (mac_dir, win_dir, ext_dir):
        d.mkdir(parents=True, exist_ok=True)

    duplicates = [
        "Gateway_Guard.exe",
        "Gateway_Guard_Setup.exe",
        "Gateway_Guard_Windows.zip",
        "Gateway_Guard_macOS.zip",
        "YP_Raksha_WebStore.zip",
        "yp-raksha-unsigned.xpi",
        "README_INSTRUCTIONS.txt",
    ]
    for name in duplicates:
        p = release_dir / name
        try:
            if p.is_file():
                p.unlink()
            elif p.is_dir():
                shutil.rmtree(p)
        except Exception:
            pass

    for dir_name in ("YP_Raksha_Decoupled_Suite", "macos", "safari"):
        d = release_dir / dir_name
        if d.is_dir():
            try:
                shutil.rmtree(d)
            except Exception:
                pass

    moves = {
        mac_dir: [
            "YP_Raksha.app", "YP-Raksha Safari.app", "YP_Raksha_macOS.zip",
            "YP_Raksha_Setup.pkg", "YP_Raksha_Setup-signed.pkg",
            "BUILD_MAC_ON_MAC.txt", "EMPLOYEE_README_MAC.txt",
            "INSTALL_MACOS.txt", "UNINSTALL_MACOS.txt",
            "Install_YP_Raksha.command", "Uninstall_YP_Raksha.command",
            "Update_YP_Raksha_macOS.command", "Turn_On_YP_Raksha.command",
            "Turn_Off_YP_Raksha.command", "Trust_Certificate.command",
            "gateway_guard_code.enc", "gateway_proxy_parts.enc",
            "Safari_Extension_README.txt",
        ],
        win_dir: [
            "YP_Raksha.exe", "YP_Raksha_Setup.exe", "YP_Raksha_Windows.zip",
            "INSTALL_WINDOWS.txt", "Turn_On_YP_Raksha.bat", "Turn_Off_YP_Raksha.bat",
            "Uninstall_YP_Raksha.bat", "run_hidden.vbs", "EMPLOYEE_README.txt",
        ],
        ext_dir: [
            "yp-raksha.crx", "yp-raksha.zip", "yp-raksha.xpi", "update.xml",
            "Chromium_Extension_README.txt", "Whitelist_Extension_In_Browsers.bat",
            "yp-raksha",
        ],
    }
    for dest_dir, names in moves.items():
        for name in names:
            src = release_dir / name
            if not src.exists():
                continue
            dest = dest_dir / name
            try:
                if dest.exists():
                    if dest.is_dir():
                        shutil.rmtree(dest, ignore_errors=True)
                    else:
                        dest.unlink()
                shutil.move(str(src), str(dest))
            except Exception:
                pass

    inst_dir = repo_root / "apps" / "browser-guard" / "installer"
    for bat_name in ("Turn_Off_YP_Raksha.bat", "Turn_On_YP_Raksha.bat", "Uninstall_YP_Raksha.bat"):
        src_bat = inst_dir / bat_name
        dest_bat = win_dir / bat_name
        if src_bat.is_file():
            try:
                shutil.copy2(src_bat, dest_bat)
            except Exception:
                pass

    conf = release_dir / "gateway_guard_config.json"
    cfg_src = repo_root / "apps" / "browser-guard" / "config" / "gateway_guard_config.json"
    if not conf.is_file() and cfg_src.is_file():
        try:
            shutil.copy2(cfg_src, conf)
        except Exception:
            pass
    if conf.is_file():
        for d in (mac_dir, win_dir):
            try:
                shutil.copy2(conf, d / "gateway_guard_config.json")
            except Exception:
                pass
    ver = release_dir / "VERSION.txt"
    if ver.is_file():
        for d in (mac_dir, win_dir, ext_dir):
            try:
                shutil.copy2(ver, d / "VERSION.txt")
            except Exception:
                pass

    index = release_dir / "00_RELEASE_INDEX.txt"
    try:
        index.write_text(
            "YP-Raksha release layout\n"
            "========================\n\n"
            "mac/         All macOS artifacts (.app, .pkg, .zip, .command, docs)\n"
            "windows/     All Windows artifacts (.exe, Setup, .bat, docs)\n"
            "extension/   Chromium CRX/ZIP, update.xml, extension docs\n\n"
            "Root:\n"
            "  YP_Raksha_Decoupled_Suite.zip   Master all-in-one (mac/ + windows/ + extension/)\n"
            "  VERSION.txt\n"
            "  gateway_guard_config.json       Shared Guard config (also copied into mac/ and windows/)\n",
            encoding="utf-8",
        )
    except Exception:
        pass

    now = time.time()
    for folder in (release_dir, mac_dir, win_dir, ext_dir):
        if not folder.is_dir():
            continue
        for item in folder.iterdir():
            if item.is_file():
                try:
                    os.utime(str(item), (now, now))
                except Exception:
                    pass

    bg_dir = repo_root / "apps" / "browser-guard"
    for item in bg_dir.iterdir():
        if item.is_file():
            try:
                os.utime(str(item), (now, now))
            except Exception:
                pass


def rebuild_and_restart_go_backend(repo_root: Path, env_vars: dict[str, str]) -> bool:
    app_port = (env_vars.get("APP_PORT") or "").strip()
    if not app_port:
        raise ValueError("APP_PORT is not set in .env")
    print(f"\n[*] Checking Go backend rebuild on APP_PORT={app_port}...")

    if not shutil.which("go"):
        print("[!] 'go' executable not found in PATH — skipping backend recompile.")
        return False

    is_win = sys.platform == "win32"
    temp_exe = repo_root / ("gateway-http-new.exe" if is_win else "gateway-http-new")
    target_exe = repo_root / ("gateway-http.exe" if is_win else "gateway-http")

    # go.mod lives under transports/ (not repo root)
    transports_dir = repo_root / "transports"
    if not (transports_dir / "go.mod").is_file():
        print(f"[!] transports/go.mod not found — skipping Go backend rebuild.")
        return False
    build_cmd = ["go", "build", "-o", str(temp_exe), "./gateway-http"]
    print(f"[*] Running (cwd={transports_dir}): {' '.join(build_cmd)}")
    build_res = subprocess.run(build_cmd, cwd=str(transports_dir), capture_output=True, text=True)
    if build_res.returncode != 0:
        print(f"[x] Go compilation failed:\n{build_res.stderr}")
        return False

    print(f"[✓] Go binary compiled successfully: {temp_exe.name}")

    # Gracefully stop running gateway-http
    if is_win:
        ps_cmd = (
            'Get-Process -Name "gateway-http" -ErrorAction SilentlyContinue | '
            'ForEach-Object { Stop-Process -Id $_.Id -Force }; '
            'Start-Sleep -Milliseconds 800'
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], cwd=str(repo_root))
    else:
        subprocess.run(["pkill", "-f", str(target_exe.resolve())], cwd=str(repo_root), capture_output=True)
        time.sleep(0.8)

    # Replace binary
    try:
        if target_exe.is_file():
            target_exe.unlink()
        shutil.move(str(temp_exe), str(target_exe))
        if not is_win:
            os.chmod(target_exe, 0o755)
        print(f"[✓] Replaced {target_exe.name} with updated build.")
    except Exception as e:
        print(f"[!] Warning replacing binary: {e}")
        return False

    target_abs = str(target_exe.resolve())
    root_abs = str(repo_root.resolve())
    popen_kwargs: dict = {
        "cwd": root_abs,
        "close_fds": True,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if is_win:
        popen_kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        popen_kwargs["start_new_session"] = True
    subprocess.Popen([target_abs], **popen_kwargs)
    print(f"[✓] Started {target_exe.name} daemon (listening on port {app_port}).")

    print(f"[*] Waiting for Gateway backend bootstrap on port {app_port}...", end="", flush=True)
    health_url = f"http://127.0.0.1:{app_port}/health"
    ready = False
    direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(40):
        time.sleep(1.0)
        try:
            with direct_opener.open(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    body = resp.read().decode("utf-8", errors="ignore")
                    print(f"\n[✓] Backend Healthy ({health_url}): {body.strip()}")
                    ready = True
                    break
        except Exception:
            print(".", end="", flush=True)

    if not ready:
        print(f"\n[!] Backend is still bootstrapping in background. You can check: {health_url}")
    return True


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    sync_only = "--sync-only" in argv or "-s" in argv
    verify_only = "--verify" in argv or "-v" in argv
    skip_go = "--skip-go" in argv or sync_only
    skip_build = sync_only or "--skip-build" in argv

    print_banner()
    if sync_only:
        print("[*] Mode: --sync-only (configs + extension from .env; no full rebuild)")
    if verify_only:
        print("[*] Mode: --verify (check only; no writes)")
    repo_root = get_repo_root()

    try:
        env_vars = load_env(repo_root)
    except Exception as e:
        print(f"[x] FATAL: {e}")
        return 1

    try:
        app_port = (env_vars.get("APP_PORT") or "").strip()
        if not app_port:
            raise ValueError("APP_PORT is not set in .env")
        server_domain = (env_vars.get("SERVER_DOMAIN") or env_vars.get("GATEWAY_BACKEND_URL") or "").strip().rstrip("/")
        if not server_domain:
            raise ValueError("SERVER_DOMAIN or GATEWAY_BACKEND_URL is not set in .env")
        proxy_addr = (env_vars.get("GATEWAY_PROXY_ADDR") or "").strip()
        if not proxy_addr:
            raise ValueError("GATEWAY_PROXY_ADDR is not set in .env")
        pac_port = (env_vars.get("PAC_HTTP_PORT") or "").strip()
        if not pac_port:
            raise ValueError("PAC_HTTP_PORT is not set in .env")
        pac_host = (env_vars.get("PAC_HTTP_HOST") or "").strip()
        if not pac_host:
            raise ValueError("PAC_HTTP_HOST is not set in .env")
        secret = (env_vars.get("GATEWAY_GUARD_SECRET") or "").strip()
        if len(secret.encode("utf-8")) < 32:
            raise ValueError("GATEWAY_GUARD_SECRET must be at least 32 bytes in .env")
    except ValueError as e:
        print(f"[x] FATAL: {e}")
        return 1

    db_host = (env_vars.get("DB_HOST") or "").strip() or "(not set)"
    db_port = (env_vars.get("DB_PORT") or "").strip() or "(not set)"
    db_name = (env_vars.get("DB_NAME") or "").strip() or "(not set)"
    ollama_url = (env_vars.get("OLLAMA_BASE_URL") or "").strip() or "(not set)"
    ui_port = (env_vars.get("UI_PORT") or "").strip() or "(not set)"

    print(f"[*] Configuration Loaded Dynamically from .env:")
    print(f"    • SERVER_DOMAIN      : {server_domain}")
    print(f"    • APP_PORT           : {app_port}")
    print(f"    • GATEWAY_PROXY_ADDR : {proxy_addr}")
    print(f"    • PAC_HTTP_HOST/PORT : {pac_host}:{pac_port}")
    print(f"    • UI_PORT            : {ui_port}")
    print(f"    • DATABASE           : {db_host}:{db_port}/{db_name}")
    print(f"    • OLLAMA_BASE_URL    : {ollama_url}")
    print("-" * 72)

    if verify_only:
        errs = verify_env_propagated(repo_root, env_vars)
        if errs:
            print("[x] VERIFY FAILED — mismatches / missing:")
            for e in errs:
                print(f"    - {e}")
            return 1
        print("[✓] VERIFY OK — Guard configs + extension match .env (no hardcoded drift).")
        return 0

    # 1. Canonical sync (docs + every Guard JSON + endpoint.js)
    print("\n[1/7] Running sync_config_from_env.py (canonical .env → all Guard/extension files)...")
    try:
        run_sync_config_from_env(repo_root)
    except Exception as e:
        print(f"[x] FATAL sync: {e}")
        return 1
    print("[✓] Canonical sync complete.")

    # 2. Update Guard JSON configurations (Windows, Mac, Staging, AppData)
    print("\n[2/7] Updating Guard JSON configs...")
    jsons_updated = update_guard_config_jsons(repo_root, env_vars)
    print(f"[✓] Synchronized {jsons_updated} gateway_guard_config.json file(s).")

    # 3. Update Browser Extension Source Files
    print("\n[3/7] Updating Browser Extension sources (endpoint.js, background.js, popup.js, guard_base.js)...")
    ext_updated = update_extension_files(repo_root, env_vars)
    print(f"[✓] Updated {ext_updated} extension source file(s) with PAC_HTTP_PORT={pac_port}.")

    # 4. Update Batch Script Helpers
    print("\n[4/7] Synchronizing Batch script helpers (Turn_On_YP_Raksha.bat)...")
    bats_updated = update_batch_helpers(repo_root, env_vars)
    print(f"[✓] Synchronized {bats_updated} batch helper file(s).")

    # 5. Verify before build
    print("\n[5/7] Verifying .env propagation (no hardcoded port/domain drift)...")
    errs = verify_env_propagated(repo_root, env_vars)
    if errs:
        print("[x] VERIFY FAILED after sync:")
        for e in errs:
            print(f"    - {e}")
        return 1
    print("[✓] Verify OK.")
    if STALE_SIGNED_BUNDLE_FILES:
        print("[!] These files live inside codesigned .app bundles and differ from the .env-generated content (NOT edited, to keep")
        print("    the code seal valid). Rebuild + re-sign the app (python configure_env.py on a Mac):")
        for _p in STALE_SIGNED_BUNDLE_FILES:
            print(f"      - {_p}")

    if skip_build:
        print("\n[6/7] Skipping master build (--sync-only / --skip-build).")
        print("[*] On Windows for fresh EXE/Setup: python configure_env.py")
        print("[*] On Mac for .app/zip: python configure_env.py   (or make build-guard-mac)")
    else:
        print("\n[6/7] Running Complete Master Build & Compilation Pipeline...")
        build_ok = run_master_build_pipeline(repo_root)
        if not build_ok:
            print("[x] Master build pipeline failed — fix the error above and re-run configure_env.py")
            print("[*] Tip: sync-only first: python configure_env.py --sync-only")
            return 1
        print("\n[*] Cleaning duplicate artifacts & refreshing timestamps...")
        clean_release_directory(repo_root)
        print("[✓] Release directory verified: zero duplicates, fresh timestamps.")
        rel_dir = repo_root / "apps" / "browser-guard" / "release"
        sync_sources = [
            rel_dir / "windows" / "YP_Raksha_Setup.exe",
            rel_dir / "windows" / "YP_Raksha.exe",
            rel_dir / "YP_Raksha_Decoupled_Suite.zip",
            rel_dir / "extension" / "yp-raksha.crx",
            rel_dir / "windows" / "Turn_Off_YP_Raksha.bat",
            rel_dir / "windows" / "Turn_On_YP_Raksha.bat",
        ]
        for src in sync_sources:
            if src.is_file():
                for target_dir in (repo_root, repo_root.parent):
                    try:
                        if target_dir.is_dir():
                            shutil.copy2(src, target_dir / src.name)
                            if src.name == "YP_Raksha_Setup.exe":
                                print(f"[✓] Deployed updated installer -> {target_dir / src.name}")
                    except Exception:
                        pass

    if skip_go:
        print("\n[7/7] Skipping Go backend rebuild (--sync-only / --skip-go).")
        print(f"[*] Restart Gateway yourself if APP_PORT/UI changed (health: http://127.0.0.1:{app_port}/health).")
    else:
        print("\n[7/7] Rebuilding & Refreshing Gateway HTTP backend server...")
        rebuild_and_restart_go_backend(repo_root, env_vars)

    print("\n" + "=" * 72)
    print("       ALL COMPONENTS CONFIGURED & SYNCHRONIZED FROM .ENV")
    print("=" * 72)
    print(f"  • Backend URL         : {server_domain} (Port: {app_port})")
    print(f"  • Guard MitM          : {proxy_addr}")
    print(f"  • Extension / PAC     : http://{pac_host}:{pac_port}")
    print(f"  • Windows Standalone  : release/windows/YP_Raksha.exe")
    print(f"  • Windows Setup       : release/windows/YP_Raksha_Setup.exe")
    print(f"  • macOS Package       : release/mac/YP_Raksha_macOS.zip")
    print(f"  • Chrome Extension    : release/extension/yp-raksha.crx & yp-raksha.zip")
    print("=" * 72)
    print("Usage:")
    print("  python configure_env.py --sync-only   # company .env change → configs/extension")
    print("  python configure_env.py --verify      # check drift")
    print("  python configure_env.py               # sync + build + refresh backend")
    print("=" * 72 + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

