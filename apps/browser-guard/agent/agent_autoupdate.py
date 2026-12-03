"""
Gateway Guard — Silent Auto-Updater
===================================
Guard startup + every heartbeat cycle-ல server version check பண்ணும்.
New version இருந்தா → background-ல download → silent install → Guard restart.
Employee laptop-ல manual action தேவையில்லை.

Windows + macOS both supported with the same Guard-Key auth path.
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import urllib.error
from typing import Optional

from agent_config import AGENT_VERSION, GATEWAY_BACKEND_URL, GATEWAY_GUARD_SECRET
from agent_http import _DIRECT_OPENER

# ── Constants ──────────────────────────────────────────────────────────────────
_WIN_DL_URL = "{backend}/api/browser-ai/setup/download-windows.zip"
_MAC_DL_URL = "{backend}/api/browser-ai/setup/download-mac.zip"
_CHECK_INTERVAL = 3600  # 1 hour
_DOWNLOAD_TIMEOUT = 120
_IS_WIN = platform.system().lower() == "windows"
_IS_MAC = platform.system().lower() == "darwin"

_NUDGE_MIN_INTERVAL = 300
_update_lock = threading.Lock()
_last_check: float = 0.0
_last_nudge: float = 0.0


def _auth_headers() -> dict[str, str]:
    headers = {"User-Agent": f"Gateway-Guard/{AGENT_VERSION}"}
    secret = (GATEWAY_GUARD_SECRET or "").strip()
    if secret:
        headers["X-Gateway-Guard-Key"] = secret
    return headers


def _download_url() -> str:
    if _IS_WIN:
        return _WIN_DL_URL.format(backend=GATEWAY_BACKEND_URL)
    return _MAC_DL_URL.format(backend=GATEWAY_BACKEND_URL)


def _get_server_version() -> Optional[str]:
    """Server-ல இருக்க latest version-ஐ HTTP header-ல இருந்து படிக்கும்."""
    url = _download_url()
    try:
        req = urllib.request.Request(url, method="HEAD")
        for k, v in _auth_headers().items():
            req.add_header(k, v)
        with _DIRECT_OPENER.open(req, timeout=10) as resp:
            version = resp.headers.get("X-Gateway-Guard-Version", "").strip()
            if version:
                return version
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] HEAD check failed ({e}), trying GET fallback...")

    try:
        req = urllib.request.Request(url, method="GET")
        for k, v in _auth_headers().items():
            req.add_header(k, v)
        req.add_header("Range", "bytes=0-0")
        with _DIRECT_OPENER.open(req, timeout=10) as resp:
            version = resp.headers.get("X-Gateway-Guard-Version", "").strip()
            return version if version else None
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] GET fallback failed: {e}")
        return None


def _versions_differ(current: str, server: str) -> bool:
    def parse(v: str):
        try:
            return tuple(int(x) for x in v.strip().lstrip("v").split("."))
        except Exception:
            return (0,)

    return parse(server) > parse(current)


def _download_file(url: str, dest: str) -> None:
    req = urllib.request.Request(url, method="GET")
    for k, v in _auth_headers().items():
        req.add_header(k, v)
    with _DIRECT_OPENER.open(req, timeout=_DOWNLOAD_TIMEOUT) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(1024 * 256)
            if not chunk:
                break
            out.write(chunk)


def _download_and_install_windows(server_version: str) -> bool:
    """Download latest Windows ZIP, extract Setup EXE, silent install, restart Guard."""
    import zipfile

    dl_url = _WIN_DL_URL.format(backend=GATEWAY_BACKEND_URL)
    tmp_zip = os.path.join(tempfile.gettempdir(), "gateway_guard_autoupdate.zip")
    tmp_exe = os.path.join(tempfile.gettempdir(), "gateway_guard_autoupdate_setup.exe")

    print(f"[Gateway Guard AutoUpdate] Downloading {dl_url}")
    try:
        _download_file(dl_url, tmp_zip)
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] Download failed: {e}")
        return False

    try:
        with zipfile.ZipFile(tmp_zip, "r") as z:
            names = z.namelist()
            setup = next((n for n in names if n.lower().endswith("setup.exe")), None)
            if not setup:
                setup = next((n for n in names if n.lower().endswith(".exe")), None)
            if not setup:
                print("[Gateway Guard AutoUpdate] No EXE found in ZIP")
                return False
            with z.open(setup) as src, open(tmp_exe, "wb") as dst:
                dst.write(src.read())
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] Extract failed: {e}")
        return False
    finally:
        try:
            os.remove(tmp_zip)
        except Exception:
            pass

    print(f"[Gateway Guard AutoUpdate] Installing v{server_version} silently...")
    try:
        local = os.environ.get("LOCALAPPDATA", "")
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        # Prefer the running EXE path (current install), then known YP Raksha locations.
        # Old Gateway_Guard paths are last-resort only — wrong path left laptops "uninstalled"
        # after silent update because the safety relaunch never found the binary.
        running = ""
        try:
            import sys as _sys

            if getattr(_sys, "frozen", False) and _sys.executable.lower().endswith(".exe"):
                running = _sys.executable
        except Exception:
            running = ""
        candidates = [
            running,
            os.path.join(local, "Programs", "YP Raksha", "YP_Raksha.exe") if local else "",
            os.path.join(pf, "YP Raksha", "YP_Raksha.exe"),
            os.path.join(local, "Programs", "Gateway", "Guard", "YP_Raksha.exe") if local else "",
            os.path.join(local, "Programs", "Gateway", "Guard", "Gateway_Guard.exe") if local else "",
            os.path.join(pf, "Gateway", "Guard", "Gateway_Guard.exe"),
        ]
        guard_exe = next((p for p in candidates if p and os.path.isfile(p)), candidates[1] or candidates[0] or "")
        # Mark update so orphan failsafe does not treat this exit as tamper/uninstall.
        try:
            from guard_platform import data_dir

            flag = os.path.join(data_dir(), "update_in_progress.flag")
            with open(flag, "w", encoding="utf-8") as uf:
                uf.write(f"windows_autoupdate {server_version}\n")
        except Exception:
            pass
        # The installer relaunches Guard too; both must not inherit this onefile's _MEI dir.
        fresh_env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
        if guard_exe:
            # Safety-net relaunch if the installer's own restart fails. ~20s wait (was ~45s)
            # so Agent status reconnects faster after update.
            subprocess.Popen(
                f'cmd.exe /d /q /c ping -n 21 127.0.0.1 >nul & start /B "" "{guard_exe}"',
                env=fresh_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
                close_fds=True,
            )

        # CREATE_NO_WINDOW only — never DETACHED_PROCESS (employee laptop console flash).
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen(
            [tmp_exe, "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"],
            env=fresh_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creation_flags,
            close_fds=True,
        )
        print("[Gateway Guard AutoUpdate] Install launched. Guard will restart.")
        time.sleep(3)
        os._exit(0)
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] Install launch failed: {e}")
        return False


_SKIP_FILE = "autoupdate_skip.json"
_SKIP_SECONDS = 6 * 3600


def _skip_path() -> str:
    try:
        from guard_platform import data_dir
        return os.path.join(data_dir(), _SKIP_FILE)
    except Exception:
        return ""


def _update_skipped(server_version: str) -> bool:
    import json
    try:
        with open(_skip_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        return d.get("version") == server_version and time.time() < float(d.get("until") or 0)
    except Exception:
        return False


def _skip_update(server_version: str, reason: str) -> None:
    """Never retry a broken / mismatched server package in a loop (it killed Guard)."""
    import json
    print(f"[Gateway Guard AutoUpdate] NOT installing v{server_version}: {reason} — skipping it for "
          f"{_SKIP_SECONDS // 3600}h (fix the package on the server).")
    try:
        with open(_skip_path(), "w", encoding="utf-8") as f:
            json.dump({"version": server_version, "until": time.time() + _SKIP_SECONDS, "reason": reason}, f)
    except Exception:
        pass


def _mac_verify_app(app_path: str, server_version: str) -> str:
    """'' when the downloaded .app is intact and is the advertised version, else the reason."""
    import plistlib
    try:
        with open(os.path.join(app_path, "Contents", "Info.plist"), "rb") as f:
            ver = str(plistlib.load(f).get("CFBundleShortVersionString") or "").strip()
    except Exception as e:
        return f"Info.plist unreadable ({e})"
    if server_version and server_version != "latest" and ver != server_version.strip():
        return f"server advertises v{server_version} but its package contains v{ver or '?'}"

    def _verify() -> tuple[int, str]:
        r = subprocess.run(["codesign", "--verify", "--deep", "--strict", app_path],
                           capture_output=True, text=True, check=False)
        return r.returncode, (r.stderr or "").strip()

    rc, err = _verify()
    if rc != 0 and "sealed resource is missing or invalid" in err:
        # The server swaps in this company's gateway_guard_config.json inside the .app
        # when it serves the zip — that alone breaks the seal. Re-seal locally (ad-hoc)
        # and accept only if the bundle then verifies cleanly.
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", app_path],
                       capture_output=True, text=True, check=False)
        rc, err = _verify()
    if rc != 0:
        return "app bundle broken (" + (err.splitlines() or ["?"])[0][:160] + ")"
    return ""


def _mac_running_bundle() -> str:
    """The .app this Guard runs from (…/X.app/Contents/MacOS/X), or ""."""
    exe = os.path.realpath(sys.executable or "")
    marker = ".app/Contents/MacOS/"
    if marker in exe:
        return exe.split(marker, 1)[0] + ".app"
    return ""


def _mac_install_dest(new_app_name: str = "") -> str:
    """Replace the app Guard actually runs from; fall back to ~/Applications/<same name>.

    The old code targeted the legacy Gateway_Guard.app name, so a YP_Raksha install
    never replaced itself (a root-owned /Applications copy cannot be replaced without
    admin rights — then the per-user copy is used and the LaunchAgent follows it).
    """
    running = _mac_running_bundle()
    name = os.path.basename(running) if running else (new_app_name or "YP_Raksha.app")
    # Ownership, not os.access: Guard's own immutable lock (chflags uchg) makes the
    # bundle report "not writable" though we can unlock it (_mac_clear_dest does).
    try:
        own_it = bool(running) and os.stat(running).st_uid == os.getuid()
    except OSError:
        own_it = False
    if running and own_it and os.access(os.path.dirname(running), os.W_OK):
        return running
    home_dir = os.path.expanduser("~/Applications")
    try:
        os.makedirs(home_dir, exist_ok=True)
    except Exception:
        pass
    return os.path.join(home_dir, name)


def _mac_clear_dest(dest: str) -> None:
    """Remove the old bundle even though Guard locked it (chflags uchg) against deletion."""
    import shutil
    if not os.path.lexists(dest):
        return
    subprocess.run(["chflags", "-R", "nouchg", dest], check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        shutil.rmtree(dest)
        return
    except Exception:
        pass
    aside = f"{dest}.old-{int(time.time())}"
    os.rename(dest, aside)
    shutil.rmtree(aside, ignore_errors=True)


def _mac_point_launch_agent(app_dest: str) -> None:
    """Keep the LaunchAgent on the copy we just installed (else a reboot starts the old one)."""
    import plistlib
    plist = os.path.expanduser("~/Library/LaunchAgents/com.yespanchi.raksha.plist")
    exe = os.path.join(app_dest, "Contents", "MacOS", os.path.splitext(os.path.basename(app_dest))[0])
    try:
        if not (os.path.isfile(plist) and os.path.isfile(exe)):
            return
        with open(plist, "rb") as f:
            data = plistlib.load(f)
        args = list(data.get("ProgramArguments") or [])
        if args and args[0] == exe:
            return
        data["ProgramArguments"] = [exe] + args[1:]
        with open(plist, "wb") as f:
            plistlib.dump(data, f)
        print(f"[Gateway Guard AutoUpdate] LaunchAgent now starts {exe}")
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] LaunchAgent update skipped: {e}")


def _mac_stop_guard() -> None:
    try:
        subprocess.run(
            ["pkill", "-f", "Gateway_Guard"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(2)
    except Exception:
        pass


def _download_and_install_mac(server_version: str) -> bool:
    """Download latest macOS ZIP, extract .app, replace current install, restart."""
    import zipfile
    import shutil

    dl_url = _MAC_DL_URL.format(backend=GATEWAY_BACKEND_URL)
    tmp_zip = os.path.join(tempfile.gettempdir(), "gateway_guard_autoupdate_mac.zip")

    print(f"[Gateway Guard AutoUpdate] Downloading macOS package {dl_url}")
    try:
        _download_file(dl_url, tmp_zip)
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] Download failed: {e}")
        return False

    tmp_dir = os.path.join(tempfile.gettempdir(), "gateway_guard_autoupdate_mac")
    try:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        os.makedirs(tmp_dir, exist_ok=True)
        # Python zipfile writes symlinks as plain files → every .app framework
        # (Python.framework/Versions/Current, …) came out broken: "code object is not
        # signed at all" and macOS refused to launch the update. ditto keeps them.
        with zipfile.ZipFile(tmp_zip, "r") as z:
            for info in z.infolist():
                n = info.filename.replace("\\", "/")
                if n.startswith("/") or ".." in n.split("/"):
                    raise ValueError(f"unsafe path in package: {info.filename}")
        d = subprocess.run(["ditto", "-x", "-k", tmp_zip, tmp_dir], capture_output=True, text=True, check=False)
        if d.returncode != 0:
            raise RuntimeError(f"ditto unzip failed: {(d.stderr or '').strip()[:200]}")
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] Extract failed: {e}")
        return False
    finally:
        try:
            os.remove(tmp_zip)
        except Exception:
            pass

    app_path = None
    for root, dirs, _ in os.walk(tmp_dir):
        for d in dirs:
            if d == "Gateway_Guard.app" or d.endswith(".app"):
                app_path = os.path.join(root, d)
                break
        if app_path:
            break

    if not app_path:
        install_cmd = None
        for root, _, files in os.walk(tmp_dir):
            for f in files:
                if f == "Install_Gateway_Guard.command":
                    install_cmd = os.path.join(root, f)
                    break
            if install_cmd:
                break
        if install_cmd:
            _mac_stop_guard()
            os.chmod(install_cmd, 0o755)
            subprocess.Popen(["bash", install_cmd])
            print("[Gateway Guard AutoUpdate] Install script launched. Guard will restart.")
            time.sleep(5)
            os._exit(0)
        print("[Gateway Guard AutoUpdate] No .app or install script found")
        return False

    bad = _mac_verify_app(app_path, server_version)
    if bad:
        _skip_update(server_version, bad)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return False

    print(f"[Gateway Guard AutoUpdate] Installing .app from {app_path}")
    try:
        dest = _mac_install_dest(os.path.basename(app_path))
        # Failsafe watcher: a marker < 3 min old means "update", not "Tampered".
        try:
            from guard_platform import data_dir
            with open(os.path.join(data_dir(), "update_in_progress.flag"), "w", encoding="utf-8") as f:
                f.write(str(int(time.time())))
        except Exception:
            pass
        _mac_clear_dest(dest)
        parent = os.path.dirname(dest)
        os.makedirs(parent, exist_ok=True)
        # ditto (not copytree) keeps the bundle's symlinks + signature seal intact.
        subprocess.run(["ditto", app_path, dest], check=True, capture_output=True)
        _mac_point_launch_agent(dest)

        # VERSION.txt goes per-user (writing into Resources broke the code seal → Gatekeeper
        # "damaged"); agent_config / guard_bootstrap read this copy first on macOS.
        from guard_platform import data_dir as _gdd
        res = _gdd()
        os.makedirs(res, exist_ok=True)
        ver_src = os.path.join(tmp_dir, "VERSION.txt")
        ver_dst = os.path.join(res, "VERSION.txt")
        if os.path.isfile(ver_src):
            shutil.copy2(ver_src, ver_dst)
        elif server_version and server_version != "latest":
            with open(ver_dst, "w", encoding="utf-8", newline="\n") as f:
                f.write(server_version.strip() + "\n")

        # Clear Gatekeeper quarantine so open works without user click.
        try:
            subprocess.run(
                ["xattr", "-dr", "com.apple.quarantine", dest],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

        shutil.rmtree(tmp_dir, ignore_errors=True)
        subprocess.Popen(["open", dest])
        print(f"[Gateway Guard AutoUpdate] v{server_version} installed → restarting.")
        time.sleep(3)
        os._exit(0)
    except Exception as e:
        print(f"[Gateway Guard AutoUpdate] Install failed: {e}")
        return False


def nudge_update_check(server_version: str) -> None:
    """Heartbeat says the server serves a newer Guard: run the update check now, not in up to 1h."""
    global _last_check, _last_nudge
    _dis = (os.environ.get("GATEWAY_DISABLE_AUTOUPDATE") or os.environ.get("YP_RAKSHA_DISABLE_AUTOUPDATE") or "").strip().lower()
    if _dis in ("1", "true", "yes", "on"):
        return
    if not server_version or not _versions_differ(AGENT_VERSION, server_version):
        return
    now = time.time()
    if now - _last_nudge < _NUDGE_MIN_INTERVAL:
        return
    _last_nudge = now
    _last_check = 0.0
    print(f"[Gateway Guard AutoUpdate] Server published v{server_version} — checking now")


def check_and_update_if_needed() -> None:
    """
    Startup + heartbeat loop-ல call பண்ணு.
    Server newer version இருந்தா → background thread-ல update பண்ணும்.
    """
    global _last_check

    now = time.time()
    if now - _last_check < _CHECK_INTERVAL:
        return
    _last_check = now

    # Local/dev builds: set GATEWAY_DISABLE_AUTOUPDATE=1 so a stale server package
    # cannot silently replace a newer local EXE and kill Search/Prompt logs mid-session.
    _dis = (os.environ.get("GATEWAY_DISABLE_AUTOUPDATE") or os.environ.get("YP_RAKSHA_DISABLE_AUTOUPDATE") or "").strip().lower()
    if _dis in ("1", "true", "yes", "on"):
        return

    if not GATEWAY_BACKEND_URL:
        return
    if not _IS_WIN and not _IS_MAC:
        return

    def _run():
        if not _update_lock.acquire(blocking=False):
            return
        try:
            server_ver = _get_server_version()
            if not server_ver:
                return
            if _update_skipped(server_ver):
                return  # this server package failed verification recently — no install loop
            if not _versions_differ(AGENT_VERSION, server_ver):
                print(f"[Gateway Guard AutoUpdate] Up to date (v{AGENT_VERSION})")
                return

            print(f"[Gateway Guard AutoUpdate] New version available: v{AGENT_VERSION} → v{server_ver}")
            if _IS_WIN:
                _download_and_install_windows(server_ver)
            elif _IS_MAC:
                _download_and_install_mac(server_ver)
            else:
                print("[Gateway Guard AutoUpdate] Unsupported OS for auto-update")
        except Exception as e:
            print(f"[Gateway Guard AutoUpdate] Unexpected error: {e}")
        finally:
            _update_lock.release()

    threading.Thread(target=_run, name="gateway-autoupdate", daemon=True).start()
