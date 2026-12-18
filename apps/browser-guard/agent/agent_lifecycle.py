"""First-run UX, uninstall flows, and native message wrappers."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

from agent_config import AGENT_VERSION, GATEWAY_BACKEND_URL
from agent_health import first_run_path
from agent_http import _http_json
from agent_identity import get_or_create_agent_id
from agent_pac_orchestration import clear_guard_runtime
from guard_platform import (
    IS_MAC,
    IS_WIN,
    data_dir,
    log_hint_path,
    prompt_uninstall_key as platform_prompt_uninstall_key,
    show_message as platform_show_message,
)


def show_message(title: str, text: str, flags: int = 0x40) -> None:
    """Native dialog (Windows MessageBox / macOS AppleScript). flags 0x10 = error."""
    platform_show_message(title, text, error=(flags & 0x10) != 0)


def show_message_async(title: str, text: str, flags: int = 0x40) -> None:
    """Show a dialog without blocking proxy / health startup."""
    threading.Thread(
        target=show_message,
        args=(title, text, flags),
        name="gateway-guard-msg",
        daemon=True,
    ).start()


def maybe_first_run_prompt() -> None:
    """Show first-run tips without blocking mitmproxy start.

    A modal MessageBox on the main thread previously left health stuck on
    "starting" and PAC unset until the user clicked OK — zero predicts.
    """
    path = first_run_path()
    if os.path.isfile(path):
        return
    # Mark seen immediately so a stuck dialog cannot block every restart.
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(AGENT_VERSION + "\n")
    except Exception:
        pass
    # Employee laptops: no popup / no extension helper page. Guard pairs silently via policy.
    print(
        f"[Gateway Guard] First run OK — v{AGENT_VERSION} silent extension force-install "
        f"(no employee UI). Backend={GATEWAY_BACKEND_URL} logs={log_hint_path()}",
        flush=True,
    )


def prompt_uninstall_key() -> str | None:
    return platform_prompt_uninstall_key()


def _win_hidden_popen(
    args: list[str] | str,
    *,
    env: dict | None = None,
    cwd: str | None = None,
) -> subprocess.Popen | None:
    """Launch a Windows process with ZERO visible console (employee laptop safe).

    Do NOT combine CREATE_NO_WINDOW with DETACHED_PROCESS — that combo flashes cmd.
    """
    if not IS_WIN:
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)) | int(
        getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    )
    kw: dict = {
        "startupinfo": si,
        "creationflags": flags,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if env is not None:
        kw["env"] = env
    if cwd is not None:
        kw["cwd"] = cwd
    return subprocess.Popen(args, **kw)


def _win_hidden_run(args: list[str], timeout: float = 8) -> None:
    """Run a short console tool (reg/netsh/…) without a flashing terminal."""
    if not IS_WIN:
        return
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    subprocess.run(
        args,
        capture_output=True,
        timeout=timeout,
        check=False,
        creationflags=flags,
        startupinfo=si,
        stdin=subprocess.DEVNULL,
    )


def _guard_exe_image_names() -> set[str]:
    """All Task Manager image names that may be this Guard build."""
    names = {
        "YP_Raksha.exe",
        "Gateway_Guard.exe",
        "YP Raksha.exe",
        "Gateway Guard.exe",
    }
    try:
        if getattr(sys, "frozen", False):
            base = os.path.basename(sys.executable or "")
            if base:
                names.add(base)
    except Exception:
        pass
    return {n for n in names if n}


def force_kill_guard_processes(*, exclude_pid: int | None = None) -> None:
    """Force-stop Guard EXE(s) / .app so Task Manager / Activity Monitor clears after uninstall.

    IMPORTANT: Call only AFTER proxy/PAC wipe — never kill first (that breaks sites).
    When exclude_pid is set (usually this process), other Guard instances are killed
    so the MessageBox can still show; then exit_after_authorized_uninstall finishes.
    """
    my_pid = int(os.getpid())
    skip_pids = {my_pid}
    if exclude_pid is not None:
        skip_pids.add(int(exclude_pid))

    if IS_MAC:
        try:
            import signal

            patterns = (
                "YP_Raksha.app/Contents/MacOS/YP_Raksha",
                "Gateway_Guard.app/Contents/MacOS/Gateway_Guard",
                "/MacOS/YP_Raksha",
                "/MacOS/Gateway_Guard",
            )
            for pat in patterns:
                try:
                    out = subprocess.run(
                        ["pgrep", "-f", pat],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    for line in (out.stdout or "").splitlines():
                        line = line.strip()
                        if not line.isdigit():
                            continue
                        pid = int(line)
                        if pid in skip_pids:
                            continue
                        try:
                            os.kill(pid, signal.SIGTERM)
                        except Exception:
                            pass
                except Exception:
                    pass
            time.sleep(0.4)
            for pat in patterns:
                try:
                    out = subprocess.run(
                        ["pgrep", "-f", pat],
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    for line in (out.stdout or "").splitlines():
                        line = line.strip()
                        if not line.isdigit():
                            continue
                        pid = int(line)
                        if pid in skip_pids:
                            continue
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except Exception:
                            pass
                except Exception:
                    pass
        except Exception as exc:
            print(f"[Gateway Guard WARNING] macOS force_kill_guard_processes: {exc}")
        return

    if not IS_WIN:
        return

    # Prefer PID-targeted stop so we never accidentally kill browsers / other apps.
    try:
        skip_list = ",".join(str(p) for p in sorted(skip_pids))
        ps = (
            "$ErrorActionPreference='SilentlyContinue'; "
            f"$skip = @({skip_list}); "
            "Get-CimInstance Win32_Process | Where-Object { "
            "  $_.Name -match '(?i)^(YP_Raksha|Gateway_Guard|YP Raksha|Gateway Guard)\\.exe$' "
            "  -or ($_.ExecutablePath -and ( "
            "    $_.ExecutablePath -match '(?i)\\\\(YP[_ ]Raksha|Gateway\\\\Guard)\\\\' "
            "  )) "
            "} | ForEach-Object { "
            "  if ($skip -notcontains $_.ProcessId) { "
            "    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue "
            "  } "
            "}"
        )
        _win_hidden_run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps],
            timeout=20,
        )
    except Exception:
        pass

    # Image-name taskkill only when we are also exiting (no exclude) — bat does the same.
    if exclude_pid is None:
        for name in sorted(_guard_exe_image_names()):
            try:
                _win_hidden_run(["taskkill", "/F", "/T", "/IM", name], timeout=15)
            except Exception:
                pass
        try:
            _win_hidden_run(["taskkill", "/F", "/T", "/PID", str(my_pid)], timeout=8)
        except Exception:
            pass


def exit_after_authorized_uninstall() -> None:
    """Hard-exit this process after authorized uninstall (Task Manager must clear).

    Proxy/PAC already wiped in _finalize — killing now cannot leave sites on dead proxy.
    """
    try:
        # Final belt-and-suspenders wipe right before kill.
        from agent_proxy_failsafe import strip_dead_proxy_policies_best_effort

        strip_dead_proxy_policies_best_effort(fast=True)
    except Exception:
        pass
    try:
        force_kill_guard_processes(exclude_pid=None)
    except Exception:
        pass
    try:
        os._exit(0)
    except Exception:
        sys.exit(0)


def _is_guard_install_path(path: str) -> bool:
    """True when path looks like a Guard install (avoid deleting unrelated dirs)."""
    n = (path or "").replace("\\", "/").lower()
    if not n:
        return False
    if "gateway" in n and "guard" in n:
        return True
    if "yp" in n and "raksha" in n:
        return True
    if n.endswith("/gateway_guard.app") or n.endswith("gateway_guard.app"):
        return True
    if n.endswith("/yp_raksha.app") or n.endswith("yp_raksha.app"):
        return True
    if n.endswith("gateway_guard.exe") or n.endswith("yp_raksha.exe"):
        return True
    return False


def schedule_install_removal() -> None:
    """After PAC/autostart clear: delete Guard EXE / .app, registry entries, and shortcuts.

    Windows: detached cmd waits, terminates Guard, deletes registry uninstall & run keys,
    shortcuts, EXE, and install/data directories completely.
    macOS: detached shell removes LaunchAgent, .app locations, and data dir.
    """
    try:
        if IS_WIN:
            exe = os.path.abspath(sys.executable) if getattr(sys, "frozen", False) else ""
            targets: list[str] = []
            if exe and os.path.isfile(exe) and _is_guard_install_path(exe):
                targets.append(exe)
            local = os.environ.get("LOCALAPPDATA", "")
            pf = os.environ.get("ProgramFiles", r"C:\Program Files")
            appdata = os.environ.get("APPDATA", "")
            userprofile = os.environ.get("USERPROFILE", "")
            allusersprofile = os.environ.get("ALLUSERSPROFILE", "")

            for cand in (
                os.path.join(local, "Programs", "YP Raksha", "YP_Raksha.exe") if local else "",
                os.path.join(local, "Programs", "Gateway", "Guard", "YP_Raksha.exe") if local else "",
                os.path.join(local, "Programs", "Gateway", "Guard", "Gateway_Guard.exe") if local else "",
                os.path.join(pf, "YP Raksha", "YP_Raksha.exe"),
                os.path.join(pf, "Gateway", "Guard", "Gateway_Guard.exe"),
            ):
                if cand and os.path.isfile(cand) and cand not in targets:
                    targets.append(cand)

            # Write a real .bat (never one giant cmd.exe /c "…") so nested quotes cannot
            # break uninstall — that left YP Raksha stuck in Apps & Features.
            parts: list[str] = [
                "@echo off",
                "setlocal EnableExtensions",
                # CRITICAL: clear proxy BEFORE kill — kill-first leaves WinINET on dead
                # 127.0.0.1:PORT → ProxyError / ECONNREFUSED in Cursor and other apps.
                'reg add "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v AutoConfigURL /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyServer /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyOverride /f >nul 2>&1',
                'reg delete "HKCU\\Environment" /v HTTP_PROXY /f >nul 2>&1',
                'reg delete "HKCU\\Environment" /v HTTPS_PROXY /f >nul 2>&1',
                'reg delete "HKCU\\Environment" /v ALL_PROXY /f >nul 2>&1',
                "netsh winhttp reset proxy >nul 2>&1",
                "taskkill /F /T /IM YP_Raksha.exe >nul 2>&1",
                "taskkill /F /T /IM Gateway_Guard.exe >nul 2>&1",
                "taskkill /F /T /IM \"YP Raksha.exe\" >nul 2>&1",
                "taskkill /F /T /IM \"Gateway Guard.exe\" >nul 2>&1",
                # Belt-and-suspenders: clear again after kill (in case Guard re-asserted PAC).
                'reg add "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v AutoConfigURL /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyServer /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyOverride /f >nul 2>&1',
                'reg delete "HKCU\\Environment" /v HTTP_PROXY /f >nul 2>&1',
                'reg delete "HKCU\\Environment" /v HTTPS_PROXY /f >nul 2>&1',
                'reg delete "HKCU\\Environment" /v ALL_PROXY /f >nul 2>&1',
                "netsh winhttp reset proxy >nul 2>&1",
                # Apps & Features entry MUST go — key uninstall must remove the listing immediately.
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{8F3C2A91-6B4E-4D2F-9A71-A1B2C3D4E5F6}" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\{9A4D3B02-7C5F-5E3A-0B82-B2C3D4E5F6A7}" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run" /v "YP_Raksha" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run" /v "Gateway_Guard" /f >nul 2>&1',
                # Stale ProxyPacUrl with Guard dead = ERR_PROXY_CONNECTION_FAILED (Claude/Chrome/Edge).
                # Always strip PAC policies on uninstall — never leave browsers pointing at a dead local PAC port.
                'reg delete "HKCU\\Software\\Policies\\Google\\Chrome" /v ProxyMode /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Google\\Chrome" /v ProxyPacUrl /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Google\\Chrome" /v DnsOverHttpsMode /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Google\\Chrome" /v QuicAllowed /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Microsoft\\Edge" /v ProxyMode /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Microsoft\\Edge" /v ProxyPacUrl /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Microsoft\\Edge" /v DnsOverHttpsMode /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Microsoft\\Edge" /v QuicAllowed /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\BraveSoftware\\Brave" /v ProxyMode /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\BraveSoftware\\Brave" /v ProxyPacUrl /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\BraveSoftware\\Brave" /v DnsOverHttpsMode /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\BraveSoftware\\Brave" /v QuicAllowed /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Google\\Chrome\\ExtensionInstallForcelist" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Google\\Chrome\\ExtensionSettings" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Google\\Chrome\\ExtensionInstallSources" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Microsoft\\Edge\\ExtensionInstallForcelist" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Microsoft\\Edge\\ExtensionSettings" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Microsoft\\Edge\\ExtensionInstallSources" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\BraveSoftware\\Brave\\ExtensionInstallForcelist" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\BraveSoftware\\Brave\\ExtensionSettings" /f >nul 2>&1',
                'reg delete "HKCU\\Software\\Policies\\Mozilla\\Firefox\\ExtensionSettings" /f >nul 2>&1',
                # Machine-wide force-install leftovers (admin elevation path).
                'reg delete "HKLM\\Software\\Policies\\Google\\Chrome" /v ProxyMode /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Google\\Chrome" /v ProxyPacUrl /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Google\\Chrome" /v DnsOverHttpsMode /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Google\\Chrome" /v QuicAllowed /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Microsoft\\Edge" /v ProxyMode /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Microsoft\\Edge" /v ProxyPacUrl /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Microsoft\\Edge" /v DnsOverHttpsMode /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Microsoft\\Edge" /v QuicAllowed /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\BraveSoftware\\Brave" /v ProxyMode /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\BraveSoftware\\Brave" /v ProxyPacUrl /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\BraveSoftware\\Brave" /v DnsOverHttpsMode /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\BraveSoftware\\Brave" /v QuicAllowed /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Google\\Chrome\\ExtensionInstallForcelist" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Google\\Chrome\\ExtensionSettings" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Google\\Chrome\\ExtensionInstallSources" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Microsoft\\Edge\\ExtensionInstallForcelist" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Microsoft\\Edge\\ExtensionSettings" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Microsoft\\Edge\\ExtensionInstallSources" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\BraveSoftware\\Brave\\ExtensionInstallForcelist" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\BraveSoftware\\Brave\\ExtensionSettings" /f >nul 2>&1',
                'reg delete "HKLM\\Software\\Policies\\Mozilla\\Firefox\\ExtensionSettings" /f >nul 2>&1',
            ]
            # Desktop AI app firewall rules (port-443 block) — never leave after uninstall.
            try:
                from desktop_ai_catalog import desktop_ai_firewall_basenames

                _fw = desktop_ai_firewall_basenames()
            except Exception:
                # Current catalog + legacy names so uninstall clears orphan *443 rules.
                _fw = (
                    "chatgpt.exe",
                    "codex.exe",
                    "claude.exe",
                    "claude-code.exe",
                    "claudecode.exe",
                    "gemini.exe",
                    "googlegemini.exe",
                    "geminiapplauncher.exe",
                    "copilot.exe",
                    "copilotapp.exe",
                    "copilotapphost.exe",
                    "microsoftcopilot.exe",
                    "windowscopilot.exe",
                    # legacy (removed from catalog)
                    "google.exe",
                    "deepseek.exe",
                    "deepseek harness.exe",
                    "deepseek-harness.exe",
                    "perplexity.exe",
                    "cursor.exe",
                    "antigravity.exe",
                    "antigravity ide.exe",
                    "chatbox.exe",
                    "jan.exe",
                )
            for _exe in _fw:
                parts.append(
                    f'netsh advfirewall firewall delete rule name="YP-Raksha desktop {_exe} TCP443" >nul 2>&1'
                )
                parts.append(
                    f'netsh advfirewall firewall delete rule name="YP-Raksha desktop {_exe} UDP443" >nul 2>&1'
                )

            if userprofile:
                parts.append(f'del /f /q "{userprofile}\\Desktop\\YP Raksha.lnk" >nul 2>&1')
                parts.append(f'del /f /q "{userprofile}\\Desktop\\Gateway Guard.lnk" >nul 2>&1')
            if allusersprofile:
                parts.append(f'del /f /q "{allusersprofile}\\Desktop\\YP Raksha.lnk" >nul 2>&1')
                parts.append(f'del /f /q "{allusersprofile}\\Desktop\\Gateway Guard.lnk" >nul 2>&1')

            if appdata:
                for folder in ("YP Raksha", "Gateway Guard"):
                    sm = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", folder)
                    parts.append(f'del /f /q "{sm}\\*.*" >nul 2>&1')
                    parts.append(f'rmdir /s /q "{sm}" >nul 2>&1')
            if allusersprofile:
                for folder in ("YP Raksha", "Gateway Guard"):
                    sm_all = os.path.join(allusersprofile, "Microsoft", "Windows", "Start Menu", "Programs", folder)
                    parts.append(f'del /f /q "{sm_all}\\*.*" >nul 2>&1')
                    parts.append(f'rmdir /s /q "{sm_all}" >nul 2>&1')

            dirs: set[str] = set()
            for t in targets:
                parts.append(f'del /f /q "{t}" >nul 2>&1')
                d = os.path.dirname(t)
                if _is_guard_install_path(d):
                    dirs.add(d)
            if local:
                dirs.add(os.path.join(local, "Programs", "YP Raksha"))
                dirs.add(os.path.join(local, "Programs", "YP", "Raksha"))
                dirs.add(os.path.join(local, "YP", "Raksha"))
                dirs.add(os.path.join(local, "Programs", "Gateway", "Guard"))
                dirs.add(os.path.join(local, "Gateway", "Guard"))

            if pf:
                dirs.add(os.path.join(pf, "YP Raksha"))
                dirs.add(os.path.join(pf, "Gateway", "Guard"))

            for d in dirs:
                # Retry deletes — AV/file locks often hold YP_Raksha.exe briefly after taskkill.
                for _ in range(3):
                    parts.append(f'del /f /q "{d}\\*.*" >nul 2>&1')
                    parts.append(f'rmdir /s /q "{d}" >nul 2>&1')
                    parts.append("ping -n 2 127.0.0.1 >nul")
                parent = os.path.dirname(d)
                if parent and parent.lower().endswith("\\gateway"):
                    parts.append(f'rmdir "{parent}" >nul 2>&1')
                if parent and parent.lower().endswith("\\yp"):
                    parts.append(f'rmdir "{parent}" >nul 2>&1')

            if local:
                parts.append(f'del /f /q "{os.path.join(local, "Gateway", "Guard")}\\*.*" >nul 2>&1')
                parts.append(f'rmdir /s /q "{os.path.join(local, "Gateway", "Guard")}" >nul 2>&1')
                parts.append(f'rmdir "{os.path.join(local, "Gateway")}" >nul 2>&1')
                parts.append(f'del /f /q "{os.path.join(local, "YP", "Raksha")}\\*.*" >nul 2>&1')
                parts.append(f'rmdir /s /q "{os.path.join(local, "YP", "Raksha")}" >nul 2>&1')
                parts.append(f'rmdir "{os.path.join(local, "YP")}" >nul 2>&1')

            # Machine-wide unpacked extension (force-install path).
            program_data = os.environ.get("ProgramData", "")
            if program_data:
                pd_guard = os.path.join(program_data, "Gateway", "Guard")
                parts.append(f'rmdir /s /q "{pd_guard}" >nul 2>&1')
                parts.append(f'rmdir "{os.path.join(program_data, "Gateway")}" >nul 2>&1')

            # Durable AgentId registry — authorized uninstall must leave zero Guard traces.
            parts.append('reg delete "HKCU\\Software\\Gateway\\Guard" /f >nul 2>&1')
            parts.append('reg delete "HKCU\\Software\\Gateway" /f >nul 2>&1')

            # Drop empty / comment-only lines; keep real batch commands.
            bat_lines = [ln for ln in parts if ln and not ln.lstrip().startswith("#")]
            bat_path = os.path.join(os.environ.get("TEMP", local or "."), "yp_raksha_uninstall_cleanup.bat")
            try:
                with open(bat_path, "w", encoding="utf-8", newline="\r\n") as fh:
                    fh.write("\r\n".join(bat_lines) + "\r\n")
                    fh.write(f'del /f /q "{bat_path}" >nul 2>&1\r\n')
            except Exception as exc:
                print(f"[YP Raksha WARNING] Could not write uninstall bat: {exc}")
                bat_path = ""
            # /d = no AutoRun, /q = quiet — launched with CREATE_NO_WINDOW only (no flash).
            if bat_path and os.path.isfile(bat_path):
                _win_hidden_popen(["cmd.exe", "/d", "/q", "/c", bat_path])
            else:
                cmd = " & ".join(
                    ln
                    for ln in bat_lines
                    if not ln.lower().startswith("@") and ln.lower() != "setlocal enableextensions"
                )
                _win_hidden_popen(["cmd.exe", "/d", "/q", "/c", cmd])
            print("[YP Raksha] Scheduled complete Windows uninstall cleanup (silent).")
            return

        if IS_MAC:
            home = os.path.expanduser("~")
            apps = [
                "/Applications/YP_Raksha.app",
                os.path.join(home, "Applications", "YP_Raksha.app"),
                "/Applications/YP-Raksha Safari.app",
                os.path.join(home, "Applications", "YP-Raksha Safari.app"),
                "/Applications/Gateway_Guard.app",
                os.path.join(home, "Applications", "Gateway_Guard.app"),
                "/Applications/UnifAI_Guard.app",
                os.path.join(home, "Applications", "UnifAI_Guard.app"),
            ]
            if getattr(sys, "frozen", False):
                exe = os.path.abspath(sys.executable)
                marker = "/Contents/MacOS/"
                if marker in exe.replace("\\", "/"):
                    app = exe[: exe.replace("\\", "/").index(marker)]
                    if app.endswith(".app") and app not in apps:
                        apps.append(app)
            uid = os.getuid()
            plists = [
                os.path.join(home, "Library", "LaunchAgents", "com.yespanchi.raksha.plist"),
                os.path.join(home, "Library", "LaunchAgents", "com.gateway.guard.plist"),
                os.path.join(home, "Library", "LaunchAgents", "com.yespanchi.raksha.caenv.plist"),
            ]
            labels = (
                "com.yespanchi.raksha",
                "com.gateway.guard",
                "com.yespanchi.raksha.caenv",
            )
            guard_data = os.path.join(home, "Library", "Application Support", "Gateway")
            machine_guard = "/Library/Application Support/Gateway"
            legacy_gateway = os.path.join(home, "Gateway")
            mitm_dir = os.path.join(home, ".mitmproxy")
            prefs_plist = os.path.join(home, "Library", "Preferences", "com.gateway.guard.plist")
            policy_dirs = [
                os.path.join(home, "Library", "Application Support", "Google", "Chrome", "policies", "managed"),
                os.path.join(home, "Library", "Application Support", "Google", "Chrome Canary", "policies", "managed"),
                os.path.join(home, "Library", "Application Support", "Microsoft Edge", "policies", "managed"),
                os.path.join(home, "Library", "Application Support", "BraveSoftware", "Brave-Browser", "policies", "managed"),
                os.path.join(home, "Library", "Application Support", "Chromium", "policies", "managed"),
                os.path.join(home, "Library", "Application Support", "Vivaldi", "policies", "managed"),
                "/Library/Application Support/Google/Chrome/policies/managed",
                "/Library/Application Support/Microsoft Edge/policies/managed",
                "/Library/Application Support/BraveSoftware/Brave-Browser/policies/managed",
            ]

            lines: list[str] = [
                "#!/bin/bash",
                "sleep 2",
            ]
            for lab in labels:
                lines.append(f'launchctl bootout "gui/{uid}/{lab}" 2>/dev/null || true')
            for p in plists:
                lines.append(f'launchctl unload "{p}" 2>/dev/null || true')
                lines.append(f'rm -f "{p}" 2>/dev/null || true')
            lines.extend(
                [
                    "defaults delete com.gateway.guard 2>/dev/null || true",
                    f'rm -f "{prefs_plist}" 2>/dev/null || true',
                    'if command -v networksetup >/dev/null 2>&1; then',
                    '  while IFS= read -r svc; do',
                    '    [ -z "$svc" ] && continue',
                    '    case "$svc" in *\\**) continue ;; esac',
                    '    networksetup -setautoproxystate "$svc" off >/dev/null 2>&1 || true',
                    "  done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)",
                    "fi",
                ]
            )
            for d in policy_dirs:
                lines.append(f'rm -f "{d}/yp-raksha.json" "{d}/gateway_guard.json" 2>/dev/null || true')
            for a in apps:
                lines.append(f'chmod -RN "{a}" 2>/dev/null || true')
                lines.append(f'chflags -R nouchg,noschg "{a}" 2>/dev/null || chflags -R nouchg "{a}" 2>/dev/null || true')
                lines.append(f'rm -rf "{a}" 2>/dev/null || true')
            for path in (guard_data, legacy_gateway, mitm_dir, machine_guard):
                lines.append(f'rm -rf "{path}" 2>/dev/null || true')
            # pkg installs are root-owned + delete-locked. User rm almost always fails for
            # /Applications — ONE synchronous admin prompt must wipe apps + data + System CA.
            # (Detached osascript often never shows a password dialog → leftovers. Fixed: run sync.)
            admin_helper = f"/tmp/yp_raksha_admin_rm_{os.getpid()}.sh"
            # Snapshot paths that exist NOW into the script (stable; not re-probed after race).
            admin_paths: list[str] = []
            for a in apps:
                if os.path.exists(a):
                    admin_paths.append(a)
            for path in (guard_data, legacy_gateway, mitm_dir, machine_guard):
                if os.path.exists(path) and path not in admin_paths:
                    admin_paths.append(path)
            try:
                from guard_platform import mac_ca_admin_commands

                ca_admin_cmds = mac_ca_admin_commands()
            except Exception:
                ca_admin_cmds = []
            # Embed wipe paths inside the admin helper (not osascript argv).
            # Paths with spaces ("YP-Raksha Safari.app", "Application Support") broke
            # nested AppleScript quoting and left leftovers after a "successful" key uninstall.
            import shlex

            helper_body: list[str] = ["#!/bin/bash", "set +e", *ca_admin_cmds]
            for pth in admin_paths:
                helper_body.append(f"P={shlex.quote(pth)}")
                helper_body.append('chmod -RN "$P" 2>/dev/null || true')
                helper_body.append(
                    '{ chflags -R nouchg,noschg "$P" 2>/dev/null || chflags -R nouchg "$P" 2>/dev/null; } || true'
                )
                helper_body.append('rm -rf "$P" 2>/dev/null || true')
            helper_body.append("exit 0")

            need_admin_escalate = bool(admin_paths) or bool(ca_admin_cmds)
            if need_admin_escalate:
                lines.append(f"cat > {shlex.quote(admin_helper)} <<'ADMIN_EOF'")
                lines.extend(helper_body)
                lines.append("ADMIN_EOF")
                lines.append(f"chmod 700 {shlex.quote(admin_helper)}")
                # AppleScript needs a quoted string: do shell script "/tmp/helper.sh"
                # Only the helper path is passed — wipe targets are inside the script.
                _as_path = admin_helper.replace("\\", "\\\\").replace('"', '\\"')
                _as_cmd = f'do shell script "{_as_path}" with administrator privileges'
                lines.append(
                    "osascript -e "
                    + shlex.quote(_as_cmd)
                    + " >/tmp/yp_raksha_admin_rm.log 2>&1 || true"
                )
                lines.append(f"rm -f {shlex.quote(admin_helper)} 2>/dev/null || true")
            lines.extend(
                [
                    'for cn in mitmproxy "Gateway Guard" "YP Raksha"; do',
                    '  security delete-certificate -c "$cn" 2>/dev/null || true',
                    "done",
                    'pkill -f "YP_Raksha.app/Contents/MacOS/YP_Raksha" 2>/dev/null || true',
                    'pkill -f "YP-Raksha Safari" 2>/dev/null || true',
                    'pkill -f "Gateway_Guard" 2>/dev/null || true',
                    'pkill -f "UnifAI_Guard" 2>/dev/null || true',
                ]
            )

            sh_path = os.path.join("/tmp", f"yp_raksha_uninstall_cleanup_{os.getpid()}.sh")
            try:
                with open(sh_path, "w", encoding="utf-8") as fh:
                    fh.write("\n".join(lines) + "\n")
                    fh.write(f'rm -f "{sh_path}" 2>/dev/null || true\n')
                os.chmod(sh_path, 0o700)
                # SYNC: password dialog must appear during uninstall, not in a detached session.
                print("[YP Raksha] Removing app + traces (Mac password once if asked)...")
                subprocess.run(["/bin/bash", sh_path], check=False, timeout=300)
            except Exception as exc:
                print(f"[YP Raksha WARNING] Could not run macOS uninstall script: {exc}")
                # Fallback: best-effort inline wipe (no admin elevate).
                app_q = " ".join(f'"{a}"' for a in apps)
                plist_q = " ".join(f'"{p}"' for p in plists)
                fallback = (
                    f'(sleep 2; rm -rf {app_q} "{guard_data}" "{legacy_gateway}" "{mitm_dir}"; '
                    f'rm -f {plist_q}; '
                    f'defaults delete com.gateway.guard 2>/dev/null) >/dev/null 2>&1 &'
                )
                subprocess.Popen(["/bin/bash", "-c", fallback], start_new_session=True)
            print("[YP Raksha] Complete macOS uninstall cleanup finished (app + Safari + data + Keychain CA).")
            return
    except Exception as e:
        print(f"[YP Raksha WARNING] Could not schedule install removal: {e}")


def remote_uninstall_authorized(agent_id: str) -> bool:
    """True when an admin already approved removing this Guard from the dashboard."""
    status, data = _http_json(
        "POST",
        f"{GATEWAY_BACKEND_URL}/api/browser-ai/agents/uninstall-status",
        {"agent_id": agent_id},
    )
    return status == 200 and isinstance(data, dict) and bool(data.get("authorized"))


def launch_windows_uninstaller() -> bool:
    """Run the Inno Setup uninstaller silently if present (removes files, autostart, Apps entry)."""
    if not IS_WIN or not getattr(sys, "frozen", False):
        return False
    app_dir = os.path.dirname(os.path.abspath(sys.executable))
    try:
        names = sorted(n for n in os.listdir(app_dir) if n.lower().startswith("unins") and n.lower().endswith(".exe"))
    except OSError:
        return False
    if not names:
        return False
    uninstaller = os.path.join(app_dir, names[-1])
    try:
        _win_hidden_popen(
            [uninstaller, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
            cwd=os.environ.get("TEMP") or None,
            env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"},
        )
        print(f"[Gateway Guard] Launched silent uninstaller: {uninstaller}")
        return True
    except Exception as e:
        print(f"[Gateway Guard WARNING] Could not launch uninstaller: {e}")
        return False


def _authorized_uninstall_in_progress() -> bool:
    try:
        return os.path.isfile(os.path.join(data_dir(), "authorized_uninstall.flag"))
    except Exception:
        return False


def _mac_install_app_candidates() -> list[str]:
    home = os.path.expanduser("~")
    candidates = [
        "/Applications/YP_Raksha.app",
        os.path.join(home, "Applications", "YP_Raksha.app"),
        "/Applications/YP-Raksha Safari.app",
        os.path.join(home, "Applications", "YP-Raksha Safari.app"),
        "/Applications/Gateway_Guard.app",
        os.path.join(home, "Applications", "Gateway_Guard.app"),
    ]
    if getattr(sys, "frozen", False):
        exe = os.path.abspath(sys.executable)
        marker = "/Contents/MacOS/"
        if marker in exe:
            app_bundle = exe[: exe.index(marker)]
            if app_bundle.endswith(".app") and app_bundle not in candidates:
                candidates.append(app_bundle)
    return candidates


def _mac_apply_delete_acl(app: str) -> None:
    """Deny delete for the logged-in user (Windows icacls DE,DC parity). Best-effort."""
    user = ""
    try:
        user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""
    except Exception:
        user = ""
    if not user or user == "root":
        return
    try:
        subprocess.run(["chmod", "-RN", app], capture_output=True, timeout=30, check=False)
        subprocess.run(
            [
                "chmod",
                "-R",
                "+a",
                f"user:{user} deny delete,delete_child,writeattr,writeextattr,chown",
                app,
            ],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except Exception:
        pass


def _mac_clear_delete_acl(app: str) -> None:
    try:
        subprocess.run(["chmod", "-RN", app], capture_output=True, timeout=30, check=False)
    except Exception:
        pass


def _win_install_dirs_to_protect() -> set[str]:
    """Production Guard folders only — never lock source / build trees."""
    dirs_to_lock: set[str] = set()
    app_dir = os.environ.get("LOCALAPPDATA", "")
    if app_dir:
        for sub in (os.path.join("Programs", "YP Raksha"), os.path.join("Programs", "Gateway", "Guard")):
            std_guard_dir = os.path.join(app_dir, sub)
            if os.path.isdir(std_guard_dir):
                dirs_to_lock.add(std_guard_dir)

    if not getattr(sys, "frozen", False):
        return dirs_to_lock

    exe_path = os.path.abspath(sys.executable)
    exe_dir = os.path.dirname(exe_path)
    temp_dir = (os.environ.get("TEMP") or "").lower()
    low = exe_dir.lower().replace("/", "\\")
    # Always protect real installs under LocalAppData\\Programs even if path
    # also contains a build keyword (older builds skipped lock when "release" matched).
    under_programs = "\\programs\\yp raksha" in low or "\\programs\\gateway\\guard" in low
    clear_dev = any(
        marker in low
        for marker in (
            "\\apps\\browser-guard\\",
            "\\.git\\",
            "\\workspace\\",
            "\\unifai\\",
        )
    )
    if under_programs or (not clear_dev and os.path.isdir(exe_dir)):
        if not temp_dir or not low.startswith(temp_dir):
            dirs_to_lock.add(exe_dir)
    return dirs_to_lock


def _mac_bundle_has_uchg(app: str) -> bool:
    """True when the .app root already carries the user-immutable flag."""
    try:
        completed = subprocess.run(
            ["ls", "-ldO", app],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        out = (completed.stdout or "") + (completed.stderr or "")
        return "uchg" in out.split()
    except Exception:
        return False


def lock_install_dir_against_deletion(*, quiet: bool = False) -> None:
    """Protect installation directory against unauthorized deletion.

    Windows: NTFS deny rules via icacls (blocks Explorer / PowerShell deletion).
    macOS:   ACL deny delete + chflags uchg (blocks Finder Trash and rm -rf).

    Uninstall / delete without the company uninstall key must fail. Heartbeat
    re-applies this lock if someone clears flags/ACLs manually.
    """
    if IS_WIN:
        try:
            user = os.environ.get("USERNAME", "")
            if not user:
                return
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            dirs_to_lock = _win_install_dirs_to_protect()

            for d in dirs_to_lock:
                # Drop the previous deny first: icacls /deny appends a new entry on every start.
                subprocess.run(["icacls", d, "/remove:d", user], capture_output=True, text=True, creationflags=flags)
                # DE/DC = delete; WD/AD = create files/dirs (needed to empty a folder before delete).
                subprocess.run(
                    ["icacls", d, "/deny", f"{user}:(OI)(CI)(DE,DC,WD,AD)"],
                    capture_output=True,
                    text=True,
                    creationflags=flags,
                )
                if not quiet:
                    print(f"[Gateway Guard] Windows delete-lock applied: {d}")
        except Exception:
            pass
        return

    if IS_MAC:
        try:
            for app in _mac_install_app_candidates():
                if os.path.isdir(app):
                    _mac_apply_delete_acl(app)
                    # User-immutable flag — Finder Trash / rm -rf fail until uninstall unlocks
                    subprocess.run(
                        ["chflags", "-R", "uchg", app],
                        capture_output=True,
                        timeout=60,
                        check=False,
                    )
                    if not quiet:
                        print(f"[Gateway Guard] macOS delete-lock applied: {app}")
        except Exception:
            pass


def ensure_install_dir_locked() -> None:
    """Re-lock install dirs if flags/ACLs were cleared without an authorized uninstall.

    Call from heartbeat so manual `chflags nouchg` / ACL edits cannot leave the
    Guard app permanently deletable without the uninstall key.
    """
    if _authorized_uninstall_in_progress():
        return
    try:
        if os.path.isfile(os.path.join(data_dir(), "update_in_progress.flag")):
            return
    except Exception:
        pass

    if IS_MAC:
        try:
            needs = False
            for app in _mac_install_app_candidates():
                if os.path.isdir(app) and not _mac_bundle_has_uchg(app):
                    needs = True
                    break
            if needs:
                print("[Gateway Guard] Install lock missing — re-applying (uninstall key required to remove).")
                lock_install_dir_against_deletion()
        except Exception:
            pass
        return

    if IS_WIN:
        # Re-assert quietly — deny rules are idempotent; avoid log spam every heartbeat.
        try:
            lock_install_dir_against_deletion(quiet=True)
        except Exception:
            pass


def unlock_install_dir_for_uninstall() -> None:
    """Remove protection lock before authorized uninstallation.

    Windows: Remove NTFS deny rule via icacls.
    macOS:   Clear ACL deny + chflags nouchg (admin helper finishes root-owned bundles).
    """
    if IS_WIN:
        try:
            user = os.environ.get("USERNAME", "")
            if not user:
                return
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            dirs_to_unlock = set(_win_install_dirs_to_protect())
            # Also clear deny on the live exe dir even if helper skipped it earlier.
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            if os.path.isdir(exe_dir):
                dirs_to_unlock.add(exe_dir)

            for d in dirs_to_unlock:
                subprocess.run(["icacls", d, "/remove:d", user], capture_output=True, text=True, creationflags=flags)
        except Exception:
            pass
        return

    if IS_MAC:
        try:
            for app in _mac_install_app_candidates():
                if os.path.isdir(app):
                    _mac_clear_delete_acl(app)
                    subprocess.run(
                        ["chflags", "-R", "nouchg,noschg", app],
                        capture_output=True,
                        timeout=60,
                        check=False,
                    )
                    # Older macOS may reject combined flags — fall back.
                    subprocess.run(
                        ["chflags", "-R", "nouchg", app],
                        capture_output=True,
                        timeout=60,
                        check=False,
                    )
                    print(f"[Gateway Guard] macOS delete-lock removed: {app}")
        except Exception:
            pass


def _finalize_authorized_uninstall(schedule_cleanup: bool = True) -> int:
    """Shared success path — always error-tolerant; never leave PAC/firewall/extension armed."""
    import time as _time

    try:
        import agent_policy_sync

        agent_policy_sync.signal_uninstalling()
        # Brief yield so parked /extension/wait can see uninstalling=true — keep under 200ms.
        _time.sleep(0.15)
    except Exception as exc:
        print(f"[Gateway Guard WARNING] extension uninstall signal: {exc}")

    # Mark authorized uninstall so orphan failsafe does NOT write tamper.flag.
    try:
        marker = os.path.join(data_dir(), "authorized_uninstall.flag")
        with open(marker, "w", encoding="utf-8") as mf:
            mf.write("authorized")
    except Exception:
        pass

    # IMMEDIATE fast proxy wipe — no long waits; full policy wipe runs in detached bat.
    try:
        from agent_proxy_failsafe import strip_dead_proxy_policies_best_effort

        strip_dead_proxy_policies_best_effort(fast=True)
    except Exception as exc:
        print(f"[Gateway Guard WARNING] early proxy wipe: {exc}")
    try:
        from agent_proxy_engine import stop_proxy_worker

        stop_proxy_worker()
    except Exception:
        pass

    try:
        tamper_flag = os.path.join(data_dir(), "tamper.flag")
        if os.path.isfile(tamper_flag):
            os.remove(tamper_flag)
    except Exception:
        pass

    unlock_install_dir_for_uninstall()

    # Remove mitmproxy CA from Windows store / macOS Keychains + ~/.mitmproxy. macOS may show ONE admin
    # prompt for the System keychain: run it beside the rest of the cleanup (joined before the kill below)
    # so an unattended / website-triggered uninstall is never held up by that prompt.
    _ca_worker = None
    try:
        import threading as _ca_thr
        from guard_platform import remove_ca_certificate

        # With schedule_cleanup the detached cleanup script removes the System-keychain CAs inside its own single
        # admin prompt (together with a root-owned .app), so the user sees ONE password prompt, not two.
        _ca_worker = _ca_thr.Thread(
            target=remove_ca_certificate,
            kwargs={"allow_admin": not (IS_MAC and schedule_cleanup)},
            name="uninstall-ca",
            daemon=False,
        )
        _ca_worker.start()
    except Exception as exc:
        print(f"[Gateway Guard WARNING] CA/Keychain uninstall cleanup: {exc}")

    # Remove Apps & Features listing NOW (before detached file delete) so the
    # entry disappears the moment the uninstall key is accepted.
    if IS_WIN:
        for guid in (
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F3C2A91-6B4E-4D2F-9A71-A1B2C3D4E5F6}",
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{9A4D3B02-7C5F-5E3A-0B82-B2C3D4E5F6A7}",
        ):
            try:
                import winreg

                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, guid)  # type: ignore
            except FileNotFoundError:
                pass
            except Exception:
                try:
                    _win_hidden_run(["reg", "delete", f"HKCU\\{guid}", "/f"], timeout=8)
                except Exception:
                    pass
        try:
            import winreg

            with winreg.OpenKey(  # type: ignore
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0,
                winreg.KEY_SET_VALUE,  # type: ignore
            ) as rk:
                for v in ("YP_Raksha", "Gateway_Guard"):
                    try:
                        winreg.DeleteValue(rk, v)  # type: ignore
                    except FileNotFoundError:
                        pass
        except Exception:
            pass

    try:
        clear_guard_runtime(clear_startup=True)
    except Exception as exc:
        print(f"[Gateway Guard WARNING] clear_guard_runtime: {exc}")
    # Fast proxy wipe before kill — detached cleanup bat finishes the full wipe so
    # the uninstall key UI returns in under ~1s instead of waiting on netsh/reg loops.
    try:
        from agent_proxy_failsafe import strip_dead_proxy_policies_best_effort

        strip_dead_proxy_policies_best_effort(fast=True)
    except Exception as exc:
        print(f"[Gateway Guard WARNING] pre-kill proxy wipe: {exc}")

    # Leftover caches / flags — reinstall must start clean.
    try:
        d = data_dir()
        for name in (
            "cached_uninstall_keys.json",
            "tamper.flag",
            "license_expired.flag",
            "desktop_monitor_active.json",
            "extension_uninstalled.flag",
            "extension_last_seen.txt",
            "failsafe_contact.json",
            "proxy.pac",
            "governance_cache.json",
            "rules_cache.json",
            "chrome_storage_cache.json",
        ):
            fp = os.path.join(d, name)
            if os.path.isfile(fp):
                try:
                    os.remove(fp)
                except Exception:
                    pass
    except Exception:
        pass

    try:
        from agent_identity import agent_id_path, clear_durable_agent_id

        p = agent_id_path()
        if os.path.isfile(p):
            os.remove(p)
        clear_durable_agent_id()
    except Exception:
        pass

    if schedule_cleanup:
        try:
            schedule_install_removal()
        except Exception as exc:
            print(f"[Gateway Guard WARNING] schedule_install_removal: {exc}")
    if _ca_worker is not None:
        _ca_worker.join(timeout=100)
    # Kill other Guard instances NOW (keep this PID for success MessageBox).
    # Proxy already cleared above — Task Manager clear must not break browsing.
    try:
        force_kill_guard_processes(exclude_pid=os.getpid())
        print("[Gateway Guard] Other Guard processes stopped (proxy already cleared).")
    except Exception as exc:
        print(f"[Gateway Guard WARNING] force_kill_guard_processes: {exc}")
    print("[Gateway Guard] Uninstall cleanup finished (error-tolerant).")
    return 0


def _offline_uninstall_hashes() -> set[str]:
    """Baked + cached hashes only (no slow disk LevelDB scan)."""
    import hashlib  # noqa: F401 — kept for callers that hash keys nearby

    valid: set[str] = set()
    try:
        from baked_uninstall_keys import baked_uninstall_hashes

        valid |= baked_uninstall_hashes()
    except Exception:
        pass
    for fname in ("cached_uninstall_keys.json", "chrome_storage_cache.json"):
        path = os.path.join(data_dir(), fname)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                s = json.load(f)
        except Exception:
            continue
        if not isinstance(s, dict):
            continue
        for k in ("agent_key_hash", "company_key_hash", "daily_key_hash", "common_key_hash"):
            val = s.get(k)
            if val and str(val).strip():
                valid.add(str(val).lower().strip())
    return valid


def _notify_backend_authorized_uninstall(agent_id: str, key: str = "") -> None:
    """Best-effort mark agent uninstalled on the website (never blocks local cleanup).

    Key path → POST /uninstall (verifies + MarkAgentUninstalled).
    Remote-approved path → POST /uninstall-ack.
    """
    aid = (agent_id or "").strip()
    if not aid:
        return
    clean_key = (key or "").strip()
    try:
        if clean_key:
            status, _ = _http_json(
                "POST",
                f"{GATEWAY_BACKEND_URL}/api/browser-ai/agents/uninstall",
                {"agent_id": aid, "key": clean_key},
                timeout=2,
            )
            if status == 200:
                print("[Gateway Guard] Backend marked agent Uninstalled (key).")
                return
        status, _ = _http_json(
            "POST",
            f"{GATEWAY_BACKEND_URL}/api/browser-ai/agents/uninstall-ack",
            {"agent_id": aid},
            timeout=2,
        )
        if status == 200:
            print("[Gateway Guard] Backend marked agent Uninstalled (ack).")
        elif clean_key:
            # Ack may fail if remote uninstall was never requested; key path already tried.
            print(f"[Gateway Guard WARNING] Backend uninstall notify status={status} (local cleanup continues).")
    except Exception as exc:
        print(f"[Gateway Guard WARNING] Backend uninstall notify failed: {exc}")


def run_uninstall(key: str, schedule_cleanup: bool = True) -> int:
    """Verify company uninstall key, mark agent uninstalled, clear local proxy.

    Exit codes: 0=ok, 2=bad key, 3=cancelled (prompt), 1=other.
    Fast path: baked/cached key match → uninstall that second (no long backend wait).
    """
    import hashlib

    agent_id = get_or_create_agent_id()
    clean_key = (key or "").strip()
    key_hash = hashlib.sha256(clean_key.encode("utf-8")).hexdigest().lower()

    # Instant offline authorize when baked/cached key matches — no 15s backend hang.
    offline = _offline_uninstall_hashes()
    if offline and key_hash in offline:
        print("[Gateway Guard] Uninstall authorized by baked/cached key (instant).")
        _notify_backend_authorized_uninstall(agent_id, clean_key)
        return _finalize_authorized_uninstall(schedule_cleanup=schedule_cleanup)

    # Short backend try only when offline hashes miss (wrong key or first-time).
    status, data = _http_json(
        "POST",
        f"{GATEWAY_BACKEND_URL}/api/browser-ai/agents/uninstall",
        {"agent_id": agent_id, "key": clean_key},
        timeout=3,
    )
    if status == 200:
        print("[Gateway Guard] Uninstall authorized by backend.")
        return _finalize_authorized_uninstall(schedule_cleanup=schedule_cleanup)

    # Reachable gateway rejected the key (or rate-limited) — never fall through to weak keys.
    if status in (401, 403, 429):
        print(f"[Gateway Guard ERROR] Uninstall rejected status={status} body={data}")
        lock_install_dir_against_deletion()
        try:
            tamper_flag = os.path.join(data_dir(), "tamper.flag")
            with open(tamper_flag, "w", encoding="utf-8") as tf:
                tf.write("Unauthorized uninstall attempted with invalid key")
        except Exception:
            pass
        return 2

    # Offline / transport failure / gateway 5xx: baked + cached hashes only.
    # Skip Chrome LevelDB scan (can take many seconds) — key must already be cached
    # from heartbeat / bake so uninstall stays instant and error-free.
    if status == 0 or status >= 500:
        valid_hashes = set(offline)
        if valid_hashes and key_hash in valid_hashes:
            print("[Gateway Guard] Offline uninstall authorized by baked/cached key.")
            _notify_backend_authorized_uninstall(agent_id, clean_key)
            return _finalize_authorized_uninstall(schedule_cleanup=schedule_cleanup)

        print("[Gateway Guard ERROR] Backend unreachable and offline key verification failed.")
        lock_install_dir_against_deletion()
        try:
            tamper_flag = os.path.join(data_dir(), "tamper.flag")
            with open(tamper_flag, "w", encoding="utf-8") as tf:
                tf.write("Unauthorized offline uninstall attempted with invalid key")
        except Exception:
            pass
        return 2

    print(f"[Gateway Guard ERROR] Uninstall rejected status={status} body={data}")
    return 1


def run_uninstall_prompt() -> int:
    agent_id = get_or_create_agent_id()
    if remote_uninstall_authorized(agent_id):
        print("[Gateway Guard] Uninstall already approved by admin — no key needed.")
        _notify_backend_authorized_uninstall(agent_id, "")
        code = _finalize_authorized_uninstall(schedule_cleanup=True)
        if IS_WIN or not os.environ.get("GATEWAY_WRAPPER_UI"):
            show_message(
                "Gateway Guard Uninstalled",
                "Gateway Guard has been successfully uninstalled.\n\nBrowser protection has been disabled and files have been removed.\nPlease restart your browsers.",
            )
        if code == 0:
            exit_after_authorized_uninstall()
        return code

    key = prompt_uninstall_key()
    if key is None:
        print("[Gateway Guard] Uninstall cancelled by user.")
        return 3
    if not key.strip():
        if IS_WIN or not os.environ.get("GATEWAY_WRAPPER_UI"):
            show_message(
                "Uninstall Key Required",
                "Uninstall key is required to uninstall Gateway Guard.\n\nGateway Guard remains installed and active.",
                flags=0x10,
            )
        return 2

    code = run_uninstall(key, schedule_cleanup=True)
    if IS_WIN or not os.environ.get("GATEWAY_WRAPPER_UI"):
        if code == 0:
            show_message(
                "Gateway Guard Uninstalled",
                "Gateway Guard has been successfully uninstalled.\n\nBrowser protection has been disabled and files have been removed.\nPlease restart your browsers.",
            )
        elif code == 2:
            show_message(
                "Invalid Uninstall Key",
                "The uninstall key entered is incorrect.\n\nGateway Guard remains installed and active.\nContact your IT administrator for the uninstall key.",
                flags=0x10,
            )
        else:
            show_message(
                "Uninstall Failed",
                "Unable to verify uninstall key with the server.\n\nCheck your network connection and try again.\nGateway Guard remains active.",
                flags=0x10,
            )
    if code == 0:
        # After MessageBox: clear Task Manager + hard exit (proxy already wiped).
        exit_after_authorized_uninstall()
    return code
