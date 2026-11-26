@echo off
setlocal EnableExtensions EnableDelayedExpansion

rem Employee laptop: NEVER show a console.
if /I "%~1"=="__SILENT__" goto :MAIN
if exist "%~dp0run_hidden.vbs" (
  wscript //B //Nologo "%~dp0run_hidden.vbs" "%~f0" __SILENT__
  exit /b 0
)
powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList @('/d','/q','/c','\"\"%~f0\"\" __SILENT__') -WindowStyle Hidden" >nul 2>&1
exit /b 0

:MAIN
shift

net session >nul 2>&1
if %errorLevel% neq 0 (
  powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'cmd.exe' -ArgumentList @('/d','/q','/c','\"\"%~f0\"\" __SILENT__') -Verb RunAs -WindowStyle Hidden" >nul 2>&1
  exit /b 0
)

set "GUARD_BASE="
for %%C in (
    "%LOCALAPPDATA%\Programs\YP Raksha\gateway_guard_config.json"
    "%LOCALAPPDATA%\Gateway\Guard\gateway_guard_config.json"
    "%~dp0gateway_guard_config.json"
) do (
    if not defined GUARD_BASE if exist "%%~C" (
        for /f "usebackq delims=" %%P in (`powershell -NoProfile -WindowStyle Hidden -Command "$j=Get-Content -Raw '%%~C' | ConvertFrom-Json; $h=[string]$j.pac_http_host; if(-not $h){$h=[string]$j.listen_host}; if(-not $h){$h='127.0.0.1'}; $p=[string]$j.pac_http_port; if($p){Write-Output ('http://'+$h.Trim() + ':' + $p.Trim())}"`) do set "GUARD_BASE=%%P"
    )
)

if defined GUARD_BASE (
    powershell -NoProfile -WindowStyle Hidden -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 '%GUARD_BASE%/extension/agent-off' | Out-Null } catch {}" >nul 2>&1
)

reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyOverride /f >nul 2>&1
reg add "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg delete "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /f >nul 2>&1
reg delete "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1
netsh winhttp reset proxy >nul 2>&1
powershell -NoProfile -WindowStyle Hidden -Command "try { Add-Type -Namespace YPOff -Name N -MemberDefinition '[DllImport(\"wininet.dll\")] public static extern bool InternetSetOption(System.IntPtr h,int o,System.IntPtr b,int l);'; [YPOff.N]::InternetSetOption([IntPtr]::Zero,39,[IntPtr]::Zero,0)|Out-Null; [YPOff.N]::InternetSetOption([IntPtr]::Zero,37,[IntPtr]::Zero,0)|Out-Null } catch {}" >nul 2>&1

schtasks /Change /TN "YP_Raksha_Guard" /Disable >nul 2>&1
schtasks /End /TN "YP_Raksha_Guard" >nul 2>&1
taskkill /F /T /IM YP_Raksha.exe >nul 2>&1
taskkill /F /T /IM Gateway_Guard.exe >nul 2>&1

reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /f >nul 2>&1
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1
reg add "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
reg delete "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /f >nul 2>&1
reg delete "HKLM\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1

for /f "tokens=2" %%i in ('whoami /user /fo table /nh 2^>nul') do set "USER_SID=%%i"
if defined USER_SID (
    reg add "HKU\%USER_SID%\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyEnable /t REG_DWORD /d 0 /f >nul 2>&1
    reg delete "HKU\%USER_SID%\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v AutoConfigURL /f >nul 2>&1
    reg delete "HKU\%USER_SID%\Software\Microsoft\Windows\CurrentVersion\Internet Settings" /v ProxyServer /f >nul 2>&1
)

for %%R in ("HKCU" "HKLM" "HKU\%USER_SID%") do (
    for %%P in (
        "Software\Policies\Google\Chrome"
        "Software\Policies\Google\Chrome Beta"
        "Software\Policies\Google\Chrome Dev"
        "Software\Policies\Microsoft\Edge"
        "Software\Policies\Microsoft\Edge Beta"
        "Software\Policies\BraveSoftware\Brave"
        "Software\Policies\Opera Software\Opera"
        "Software\Google\Chrome"
        "Software\Microsoft\Edge"
    ) do (
        reg delete "%%~R\%%~P" /v ProxyMode /f >nul 2>&1
        reg delete "%%~R\%%~P" /v ProxyPacUrl /f >nul 2>&1
        reg delete "%%~R\%%~P" /v ProxyServer /f >nul 2>&1
        reg delete "%%~R\%%~P" /v ProxyBypassList /f >nul 2>&1
        reg delete "%%~R\%%~P" /v DnsOverHttpsMode /f >nul 2>&1
        reg delete "%%~R\%%~P" /v QuicAllowed /f >nul 2>&1
    )
)

if exist "%LOCALAPPDATA%\Gateway\Guard\chrome_storage_cache.json" del /f /q "%LOCALAPPDATA%\Gateway\Guard\chrome_storage_cache.json" >nul 2>&1
if exist "%LOCALAPPDATA%\Gateway\Guard\targets_cache.json" del /f /q "%LOCALAPPDATA%\Gateway\Guard\targets_cache.json" >nul 2>&1
if exist "%LOCALAPPDATA%\Gateway\Guard\rules_cache.json" del /f /q "%LOCALAPPDATA%\Gateway\Guard\rules_cache.json" >nul 2>&1
if exist "%LOCALAPPDATA%\Gateway\Guard\recent_extension_evals.json" del /f /q "%LOCALAPPDATA%\Gateway\Guard\recent_extension_evals.json" >nul 2>&1
if exist "%LOCALAPPDATA%\Gateway\Guard\proxy.pac" del /f /q "%LOCALAPPDATA%\Gateway\Guard\proxy.pac" >nul 2>&1

reg delete "HKCU\Environment" /v NODE_EXTRA_CA_CERTS /f >nul 2>&1
reg delete "HKCU\Environment" /v REQUESTS_CA_BUNDLE /f >nul 2>&1
reg delete "HKCU\Environment" /v SSL_CERT_FILE /f >nul 2>&1
reg delete "HKCU\Environment" /v CURL_CA_BUNDLE /f >nul 2>&1
rem Dead HTTP_PROXY to 127.0.0.1:18103 breaks Cursor/Claude/all apps (proxyconnect ECONNREFUSED).
reg delete "HKCU\Environment" /v HTTP_PROXY /f >nul 2>&1
reg delete "HKCU\Environment" /v HTTPS_PROXY /f >nul 2>&1
reg delete "HKCU\Environment" /v ALL_PROXY /f >nul 2>&1

powershell -NoProfile -WindowStyle Hidden -Command "try { Add-Type -Namespace YPOff2 -Name N -MemberDefinition '[DllImport(\"wininet.dll\")] public static extern bool InternetSetOption(System.IntPtr h,int o,System.IntPtr b,int l);'; [YPOff2.N]::InternetSetOption([IntPtr]::Zero,39,[IntPtr]::Zero,0)|Out-Null; [YPOff2.N]::InternetSetOption([IntPtr]::Zero,37,[IntPtr]::Zero,0)|Out-Null } catch {}" >nul 2>&1

powershell -NoProfile -WindowStyle Hidden -Command "Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show('YP Raksha Guard is OFF.`nBrowsers connect directly (no proxy).','YP Raksha',0,64)" >nul 2>&1
exit /b 0
