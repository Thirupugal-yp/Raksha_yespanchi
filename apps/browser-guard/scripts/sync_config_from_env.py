#!/usr/bin/env python3
"""
Sync Guard configs + docs from repository root .env.

Usage (from gateway_product):
    python apps/browser-guard/scripts/sync_config_from_env.py
"""

from __future__ import annotations

import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def find_repo_root() -> str:
    start = os.path.abspath(os.path.dirname(__file__))
    current = start
    for _ in range(6):
        if os.path.exists(os.path.join(current, ".env")) or os.path.exists(
            os.path.join(current, "docker-compose.yml")
        ):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return os.path.abspath(os.path.join(start, "..", ".."))


def read_env_var(repo_root: str, key: str, default: str = "") -> str:
    """Read key; also try GATEWAY_/GATEWAY_ sibling when one prefix is given."""
    keys = [key]
    if key.startswith("GATEWAY_"):
        keys.append("GATEWAY_" + key[len("GATEWAY_") :])
    elif key.startswith("GATEWAY_"):
        keys.insert(0, "GATEWAY_" + key[len("GATEWAY_") :])

    for ktry in keys:
        env_val = os.environ.get(ktry, "").strip()
        if env_val:
            return env_val

    for name in (".env", ".env.example"):
        env_path = os.path.join(repo_root, name)
        if not os.path.isfile(env_path):
            continue
        try:
            with open(env_path, "r", encoding="utf-8", errors="ignore") as f:
                file_vals: dict[str, str] = {}
                for line in f:
                    line = line.strip()
                    if line.startswith("#") or not line or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    file_vals[k.strip()] = v.strip().strip("'\"")
                for ktry in keys:
                    val = file_vals.get(ktry, "").strip()
                    if val:
                        return val
        except Exception as e:
            print(f"[sync_config_from_env] Error reading {name}: {e}", file=sys.stderr)
    return default


def rel(path: str, repo_root: str) -> str:
    try:
        return os.path.relpath(path, repo_root).replace("\\", "/")
    except ValueError:
        return path.replace("\\", "/")


def runtime_guard_dirs() -> list[str]:
    """Installed / live Guard data dirs — Configure must refresh these even when only .enc exists."""
    dirs: list[str] = []
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        dirs.extend(
            [
                os.path.join(local_app_data, "Programs", "YP Raksha"),
                os.path.join(local_app_data, "YP Raksha"),
                os.path.join(local_app_data, "Programs", "Gateway", "Guard"),
                os.path.join(local_app_data, "Gateway", "Guard"),
            ]
        )
    home = os.path.expanduser("~")
    if home and home != "~":
        dirs.extend(
            [
                os.path.join(home, "Library", "Application Support", "Gateway", "Guard"),
                os.path.join(home, "Library", "Application Support", "YP Raksha"),
                os.path.join(home, ".local", "share", "Gateway", "Guard"),
                os.path.join(home, ".config", "Gateway", "Guard"),
            ]
        )
    return dirs


def should_force_runtime_config(path: str) -> bool:
    """True when this path is a live Guard data dir that must follow .env on every Configure."""
    parent = os.path.dirname(path)
    if not os.path.isdir(parent):
        return False
    if os.path.isfile(os.path.join(parent, "gateway_guard_config.enc")):
        return True
    if os.path.isfile(os.path.join(parent, "failsafe_contact.json")):
        return True
    if os.path.isfile(os.path.join(parent, "agent_id.txt")):
        return True
    norm = parent.replace("\\", "/").lower()
    markers = (
        "/application support/gateway/guard",
        "/application support/yp raksha",
        "/programs/yp raksha",
        "/programs/gateway/guard",
        "/.local/share/gateway/guard",
        "/.config/gateway/guard",
    )
    return any(m in norm for m in markers)


