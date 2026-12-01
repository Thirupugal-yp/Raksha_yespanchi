"""Orphan PAC failsafe — if Guard is killed hard, strip dead proxy policies.

Windows: taskkill /F skips atexit → Chrome/Edge keep ProxyPacUrl / ProxyServer=127.0.0.1:PORT
→ ProxyError / ERR_PROXY_CONNECTION_FAILED. A detached watcher (not named YP_Raksha.exe)
survives the kill and clears WinINET so the machine stays online.

macOS: LaunchAgent KeepAlive usually restarts Guard; if the process dies and does NOT
come back (app deleted / KeepAlive removed), a detached shell watcher clears system PAC.

Unauthorized kill/remove → write tamper.flag + last-gasp report to website.
Authorized website/key uninstall leaves authorized_uninstall.flag so Tampered is skipped.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap

from desktop_ai_catalog import desktop_ai_firewall_basenames
from guard_platform import IS_MAC, IS_WIN


_FAILSAFE_FLAG = "yp_raksha_pac_failsafe.flag"
_FAILSAFE_CONTACT = "failsafe_contact.json"


def _failsafe_flag_path() -> str:
    from guard_platform import data_dir

    return os.path.join(data_dir(), _FAILSAFE_FLAG)


def _failsafe_contact_path() -> str:
    from guard_platform import data_dir

    return os.path.join(data_dir(), _FAILSAFE_CONTACT)


def write_failsafe_contact(agent_id: str = "") -> None:
    """Persist backend URL + agent id for orphan last-gasp tamper report."""
    try:
        from agent_config import GATEWAY_BACKEND_URL, GATEWAY_GUARD_SECRET
        from guard_platform import data_dir

        os.makedirs(data_dir(), exist_ok=True)
        payload = {
            "backend_url": str(GATEWAY_BACKEND_URL or "").rstrip("/"),
            "agent_id": str(agent_id or os.environ.get("GATEWAY_AGENT_ID") or "").strip(),
            "guard_secret": str(GATEWAY_GUARD_SECRET or os.environ.get("GATEWAY_GUARD_SECRET") or "").strip(),
        }
        with open(_failsafe_contact_path(), "w", encoding="utf-8") as f:
            json.dump(payload, f)
    except Exception:
        pass


def _notify_wininet_settings_changed() -> None:
    """Force WinINET clients to re-read registry (InternetSetOption SETTINGS_CHANGED / REFRESH)."""
    if not IS_WIN:
        return
    try:
        import ctypes

        wininet = ctypes.windll.Wininet
        wininet.InternetSetOptionW(0, 39, 0, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
        wininet.InternetSetOptionW(0, 37, 0, 0)  # INTERNET_OPTION_REFRESH
    except Exception:
        pass


def _strip_mac_system_pac() -> None:
    """Best-effort: turn off system Auto Proxy so Safari/Chrome stay online after Guard dies."""
    if not IS_MAC:
        return
    try:
        from guard_platform import _mac_network_services

        for service in _mac_network_services():
            try:
                subprocess.run(
                    ["networksetup", "-setautoproxystate", service, "off"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=10,
                    check=False,
                )
            except Exception:
                pass
    except Exception:
        pass
    # Clear launchctl-injected HTTP(S)_PROXY leftovers
    try:
        uid = os.getuid()
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
            subprocess.run(
                ["launchctl", "unsetenv", key],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            subprocess.run(
                ["launchctl", f"asuser", str(uid), "launchctl", "unsetenv", key],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
    except Exception:
        pass


def strip_dead_proxy_policies_best_effort(*, fast: bool = False) -> None:
    """Clear PAC/proxy leftovers. Best-effort, no raise.

    Windows: WinINET + Chromium policies + desktop 443 blocks.
    macOS: system Auto Proxy off.
    fast=True: Windows WinINET/WinHTTP only (uninstall key path — finish in that second).
    """
    if IS_MAC:
        _strip_mac_system_pac()
        return
    if not IS_WIN:
        return
    cmds = [
        'reg add "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f',
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v AutoConfigURL /f',
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyServer /f',
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyOverride /f',
        'reg delete "HKCU\\Environment" /v HTTP_PROXY /f',
        'reg delete "HKCU\\Environment" /v HTTPS_PROXY /f',
        'reg delete "HKCU\\Environment" /v ALL_PROXY /f',
        "netsh winhttp reset proxy",
    ]
    if not fast:
        for hive in ("HKCU", "HKLM"):
            for browser in (
                r"Software\Policies\Google\Chrome",
                r"Software\Policies\Microsoft\Edge",
                r"Software\Policies\BraveSoftware\Brave",
            ):
                for value in ("ProxyMode", "ProxyPacUrl", "DnsOverHttpsMode", "QuicAllowed"):
                    cmds.append(f'reg delete "{hive}\\{browser}" /v {value} /f')
        for basename in desktop_ai_firewall_basenames():
            for proto in ("TCP", "UDP"):
                cmds.append(
                    f'netsh advfirewall firewall delete rule name="YP-Raksha desktop {basename} {proto}443"'
                )
    t_out = 2 if fast else 4
    flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)) if sys.platform == "win32" else 0
    for cmd in cmds:
        try:
            subprocess.run(
                cmd,
                shell=True,
                check=False,
                capture_output=True,
                timeout=t_out,
                stdin=subprocess.DEVNULL,
                creationflags=flags,
            )
        except Exception:
            pass
    _notify_wininet_settings_changed()


def _report_tamper_urls(backend: str) -> list[str]:
    base = (backend or "").rstrip("/")
    if not base:
        return []
    return [
        f"{base}/api/browser-ai/agents/report-tamper",
    ]


def start_orphan_proxy_failsafe(parent_pid: int | None = None, agent_id: str = "") -> None:
    """Detach a watcher that clears PAC/proxy the instant this Guard PID disappears."""
    pid = int(parent_pid or os.getpid())
    flag = _failsafe_flag_path()
    try:
        os.makedirs(os.path.dirname(flag), exist_ok=True)
        with open(flag, "w", encoding="utf-8") as f:
            f.write(str(pid))
    except Exception:
        pass

    write_failsafe_contact(agent_id)

    if IS_WIN:
        _start_windows_failsafe(pid, flag)
    elif IS_MAC:
        _start_macos_failsafe(pid, flag)
    else:
        return


def _start_windows_failsafe(pid: int, flag: str) -> None:
    from guard_platform import data_dir

    data = data_dir().replace("'", "''")
    flag_ps = flag.replace("'", "''")
    auth_marker = os.path.join(data_dir(), "authorized_uninstall.flag").replace("'", "''")
    tamper_path = os.path.join(data_dir(), "tamper.flag").replace("'", "''")
    contact_path = _failsafe_contact_path().replace("'", "''")
    upd_marker = os.path.join(data_dir(), "update_in_progress.flag").replace("'", "''")
    _ps_app_list = ",".join(
        "'" + str(b).replace("'", "''") + "'" for b in desktop_ai_firewall_basenames()
    )
    # Order matters:
    # 1) Wait for parent PID to die
    # 2) If authorized_uninstall.flag → clean exit (NO Tampered) — key / website uninstall
    # 3) If update_in_progress.flag → exit (autoupdate restart)
    # 4) If a new Guard already started → exit (KeepAlive / Start Menu restart)
    # 5) Else strip dead PAC + write tamper.flag + POST report-tamper
    # Settle ~20s like macOS — short waits false-fired on every brief restart and
    # looked like Guard "auto-uninstalled" after offline/crash blips.
    ps = (
        "$ErrorActionPreference = 'SilentlyContinue'\n"
        f"$ppid = {pid}\n"
        f"$flag = '{flag_ps}'\n"
        f"$auth = '{auth_marker}'\n"
        f"$tamper = '{tamper_path}'\n"
        f"$contact = '{contact_path}'\n"
        f"$upd = '{upd_marker}'\n"
        f"$dataDir = '{data}'\n"
        "while ($true) {\n"
        "  if (-not (Get-Process -Id $ppid -ErrorAction SilentlyContinue)) { break }\n"
        "  Start-Sleep -Milliseconds 400\n"
        "}\n"
        # Authorized uninstall (key OR website) — never mark Tampered
        "if (Test-Path -LiteralPath $auth) {\n"
        "  Remove-Item -Force -ErrorAction SilentlyContinue $auth\n"
        "  Remove-Item -Force -ErrorAction SilentlyContinue $flag\n"
        "  exit 0\n"
        "}\n"
        # Autoupdate / package replace — never strip PAC / never Tamper
        "if (Test-Path -LiteralPath $upd) {\n"
        "  Remove-Item -Force -ErrorAction SilentlyContinue $flag\n"
        "  exit 0\n"
        "}\n"
        # New Guard may have already started — never strip its live PAC / never Tamper
        "if (Get-Process -Name 'YP_Raksha','Gateway_Guard' -ErrorAction SilentlyContinue) {\n"
        "  Remove-Item -Force -ErrorAction SilentlyContinue $flag\n"
        "  exit 0\n"
        "}\n"
        # Settle for autostart / update relaunch (parity with macOS 20s window)
        "for ($i = 0; $i -lt 40; $i++) {\n"
        "  Start-Sleep -Milliseconds 500\n"
        "  if (Test-Path -LiteralPath $auth) {\n"
        "    Remove-Item -Force -ErrorAction SilentlyContinue $auth\n"
        "    Remove-Item -Force -ErrorAction SilentlyContinue $flag\n"
        "    exit 0\n"
        "  }\n"
        "  if (Test-Path -LiteralPath $upd) {\n"
        "    Remove-Item -Force -ErrorAction SilentlyContinue $flag\n"
        "    exit 0\n"
        "  }\n"
        "  if (Get-Process -Name 'YP_Raksha','Gateway_Guard' -ErrorAction SilentlyContinue) {\n"
        "    Remove-Item -Force -ErrorAction SilentlyContinue $flag\n"
        "    exit 0\n"
        "  }\n"
        "}\n"
        # Unauthorized kill / remove → Tampered
        "try {\n"
        "  'Unauthorized process kill / remove attempt' | Set-Content -LiteralPath $tamper -Encoding UTF8\n"
        "} catch {}\n"
        "try {\n"
        "  if (Test-Path -LiteralPath $contact) {\n"
        "    $c = Get-Content -LiteralPath $contact -Raw | ConvertFrom-Json\n"
        "    $url = [string]$c.backend_url\n"
        "    $aid = [string]$c.agent_id\n"
        "    $sec = [string]$c.guard_secret\n"
        "    if ($url -and $aid) {\n"
        "      $body = @{ agent_id = $aid; detail = 'Unauthorized process kill / remove attempt' } | ConvertTo-Json -Compress\n"
        "      $headers = @{}\n"
        "      if ($sec) { $headers['X-Gateway-Guard-Secret'] = $sec; $headers['X-Guard-Secret'] = $sec }\n"
        "      Invoke-RestMethod -Method Post -Uri ($url.TrimEnd('/') + '/api/browser-ai/agents/report-tamper') -Body $body -ContentType 'application/json' -Headers $headers -TimeoutSec 8 | Out-Null\n"
        "    }\n"
        "  }\n"
        "} catch {}\n"
        'reg add "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f | Out-Null\n'
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v AutoConfigURL /f | Out-Null\n'
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyServer /f | Out-Null\n'
        'reg delete "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings" /v ProxyOverride /f | Out-Null\n'
        'reg delete "HKCU\\Environment" /v HTTP_PROXY /f | Out-Null\n'
        'reg delete "HKCU\\Environment" /v HTTPS_PROXY /f | Out-Null\n'
        'reg delete "HKCU\\Environment" /v ALL_PROXY /f | Out-Null\n'
        "netsh winhttp reset proxy | Out-Null\n"
        "try {\n"
        "  Add-Type -Namespace YPRakshaFailsafe -Name Native -MemberDefinition @'\n"
        "    [DllImport(\"wininet.dll\", SetLastError=true)]\n"
        "    public static extern bool InternetSetOption(IntPtr h, int o, IntPtr b, int l);\n"
        "    [DllImport(\"user32.dll\", SetLastError=true, CharSet=CharSet.Unicode)]\n"
        "    public static extern IntPtr SendMessageTimeout(IntPtr h, uint m, UIntPtr w, string l, uint f, uint t, out UIntPtr r);\n"
        "'@ -ErrorAction SilentlyContinue\n"
        "  [YPRakshaFailsafe.Native]::InternetSetOption([IntPtr]::Zero, 39, [IntPtr]::Zero, 0) | Out-Null\n"
        "  [YPRakshaFailsafe.Native]::InternetSetOption([IntPtr]::Zero, 37, [IntPtr]::Zero, 0) | Out-Null\n"
        "  $r = [UIntPtr]::Zero\n"
        "  [YPRakshaFailsafe.Native]::SendMessageTimeout([IntPtr]0xFFFF, 0x1A, [UIntPtr]::Zero, 'Environment', 2, 1000, [ref]$r) | Out-Null\n"
        "} catch {}\n"
        "foreach ($hive in @('HKCU','HKLM')) {\n"
        "  foreach ($browser in @(\n"
        "    'Software\\Policies\\Google\\Chrome',\n"
        "    'Software\\Policies\\Microsoft\\Edge',\n"
        "    'Software\\Policies\\BraveSoftware\\Brave'\n"
        "  )) {\n"
        "    foreach ($v in @('ProxyMode','ProxyPacUrl','DnsOverHttpsMode','QuicAllowed')) {\n"
        '      reg delete "$hive\\$browser" /v $v /f | Out-Null\n'
        "    }\n"
        "  }\n"
        "}\n"
        f"foreach ($app in @({_ps_app_list})) {{\n"
        "  foreach ($p in @('TCP','UDP')) {\n"
        '    netsh advfirewall firewall delete rule name="YP-Raksha desktop $app ${p}443" | Out-Null\n'
        "  }\n"
        "}\n"
        "Remove-Item -Force -ErrorAction SilentlyContinue $flag\n"
    )
    try:
        creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)) | int(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-WindowStyle",
                "Hidden",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                ps,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            startupinfo=si,
            close_fds=True,
        )
        print(f"[Gateway Guard] Orphan PAC failsafe armed (Windows parent pid={pid}).")
    except Exception as exc:
        print(f"[Gateway Guard WARNING] Orphan PAC failsafe not started: {exc}")


def _start_macos_failsafe(pid: int, flag: str) -> None:
    """Detached bash watcher — survives kill of YP_Raksha; reports Tampered if Guard gone."""
    from guard_platform import data_dir

    data = data_dir()
    auth_marker = os.path.join(data, "authorized_uninstall.flag")
    tamper_path = os.path.join(data, "tamper.flag")
    contact_path = _failsafe_contact_path()
    script = textwrap.dedent(
        f"""\
        #!/bin/bash
        PPID_WATCH={pid}
        FLAG={_shell_quote(flag)}
        AUTH={_shell_quote(auth_marker)}
        TAMPER={_shell_quote(tamper_path)}
        CONTACT={_shell_quote(contact_path)}
        UPD={_shell_quote(os.path.join(data, "update_in_progress.flag"))}
        while kill -0 "$PPID_WATCH" 2>/dev/null; do
          sleep 0.4
        done
        # Package update (postinstall marker, < 3 min old) — not Tampered, keep PAC
        if [[ -f "$UPD" ]] && [[ -n "$(find "$UPD" -mmin -3 2>/dev/null)" ]]; then
          rm -f "$FLAG"
          exit 0
        fi
        # Authorized uninstall (key OR website) — no Tampered
        if [[ -f "$AUTH" ]]; then
          rm -f "$AUTH" "$FLAG"
          exit 0
        fi
        # Guard restarted (LaunchAgent KeepAlive / reinstall) — no Tampered
        if pgrep -f 'YP_Raksha.app/Contents/MacOS/YP_Raksha' >/dev/null 2>&1 \\
           || pgrep -x YP_Raksha >/dev/null 2>&1; then
          rm -f "$FLAG"
          exit 0
        fi
        # An update / KeepAlive restart can take several seconds (old Guard's mitm
        # teardown + launchd ThrottleInterval 5s). 0.8s was too short and wrote a
        # false "Tampered" on every package update. Give a successor up to 20s.
        for _ in $(seq 1 40); do
          sleep 0.5
          if [[ -f "$AUTH" ]]; then
            rm -f "$AUTH" "$FLAG"
            exit 0
          fi
          if [[ -f "$UPD" ]] && [[ -n "$(find "$UPD" -mmin -3 2>/dev/null)" ]]; then
            rm -f "$FLAG"
            exit 0
          fi
          if pgrep -f 'YP_Raksha.app/Contents/MacOS/YP_Raksha' >/dev/null 2>&1 \\
             || pgrep -x YP_Raksha >/dev/null 2>&1; then
            rm -f "$FLAG"
            exit 0
          fi
        done
        # Unauthorized kill / remove → Tampered
        printf '%s\\n' 'Unauthorized process kill / remove attempt' > "$TAMPER" 2>/dev/null || true
        if [[ -f "$CONTACT" ]]; then
          /usr/bin/python3 - "$CONTACT" <<'PY' 2>/dev/null || true
        import json, sys, urllib.request
        try:
            c = json.load(open(sys.argv[1], encoding="utf-8"))
            url = (c.get("backend_url") or "").rstrip("/")
            aid = (c.get("agent_id") or "").strip()
            sec = (c.get("guard_secret") or "").strip()
            if not url or not aid:
                raise SystemExit(0)
            body = json.dumps({{
                "agent_id": aid,
                "detail": "Unauthorized process kill / remove attempt",
            }}).encode("utf-8")
            req = urllib.request.Request(
                url + "/api/browser-ai/agents/report-tamper",
                data=body,
                headers={{
                    "Content-Type": "application/json",
                    **({{"X-Gateway-Guard-Secret": sec, "X-Guard-Secret": sec}} if sec else {{}}),
                }},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=8).read()
        except Exception:
            pass
        PY
        fi
        # Clear system Auto Proxy so browsers stay online
        while IFS= read -r svc; do
          [[ -n "$svc" ]] || continue
          networksetup -setautoproxystate "$svc" off >/dev/null 2>&1 || true
        done < <(networksetup -listallnetworkservices 2>/dev/null | tail -n +2)
        launchctl unsetenv HTTP_PROXY >/dev/null 2>&1 || true
        launchctl unsetenv HTTPS_PROXY >/dev/null 2>&1 || true
        rm -f "$FLAG"
        """
    )
    try:
        subprocess.Popen(
            ["/bin/bash", "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
        print(f"[Gateway Guard] Orphan PAC failsafe armed (macOS parent pid={pid}).")
    except Exception as exc:
        print(f"[Gateway Guard WARNING] macOS orphan failsafe not started: {exc}")


def _shell_quote(value: str) -> str:
    return "'" + str(value).replace("'", "'\"'\"'") + "'"
