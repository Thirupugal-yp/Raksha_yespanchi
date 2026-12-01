#!/usr/bin/env python3
"""
================================================================================
YP-Raksha / Browser Guard - Master Unified Build & Packaging Pipeline
================================================================================

One single script to build, encrypt, package, and verify everything:
  1. Sync configuration from repo root .env (sync_config_from_env.py)
  2. Package browser extensions (.crx, .zip, .xpi) (pack_all_extensions.py)
  3. Encrypt proxy runtime and agent code (encrypt_proxy_bundle.py)
  4. Compile Windows standalone agent YP_Raksha.exe (build_agent.py)
  5. Compile Inno Setup installer YP_Raksha_Setup.exe (ISCC.exe on YP_Raksha.iss)
  6. Package Windows employee zip (YP_Raksha_Windows.zip)
  7. Stage and package macOS suite (YP_Raksha_macOS.zip)
  8. Assemble master decoupled suite (YP_Raksha_Decoupled_Suite.zip)
     with:
       - windows/ (Setup EXE, portable EXE, config, uninstaller)
       - extension/ (.crx, unpacked extension zip, folder, whitelist bat)
       - mac/ (macOS zip, install/uninstall scripts, config)
       - README_INSTRUCTIONS.txt
  9. Run integrity verification checks on all generated artifacts.

Usage:
  python apps/browser-guard/build_all.py
  # Preferred one-click from repo root (syncs .env first, then builds):
  python configure_env.py
  python env.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Resolve directories
SCRIPT_DIR = Path(__file__).resolve().parent
if SCRIPT_DIR.name == "browser-guard":
    BG_DIR = SCRIPT_DIR
    REPO_DIR = BG_DIR.parents[1]
else:
    BG_DIR = SCRIPT_DIR / "apps" / "browser-guard"
    REPO_DIR = SCRIPT_DIR

SCRIPTS_DIR = BG_DIR / "scripts"
INSTALLER_DIR = BG_DIR / "installer"
RELEASE_DIR = BG_DIR / "release"
RELEASE_MAC = RELEASE_DIR / "mac"
RELEASE_WIN = RELEASE_DIR / "windows"
RELEASE_EXT = RELEASE_DIR / "extension"
PROXY_DIR = BG_DIR / "proxy"
CONFIG_DIR = BG_DIR / "config"
AGENT_DIR = BG_DIR / "agent"


def _ensure_release_layout() -> None:
    for d in (RELEASE_DIR, RELEASE_MAC, RELEASE_WIN, RELEASE_EXT):
        d.mkdir(parents=True, exist_ok=True)


def _first_existing(*cands: Path) -> Path | None:
    for p in cands:
        if p.is_file() or p.is_dir():
            return p
    return None


def resolve_guard_python() -> str:
    """Use .venv-guard when present so pack/build have cryptography + PyInstaller deps."""
    for cand in (
        BG_DIR / ".venv-guard" / "bin" / "python",
        BG_DIR / ".venv-guard" / "Scripts" / "python.exe",
    ):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return sys.executable


GUARD_PYTHON = resolve_guard_python()


def find_iscc() -> Path | None:
    candidates = [
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe")),
        Path(os.path.expandvars(r"%USERPROFILE%\AppData\Local\Programs\Inno Setup 6\ISCC.exe")),
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return None


def run_py(script_path: Path, args: list[str] | None = None, cwd: Path | None = None) -> None:
    cmd = [GUARD_PYTHON, str(script_path)] + (args or [])
    res = subprocess.run(cmd, cwd=cwd or BG_DIR)
    if res.returncode != 0:
        raise SystemExit(f"\n[ERROR] Step failed with exit code {res.returncode}: {script_path.name}")


def step_banner(num: int, title: str) -> None:
    print("\n" + "=" * 70)
    print(f" STEP {num}: {title}")
    print("=" * 70)


def build_inno_setup(iscc: Path) -> Path:
    iss_file = INSTALLER_DIR / "YP_Raksha.iss"
    staging_dir = INSTALLER_DIR / "staging"
    output_dir = INSTALLER_DIR / "output"
    staging_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Stage required binaries & assets
    built_exe = BG_DIR / "build" / "exe" / "YP_Raksha.exe"
    if not built_exe.is_file():
        built_exe = RELEASE_WIN / "YP_Raksha.exe"
    if not built_exe.is_file():
        built_exe = RELEASE_DIR / "YP_Raksha.exe"
    if not built_exe.is_file():
        raise SystemExit("[ERROR] YP_Raksha.exe not found to stage for Inno Setup")

    shutil.copy2(built_exe, staging_dir / "YP_Raksha.exe")

    config_src = RELEASE_WIN / "gateway_guard_config.json"
    if not config_src.is_file():
        config_src = RELEASE_DIR / "gateway_guard_config.json"
    if not config_src.is_file():
        config_src = CONFIG_DIR / "gateway_guard_config.json"
    shutil.copy2(config_src, staging_dir / "gateway_guard_config.json")

    ico_src = BG_DIR / "yp_raksha.ico"
    if ico_src.is_file():
        shutil.copy2(ico_src, staging_dir / "yp_raksha.ico")
        shutil.copy2(ico_src, INSTALLER_DIR / "yp_raksha.ico")

    for opt in ["VERSION.txt", "INSTALL_WINDOWS.txt"]:
        f = _first_existing(RELEASE_WIN / opt, RELEASE_DIR / opt, INSTALLER_DIR / opt)
        if f and f.is_file():
            shutil.copy2(f, staging_dir / opt)

    uninstaller_src = INSTALLER_DIR / "Uninstall_YP_Raksha.bat"
    if uninstaller_src.is_file():
        shutil.copy2(uninstaller_src, staging_dir / "Uninstall_YP_Raksha.bat")

    turnoff_src = INSTALLER_DIR / "Turn_Off_YP_Raksha.bat"
    if turnoff_src.is_file():
        shutil.copy2(turnoff_src, staging_dir / "Turn_Off_YP_Raksha.bat")

    turnon_src = INSTALLER_DIR / "Turn_On_YP_Raksha.bat"
    if turnon_src.is_file():
        shutil.copy2(turnon_src, staging_dir / "Turn_On_YP_Raksha.bat")

    readme_src = INSTALLER_DIR / "EMPLOYEE_README.txt"
    if readme_src.is_file():
        shutil.copy2(readme_src, staging_dir / "EMPLOYEE_README.txt")

    # Stage Chromium extension next to the EXE (same parity as macOS Resources/extension).
    # Prefer live source tree, then release unpacked folder.
    ext_dest = staging_dir / "extension"
    if ext_dest.exists():
        shutil.rmtree(ext_dest, ignore_errors=True)
    ext_src = _first_existing(
        BG_DIR / "extension",
        RELEASE_EXT / "yp-raksha",
        RELEASE_DIR / "extension" / "yp-raksha",
    )
    if ext_src and ext_src.is_dir() and (ext_src / "manifest.json").is_file():
        shutil.copytree(ext_src, ext_dest, dirs_exist_ok=True)
        print(f"  [OK] Staged extension for Setup: {ext_src}")
    else:
        print("  [WARNING] No extension folder to stage; Setup will omit {app}\\extension")

    run_hidden = _first_existing(
        INSTALLER_DIR / "run_hidden.vbs",
        RELEASE_WIN / "run_hidden.vbs",
        RELEASE_DIR / "run_hidden.vbs",
    )
    if run_hidden and run_hidden.is_file():
        shutil.copy2(run_hidden, staging_dir / "run_hidden.vbs")

    # Run ISCC
    print(f"Running Inno Setup compiler: {iscc}")
    out_setup = output_dir / "YP_Raksha_Setup.exe"
    if out_setup.is_file():
        try:
            out_setup.unlink()
        except Exception:
            pass

    cmd = [str(iscc), str(iss_file)]
    res = subprocess.run(cmd, cwd=INSTALLER_DIR)
    if res.returncode != 0:
        raise SystemExit(f"[ERROR] Inno Setup compiler failed with code {res.returncode}")

    if not out_setup.is_file():
        raise SystemExit(f"[ERROR] Inno Setup reported success but {out_setup} does not exist")

    # Copy to release/windows/
    _ensure_release_layout()
    dest = RELEASE_WIN / "YP_Raksha_Setup.exe"
    shutil.copy2(out_setup, dest)
    print(f"  [OK] Compiled: {dest} ({dest.stat().st_size:,} bytes)")
    return dest


def package_windows_zip() -> Path:
    _ensure_release_layout()
    out_zip = RELEASE_WIN / "YP_Raksha_Windows.zip"
    stage_dir = INSTALLER_DIR / "staging-win-zip"
    if stage_dir.is_dir():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    def _pick(*cands: Path) -> Path | None:
        for c in cands:
            if c.is_file():
                return c
        return None

    files_to_copy = [
        (_pick(RELEASE_WIN / "YP_Raksha_Setup.exe", RELEASE_DIR / "YP_Raksha_Setup.exe"), "YP_Raksha_Setup.exe"),
        (_pick(RELEASE_WIN / "YP_Raksha.exe", RELEASE_DIR / "YP_Raksha.exe"), "YP_Raksha.exe"),
        (_pick(RELEASE_WIN / "gateway_guard_config.json", RELEASE_DIR / "gateway_guard_config.json", CONFIG_DIR / "gateway_guard_config.json"), "gateway_guard_config.json"),
        (_pick(RELEASE_WIN / "INSTALL_WINDOWS.txt", RELEASE_DIR / "INSTALL_WINDOWS.txt", INSTALLER_DIR / "INSTALL_WINDOWS.txt"), "INSTALL_WINDOWS.txt"),
        (_pick(RELEASE_WIN / "VERSION.txt", RELEASE_DIR / "VERSION.txt"), "VERSION.txt"),
        (_pick(INSTALLER_DIR / "EMPLOYEE_README.txt"), "EMPLOYEE_README.txt"),
        (_pick(RELEASE_WIN / "Turn_Off_YP_Raksha.bat", INSTALLER_DIR / "Turn_Off_YP_Raksha.bat"), "Turn_Off_YP_Raksha.bat"),
        (_pick(RELEASE_WIN / "Turn_On_YP_Raksha.bat", INSTALLER_DIR / "Turn_On_YP_Raksha.bat"), "Turn_On_YP_Raksha.bat"),
        (_pick(RELEASE_WIN / "Uninstall_YP_Raksha.bat", INSTALLER_DIR / "Uninstall_YP_Raksha.bat"), "Uninstall_YP_Raksha.bat"),
        (_pick(RELEASE_EXT / "Whitelist_Extension_In_Browsers.bat", INSTALLER_DIR / "Whitelist_Extension_In_Browsers.bat"), "Whitelist_Extension_In_Browsers.bat"),
    ]

    for src, name in files_to_copy:
        if src and src.is_file():
            shutil.copy2(src, stage_dir / name)

    # Include Chromium extension folder for load-unpacked / force-install parity with macOS.
    ext_src = _first_existing(
        BG_DIR / "extension",
        RELEASE_EXT / "yp-raksha",
        RELEASE_WIN / "extension",
    )
    if ext_src and ext_src.is_dir() and (ext_src / "manifest.json").is_file():
        shutil.copytree(ext_src, stage_dir / "extension", dirs_exist_ok=True)

    tmp_zip = out_zip.with_suffix(".tmp")
    if tmp_zip.is_file():
        tmp_zip.unlink()

    with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in stage_dir.iterdir():
            if f.is_file():
                zf.write(f, f.name)
            elif f.is_dir():
                for root, _dirs, files in os.walk(f):
                    for name in files:
                        full = Path(root) / name
                        zf.write(full, str(full.relative_to(stage_dir)).replace("\\", "/"))

    shutil.rmtree(stage_dir, ignore_errors=True)
    if out_zip.is_file():
        out_zip.unlink()
    tmp_zip.replace(out_zip)
    print(f"  [OK] Windows Employee ZIP: {out_zip} ({out_zip.stat().st_size:,} bytes)")
    return out_zip


def _refresh_env_into_macos_bundles() -> None:
    """After .env sync: bake fresh config + endpoint.js into existing Mac / Safari bundles."""
    conf = RELEASE_MAC / "gateway_guard_config.json"
    if not conf.is_file():
        conf = RELEASE_DIR / "gateway_guard_config.json"
    if not conf.is_file():
        conf = CONFIG_DIR / "gateway_guard_config.json"
    endpoint = BG_DIR / "extension" / "endpoint.js"
    if not endpoint.is_file():
        return

    app_paths = [
        RELEASE_MAC / "YP_Raksha.app",
        RELEASE_DIR / "YP_Raksha.app",
        RELEASE_DIR / "macos" / "YP_Raksha.app",
        INSTALLER_DIR / "staging-mac" / "YP_Raksha.app",
    ]
    for app_path in app_paths:
        if not app_path.is_dir():
            continue
        for sub in ("Resources", "Frameworks"):
            dest_dir = app_path / "Contents" / sub
            if not dest_dir.is_dir():
                continue
            if conf.is_file():
                shutil.copy2(conf, dest_dir / "gateway_guard_config.json")
        res_ext = app_path / "Contents" / "Resources" / "extension"
        if res_ext.is_dir() or (app_path / "Contents" / "Resources").is_dir():
            res_ext.mkdir(parents=True, exist_ok=True)
            shutil.copy2(endpoint, res_ext / "endpoint.js")

    # Never patch signed Safari.app / .appex — codesign seal breaks if Resources change.
    # Rebuild via installer/build_safari_extension.sh after endpoint/env sync instead.


def package_macos_zip() -> Path:
    _ensure_release_layout()
    out_zip = RELEASE_MAC / "YP_Raksha_macOS.zip"
    app_path = RELEASE_MAC / "YP_Raksha.app"
    stage_dir = INSTALLER_DIR / "staging-mac-zip"

    # After clean_release_directory the unzipped .app may be gone — restore from dist/staging.
    if not app_path.is_dir():
        for cand in (
            BG_DIR / "dist" / "YP_Raksha.app",
            INSTALLER_DIR / "staging-mac" / "YP_Raksha.app",
            RELEASE_DIR / "YP_Raksha.app",
            RELEASE_DIR / "macos" / "YP_Raksha.app",
        ):
            if cand.is_dir():
                print(f"  [OK] Restoring YP_Raksha.app from {cand.relative_to(BG_DIR)}")
                if app_path.exists():
                    shutil.rmtree(app_path, ignore_errors=True)
                shutil.copytree(cand, app_path, symlinks=True)
                break

    _refresh_env_into_macos_bundles()

    if app_path.is_dir():
        # Update config & encrypted proxy code inside the app bundle
        res_dir = app_path / "Contents" / "Resources"
        fw_dir = app_path / "Contents" / "Frameworks"
        res_dir.mkdir(parents=True, exist_ok=True)
        conf = RELEASE_MAC / "gateway_guard_config.json"
        if not conf.is_file():
            conf = RELEASE_DIR / "gateway_guard_config.json"
        if not conf.is_file():
            conf = CONFIG_DIR / "gateway_guard_config.json"
        if conf.is_file():
            shutil.copy2(conf, res_dir / "gateway_guard_config.json")
            if fw_dir.is_dir():
                shutil.copy2(conf, fw_dir / "gateway_guard_config.json")
        code_enc = PROXY_DIR / "gateway_guard_code.enc"
        if code_enc.is_file():
            shutil.copy2(code_enc, res_dir / "gateway_guard_code.enc")
            shutil.copy2(code_enc, RELEASE_MAC / "gateway_guard_code.enc")
        stub = INSTALLER_DIR / "proxy_stub.py"
        if stub.is_file():
            shutil.copy2(stub, res_dir / "browser_ai_proxy.py")
        parts_enc = PROXY_DIR / "gateway_proxy_parts" / "gateway_proxy_parts.enc"
        if not parts_enc.is_file():
            parts_enc = PROXY_DIR / "gateway_proxy_parts" / "gateway_proxy_parts" / "gateway_proxy_parts.enc"
        if parts_enc.is_file():
            parts_dest = res_dir / "gateway_proxy_parts"
            parts_dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(parts_enc, parts_dest / "gateway_proxy_parts.enc")
            shutil.copy2(parts_enc, RELEASE_MAC / "gateway_proxy_parts.enc")
        manifest_src = PROXY_DIR / "gateway_proxy_parts" / "gateway_proxy_parts" / "MANIFEST.txt"
        if not manifest_src.is_file():
            manifest_src = PROXY_DIR / "gateway_proxy_parts" / "MANIFEST.txt"
        if manifest_src.is_file():
            parts_dest = res_dir / "gateway_proxy_parts"
            parts_dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(manifest_src, parts_dest / "MANIFEST.txt")

    if stage_dir.is_dir():
        shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True, exist_ok=True)

    if app_path.is_dir():
        shutil.copytree(app_path, stage_dir / "YP_Raksha.app", dirs_exist_ok=True)

    extra_files = [
        "gateway_guard_config.json",
        "VERSION.txt",
        "EMPLOYEE_README_MAC.txt",
        "INSTALL_MACOS.txt",
        "UNINSTALL_MACOS.txt",
        "Safari_Extension_README.txt",
        "Chromium_Extension_README.txt",
        "Install_YP_Raksha.command",
        "Uninstall_YP_Raksha.command",
        "Update_YP_Raksha_macOS.command",
        "Turn_On_YP_Raksha.command",
        "Turn_Off_YP_Raksha.command",
        "Trust_Certificate.command",
    ]
    for name in extra_files:
        for base in [RELEASE_MAC, RELEASE_EXT, RELEASE_DIR, INSTALLER_DIR]:
            src = base / name
            if src.is_file():
                shutil.copy2(src, stage_dir / name)
                break

    # Safari companion — copy as-is; never rewrite sealed Resources after codesign.
    safari_app = RELEASE_MAC / "YP-Raksha Safari.app"
    if not safari_app.is_dir():
        safari_app = RELEASE_DIR / "YP-Raksha Safari.app"
    if safari_app.is_dir():
        shutil.copytree(safari_app, stage_dir / "YP-Raksha Safari.app", dirs_exist_ok=True)
    ext_src = BG_DIR / "extension"
    if ext_src.is_dir():
        shutil.copytree(ext_src, stage_dir / "extension", dirs_exist_ok=True)
        if (stage_dir / "YP_Raksha.app").is_dir():
            res_ext = stage_dir / "YP_Raksha.app" / "Contents" / "Resources" / "extension"
            if res_ext.is_dir():
                shutil.rmtree(res_ext, ignore_errors=True)
            shutil.copytree(ext_src, res_ext, dirs_exist_ok=True)

    tmp_zip = out_zip.with_suffix(".tmp")
    if tmp_zip.is_file():
        tmp_zip.unlink()

    with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(stage_dir):
            for file in files:
                full = Path(root) / file
                rel = full.relative_to(stage_dir)
                zf.write(full, str(rel))

    shutil.rmtree(stage_dir, ignore_errors=True)
    if out_zip.is_file():
        out_zip.unlink()
    tmp_zip.replace(out_zip)
    print(f"  [OK] macOS ZIP: {out_zip} ({out_zip.stat().st_size:,} bytes)")
    return out_zip


def _ensure_unpacked_extension_folder() -> None:
    """release/extension/yp-raksha must contain a full Load-unpacked Chromium package."""
    unpacked = RELEASE_EXT / "yp-raksha"
    required = ("manifest.json", "page_hook.js", "content.js", "background.js", "endpoint.js")
    if unpacked.is_dir() and all((unpacked / n).is_file() for n in required):
        return
    # Prefer dedicated unpacked zip, then store zip.
    src_zip = _first_existing(
        RELEASE_EXT / "Unpacked_Extension_Chrome_Edge_Brave.zip",
        RELEASE_EXT / "yp-raksha.zip",
        RELEASE_DIR / "Unpacked_Extension_Chrome_Edge_Brave.zip",
        RELEASE_DIR / "yp-raksha.zip",
    )
    if not src_zip or not src_zip.is_file():
        raise RuntimeError("No yp-raksha.zip / Unpacked_Extension zip to restore unpacked folder")
    if unpacked.exists():
        shutil.rmtree(unpacked, ignore_errors=True)
    unpacked.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src_zip, "r") as zf:
        zf.extractall(unpacked)
    missing = [n for n in required if not (unpacked / n).is_file()]
    if missing:
        raise RuntimeError(f"Unpacked restore missing: {', '.join(missing)}")
    print(f"  [OK] Unpacked extension restored: {unpacked} ({len(list(unpacked.iterdir()))} files)")


def organize_release_directory() -> None:
    """Keep release/ clean: mac/ + windows/ + extension/ only (plus suite zip + shared config/version)."""
    _ensure_release_layout()
    moves = {
        RELEASE_MAC: [
            "YP_Raksha.app",
            "YP-Raksha Safari.app",
            "YP_Raksha_macOS.zip",
            "YP_Raksha_Setup.pkg",
            "YP_Raksha_Setup-signed.pkg",
            "BUILD_MAC_ON_MAC.txt",
            "EMPLOYEE_README_MAC.txt",
            "INSTALL_MACOS.txt",
            "UNINSTALL_MACOS.txt",
            "Install_YP_Raksha.command",
            "Uninstall_YP_Raksha.command",
            "Update_YP_Raksha_macOS.command",
            "Turn_On_YP_Raksha.command",
            "Turn_Off_YP_Raksha.command",
            "Trust_Certificate.command",
            "gateway_guard_code.enc",
            "gateway_proxy_parts.enc",
            "Safari_Extension_README.txt",
        ],
        RELEASE_WIN: [
            "YP_Raksha.exe",
            "YP_Raksha_Setup.exe",
            "YP_Raksha_Windows.zip",
            "INSTALL_WINDOWS.txt",
            "Turn_On_YP_Raksha.bat",
            "Turn_Off_YP_Raksha.bat",
            "Uninstall_YP_Raksha.bat",
            "run_hidden.vbs",
            "EMPLOYEE_README.txt",
        ],
        RELEASE_EXT: [
            "yp-raksha.crx",
            "yp-raksha.zip",
            "yp-raksha.xpi",
            "Unpacked_Extension_Chrome_Edge_Brave.zip",
            "update.xml",
            "Chromium_Extension_README.txt",
            "Whitelist_Extension_In_Browsers.bat",
            "Safari_Extension_README.txt",
        ],
    }
    for dest_dir, names in moves.items():
        for name in names:
            src = RELEASE_DIR / name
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
            except Exception as e:
                print(f"  [!] organize skip {name}: {e}")

    # Drop legacy stub release/yp-raksha (endpoint-only) — never let it replace
    # the full Load-unpacked folder at release/extension/yp-raksha.
    legacy_stub = RELEASE_DIR / "yp-raksha"
    if legacy_stub.is_dir():
        try:
            shutil.rmtree(legacy_stub, ignore_errors=True)
        except Exception:
            pass

    # Ensure release/extension/yp-raksha is a full unpacked Chromium package.
    try:
        _ensure_unpacked_extension_folder()
    except Exception as e:
        print(f"  [!] unpacked extension restore: {e}")

    # Legacy mirror folders
    for legacy in ("macos", "safari"):
        legacy_dir = RELEASE_DIR / legacy
        if legacy_dir.is_dir():
            try:
                shutil.rmtree(legacy_dir, ignore_errors=True)
            except Exception:
                pass

    # Shared copies
    conf = RELEASE_DIR / "gateway_guard_config.json"
    if not conf.is_file():
        conf = CONFIG_DIR / "gateway_guard_config.json"
    if conf.is_file():
        for d in (RELEASE_DIR, RELEASE_MAC, RELEASE_WIN):
            try:
                shutil.copy2(conf, d / "gateway_guard_config.json")
            except Exception:
                pass
    ver = RELEASE_DIR / "VERSION.txt"
    if not ver.is_file():
        ver = RELEASE_MAC / "VERSION.txt"
    if not ver.is_file():
        ver = RELEASE_WIN / "VERSION.txt"
    if ver.is_file():
        for d in (RELEASE_DIR, RELEASE_MAC, RELEASE_WIN, RELEASE_EXT):
            try:
                shutil.copy2(ver, d / "VERSION.txt")
            except Exception:
                pass

    index = RELEASE_DIR / "00_RELEASE_INDEX.txt"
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
    print("  [OK] release/ organized as mac/ + windows/ + extension/")


def verify_all_artifacts() -> None:
    print("\n" + "=" * 70)
    print(" FINAL VERIFICATION & INTEGRITY CHECK")
    print("=" * 70)

    is_darwin = sys.platform == "darwin"
    suite_zip = RELEASE_DIR / "YP_Raksha_Decoupled_Suite.zip"
    mac_zip = _first_existing(RELEASE_MAC / "YP_Raksha_macOS.zip", RELEASE_DIR / "YP_Raksha_macOS.zip")
    crx = _first_existing(RELEASE_EXT / "yp-raksha.crx", RELEASE_DIR / "yp-raksha.crx")
    ext_zip = _first_existing(RELEASE_EXT / "yp-raksha.zip", RELEASE_DIR / "yp-raksha.zip")
    mac_app = _first_existing(RELEASE_MAC / "YP_Raksha.app", RELEASE_DIR / "YP_Raksha.app")

    if is_darwin:
        # On Mac: require Mac package + extensions; Windows EXE is built on Windows only
        ok_mac = bool(mac_zip) or bool(mac_app)
        ok_ext = bool(crx) or bool(ext_zip)
        print(f"  • macOS package:   {'[OK]' if ok_mac else '[FAIL]'}")
        print(f"  • extension CRX/ZIP: {'[OK]' if ok_ext else '[FAIL]'}")
        if suite_zip.is_file():
            with zipfile.ZipFile(suite_zip) as zf:
                bad = zf.testzip()
                if bad:
                    raise SystemExit(f"[FAIL] Suite zip is corrupted at entry: {bad}")
                names = zf.namelist()
            has_ext = any(n.startswith("extension/") for n in names)
            has_mac = any(n.startswith("mac/") for n in names)
            print(f"  • suite extension/: {'[OK]' if has_ext else '[FAIL]'}")
            print(f"  • suite mac/:       {'[OK]' if has_mac else '[FAIL]'}")
            assert has_ext and has_mac, "Decoupled suite must include extension/ and mac/ on Darwin"
        assert ok_mac, "release/mac/YP_Raksha_macOS.zip or YP_Raksha.app must be present"
        assert ok_ext, "release/extension/yp-raksha.crx or yp-raksha.zip must be present"
        print("\n" + "=" * 70)
        print(" macOS + EXTENSION PACKAGES VERIFIED (Windows EXE build on Windows host)")
        print("=" * 70)
        return

    if not suite_zip.is_file():
        raise SystemExit(f"[FAIL] Missing {suite_zip}")

    with zipfile.ZipFile(suite_zip) as zf:
        bad = zf.testzip()
        if bad:
            raise SystemExit(f"[FAIL] Suite zip is corrupted at entry: {bad}")
        names = zf.namelist()

    # Verify 3-folder structure
    has_win_setup = any("windows/YP_Raksha_Setup.exe" in n for n in names)
    has_win_exe = any("windows/YP_Raksha.exe" in n for n in names)
    has_ext = any(n.startswith("extension/") for n in names)
    has_crx = any(n.endswith(".crx") for n in names)
    has_mac = any(n.startswith("mac/") for n in names)
    has_readme = "README_INSTRUCTIONS.txt" in names

    print(f"Suite Archive: {suite_zip.name} ({suite_zip.stat().st_size / (1024*1024):.2f} MB)")
    print(f"  • windows/ folder present:    {'[OK]' if (has_win_setup and has_win_exe) else '[FAIL]'}")
    print(f"  • extension/ folder present:  {'[OK]' if (has_ext and has_crx) else '[FAIL]'}")
    print(f"  • mac/ folder present:        {'[OK]' if has_mac else '[FAIL]'}")
    print(f"  • README_INSTRUCTIONS.txt:    {'[OK]' if has_readme else '[FAIL]'}")

    assert has_win_setup and has_win_exe, "windows/YP_Raksha_Setup.exe and YP_Raksha.exe must be present"
    assert has_ext and has_crx, "extension/ folder and CRX package must be present"
    assert has_mac, "mac/ folder must be present"

    print("\n" + "=" * 70)
    print(" ALL BUILDS & PACKAGES GENERATED AND VERIFIED 100% SUCCESSFULLY!")
    print("=" * 70)


def main() -> int:
    t0 = time.time()
    is_darwin = sys.platform == "darwin"
    print("=" * 70)
    print(" STARTING MASTER UNIFIED BUILD PIPELINE: YP-RAKSHA GUARD")
    print(f" Platform: {sys.platform}")
    print("=" * 70)

    # Step 1: Sync config from root .env
    step_banner(1, "Sync Configuration from root .env")
    run_py(SCRIPTS_DIR / "sync_config_from_env.py")

    # Step 2: Package all browser extensions
    step_banner(2, "Package Browser Extensions (.crx, .zip, .xpi)")
    run_py(SCRIPTS_DIR / "pack_all_extensions.py")

    # Step 3: Bake company (common) + daily uninstall key hashes into agent (offline uninstall)
    step_banner(3, "Bake Common + Daily Uninstall Key Hashes into Guard EXE")
    run_py(INSTALLER_DIR / "bake_uninstall_keys.py")

    # Step 4: Encrypt proxy runtime and agent code
    step_banner(4, "Encrypt Proxy Runtime & Guard Code Bundle")
    run_py(INSTALLER_DIR / "encrypt_proxy_bundle.py")

    if is_darwin:
        # Full Mac rebuild: .app + Safari + pkg + zip (env already synced)
        step_banner(5, "Build macOS Guard (.app + Safari + ZIP) via build_macos.sh")
        build_sh = BG_DIR / "build_macos.sh"
        installer_sh = INSTALLER_DIR / "build_macos.sh"
        script = build_sh if build_sh.is_file() else installer_sh
        if not script.is_file():
            raise SystemExit(f"[ERROR] Missing macOS build script: {script}")
        # Skip re-sync inside build_macos.sh wrapper when using installer script only;
        # top-level build_macos.sh re-syncs (harmless). Prefer installer path after sync.
        res = subprocess.run(
            ["bash", str(installer_sh if installer_sh.is_file() else script)],
            cwd=str(BG_DIR),
            env={**os.environ, "PYTHON": GUARD_PYTHON},
        )
        if res.returncode != 0:
            print("[WARNING] Full build_macos.sh failed — falling back to PyInstaller + zip refresh")
            run_py(INSTALLER_DIR / "build_agent.py")
            package_macos_zip()
        else:
            # Ensure endpoint/config from latest sync are inside packaged apps
            _refresh_env_into_macos_bundles()
            if not (RELEASE_MAC / "YP_Raksha_macOS.zip").is_file() and not (RELEASE_DIR / "YP_Raksha_macOS.zip").is_file():
                package_macos_zip()

        # _refresh_env_into_macos_bundles() edits files inside the loose .app after it was
        # signed, which invalidates the seal. Re-sign so release/mac/YP_Raksha.app verifies.
        loose_app = RELEASE_MAC / "YP_Raksha.app"
        sign_helper = INSTALLER_DIR / "codesign_identity.sh"
        if loose_app.is_dir() and sign_helper.is_file():
            subprocess.run(
                ["bash", "-c", f'source "{sign_helper}" && raksha_sign_app "{loose_app}"'],
                cwd=str(BG_DIR),
            )

        step_banner(6, "Assemble Master Decoupled Suite (mac + extension; Windows optional)")
        run_py(SCRIPTS_DIR / "build_master_suite.py", args=["--skip-prep", "--allow-partial"])
        organize_release_directory()
    else:
        # Step 5: Build standalone agent executable (PyInstaller)
        step_banner(5, "Build Standalone Executable (PyInstaller -> YP_Raksha.exe)")
        run_py(INSTALLER_DIR / "build_agent.py")

        # Step 6: Build Inno Setup installer
        step_banner(6, "Build Windows Setup Installer (Inno Setup -> YP_Raksha_Setup.exe)")
        iscc = find_iscc()
        if iscc:
            build_inno_setup(iscc)
        else:
            print("[WARNING] Inno Setup 6 (ISCC.exe) not found; skipping Setup EXE compilation.")

        # Step 7: Build Windows employee ZIP
        step_banner(7, "Package Windows Employee Distribution (YP_Raksha_Windows.zip)")
        package_windows_zip()

        # Step 8: Package macOS ZIP (refresh config/extension into existing Mac artifacts)
        step_banner(8, "Package macOS Distribution (YP_Raksha_macOS.zip)")
        package_macos_zip()

        # Step 9: Assemble Master Decoupled Suite (windows/, extension/, mac/)
        step_banner(9, "Assemble Master Decoupled Suite (YP_Raksha_Decoupled_Suite.zip)")
        run_py(SCRIPTS_DIR / "build_master_suite.py", args=["--skip-prep"])
        organize_release_directory()

    # Final verification
    verify_all_artifacts()

    elapsed = time.time() - t0
    print(f"\nPipeline finished in {elapsed:.1f} seconds.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
