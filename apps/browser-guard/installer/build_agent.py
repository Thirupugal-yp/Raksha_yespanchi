#!/usr/bin/env python3
"""Build Gateway Guard with PyInstaller (Windows .exe or macOS .app)."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
RELEASE = ROOT / "release"
# Intel builds set GATEWAY_RELEASE_MAC_DIR=release/mac-intel so arm64 release/mac is preserved.
_release_mac_override = (os.environ.get("GATEWAY_RELEASE_MAC_DIR") or "").strip()
RELEASE_MAC = Path(_release_mac_override) if _release_mac_override else (RELEASE / "mac")
if not RELEASE_MAC.is_absolute():
    RELEASE_MAC = (ROOT / RELEASE_MAC).resolve()
RELEASE_WIN = RELEASE / "windows"
RELEASE_EXT = RELEASE / "extension"
CONFIG = ROOT / "config" / "gateway_guard_config.json"


def run(cmd: list[str]) -> None:
    try:
        print("+", " ".join(cmd))
    except UnicodeEncodeError:
        print("+", " ".join(cmd).encode(sys.stdout.encoding or "utf-8", errors="replace").decode(sys.stdout.encoding or "utf-8", errors="replace"))
    subprocess.run(cmd, cwd=ROOT, check=True)


def copy_config_into_app(app_path: Path) -> None:
    resources = app_path / "Contents" / "Resources"
    resources.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CONFIG, resources / "gateway_guard_config.json")
    for cand in (RELEASE / "VERSION.txt", RELEASE_MAC / "VERSION.txt", RELEASE_WIN / "VERSION.txt"):
        if cand.is_file():
            shutil.copy2(cand, resources / "VERSION.txt")
            break


def bake_uninstall_keys() -> None:
    """Embed company (common) + optional daily uninstall key hashes into agent code before PyInstaller."""
    script = ROOT / "installer" / "bake_uninstall_keys.py"
    if script.is_file():
        subprocess.run([sys.executable, str(script)], cwd=ROOT, check=False)


def build_windows() -> Path:
    bake_uninstall_keys()
    spec = ROOT / "YP_Raksha.spec"
    if not spec.is_file():
        spec = ROOT / "Gateway_Guard.spec"
    if not spec.is_file():
        raise SystemExit(f"Missing spec file")
    # dist\YP_Raksha.exe can stay locked by a previous copy. Write the new
    # binary beside the PyInstaller work dir, then publish copies that file.
    out_dir = ROOT / "build" / "exe"
    work_dir = ROOT / "build" / "pyi"
    out_dir.mkdir(parents=True, exist_ok=True)
    run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(out_dir),
            "--workpath",
            str(work_dir),
            str(spec),
        ]
    )
    exe = out_dir / "YP_Raksha.exe"
    if not exe.is_file():
        exe = out_dir / "Gateway_Guard.exe"
    if not exe.is_file():
        raise SystemExit(f"Expected YP_Raksha.exe after PyInstaller")
    RELEASE_WIN.mkdir(parents=True, exist_ok=True)
    RELEASE.mkdir(parents=True, exist_ok=True)
    # Publish Windows agent under release/windows/ (platform layout).
    _replace_copy(exe, RELEASE_WIN / "YP_Raksha.exe")
    shutil.copy2(CONFIG, RELEASE_WIN / "gateway_guard_config.json")
    shutil.copy2(CONFIG, RELEASE / "gateway_guard_config.json")
    # Drop stale dist EXE if a previous build left one behind.
    stale_dist = DIST / "YP_Raksha.exe"
    if stale_dist.is_file():
        try:
            stale_dist.unlink()
        except OSError as exc:
            print(f"WARNING: could not remove stale {stale_dist}: {exc}", file=sys.stderr)
    return exe


def _replace_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(src, dest)
    except OSError as exc:
        print(f"WARNING: could not replace {dest}: {exc}", file=sys.stderr)


def strip_plain_text_sources_from_bundle(app_path: Path) -> None:
    """Ensure release bundle contains ONLY the encrypted container, removing plain text .py files."""
    enc_src = ROOT / "proxy" / "gateway_proxy_parts" / "gateway_proxy_parts.enc"
    manifest_src = ROOT / "proxy" / "gateway_proxy_parts" / "MANIFEST.txt"
    code_enc = ROOT / "proxy" / "gateway_guard_code.enc"
    stub = ROOT / "installer" / "proxy_stub.py"
    if not enc_src.is_file():
        return

    resources = app_path / "Contents" / "Resources"
    if resources.is_dir() and stub.is_file():
        shutil.copy2(stub, resources / "browser_ai_proxy.py")
    if resources.is_dir() and code_enc.is_file():
        shutil.copy2(code_enc, resources / "gateway_guard_code.enc")

    # Check Frameworks, Resources, and app root
    for base in [app_path / "Contents" / "Frameworks", app_path / "Contents" / "Resources", app_path]:
        parts_target = base / "gateway_proxy_parts"
        if parts_target.is_dir():
            shutil.copy2(enc_src, parts_target / "gateway_proxy_parts.enc")
            loose_crypto = parts_target / "bundle_crypto.py"
            if loose_crypto.is_file():
                loose_crypto.unlink()
            if manifest_src.is_file():
                shutil.copy2(manifest_src, parts_target / "MANIFEST.txt")

            # Strip all plain text source files
            for py_file in parts_target.glob("*.py"):
                if py_file.is_file():
                    py_file.unlink()
                    print(f"  [Security] Stripped plain text source from bundle: {py_file.name}")

            # Strip any cached pyc files of parts
            pycache = parts_target / "__pycache__"
            if pycache.is_dir():
                shutil.rmtree(pycache, ignore_errors=True)


def build_macos() -> Path:
    # Ensure proxy parts are encrypted before packaging
    enc_script = ROOT / "installer" / "encrypt_proxy_bundle.py"
    if enc_script.is_file():
        subprocess.run([sys.executable, str(enc_script)], check=True)

    spec = ROOT / "YP_Raksha.macos.spec"
    if not spec.is_file():
        spec = ROOT / "Gateway_Guard.macos.spec"
    if not spec.is_file():
        raise SystemExit(f"Missing macos spec file")
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(spec)])
    app = DIST / "YP_Raksha.app"
    if not app.is_dir():
        app = DIST / "Gateway_Guard.app"
    if not app.is_dir():
        raise SystemExit(f"Expected YP_Raksha.app after PyInstaller")
    copy_config_into_app(app)
    strip_plain_text_sources_from_bundle(app)

    RELEASE_MAC.mkdir(parents=True, exist_ok=True)
    RELEASE.mkdir(parents=True, exist_ok=True)
    release_app = RELEASE_MAC / "YP_Raksha.app"
    if release_app.exists():
        if platform.system().lower() == "darwin":
            subprocess.run(["chflags", "-R", "nouchg", str(release_app)], check=False)
        shutil.rmtree(release_app)
    shutil.copytree(app, release_app, symlinks=True)
    strip_plain_text_sources_from_bundle(release_app)
    if CONFIG.is_file():
        shutil.copy2(CONFIG, RELEASE_MAC / "gateway_guard_config.json")
        shutil.copy2(CONFIG, RELEASE / "gateway_guard_config.json")
    return release_app


def _fail_open_before_windows_rebuild() -> None:
    """Stop a running Guard and clear PAC policies before replacing the EXE.

    If YP_Raksha.exe is killed mid-rebuild while Chrome still has ProxyPacUrl
    pointing at the local Guard PAC (PAC_HTTP_HOST:PAC_HTTP_PORT from .env),
    every site (Claude included) shows ERR_PROXY_CONNECTION_FAILED.
    Clear first so the machine stays online.
    """
    if platform.system().lower() != "windows":
        return
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "YP_Raksha.exe"],
            check=False,
            capture_output=True,
        )
        subprocess.run(
            ["taskkill", "/F", "/IM", "Gateway_Guard.exe"],
            check=False,
            capture_output=True,
        )
    except Exception:
        pass
    # Best-effort policy strip (may need elevation for HKLM; still clears WinINET).
    clears = [
        'reg add "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f',
        'reg add "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v AutoConfigURL /t REG_SZ /d "" /f',
    ]
    for hive in ("HKCU", "HKLM"):
        for browser in (
            r"Software\Policies\Google\Chrome",
            r"Software\Policies\Microsoft\Edge",
            r"Software\Policies\BraveSoftware\Brave",
        ):
            for value in ("ProxyMode", "ProxyPacUrl", "DnsOverHttpsMode", "QuicAllowed"):
                clears.append(f'reg delete "{hive}\\{browser}" /v {value} /f')
    for cmd in clears:
        try:
            subprocess.run(cmd, shell=True, check=False, capture_output=True)
        except Exception:
            pass
    print("[build] Fail-open: stopped Guard + cleared PAC leftovers (no ERR_PROXY during rebuild).")


def main() -> int:
    if not (ROOT / "agent" / "gateway_agent.py").is_file():
        print("Missing agent/gateway_agent.py", file=sys.stderr)
        return 1
    if not (ROOT / "proxy" / "browser_ai_proxy.py").is_file():
        print("Missing proxy/browser_ai_proxy.py", file=sys.stderr)
        return 1
    if not CONFIG.is_file():
        print("Missing config/gateway_guard_config.json", file=sys.stderr)
        return 1

    # Always sync configs from .env before building
    sync_script = ROOT / "scripts" / "sync_config_from_env.py"
    if sync_script.is_file():
        subprocess.run([sys.executable, str(sync_script)], check=False)

    _fail_open_before_windows_rebuild()

    # Support --native flag for 100% C-compiled machine code binaries (anti-decompilation)
    if "--native" in sys.argv:
        try:
            from build_native_nuitka import main as native_main
        except ImportError:
            print(
                "ERROR: --native requires build_native_nuitka.py, which is not present "
                "in this project. Run the default PyInstaller build (omit --native).",
                file=sys.stderr,
            )
            return 1
        return native_main()

    system = platform.system().lower()
    if system == "windows":
        out = build_windows()
        safe_out = str(out).encode(sys.stdout.encoding or "ascii", errors="replace").decode(sys.stdout.encoding or "ascii")
        print(f"OK Windows build: {safe_out}")
    elif system == "darwin":
        out = build_macos()
        safe_out = str(out).encode(sys.stdout.encoding or "ascii", errors="replace").decode(sys.stdout.encoding or "ascii")
        print(f"OK macOS build: {safe_out}")
    else:
        print(f"Unsupported OS for Guard packaging: {system}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
