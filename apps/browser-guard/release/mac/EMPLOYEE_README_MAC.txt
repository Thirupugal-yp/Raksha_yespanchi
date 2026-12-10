YP Raksha — macOS Employee Install Guide
========================================

Company server: (set SERVER_DOMAIN in .env — run sync_config_from_env.py)
(If IT gave you a different backend URL, use the config in this ZIP.)

INSTALL (turn ON)
-----------------
Preferred: if IT gave you YP_Raksha_Setup.pkg — double-click the .pkg and follow prompts.
  Allow any Keychain/admin prompts so the Guard certificate is trusted.

ZIP path:
1. Remove or disable conflicting web content filters if present
   (System Settings → Network → VPN & Filters → Filters)
2. Unzip YP_Raksha_macOS.zip — keep ALL files in one folder (do not move the .app separately)
3. Double-click Install_YP_Raksha.command
   - If macOS says it cannot be opened: Right-click → Open → Open
   - Or: System Settings → Privacy & Security → Open Anyway
4. Fully quit Safari / Chrome / Edge / Firefox / Brave (Cmd+Q), then reopen
5. Safari → Settings → Extensions → enable YP-Raksha
6. Chrome / Edge / Brave → Load unpacked:
     ~/Library/Application Support/Gateway/Guard/extension
7. Safari users: System Settings → iCloud → Private Relay → Off (required for corp intercept)
8. Desktop AI apps (optional): System Settings → Privacy & Security → Accessibility
   → enable YP Raksha. Prompt Enter/Send DLP is MitM-only — do NOT add Input Monitoring.
9. Open a monitored AI website / desktop app and send a test prompt
   Extension should show ACTIVE when YP_Raksha.app is running

Health check: http://127.0.0.1:18195/
  → proxy_port must be OK (not FAIL).
  → If FAIL: Turn Off then Turn On, or reopen /Applications/YP_Raksha.app, wait 10s, refresh.
Logs: ~/Library/Application Support/Gateway/Guard/gateway_guard.log

Full install guide: INSTALL_MACOS.txt (included in this ZIP)

What it does
------------
- Connects to the company Gateway backend for rules & target websites
- Runs a local proxy on this Mac only (127.0.0.1:18103)
- Prompt / Enter / Send DLP is MitM-only (fast); Input Monitoring is NOT required
- Sets system Auto Proxy URL (PAC) — same idea as Windows
- Starts again at login (LaunchAgent KeepAlive) — like Windows Task Scheduler
- Extension talks to the agent on localhost (same as Windows EXE)
- Does NOT need Docker or direct database access

TURN OFF (keep installed)
-------------------------
1. Double-click Turn_Off_YP_Raksha.command
2. Extension shows OFF — Turn On with Turn_On_YP_Raksha.command

TURN OFF / UNINSTALL (remove app)
---------------------------------
1. Double-click Uninstall_YP_Raksha.command (in this ZIP)
   - If blocked: Right-click → Open → Open
2. Enter the company uninstall key from IT (Browser AI → Setup)
3. Wait for the success dialog — Guard stops, proxy/PAC cleared, app removed
4. Fully quit and reopen browsers (Cmd+Q)

Full uninstall guide: UNINSTALL_MACOS.txt (included in this ZIP)

Same key rule as Windows. Leave blank only if IT disabled the key requirement.

Admin remote uninstall from Browser AI also turns Guard OFF on the next heartbeat
(no employee key) — same as Windows.