def inside_signed_app(path: str) -> bool:
    """True for files inside a codesigned .app: editing them breaks the seal ('sealed resource is missing')."""
    cur = os.path.dirname(os.path.abspath(path))
    while True:
        if cur.endswith(".app"):
            return os.path.isdir(os.path.join(cur, "Contents", "_CodeSignature"))
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def update_failsafe_contact(path: str, server_domain: str, guard_secret: str = "") -> bool:
    """Keep failsafe_contact.json backend_url aligned with SERVER_DOMAIN (no stale remote)."""
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return False
        changed = False
        want = server_domain.rstrip("/")
        if str(data.get("backend_url") or "").rstrip("/") != want:
            data["backend_url"] = want
            changed = True
        if guard_secret and str(data.get("guard_secret") or "") != guard_secret:
            data["guard_secret"] = guard_secret
            changed = True
        if not changed:
            return False
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        print(f"[sync_config_from_env] Updated failsafe_contact backend_url -> {want}")
        return True
    except Exception as e:
        print(f"[sync_config_from_env] Failed failsafe_contact update ({path}): {e}", file=sys.stderr)
        return False


def update_json_config(
    path: str,
    server_domain: str,
    proxy_addr: str,
    pac_http_port: str,
    repo_root: str,
    guard_secret: str = "",
    pac_http_host: str = "",
    create_if_missing: bool = False,
) -> bool:
    parent = os.path.dirname(path)
    if not os.path.isfile(path):
        if not create_if_missing:
            return False
        # Canonical paths (config/, agent/, release/) must be creatable even when
        # the parent folder is missing after a fresh clone (gitignore used to
        # swallow config/ via a too-broad C*/ rule).
        if parent and not os.path.isdir(parent):
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError:
                return False
        if not os.path.isdir(parent):
            return False
        data: dict = {}
    else:
        try:
            with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                data = {}
        except Exception:
            data = {}

    try:
        old_url = data.get("backend_url", "")
        changed = False
        if data.get("backend_url") != server_domain:
            data["backend_url"] = server_domain
            changed = True
        if proxy_addr and data.get("proxy_addr") != proxy_addr:
            data["proxy_addr"] = proxy_addr
            changed = True
        # PAC must advertise the same MitM bind — stale pac_advertise_addr
        # (e.g. 18103 while listen is 18104) silently kills prompt predict.
        if proxy_addr and data.get("pac_advertise_addr") != proxy_addr:
            data["pac_advertise_addr"] = proxy_addr
            changed = True
        if pac_http_port:
            want = int(pac_http_port) if pac_http_port.isdigit() else pac_http_port
            if data.get("pac_http_port") != want:
                data["pac_http_port"] = want
                changed = True
        if pac_http_host:
            if data.get("pac_http_host") != pac_http_host:
                data["pac_http_host"] = pac_http_host
                changed = True
            # listen_host for Guard bind; helpers also read pac_http_host
            if data.get("listen_host") != pac_http_host:
                data["listen_host"] = pac_http_host
                changed = True
        expected_pac = f"{server_domain}/api/browser-ai/pac"
        if data.get("pac_url") != expected_pac:
            data["pac_url"] = expected_pac
            changed = True
        if guard_secret and data.get("guard_secret") != guard_secret:
            data["guard_secret"] = guard_secret
            changed = True
        pac_route_mode = read_env_var(repo_root, "GATEWAY_PAC_ROUTE_MODE", "targets").strip().lower()
        if pac_route_mode not in ("all", "everything", "full"):
            pac_route_mode = "targets"
        else:
            pac_route_mode = "all"
        if data.get("pac_route_mode") != pac_route_mode:
            data["pac_route_mode"] = pac_route_mode
            changed = True
        comment = (
            "Generated from .env — run sync_config_from_env.py after changing "
            "SERVER_DOMAIN / GATEWAY_PROXY_ADDR / PAC_HTTP_HOST / PAC_HTTP_PORT / "
            "GATEWAY_GUARD_SECRET / GATEWAY_PAC_ROUTE_MODE"
        )
        if data.get("_comment") != comment:
            data["_comment"] = comment
            changed = True

        if not changed and os.path.isfile(path):
            return False

        if inside_signed_app(path):
            print(
                f"[sync_config_from_env] SKIP signed app bundle {rel(path, repo_root)} (editing it would break "
                "the code seal) - rebuild + re-sign the app so it picks up the new .env values.",
                file=sys.stderr,
            )
            return False

        os.makedirs(parent, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
        # Purge stale encrypted config next to JSON so agent doesn't read obsolete URL
        enc_file = os.path.join(parent, "gateway_guard_config.enc")
        if os.path.isfile(enc_file):
            try:
                os.unlink(enc_file)
            except Exception:
                pass
        print(
            f"[sync_config_from_env] Updated {rel(path, repo_root)}: "
            f"{old_url} -> {server_domain} (proxy: {data.get('proxy_addr')}, "
            f"pac: {data.get('pac_http_host')}:{data.get('pac_http_port')})"
        )
        return True
    except Exception as e:
        msg = str(e)
        print(f"[sync_config_from_env] Failed updating {rel(path, repo_root)}: {msg}", file=sys.stderr)
        if "Operation not permitted" in msg or "Permission denied" in msg:
            print(
                "[sync_config_from_env] HINT: sealed/signed app or protected path — "
                "repo release configs are updated; reinstall Guard from release/mac or release/windows "
                "so the installed app picks up the new .env values.",
                file=sys.stderr,
            )
        return False


def protected_local_ports(repo_root: str, server_domain: str, proxy_addr: str, pac_http_port: str) -> set[str]:
    """Loopback ports that are NOT the Guard PAC port (MitM, backend, UI, mitm web). Read from .env."""
    ports: set[str] = set()
    for env_key in ("APP_PORT", "UI_PORT", "PROXY_PORT", "MITM_WEB_PORT"):
        raw = read_env_var(repo_root, env_key, "").strip()
        if raw.isdigit():
            ports.add(raw)
    for addr in (proxy_addr, read_env_var(repo_root, "GATEWAY_PROXY_ADDR", ""), server_domain):
        m = re.search(r":(\d{2,5})(?:/|$)", (addr or "").strip())
        if m:
            ports.add(m.group(1))
    ports.discard(str(pac_http_port))
    return ports


def update_doc_file(
    path: str,
    server_domain: str,
    proxy_addr: str,
    pac_http_port: str,
    repo_root: str,
) -> bool:
    """Rewrite domain + local proxy/PAC ports in docs from .env values."""
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        new = content

        # Company server / backend URL lines
        new = re.sub(
            r"Company server:\s*https?://[^\s\n]+",
            f"Company server: {server_domain}",
            new,
        )
        new = re.sub(
            r"(synced for |Config backend_url: |backend_url: |\*\*Backend:\*\* `)https?://[^\s`\n]+",
            lambda m: m.group(1) + server_domain,
            new,
        )
        new = re.sub(
            r"`https?://[^`\s]+`",
            lambda m: f"`{server_domain}`"
            if "yespanchi" in m.group(0) or "gateway." in m.group(0) or "dev-yp" in m.group(0)
            else m.group(0),
            new,
        )
        new = re.sub(
            r"(e\.g\.\s+)https?://[^\s\"')\]]+",
            rf"\1{server_domain}",
            new,
        )
        new = re.sub(
            r'#define\s+MyAppURL\s+"[^"]*"',
            f'#define MyAppURL "{server_domain}"',
            new,
        )

        if proxy_addr:
            # Stale laptop proxy examples (8085 and any 127.0.0.1:NNNN used as local proxy bind)
            new = re.sub(r"127\.0\.0\.1:8085\b", proxy_addr, new)
            new = re.sub(
                r"(local proxy on this (?:PC|Mac) only \()127\.0\.0\.1:\d{2,5}(\))",
                rf"\g<1>{proxy_addr}\2",
                new,
            )
            new = re.sub(
                r"(Listens:\s*)127\.0\.0\.1:\d{2,5}",
                rf"\g<1>{proxy_addr}",
                new,
            )
            new = re.sub(
                r"(proxy\.pac\?proxy=)127\.0\.0\.1:\d{2,5}",
                rf"\g<1>{proxy_addr}",
                new,
            )

        if pac_http_port:
            pac_host = (os.environ.get("PAC_HTTP_HOST") or "").strip()
            if not pac_host:
                pac_host = read_env_var(repo_root, "PAC_HTTP_HOST", "").strip()
            if pac_host in ("", "0.0.0.0", "*"):
                pac_host = "127.0.0.1"
            protected = protected_local_ports(repo_root, server_domain, proxy_addr, pac_http_port)

            def _rewrite_local_http(m: re.Match) -> str:
                # Any loopback URL whose port is NOT a MitM / app / UI port is the Guard PAC port:
                # rewrite it, whatever stale value (18085 / 18195 / 18196 ...) the doc carried.
                if m.group(1) in protected:
                    return m.group(0)
                suffix = m.group(2) or ""
                return f"http://{pac_host}:{pac_http_port}{suffix}"

            guard_url_re = r"(/status|/extension/status|/proxy\.pac)?/?"
            new = re.sub(rf"http://127\.0\.0\.1:(\d{{2,5}}){guard_url_re}", _rewrite_local_http, new)
            if pac_host != "127.0.0.1":
                new = re.sub(
                    rf"http://{re.escape(pac_host)}:(\d{{2,5}}){guard_url_re}", _rewrite_local_http, new
                )
            new = re.sub(
                r'(Health(?: check)?:?\s*)https?://[^/\s\n"\']+(/[^\s\n"\']*)?',
                lambda m: f"{m.group(1)}http://{pac_host}:{pac_http_port}{m.group(2) or '/'}",
                new,
                flags=re.I,
            )
            new = re.sub(
                r"(Open\s+)https?://127\.0\.0\.1:(\d{2,5})/?",
                lambda m: m.group(0)
                if m.group(2) in protected
                else f"{m.group(1)}http://{pac_host}:{pac_http_port}/",
                new,
            )
            new = re.sub(
                r"\b127\.0\.0\.1:(\d{2,5})\b",
                lambda m: m.group(0) if m.group(1) in protected else f"{pac_host}:{pac_http_port}",
                new,
            )

        if new == content:
            return False
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
        print(f"[sync_config_from_env] Updated docs {rel(path, repo_root)}")
        return True
    except Exception as e:
        print(f"[sync_config_from_env] Failed docs {rel(path, repo_root)}: {e}", file=sys.stderr)
        return False


def update_mobileconfig(path: str, pac_host: str, pac_http_port: str, repo_root: str) -> bool:
    """Chromium managed-proxy profile: ProxyPacUrl must follow PAC_HTTP_HOST / PAC_HTTP_PORT from .env."""
    if not os.path.isfile(path):
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
        want = f"http://{pac_host}:{pac_http_port}/proxy.pac"
        new = re.sub(
            r"(<key>ProxyPacUrl</key>\s*<string>)[^<]*(</string>)",
            lambda m: m.group(1) + want + m.group(2),
            content,
        )
        if new == content:
            return False
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(new)
        print(f"[sync_config_from_env] Updated {rel(path, repo_root)} -> {want}")
        return True
    except Exception as e:
        print(f"[sync_config_from_env] Failed mobileconfig {rel(path, repo_root)}: {e}", file=sys.stderr)
        return False


def main() -> int:
    repo_root = find_repo_root()
    server_domain = read_env_var(repo_root, "SERVER_DOMAIN", "").rstrip("/")
    if not server_domain:
        print(
            "[sync_config_from_env ERROR] SERVER_DOMAIN is not set in .env!",
            file=sys.stderr,
        )
        return 1
    proxy_addr = read_env_var(repo_root, "GATEWAY_PROXY_ADDR", "")
    if not proxy_addr:
        print(
            "[sync_config_from_env ERROR] GATEWAY_PROXY_ADDR is not set in .env!",
            file=sys.stderr,
        )
        return 1

    pac_http_port = read_env_var(repo_root, "PAC_HTTP_PORT", "")
    if not pac_http_port:
        print(
            "[sync_config_from_env ERROR] PAC_HTTP_PORT is not set in .env!",
            file=sys.stderr,
        )
        return 1

    pac_host = read_env_var(repo_root, "PAC_HTTP_HOST", "").strip()
    if not pac_host:
        print(
            "[sync_config_from_env ERROR] PAC_HTTP_HOST is not set in .env!",
            file=sys.stderr,
        )
        return 1
    if pac_host in ("0.0.0.0", "*"):
        pac_host = "127.0.0.1"
    os.environ["PAC_HTTP_HOST"] = pac_host
    os.environ["PAC_HTTP_PORT"] = pac_http_port
    if proxy_addr:
        os.environ["GATEWAY_PROXY_ADDR"] = proxy_addr

    print(f"[sync_config_from_env] SERVER_DOMAIN = {server_domain}")
    print(f"[sync_config_from_env] GATEWAY_PROXY_ADDR = {proxy_addr}")
    print(f"[sync_config_from_env] PAC_HTTP_HOST = {pac_host}")
    print(f"[sync_config_from_env] PAC_HTTP_PORT = {pac_http_port}")

    backend_url = read_env_var(repo_root, "GATEWAY_BACKEND_URL", "").rstrip("/")
    if backend_url and backend_url != server_domain:
        print(
            "[sync_config_from_env WARNING] SERVER_DOMAIN != GATEWAY_BACKEND_URL.\n"
            f"  SERVER_DOMAIN={server_domain}\n"
            f"  GATEWAY_BACKEND_URL={backend_url}\n"
            "  Guard packages + Configure sync use SERVER_DOMAIN. "
            "For client deploy set BOTH to the same public URL so UI and Guard never diverge.",
            file=sys.stderr,
        )

    guard_secret = read_env_var(repo_root, "GATEWAY_GUARD_SECRET", "")
    if len(guard_secret.encode("utf-8")) < 32:
        print(
            "[sync_config_from_env ERROR] GATEWAY_GUARD_SECRET must be set to at least 32 bytes; "
            "Guard packages cannot be built without it.",
            file=sys.stderr,
        )
        return 1
    print("[sync_config_from_env] GATEWAY_GUARD_SECRET = (set)")

    bg = os.path.join(repo_root, "apps", "browser-guard")

    # Canonical configs — create if parent exists; app-bundle copies only when present
    config_files = [
        os.path.join(bg, "config", "gateway_guard_config.json"),
        os.path.join(bg, "agent", "gateway_guard_config.json"),
        os.path.join(bg, "release", "gateway_guard_config.json"),
        os.path.join(bg, "release", "mac", "gateway_guard_config.json"),
        os.path.join(bg, "release", "mac-intel", "gateway_guard_config.json"),
        os.path.join(bg, "release", "mac-universal", "gateway_guard_config.json"),
        os.path.join(bg, "release", "windows", "gateway_guard_config.json"),
        os.path.join(bg, "installer", "staging", "gateway_guard_config.json"),
        os.path.join(bg, "installer", "staging-mac", "gateway_guard_config.json"),
        os.path.join(
            bg, "installer", "staging-mac", "Gateway_Guard.app", "Contents", "Resources", "gateway_guard_config.json"
        ),
        os.path.join(
            bg, "installer", "staging-mac", "YP_Raksha.app", "Contents", "Resources", "gateway_guard_config.json"
        ),
        os.path.join(
            bg, "installer", "staging-mac", "YP_Raksha.app", "Contents", "Frameworks", "gateway_guard_config.json"
        ),
        os.path.join(
            bg,
            "installer",
            "pkg-root",
            "Applications",
            "Gateway_Guard.app",
            "Contents",
            "Resources",
            "gateway_guard_config.json",
        ),
        os.path.join(
            bg,
            "installer",
            "pkg-root",
            "Applications",
            "YP_Raksha.app",
            "Contents",
            "Resources",
            "gateway_guard_config.json",
        ),
        os.path.join(bg, "release", "mac", "YP_Raksha.app", "Contents", "Resources", "gateway_guard_config.json"),
        os.path.join(bg, "release", "mac", "YP_Raksha.app", "Contents", "Frameworks", "gateway_guard_config.json"),
        os.path.join(
            bg, "release", "mac-intel", "YP_Raksha.app", "Contents", "Resources", "gateway_guard_config.json"
        ),
        os.path.join(
            bg, "release", "mac-intel", "YP_Raksha.app", "Contents", "Frameworks", "gateway_guard_config.json"
        ),
        os.path.join(
            bg, "release", "mac-universal", "YP_Raksha.app", "Contents", "Resources", "gateway_guard_config.json"
        ),
        os.path.join(
            bg, "release", "mac-universal", "YP_Raksha.app", "Contents", "Frameworks", "gateway_guard_config.json"
        ),
        os.path.join(bg, "release", "Gateway_Guard.app", "Contents", "Resources", "gateway_guard_config.json"),
        os.path.join(bg, "release", "YP_Raksha.app", "Contents", "Resources", "gateway_guard_config.json"),
        os.path.join(bg, "release", "YP_Raksha.app", "Contents", "Frameworks", "gateway_guard_config.json"),
        os.path.join(bg, "release", "macos", "YP_Raksha.app", "Contents", "Resources", "gateway_guard_config.json"),
        os.path.join(bg, "release", "macos", "YP_Raksha.app", "Contents", "Frameworks", "gateway_guard_config.json"),
    ]
    # Live installed Guard data dirs (Windows AppData + macOS Application Support + Linux)
    for runtime_dir in runtime_guard_dirs():
        config_files.append(os.path.join(runtime_dir, "gateway_guard_config.json"))
    # User-owned Applications copies only (never /Applications — needs sudo; rebuild installs instead)
    home = os.path.expanduser("~")
    if home and home != "~":
        for app_name in ("YP_Raksha.app", "Gateway_Guard.app"):
            base = os.path.join(home, "Applications", app_name)
            config_files.append(
                os.path.join(base, "Contents", "Resources", "gateway_guard_config.json")
            )
            config_files.append(
                os.path.join(base, "Contents", "Frameworks", "gateway_guard_config.json")
            )

    # NOTE: .command / .bat scripts are intentionally NOT listed: they read host/port from
    # gateway_guard_config.json at run time, so they must never be rewritten with literals.
    doc_files = [
        os.path.join(bg, "release", "windows", "EMPLOYEE_README.txt"),
        os.path.join(bg, "release", "mac", "EMPLOYEE_README_MAC.txt"),
        os.path.join(bg, "release", "mac-intel", "EMPLOYEE_README_MAC.txt"),
        os.path.join(bg, "release", "EMPLOYEE_README.txt"),
        os.path.join(bg, "release", "EMPLOYEE_README_MAC.txt"),
        os.path.join(bg, "installer", "EMPLOYEE_README.txt"),
        os.path.join(bg, "installer", "EMPLOYEE_README_MAC.txt"),
        os.path.join(bg, "installer", "staging", "EMPLOYEE_README.txt"),
        os.path.join(bg, "installer", "staging", "EMPLOYEE_README_MAC.txt"),
        os.path.join(bg, "installer", "staging-mac", "EMPLOYEE_README_MAC.txt"),
        os.path.join(bg, "installer", "MAC_ONLY_TODO.txt"),
        os.path.join(bg, "installer", "MACOS_PRODUCTION.md"),
        os.path.join(bg, "installer", "IT_README.txt"),
        os.path.join(bg, "installer", "README_INSTRUCTIONS.txt"),
        os.path.join(bg, "HYBRID_DEPLOY.txt"),
        os.path.join(bg, "installer", "Gateway_Guard.iss"),
        os.path.join(bg, "release", "Update_Gateway_Guard.ps1"),
        os.path.join(bg, "release", "windows", "INSTALL_WINDOWS.txt"),
        os.path.join(bg, "release", "mac", "INSTALL_MACOS.txt"),
        os.path.join(bg, "release", "mac-intel", "INSTALL_MACOS.txt"),
        os.path.join(bg, "release", "INSTALL_WINDOWS.txt"),
        os.path.join(bg, "release", "INSTALL_MACOS.txt"),
        os.path.join(bg, "installer", "INSTALL_MACOS.txt"),
        os.path.join(bg, "installer", "INSTALL_WINDOWS.txt"),
        os.path.join(bg, "installer", "staging", "INSTALL_WINDOWS.txt"),
        os.path.join(bg, "installer", "staging-mac", "INSTALL_MACOS.txt"),
        os.path.join(bg, "installer", "Safari_Extension_README.txt"),
        os.path.join(bg, "installer", "Chromium_Extension_README.txt"),
        os.path.join(bg, "release", "mac", "Safari_Extension_README.txt"),
        os.path.join(bg, "release", "mac-intel", "Safari_Extension_README.txt"),
        os.path.join(bg, "release", "extension", "Safari_Extension_README.txt"),
        os.path.join(bg, "release", "extension", "Chromium_Extension_README.txt"),
        os.path.join(bg, "release", "Safari_Extension_README.txt"),
        os.path.join(bg, "release", "Chromium_Extension_README.txt"),
        os.path.join(bg, "installer", "UNINSTALL_MACOS.txt"),
        os.path.join(bg, "release", "mac", "UNINSTALL_MACOS.txt"),
        os.path.join(bg, "release", "mac-intel", "UNINSTALL_MACOS.txt"),
        os.path.join(bg, "release", "UNINSTALL_MACOS.txt"),
    ]

    # Every *.txt / *.md next to the packaged scripts is a user-facing doc: keep it on .env values
    # too, so no hand-maintained list can miss a copy (staging, mac-intel, extension, ...).
    import glob as _glob

    for _d in (
        os.path.join(bg, "installer"),
        os.path.join(bg, "installer", "staging"),
        os.path.join(bg, "installer", "staging-mac"),
        os.path.join(bg, "release"),
        os.path.join(bg, "release", "mac"),
        os.path.join(bg, "release", "mac-intel"),
        os.path.join(bg, "release", "windows"),
        os.path.join(bg, "release", "extension"),
    ):
        for _pat in ("*.txt", "*.md"):
            for _p in sorted(_glob.glob(os.path.join(_d, _pat))):
                if _p not in doc_files:
                    doc_files.append(_p)

    # Extension endpoint.js — always from .env (never leave a stale machine host).
    from urllib.parse import urlsplit

    parsed = urlsplit(server_domain if "://" in server_domain else "//" + server_domain)
    server_host = (parsed.netloc or "").rsplit("@", 1)[-1].strip() or server_domain
    if server_host.lower().startswith("www."):
        server_host = server_host[4:]
    guard_base = f"http://{pac_host}:{pac_http_port}"
    local_base = read_env_var(repo_root, "GATEWAY_GUARD_LOCAL_BASE", "").strip().rstrip("/")
    if local_base:
        guard_base = local_base
    endpoint_body = (
        "/* Auto-synchronized from root .env by sync_config_from_env.py — do not hardcode hosts */\n"
        f"var GATEWAY_GUARD_BASE = {json.dumps(guard_base)};\n"
        f"var GATEWAY_SERVER_HOST = {json.dumps(server_host)};\n"
    )
    endpoint_targets = [
        os.path.join(bg, "extension", "endpoint.js"),
        os.path.join(bg, "extension-safari", "endpoint.js"),
        # Only refresh release/extension/yp-raksha/endpoint.js when the full
        # unpacked folder already exists (pack_all_extensions creates it).
        # Never write release/yp-raksha/ alone — that stub used to overwrite the
        # full unpacked folder during organize_release_directory.
        os.path.join(bg, "release", "extension", "yp-raksha", "endpoint.js"),
        os.path.join(bg, "installer", "staging", "extension", "endpoint.js"),
        os.path.join(bg, "installer", "staging-mac", "extension", "endpoint.js"),
        os.path.join(bg, "release", "windows", "extension", "endpoint.js"),
        os.path.join(
            bg,
            "installer",
            "staging-mac",
            "YP_Raksha.app",
            "Contents",
            "Resources",
            "extension",
            "endpoint.js",
        ),
        os.path.join(
            bg,
            "release",
            "mac",
            "YP_Raksha.app",
            "Contents",
            "Resources",
            "extension",
            "endpoint.js",
        ),
        os.path.join(
            bg,
            "release",
            "mac-intel",
            "YP_Raksha.app",
            "Contents",
            "Resources",
            "extension",
            "endpoint.js",
        ),
        os.path.join(
            bg,
            "release",
            "mac-universal",
            "YP_Raksha.app",
            "Contents",
            "Resources",
            "extension",
            "endpoint.js",
        ),
        os.path.join(
            bg,
            "release",
            "YP_Raksha.app",
            "Contents",
            "Resources",
            "extension",
            "endpoint.js",
        ),
        os.path.join(
            bg,
            "release",
            "macos",
            "YP_Raksha.app",
            "Contents",
            "Resources",
            "extension",
            "endpoint.js",
        ),
        # Do NOT write into signed YP-Raksha Safari.app / .appex Resources.
        # Post-sign edits invalidate the seal (manifest/page_hook/endpoint).
        # Safari gets endpoint.js from extension/ via prepare_safari_extension.py
        # then xcodebuild — rebuild Safari after .env sync instead.
    ]

    always_create_cfg = {
        os.path.join(bg, "config", "gateway_guard_config.json"),
        os.path.join(bg, "agent", "gateway_guard_config.json"),
        os.path.join(bg, "release", "gateway_guard_config.json"),
        os.path.join(bg, "release", "mac", "gateway_guard_config.json"),
        os.path.join(bg, "release", "mac-intel", "gateway_guard_config.json"),
        os.path.join(bg, "release", "mac-universal", "gateway_guard_config.json"),
        os.path.join(bg, "release", "windows", "gateway_guard_config.json"),
    }
    # Live runtime dirs: always recreate JSON + purge .enc so Configure never leaves a stale encrypted URL.
    for runtime_dir in runtime_guard_dirs():
        always_create_cfg.add(os.path.join(runtime_dir, "gateway_guard_config.json"))

    updated = 0
    for cfg in config_files:
        create = cfg in always_create_cfg or should_force_runtime_config(cfg) or os.path.isfile(cfg)
        if update_json_config(
            cfg,
            server_domain,
            proxy_addr,
            pac_http_port,
            repo_root,
            guard_secret,
            pac_http_host=pac_host,
            create_if_missing=create,
        ):
            updated += 1
        # Even when JSON values were already correct, drop sibling .enc so Guard reloads .env values.
        if create or os.path.isfile(cfg):
            enc_file = os.path.join(os.path.dirname(cfg), "gateway_guard_config.enc")
            if os.path.isfile(enc_file):
                try:
                    os.unlink(enc_file)
                    print(
                        f"[sync_config_from_env] Purged stale encrypted config "
                        f"{rel(enc_file, repo_root) if enc_file.startswith(repo_root) else enc_file}"
                    )
                    updated += 1
                except Exception as e:
                    print(f"[sync_config_from_env] Could not purge {enc_file}: {e}", file=sys.stderr)

    for runtime_dir in runtime_guard_dirs():
        if update_failsafe_contact(
            os.path.join(runtime_dir, "failsafe_contact.json"),
            server_domain,
            guard_secret,
        ):
            updated += 1

    for doc in doc_files:
        if update_doc_file(doc, server_domain, proxy_addr, pac_http_port, repo_root):
            updated += 1

    # MDM / configuration profiles that carry the PAC URL (Chromium QUIC-off + managed proxy).
    mdm_profiles = [
        os.path.join(bg, "installer", "mdm", "chromium_proxy_quic_off.mobileconfig"),
    ]
    for base in ("release/mac", "release/mac-intel", "release/mac-universal", "installer/staging-mac", "release"):
        mdm_profiles.append(os.path.join(bg, *base.split("/"), "mdm", "chromium_proxy_quic_off.mobileconfig"))
        mdm_profiles.append(os.path.join(bg, *base.split("/"), "chromium_proxy_quic_off.mobileconfig"))
    for prof in mdm_profiles:
        if update_mobileconfig(prof, pac_host, pac_http_port, repo_root):
            updated += 1
    # Always create canonical + Safari source endpoints; refresh bundle copies when present.
    always_write = {
        os.path.join(bg, "extension", "endpoint.js"),
        os.path.join(bg, "extension-safari", "endpoint.js"),
        os.path.join(bg, "installer", "staging", "extension", "endpoint.js"),
    }
    unpacked_endpoint = os.path.join(bg, "release", "extension", "yp-raksha", "endpoint.js")
    for ep in endpoint_targets:
        try:
            if ep == unpacked_endpoint:
                # Do not create a thin yp-raksha/ with only endpoint.js.
                if not os.path.isfile(os.path.join(os.path.dirname(ep), "manifest.json")):
                    continue
            elif ep not in always_write and not os.path.isfile(ep):
                continue
            os.makedirs(os.path.dirname(ep), exist_ok=True)
            prev = ""
            if os.path.isfile(ep):
                with open(ep, "r", encoding="utf-8", errors="ignore") as f:
                    prev = f.read()
            if prev != endpoint_body and inside_signed_app(ep):
                print(
                    f"[sync_config_from_env] SKIP signed app bundle {rel(ep, repo_root)} (rebuild + re-sign needed)",
                    file=sys.stderr,
                )
            elif prev != endpoint_body:
                with open(ep, "w", encoding="utf-8", newline="\n") as f:
                    f.write(endpoint_body)
                print(f"[sync_config_from_env] Updated {rel(ep, repo_root)}")
                updated += 1
        except Exception as e:
            print(f"[sync_config_from_env] endpoint.js update failed ({ep}): {e}", file=sys.stderr)

    print(f"[sync_config_from_env] Done — {updated} file(s) updated.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
