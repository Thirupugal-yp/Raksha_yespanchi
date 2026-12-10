@echo off
setlocal EnableExtensions EnableDelayedExpansion

rem Employee laptop: NEVER show a console. Re-enter hidden via VBS / EXE flags.
if /I "%~1"=="__SILENT__" goto :MAIN
if exist "%~dp0run_hidden.vbs" (
  wscript //B //Nologo "%~dp0run_hidden.vbs" "%~f0" __SILENT__
  exit /b 0
)
powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList @('/d','/q','/c','\"\"%~f0\"\" __SILENT__') -WindowStyle Hidden" >nul 2>&1
exit /b 0

:MAIN
shift

rem Elevate silently (UAC yes/no only — no black cmd window).
net session >nul 2>&1
if %errorLevel% neq 0 (
  powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList @('/d','/q','/c','\"\"%~f0\"\" __SILENT__') -Verb RunAs -WindowStyle Hidden" >nul 2>&1
  exit /b 0
)

set "PAC_URL="
for %%C in (
    "%LOCALAPPDATA%\Programs\YP Raksha\gateway_guard_config.json"
    "%LOCALAPPDATA%\Gateway\Guard\gateway_guard_config.json"
    "%~dp0gateway_guard_config.json"
) do (
    if not defined PAC_URL if exist "%%~C" (
        for /f "usebackq delims=" %%P in (`powershell -NoProfile -WindowStyle Hidden -Command "$j=Get-Content -Raw '%%~C' | ConvertFrom-Json; $h=[string]$j.pac_http_host; if(-not $h){$h=[string]$j.listen_host}; if(-not $h){$h='127.0.0.1'}; $p=[string]$j.pac_http_port; if($p){Write-Output ('http://'+$h.Trim() + ':' + $p.Trim() + '/proxy.pac')}"`) do set "PAC_URL=http://127.0.0.1:18195/proxy.pac"
    )
)
if not defined PAC_URL (
    powershell -NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('pac_http_port missing in gateway_guard_config.json','YP Raksha',0,16)" >nul 2>&1
    exit /b 1
)

schtasks /Change /TN "YP_Raksha_Guard" /Enable >nul 2>&1
schtasks /Run /TN "YP_Raksha_Guard" >nul 2>&1

tasklist /FI "IMAGENAME eq YP_Raksha.exe" 2>nul | find /I /N "YP_Raksha.exe" >nul 2>&1
if %errorLevel% neq 0 (
    if exist "%LOCALAPPDATA%\Programs\YP Raksha\YP_Raksha.exe" (
        start "" "%LOCALAPPDATA%\Programs\YP Raksha\YP_Raksha.exe"
    ) else if exist "%~dp0YP_Raksha.exe" (
        start "" "%~dp0YP_Raksha.exe"
    )
)

rem PAC-only (ProxyEnable=0). Hard ProxyServer has no DIRECT fallback and breaks
rem Cursor/Claude when MitM is down — Guard agent arms HTTP_PROXY only while listening.
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /t REG_SZ /d "%PAC_URL%" /f >nul 2>&1
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1
reg add "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /t REG_SZ /d "%PAC_URL%" /f >nul 2>&1
reg add "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg delete "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1

for /f "tokens=2" %%i in ('whoami /user /fo table /nh 2^>nul') do set "USER_SID=%%i"
if defined USER_SID (
    reg add "HKU\%USER_SID%\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /t REG_SZ /d "%PAC_URL%" /f >nul 2>&1
    reg add "HKU\%USER_SID%\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
    reg delete "HKU\%USER_SID%\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1
)

powershell -NoProfile -WindowStyle Hidden -Command "try { Add-Type -Namespace YPOn -Name N -MemberDefinition '[DllImport(\"wininet.dll\")] public static extern bool InternetSetOption(System.IntPtr h,int o,System.IntPtr b,int l);'; [YPOn.N]::InternetSetOption([IntPtr]::Zero,39,[IntPtr]::Zero,0)|Out-Null; [YPOn.N]::InternetSetOption([IntPtr]::Zero,37,[IntPtr]::Zero,0)|Out-Null } catch {}" >nul 2>&1

powershell -NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('YP Raksha Guard is ON.`nBrowsers and desktop AI apps are protected.','YP Raksha',0,64)" >nul 2>&1
exit /b 0
