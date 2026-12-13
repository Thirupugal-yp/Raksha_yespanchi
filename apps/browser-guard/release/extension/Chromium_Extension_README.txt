YP Raksha — Chrome / Edge / Brave extension (macOS)
===================================================

Same unpacked extension as Windows. Agent must be running
(http://127.0.0.1:18195) so the popup can connect.

After Install_YP_Raksha.command
------------------------------
1. Fully quit Chrome / Edge / Brave (Cmd+Q).
2. Open the browser → Extensions → turn on Developer mode.
3. Click "Load unpacked".
4. Select:
     ~/Library/Application Support/Gateway/Guard/extension
   (or the "extension" folder inside this ZIP if you have not run Install yet)
5. Pin YP-Raksha. Popup should show SEARCHING → ACTIVE when YP_Raksha.app is on.
6. Turn Off (Turn_Off_YP_Raksha.command) → popup shows clear OFF.
7. Turn On (Turn_On_YP_Raksha.command) → reconnects automatically.

Safari users: see Safari_Extension_README.txt (enable under Safari → Settings → Extensions).

Health: http://127.0.0.1:18195/
