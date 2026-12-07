<!--
Document: YP-Raksha User Manual
Product: YP-Raksha
Version: 1.5
Audience: End users and employees using Browser Guard
-->

# YP-Raksha User Manual

## Table of Contents

1. [What YP-Raksha is for you](#1-what-yp-raksha-is-for-you)
2. [How to log in (step-by-step)](#2-how-to-log-in-step-by-step)
3. [What you see after login](#3-what-you-see-after-login)
4. [Using Prompt Repository — day-to-day how-to](#4-using-prompt-repository--day-to-day-how-to)
5. [Creating prompts and folders (when permitted)](#5-creating-prompts-and-folders-when-permitted)
6. [Skills Repository (when granted)](#6-skills-repository-when-granted)
7. [Using your Virtual Key with the API](#7-using-your-virtual-key-with-the-api)
8. [MCP authentication in the browser](#8-mcp-authentication-in-the-browser)
9. [Browser Guard install on Windows](#9-browser-guard-install-on-windows)
10. [Browser Guard install on macOS](#10-browser-guard-install-on-macos)
11. [Viewing logs (when IT granted access)](#11-viewing-logs-when-it-granted-access)
12. [FAQ and how to get help](#12-faq-and-how-to-get-help)

---

## 1. What YP-Raksha is for you

YP-Raksha is how your organization gives you **approved, logged, policy-controlled access** to artificial intelligence. You sign in once to a company workspace instead of using personal AI accounts or embedding secret keys in your own tools.

As an employee, you typically use YP-Raksha in one or more of these ways:

| What you use | What it does for you |
|--------------|----------------------|
| **Prompt Repository** | Run company-approved prompt templates in a browser playground with the models and keys IT allows. |
| **Skills Repository** | Browse curated agent skills and attach them to playground runs (only if IT granted access). |
| **Virtual key** | Call the same OpenAI-style APIs your developers know, through the company gateway, with budgets and guardrails applied. |
| **MCP authentication** | Approve tool connections when an IDE or agent opens a browser consent page. |
| **Browser Guard** | A small desktop app on your laptop that enforces data-loss prevention when you use public AI websites in the browser. |

You do **not** operate servers or change global policy. Your job is to sign in with company credentials, use only approved paths for AI work, protect virtual keys like passwords, and install Browser Guard when IT requires it.

---

## 2. How to log in (step-by-step)

IT gives you a **workspace URL** (for example `https://raksha.yourcompany.com`). All steps below use that host; append paths such as `/login` as shown.

### 2.1 Normal sign-in

1. Open your web browser (Chrome, Edge, Firefox, or Safari).
2. Go to **`/login`** on your workspace URL (example: `https://raksha.yourcompany.com/login`).
3. On the **Sign In** screen, in the **Username** field, type your **username or email** (placeholder: *Username or email*).
4. In the **Password** field, type your password (placeholder: *Enter your password*).
5. Click **Sign In** (or press Enter while focus is in the form).

**What happens next**

- If sign-in succeeds and your password is **not** temporary, the browser opens the workspace (see Section 3).
- If your organization uses single sign-on, you may see an extra corporate login or MFA step **before** YP-Raksha opens—complete those prompts as you normally would for company apps.
- If you see an error, read the message on screen (wrong password, locked account, etc.) and use Section 12 or contact IT.

### 2.2 First login with a temporary password

Some accounts are created with a **temporary password** you must change immediately.

1. Complete steps 1–5 in Section 2.1 with the temporary password IT sent you.
2. The page title changes to **Set New Password** with the note that you signed in with a temporary password.
3. In **New Password**, enter a password that meets your organization’s rules (length, complexity—shown on screen if validation fails).
4. In **Confirm New Password**, type the same password again.
5. Click **Set Password & Continue**.
6. After success, you are taken into the workspace (Section 3).

### 2.3 Forgot password (OTP flow)

Use this when you know your username but not your password.

1. On **Sign In**, click **Forgot password?** (under the Password field).
2. The heading becomes **Forgot Password**.
3. In **Email Address or Username**, enter the email or username registered on your account.
4. Click **Send Verification Code**.
5. Check your corporate email for the one-time code. If you do not receive it within a few minutes, wait for the **Resend Code** cooldown on screen, then click **Resend Code** if needed.
6. The screen advances to **Reset Password**.
7. In **Verification OTP Code**, type the **6-digit code** from email.
8. Click **Verify Code**. When verified, you see **Verified** next to the field.
9. Enter **New Password** and **Confirm New Password**.
10. Click **Update Password**.
11. Click **Back to Sign In** if needed, then sign in with your new password (Section 2.1).

**Notes**

- If the account is **temporarily locked**, the button may show **Try again in …** and forgot-password actions are blocked until the countdown ends.
- To start over, click **Back to Sign In** or **Back to forgot password** at the top of the form.

### 2.4 Forgot username (optional)

1. On **Sign In**, click **Forgot your username?** at the bottom of the form.
2. On **Forgot Username**, enter your registered **Email Address**.
3. Click **Retrieve Username**.
4. Check email for your username, then use **Back to Sign In** and sign in (Section 2.1).

### 2.5 Logout

1. In the workspace, open the **sidebar** on the left (collapse/expand chevron if the sidebar is hidden).
2. Scroll to the bottom of the sidebar to your user area.
3. Click **Logout**.
4. You return to the login page. For a clean session on a shared PC, close the browser tab after logout.

---

## 3. What you see after login

### 3.1 Where you land

For most employees with the standard **user** role, the home page is **Prompt Repository**:

- URL path: **`/workspace/prompt-repo`**
- Sidebar label: **Prompt Repository**

That is your daily starting point for chatting with approved prompts.

### 3.2 What appears in the sidebar

Typical employees see **only Prompt Repository** in the sidebar unless IT assigned extra **Workspace Access** on your account.

You might also see sections such as **Skills Repository**, **Observability**, or **Browser AI** if your admin granted them. If a menu item is **missing**, you were not given that section—do not assume you can open it by typing a URL; access may be denied.

Administrators and specialized roles may see **Governance**, **Models**, **MCP Gateway**, **Guardrails**, **Settings**, and more. This manual focuses on employee workflows; configuration is handled by IT using the Administrator Manual.

### 3.3 Bookmarks and deep links

If IT shared a direct link (for example to a specific prompt or log view), it works only when you are signed in **and** your account has access to that area. Otherwise you may see an error or be redirected to Prompt Repository.

---

## 4. Using Prompt Repository — day-to-day how-to

Prompt Repository is where you **select an approved template**, adjust run settings if allowed, and **chat in the playground**. Path: **`/workspace/prompt-repo`**.

### 4.1 Member view: open a prompt and use the playground

Most users are **members**: they run prompts an admin assigned, without editing the template library.

1. Sign in and confirm you are on **Prompt Repository** (sidebar).
2. In the left sidebar panel, find the section titled **Your prompts**.
3. Expand folder names (click the folder row) until you see prompt names listed.
4. Click the **prompt** you need. The main area opens the **playground** for that template.
5. If the center of the screen says **Select a prompt from Your prompts in the sidebar**, no prompt is selected yet—repeat step 4.

### 4.2 Start a new chat or resume history

Each prompt keeps separate chat threads.

**New conversation**

1. With a prompt selected, in the left chat column, click **New Chat**.
2. The message area clears for a fresh thread tied to that prompt.

**Resume an old conversation**

1. With the same prompt selected, open **Chat History** in the left column (section header **Chat History** with your past threads listed below).
2. Click the thread you want. Earlier messages load in the playground.

### 4.3 Settings panel: virtual key, model, and skill

Before the model answers, you must have a valid **key** and **model** selected (the send area will tell you if something is missing).

1. In the playground header bar, click the **Settings** control (tooltip: **Show Settings panel**).
2. The right side opens **Settings & Keys**.
3. **Virtual key** (most employees): Open the virtual key dropdown and choose the key IT assigned to you. If only one key exists, it may already be selected.
4. **Model**: Under parameters, choose the **provider** and **model** your company allows for that key. If a model is greyed out or missing, you do not have entitlement—ask IT.
5. **Skill** (optional): If you see **Active skill**, pick a skill from the list. Skills inject extra instructions for this run only (see Section 6). If there is no skill dropdown, none are configured for your role or prompt.
6. Adjust other parameters (temperature, max tokens, etc.) only if your policy allows; when unsure, leave defaults.
7. To hide the panel, click **Hide Settings panel** (same control as step 1).

If you see a toast **Virtual Key or API Key Required**, return to Settings and select a real virtual key—not an empty or preview-only state—and a model.

### 4.4 Send messages and stop streaming

1. Click in the message box at the bottom of the playground.
2. Type your question or input for the template.
3. Send the message using either method:
   - Click the **Send** button (tooltip: **Send (Enter)**), or
   - Press **Enter** on your keyboard (unless your organization documented a different shortcut for new lines).
4. While the model is still typing (**streaming**), you can click **Stop** (aria-label **Stop**) to cancel the rest of the response.
5. Continue the conversation by sending more messages in the same thread.

Playground usage is logged and may count against organizational budgets. Avoid huge paste-ins of confidential data unless policy allows; Browser Guard and gateway guardrails may block or redact sensitive content.

### 4.5 When you see “No prompts available”

If the main area shows **No prompts available** and **Your prompts** says **No prompts assigned. Ask your admin to allow prompt repositories on your user**:

1. You are signed in correctly, but no prompt repository folders are linked to your account yet.
2. Contact your manager or IT and ask them to assign repositories under **Governance → Users**:
   - IT opens **`/workspace/governance/users`**, edits your user, and sets **Allowed Prompt Repositories (Optional)** to the folders you need.
3. After IT saves changes, click **Logout**, sign in again, and reopen **Prompt Repository**. Your prompts should appear under **Your prompts**.

---

## 5. Creating prompts and folders (when permitted)

Some users have **operator** or **author** rights inside Prompt Repository (not just member run-only access). If you do **not** see the buttons below, skip this section—you are a member only.

### 5.1 Create a new folder

1. Go to **Prompt Repository**.
2. In the library sidebar (folder tree), use the actions menu or **New Folder** (exact placement depends on your view—look for **New Folder** near the tree header).
3. Enter a folder name and confirm. The new folder appears in the tree.

### 5.2 Create a new prompt

1. Select the folder where the prompt should live.
2. Click **New Prompt**.
3. Enter the prompt name and template content when the editor opens.
4. Save your work using the save action in the header (unsaved changes may be lost if you navigate away).

### 5.3 Save a playground session

When you have a conversation worth keeping as a named session:

1. Run the chat in the playground as usual.
2. In the header, click **Save Session**.
3. Follow any naming dialog. The session appears under **Chat History** for that prompt.

### 5.4 Commit a version (publish template changes)

When you edit template text and need a numbered version for audit or rollback:

1. Finish editing the prompt body.
2. Click **Commit Version** in the header.
3. In the sheet that opens, add a version note if requested.
4. Click **Commit Version** to confirm (button may show **Committing…** while saving).

Members who only run prompts do not need **Commit Version**; admins often handle publishing.

---

## 6. Skills Repository (when granted)

If IT enabled **Skills Repository** on your account:

1. In the sidebar, click **Skills Repository**.
2. The browser opens **`/workspace/skills-repo`**.
3. Browse folders and skill names the company maintains. Read descriptions before use—skills change how the model behaves.

**Use a skill in Prompt Repository**

1. Open a prompt playground (Section 4).
2. Open **Settings & Keys**.
3. Under **Active skill**, choose a skill (options appear as `skill --- <name>`).
4. Send messages as usual; the skill’s markdown is injected as system context for that run.

If **Skills Repository** is not in your sidebar, you can still use skills an admin attached to your prompt or virtual key—you just cannot browse the library.

---

## 7. Using your Virtual Key with the API

Developers and automation use a **virtual key** from IT (a long secret token). The playground uses the same keys through Settings; this section is for **scripts, apps, and SDKs**.

### 7.1 Treat the key like a password

- Do not commit it to Git, screenshots, tickets, or chat.
- Do not share it with coworkers; ask IT for separate keys per person or app.
- If it leaks, ask IT to rotate or revoke it immediately.

### 7.2 Base URL and authorization

Your admin gives you a **gateway host** (example: `raksha.yourcompany.com`).

| Item | Value |
|------|--------|
| Base URL | `https://<gateway-host>/v1` |
| Authorization header | `Authorization: Bearer <virtual-key>` |
| Common endpoint | `POST /v1/chat/completions` |

Replace `<gateway-host>` with your real host. Use `https` unless IT documents a lab exception.

### 7.3 Example request

```bash
curl -s "https://<gateway-host>/v1/chat/completions" \
  -H "Authorization: Bearer YOUR_VIRTUAL_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "messages": [{"role": "user", "content": "Hello"}]
  }'
```

Use **model names from your company catalog** only. Errors such as `401`, `403`, or “model not found” usually mean a wrong key, expired key, or model not allowed on that key—contact IT with the error text, not the secret key.

Some clients accept alternate headers IT may document (`x-api-key`, etc.); **Bearer** is the default portable method.

---

## 8. MCP authentication in the browser

**Model Context Protocol (MCP)** lets approved tools (calendars, repos, ticket systems) connect to AI clients through YP-Raksha. You often **do not** need the MCP menu in the sidebar—you only complete the browser step when a client asks you to sign in.

### 8.1 When a client opens the auth page

1. Your IDE or agent shows a message that you must authenticate a tool.
2. Your default browser opens a URL similar to **`/workspace/mcp-sessions/auth`** (full URL includes your workspace host).
3. Read which client and tool are requesting access (page heading shows **Authenticate with** *ClientName*).
4. Click **Authenticate** (or **Re-authenticate** if you are renewing).
5. If the provider shows a consent screen, approve only scopes you expect for your task.
6. On success, the browser shows **Authentication successful** with text that your credential was stored and you **can close this tab**.
7. Close the tab and return to the MCP client; it should continue automatically.

### 8.2 If authentication fails

- You may land on a failure page under **`/workspace/mcp-sessions/auth-failed`**. Note the message, deny unexpected requests, and contact IT if you did not initiate the login.
- Do not click **Authenticate** for tools you do not recognize.

---

## 9. Browser Guard install on Windows

**YP-Raksha Browser Guard** is a desktop agent IT may require on Windows laptops that use public AI sites. It is **not** a full VPN; it applies company DLP rules locally while you browse.

IT distributes **`YP_Raksha_Windows.zip`** (often from an internal software portal or instructions referencing **Browser AI → Setup** in the admin console).

### 9.1 Install steps

1. Save **`YP_Raksha_Windows.zip`** to your Downloads folder (or IT’s preferred location).
2. **Extract completely**: Right-click the ZIP → **Extract All…** → choose a folder → **Extract**.  
   **Do not** run the installer while the file is still inside the ZIP archive.
3. Open the extracted folder and double-click **`YP_Raksha_Setup.exe`**.
4. Follow the installer wizard. Leave **Launch YP Raksha** checked when offered so protection starts immediately.
5. Click through to finish. YP Raksha configures startup at sign-in and runs in the background.
6. Open supported AI websites (ChatGPT, Claude, Gemini, etc.) as you normally would. Guard enforces rules on monitored sites.

### 9.2 Certificate or antivirus issues

- If the browser shows a **certificate warning** on AI sites, **stop** and contact IT—the company root certificate must be trusted. Status may be recorded in `%LOCALAPPDATA%\YP\Raksha\ca_install_status.txt`.
- If Windows Defender or corporate antivirus blocks the app, ask IT to allow **`YP_Raksha.exe`** and add an exclusion for:  
  `%LOCALAPPDATA%\Programs\YP\Raksha\YP_Raksha.exe`

### 9.3 Logs for support tickets

If IT asks for diagnostics, attach:

`%LOCALAPPDATA%\YP\Raksha\yp_raksha.log`

### 9.4 Uninstall

1. Open **Settings → Apps → Installed apps** (or **Apps & features**).
2. Select **YP Raksha** → **Uninstall**,  
   **or** use **Start Menu → YP Raksha → Uninstall**.
3. When prompted, enter the **company uninstall key** IT provided (unless IT disabled that requirement).
4. Uninstalling without approval may violate company policy—get the key from IT first.

---

## 10. Browser Guard install on macOS

IT may ship **`YP_Raksha_Setup.pkg`** and/or a ZIP such as **`YP_Raksha_macOS.zip`** containing **`Install_YP_Raksha.command`** and **`YP_Raksha.app`**. Follow the package your IT email specifies.

### 10.1 Install with PKG (common)

1. Double-click **`YP_Raksha_Setup.pkg`**.
2. Walk through the installer; approve Keychain or administrator prompts so the Guard TLS certificate is trusted.
3. Fully quit browsers (**Cmd+Q**), then reopen them.
4. If you use Safari: **Safari → Settings → Extensions** → enable **YP-Raksha**.
5. For Chrome, Edge, or Brave, enable the extension path IT documents (often an unpacked extension folder under Application Support).

### 10.2 Install with ZIP and command script

1. If IT instructs, remove conflicting content filters under **System Settings → Network → VPN & Filters**.
2. Unzip **`YP_Raksha_macOS.zip`** and keep **all** files in one folder—do not move **`YP_Raksha.app`** out alone.
3. Double-click **`Install_YP_Raksha.command`**.
4. If macOS blocks the script: right-click → **Open** → **Open**, or use **System Settings → Privacy & Security → Open Anyway**.
5. Quit browsers completely (**Cmd+Q**), then reopen.
6. Optional: if IT requests desktop AI app monitoring, enable **YP Raksha** under **Privacy & Security → Accessibility**.

### 10.3 Health check

1. With Guard running, open a browser and go to `http://127.0.0.1:18196/`.
2. Confirm **`proxy_port`** (or overall status) reports OK.
3. If it fails, quit and reopen **`/Applications/YP_Raksha.app`**, or run IT’s **Turn_Off** / **Turn_On** helper scripts from the install folder.

Logs (path may vary by package version):

`~/Library/Application Support/Gateway/Guard/gateway_guard.log`

Follow the README inside your IT ZIP if paths differ.

### 10.4 Turn off or uninstall

- **Pause protection**: run **`Turn_Off_YP_Raksha.command`** from the install bundle.
- **Remove software**: run **`Uninstall_YP_Raksha.command`**, enter the **company uninstall key** when prompted, then quit and reopen browsers.

---

## 11. Viewing logs (when IT granted access)

Log views are **not** for every employee. You see them only if IT granted **Observability** and/or **Browser AI** workspace access.

### 11.1 LLM Logs (API and gateway traffic)

1. In the sidebar, expand **Observability**.
2. Click **LLM Logs** (opens **`/workspace/logs`**).
3. Use filters (time range, user, model, status) as your role allows.
4. Open a row to inspect request metadata; content may be redacted per policy.
5. Export only when policy allows—exports may still contain sensitive data.

### 11.2 Prompt Logs (Browser AI / Guard)

1. In the sidebar, expand **Browser AI**.
2. Click **Prompt Logs** (Browser AI page with the logs view).
3. Review intercepted or stored prompts from monitored browser sessions, subject to `browser.prompt_guard` and retention settings IT configured.
4. Use filters to narrow by user, site, or rule outcome (allowed, blocked, warned, redacted).

### 11.3 Other log types

If present on your account:

- **MCP Logs** under **Observability** — tool execution through the MCP gateway.
- **Search Logs** under **Browser AI** — search queries on monitored sites.

If you need a trace for a ticket but **do not** see these menus, provide IT the **time**, **application**, and **what you clicked**; admins can search central logs with correlation IDs.

---

## 12. FAQ and how to get help

### Frequently asked questions

**Why must I use YP-Raksha instead of going directly to chat.openai.com?**  
Company policy routes AI through governed channels for data protection, spend control, and audit. Browser Guard adds protection when you still visit vendor websites.

**I only see Prompt Repository—is something wrong?**  
No. Standard **user** accounts always get Prompt Repository at **`/workspace/prompt-repo`**. Other sidebar items require extra Workspace Access from IT.

**I see “No prompts assigned” under Your prompts.**  
Ask IT to set **Allowed Prompt Repositories** on your user under **Governance → Users**, then sign out and sign in again.

**Send is disabled or says to select a key and model.**  
Open **Settings & Keys**, choose your **virtual key**, then select an allowed **model**.

**My API call returns 401 or “model not found”.**  
Check the Bearer token, base URL `https://<gateway-host>/v1`, and model name against IT’s catalog. Rotate the key if you suspect leakage.

**Browser Guard blocked my prompt.**  
Read the on-screen warning. Remove or rephrase sensitive content, use an approved internal template, or open a ticket if you believe the rule is a false positive.

**MCP asked me to authenticate in the browser— is that normal?**  
Yes, when using an approved client. Only click **Authenticate** for tools you started yourself.

**Does Guard slow down all internet traffic?**  
Generally only monitored AI site traffic uses the local proxy; everyday browsing is unaffected.

**Can I remove Guard without IT?**  
Uninstall requires the **company uninstall key** unless IT disabled that gate. Unauthorized removal may violate policy.

### How to contact IT or your admin

| Need | Who to contact |
|------|----------------|
| Password, lockout, login errors | Corporate IT service desk |
| Prompt assignment, virtual keys, model access | YP-Raksha platform admin / AI team |
| Browser Guard ZIP, certificate, uninstall key | IT endpoint team |
| What content may go into AI tools | Manager or information security |

**When opening a ticket, include:**

- Your **username** (not your password).
- Virtual key **name** or id if relevant (never paste the secret key).
- Exact **error text** or screenshot of the YP-Raksha page.
- For Guard: platform (Windows/macOS), time of issue, and log file if IT asked (`yp_raksha.log` on Windows, or the macOS path from Section 10).

---

*Document version 1.5 — YP-Raksha. For platform configuration and deployment, administrators should use the YP-Raksha Administrator Manual.*