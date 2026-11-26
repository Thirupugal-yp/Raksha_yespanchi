@echo off
setlocal EnableExtensions

rem Employee laptop: NEVER show a console for key uninstall.
if /I "%~1"=="__SILENT__" goto :MAIN
if exist "%~dp0run_hidden.vbs" (
  wscript //B //Nologo "%~dp0run_hidden.vbs" "%~f0" __SILENT__ %*
  exit /b 0
)
powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList @('/d','/q','/c','\"\"%~f0\"\" __SILENT__') -WindowStyle Hidden" >nul 2>&1
exit /b 0

:MAIN
shift

call :WIPE_PROXY_FAST

set "GUARD_EXE="
for %%F in (
    "%LOCALAPPDATA%\Programs\YP Raksha\YP_Raksha.exe"
    "%LOCALAPPDATA%\Programs\YP\Raksha\YP_Raksha.exe"
    "%LOCALAPPDATA%\YP\Raksha\YP_Raksha.exe"
    "%LOCALAPPDATA%\Programs\Gateway\Guard\YP_Raksha.exe"
    "%LOCALAPPDATA%\Programs\Gateway\Guard\Gateway_Guard.exe"
    "%~dp0YP_Raksha.exe"
    "%~dp0portable\YP_Raksha.exe"
    "%~dp0Gateway_Guard.exe"
    "%~dp0portable\Gateway_Guard.exe"
) do (
    if exist "%%~F" (
        if not defined GUARD_EXE set "GUARD_EXE=%%~F"
    )
)

if not defined GUARD_EXE goto :CLEANUP

rem Launch Guard uninstall with ZERO visible console (key prompt is a WinForms dialog only).
set "EXIT_CODE=1"
if "%~1"=="" (
    powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command " $p = Start-Process -FilePath '%GUARD_EXE%' -ArgumentList '--uninstall-prompt' -WorkingDirectory '%~dp0' -WindowStyle Hidden -Wait -PassThru; if ($null -eq $p) { exit 1 }; exit $p.ExitCode " >nul 2>&1
) else (
    powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command " $p = Start-Process -FilePath '%GUARD_EXE%' -ArgumentList @('--uninstall', '%~1') -WorkingDirectory '%~dp0' -WindowStyle Hidden -Wait -PassThru; if ($null -eq $p) { exit 1 }; exit $p.ExitCode " >nul 2>&1
)
set EXIT_CODE=%ERRORLEVEL%

call :WIPE_PROXY_FAST

if not "%EXIT_CODE%"=="0" (
    exit /b %EXIT_CODE%
)

:CLEANUP
call :WIPE_PROXY_FULL
reg delete "HKCU\Software\Policies\Google\Chrome\ExtensionInstallForcelist" /f >nul 2>&1
reg delete "HKCU\Software\Policies\Google\Chrome\ExtensionSettings" /f >nul 2>&1
reg delete "HKCU\Software\Policies\Google\Chrome\ExtensionInstallSources" /f >nul 2>&1
reg delete "HKCU\Software\Policies\Microsoft\Edge\ExtensionInstallForcelist" /f >nul 2>&1
reg delete "HKCU\Software\Policies\Microsoft\Edge\ExtensionSettings" /f >nul 2>&1
reg delete "HKCU\Software\Policies\Microsoft\Edge\ExtensionInstallSources" /f >nul 2>&1
reg delete "HKCU\Software\Policies\BraveSoftware\Brave\ExtensionInstallForcelist" /f >nul 2>&1
reg delete "HKCU\Software\Policies\BraveSoftware\Brave\ExtensionSettings" /f >nul 2>&1
reg delete "HKCU\Software\Policies\Mozilla\Firefox\ExtensionSettings" /f >nul 2>&1
reg delete "HKLM\Software\Policies\Google\Chrome\ExtensionInstallForcelist" /f >nul 2>&1
reg delete "HKLM\Software\Policies\Google\Chrome\ExtensionSettings" /f >nul 2>&1
reg delete "HKLM\Software\Policies\Microsoft\Edge\ExtensionInstallForcelist" /f >nul 2>&1
reg delete "HKLM\Software\Policies\Microsoft\Edge\ExtensionSettings" /f >nul 2>&1
reg delete "HKLM\Software\Policies\BraveSoftware\Brave\ExtensionInstallForcelist" /f >nul 2>&1
reg delete "HKLM\Software\Policies\BraveSoftware\Brave\ExtensionSettings" /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F3C2A91-6B4E-4D2F-9A71-A1B2C3D4E5F6}" /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\{9A4D3B02-7C5F-5E3A-0B82-B2C3D4E5F6A7}" /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "YP_Raksha" /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "Gateway_Guard" /f >nul 2>&1
for %%P in (chatgpt.exe claude.exe gemini.exe googlegemini.exe copilot.exe deepseek.exe perplexity.exe) do (
    netsh advfirewall firewall delete rule name="YP-Raksha desktop %%P TCP443" >nul 2>&1
    netsh advfirewall firewall delete rule name="YP-Raksha desktop %%P UDP443" >nul 2>&1
)
exit /b 0

:WIPE_PROXY_FAST
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyOverride /f >nul 2>&1
netsh winhttp reset proxy >nul 2>&1
exit /b 0

:WIPE_PROXY_FULL
call :WIPE_PROXY_FAST
for %%H in (HKCU HKLM) do (
    for %%B in (
        "Software\Policies\Google\Chrome"
        "Software\Policies\Microsoft\Edge"
        "Software\Policies\BraveSoftware\Brave"
    ) do (
        for %%V in (ProxyMode ProxyPacUrl DnsOverHttpsMode QuicAllowed) do (
            reg delete "%%H\%%~B" /v %%V /f >nul 2>&1
        )
    )
)
exit /b 0
