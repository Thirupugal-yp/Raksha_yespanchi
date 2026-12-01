YP Raksha — Chrome / Edge / Brave / Opera extension
===================================================

Packages in this folder
-----------------------
  yp-raksha.crx     Signed Chromium package (preferred when policy allows CRX)
  yp-raksha.zip     Store / zip package (same files as unpacked)
  yp-raksha/        Unpacked folder — use with "Load unpacked"
  Unpacked_Extension_Chrome_Edge_Brave.zip
                    Zip of the unpacked folder (same contents as yp-raksha/)

Agent must be running (http://127.0.0.1:18196) so the popup can connect.

Load unpacked (recommended for testing / Mac)
---------------------------------------------
1. Fully quit Chrome / Edge / Brave (Cmd+Q / close all windows).
2. Open the browser → Extensions → turn on Developer mode.
3. Click "Load unpacked".
4. Select this folder:
     release/extension/yp-raksha
   Or after install:
     ~/Library/Application Support/Gateway/Guard/guard_extension
5. Pin YP-Raksha. Popup should show SEARCHING → ACTIVE when YP_Raksha.app is on.
6. After any extension rebuild: reload the extension, then fully close and reopen
   every ChatGPT / Gemini / DeepSeek / Copilot tab (old tabs keep a stale page_hook).

Safari users: see Safari_Extension_README.txt (Safari → Settings → Extensions).

Health: http://127.0.0.1:18196/
