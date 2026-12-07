<!--
Document: YP-Raksha User Manual
Product: YP-Raksha
Version: 1.5
Audience: End users, employees, and developers using the workspace or Browser Guard
Last updated: 2025 (client delivery pack)
-->

# YP-Raksha User Manual (v1.5)

This manual covers sign-in, **Prompt Repository**, **MCP** browser auth, **virtual key** APIs, and **Browser Guard** install for employees. IT provides your **workspace URL** (for example `https://raksha.yourcompany.com`).

---

## Table of Contents

1. [What YP-Raksha is for you](#1-what-yp-raksha-is-for-you-and-what-you-never-need-to-do)
2. [Sign in, passwords, and logout](#2-sign-in-passwords-and-logout)
3. [After you sign in](#3-after-you-sign-in)
4. [Prompt Repository — day-to-day](#4-prompt-repository--day-to-day)
5. [Create prompts, folders, and versions (when permitted)](#5-create-prompts-folders-and-versions-when-permitted)
6. [Skills Repository](#6-skills-repository)
7. [Virtual Key API usage](#7-virtual-key-api-usage)
8. [MCP authentication in the browser](#8-mcp-authentication-in-the-browser)
9. [Browser Guard on Windows](#9-browser-guard-on-windows)
10. [Browser Guard on macOS](#10-browser-guard-on-macos)
11. [Viewing logs (when IT granted access)](#11-viewing-logs-when-it-granted-access)
12. [FAQ, glossary, and how to get help](#12-faq-glossary-and-how-to-get-help)

---

## 1. What YP-Raksha is for you (and what you never need to do)

### 1.1 What YP-Raksha does for you

YP-Raksha is your organization’s **governed AI control plane**. Instead of creating personal ChatGPT accounts, pasting API keys into spreadsheets, or bypassing security to “get work done faster,” you use company-approved channels where **identity, budgets, guardrails, and audit logging** are already applied.

| Capability | What you get |
|------------|----------------|
| **Prompt Repository** | Run vetted prompt templates in a browser playground with models and keys IT allows. |
| **Skills Repository** | Browse curated agent skills and attach them to a run (only if IT granted access). |
| **Virtual key** | Use the same OpenAI-style HTTP API your team already knows, routed through the company gateway. |
| **MCP authentication** | Approve tool connections when an IDE or agent opens a browser consent page. |
| **Browser Guard** | A small desktop app on your laptop that applies data-loss prevention when you use public AI websites in the browser. |

### 1.2 What you never need to do

Unless IT explicitly assigns you an **operator**, **author**, or **administrator** role, you should **not** expect to perform platform work. End users on a standard **user** role never need to:

- Install or patch the YP-Raksha **server**, database, or Kubernetes cluster.
- Create **virtual keys** for other people, edit **budgets**, or change **guardrail** rules.
- Open **Governance**, **Models**, **MCP Gateway**, **Guardrails**, or global **Settings** in the workspace sidebar.
- Modify **Browser AI** rules, publish Guard installer packages, or manage agent fleet keys in the admin console.
- Share your **virtual key secret** with teammates, commit keys to Git, or paste keys into public tickets.
- Remove **Browser Guard** without the **company uninstall key** (when IT enables that requirement).
- Bypass certificate warnings on AI websites when Guard is installed—contact IT instead.

Your responsibilities as an employee are narrower: **sign in**, use **approved** AI paths, **protect** credentials and virtual keys, **install Guard** when mandated, and **open a ticket** with the information in [Section 12](#12-faq-glossary-and-how-to-get-help) when something breaks.

---

## 2. Sign in, passwords, and logout

All login URLs are on your workspace host. Example base: `https://raksha.yourcompany.com`. Paths such as `/login` are appended to that host.

### 2.1 Normal sign-in (Sign In)

**Prerequisites**

- Active YP-Raksha account created by IT.
- Workspace URL and password (or SSO as documented by IT).
- Supported browser: Chrome, Edge, Firefox, or Safari.

**Steps**

1. Open your browser and go to **`/login`** (example: `https://raksha.yourcompany.com/login`).
2. Confirm the page title reads **Sign In** and the subtitle mentions opening the AI control plane.
3. In **Username or email** * (required field asterisk on screen), type your company **username** or **registered email**. The placeholder text is *Username or email*.
4. In **Password**, type your password. Placeholder: *Enter your password*.
5. Click **Sign In**, or press **Enter** while focus is in the form.

**Expected result**

- You land in the workspace. Most users are redirected to **Prompt Repository** at `/workspace/prompt-repo` (see Section 3).
- If your organization uses **SSO** or **MFA**, you may complete an extra corporate login **before** YP-Raksha opens—follow those prompts as for any company application.
- Session cookies keep you signed in until you click **Logout** or your session expires per IT policy.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Red **Sign In Error** banner | Read the message. Wrong password: retry carefully or use [Forgot password](#23-forgot-password-otp-flow). |
| **Account Locked Out** with countdown | Too many failed attempts. Wait until the timer (for example `14:59`) reaches zero before trying again. **Forgot password** is blocked during lockout. |
| **Account Blocked** | Contact IT—your account may be disabled. |
| Blank page or certificate error on the host URL | Do not continue. Report URL and screenshot to IT (possible misconfiguration or network intercept). |
| Sign-in succeeds but you only see **No sections assigned** | IT gave you a login but no workspace sections. See [Section 3.4](#34-no-sections-assigned). |

---

### 2.2 First login — temporary password (Set New Password)

IT sometimes provisions accounts with a **temporary password** you must replace on first successful sign-in.

**Prerequisites**

- Temporary password from IT (email, ticket, or onboarding pack).
- Ability to choose a new password that meets policy (see below).

**Steps**

1. Complete [normal sign-in](#21-normal-sign-in-sign-in) using the **temporary** password.
2. The view changes to **Set New Password**. An info banner explains you signed in with a temporary password.
3. Enter **New Password** and **Confirm New Password** using the same value in both fields.
4. Click **Set Password & Continue**.

**Password policy (enforced on screen)**

- At least **8 characters**.
- Must include **uppercase**, **lowercase**, a **digit**, and a **symbol** (special character).
- If validation fails, the page shows: *Password must be at least 8 characters and include uppercase, lowercase, a number, and a symbol*.

**Expected result**

- Password is saved permanently. You continue into the workspace without returning to Sign In.
- The temporary password **stops working**; use only the new password from now on.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Loop back to Sign In with temporary password still required | You closed the browser before **Set Password & Continue** finished. Sign in again with the temporary password and complete steps 2–4 in one sitting. |
| **Password Change Error** | Confirm both fields match and meet complexity rules. |
| Policy error you do not understand | Ask IT whether a stricter directory password policy also applies. |

---

### 2.3 Forgot password (OTP flow)

Use when you know your **username or email** but not your password.

**Prerequisites**

- Corporate email receives OTP messages (SMTP must be configured by IT).
- Account is **not** in active lockout countdown.

**Steps**

1. On **Sign In**, click **Forgot password?** below the Password field.
2. Heading becomes **Forgot Password**. Enter **Email Address or Username**.
3. Click **Send Verification Code**.
4. Check corporate email for a **6-digit** code. If it does not arrive within a few minutes, use **Resend Code** after the on-screen cooldown.
5. The screen advances to **Reset Password**.
6. In **Verification OTP Code**, enter the **6-digit** code. Click **Verify Code**. When correct, the field shows **Verified** and an info message may say OTP verified successfully.
7. Enter **New Password** and **Confirm New Password** (same policy as Section 2.2).
8. Click **Update Password**.
9. Use **Back to Sign In** if needed, then sign in with the new password ([Section 2.1](#21-normal-sign-in-sign-in)).

**Expected result**

- Password updates. Old password no longer works.
- Next sign-in uses the new password only.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| **Forgot password is not allowed during lockout** | Wait for lockout timer on Sign In to expire. |
| Invalid or expired OTP | Use **Back to forgot password**, request a fresh code, verify before setting password. |
| *Please click 'Verify Code' to verify your code before setting password* | Click **Verify Code** while the OTP field shows **Verified** before **Update Password**. |
| No email | Check spam; confirm you used the registered address; contact IT if SMTP is down. |

---

### 2.4 Forgot username

**Prerequisites**

- You know the **email address** IT registered on your account.

**Steps**

1. On **Sign In**, click **Forgot your username?** at the bottom of the form.
2. On **Forgot Username**, enter **Email Address**.
3. Click **Retrieve Username**.
4. Check email for your username. Click **Back to Sign In** and sign in with **Username or email** *.

**Expected result**

- Email contains your YP-Raksha username. You can sign in with that username or your email, per IT setup.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| **Forgot Username Error** | Email may not match any account—confirm with IT which address is on file. |
| Email never arrives | Same as forgot-password email troubleshooting. |

---

### 2.5 Account Locked Out (countdown)

**Prerequisites**

- Multiple failed sign-in or recovery attempts triggered lockout policy.

**What you see**

- A rose banner titled **Account Locked Out** (or a custom reason from IT).
- Text: too many failed attempts for your identifier. A **monospace countdown** (for example `09:42`) must elapse before retry.
- While locked out, **Forgot password** actions are rejected if you attempt them.

**Steps**

1. Do **not** keep guessing passwords—that extends lockout.
2. Wait until the countdown reaches **zero**.
3. Sign in again with correct credentials or start [forgot password](#23-forgot-password-otp-flow).

**Expected result**

- After the timer, Sign In and password recovery work again (unless IT permanently blocked the account).

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Timer resets or lockout returns immediately | Ask IT whether your account is under attack lock or disabled. |
| You are certain the password is correct but still locked | After timer, reset password via OTP or contact IT to verify account status. |

---

### 2.6 Logout

**Prerequisites**

- Signed in to the workspace.

**Steps**

1. Open the **sidebar** on the left (use the chevron if collapsed).
2. Scroll to the **user area** at the bottom of the sidebar.
3. Click **Logout**.
4. On shared computers, close the browser tab after logout.

**Expected result**

- You return to **`/login`**. Workspace pages require sign-in again.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Back button reopens workspace | Session may still be valid briefly—close tab; on shared PCs clear site data only if IT allows. |
| Logout missing | You may be in a minimal “no sections” layout—still use **Logout** if visible; otherwise contact IT. |

---

## 3. After you sign in

### 3.1 Home page — Prompt Repository

**Prerequisites**

- Successful login with at least **Prompt Repository** access (default for role **user**).

**Steps**

1. After login, check the browser path. Standard users should see **`/workspace/prompt-repo`**.
2. Confirm the sidebar highlights **Prompt Repository**.

**Expected result**

- Main workspace loads Prompt Repository: folder tree, **Your prompts**, and playground area (Section 4).

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Redirect to a different path IT shared | Deep links are valid only with grants—see Section 3.3. |
| 403 or empty workspace | Sign out and in; if persists, IT must fix Workspace Access. |

---

### 3.2 Sidebar — what you may see when IT grants access

The sidebar lists only sections your account is allowed to use. Besides **Prompt Repository**, IT may grant:

| Sidebar area | Typical purpose |
|--------------|-----------------|
| **Skills Repository** | Browse company skills (`/workspace/skills-repo`). |
| **Observability → LLM Logs** | Review API/gateway request metadata. |
| **Observability → MCP Logs** | Review MCP tool calls through the gateway. |
| **Browser AI → Prompt Logs** | Review prompts intercepted on monitored browser AI sites. |
| **Browser AI → Search Logs** | Review search queries on monitored sites. |

Administrators may see **Governance**, **Models**, **MCP Gateway**, **Guardrails**, **Settings**, and more. If a menu item is **missing**, you were not granted that section—typing a URL directly may still be **denied**.

**Prerequisites**

- IT updated **Workspace Access** on your user record.

**Steps**

1. After IT confirms changes, click **Logout** and sign in again (grants refresh with session).
2. Scan the sidebar for new sections.

**Expected result**

- Newly granted sections appear and open without authorization errors.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| IT says they granted access but sidebar unchanged | Logout/login again; provide IT your **username** and time of change. |
| Section appears but page is empty or 403 | Partial grant or role mismatch—IT checks RBAC mapping. |

---

### 3.3 Bookmarks and deep links

**Prerequisites**

- Signed-in session; grant for the target section.

**Steps**

1. Open the IT-provided URL only while signed in.
2. If redirected to Prompt Repository, you lack grant for the deep link.

**Expected result**

- Deep link opens the intended page (specific prompt, log view, etc.).

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Always redirected to `/workspace/prompt-repo` | Request Workspace Access for that section. |

---

### 3.4 No sections assigned

Rarely, IT creates a login with **no workspace sections** at all (not even Prompt Repository).

**What you see**

- Panel titled **No sections assigned** explaining you have no workspace areas.

**Steps**

1. Contact IT or your manager. Ask them to assign at least **Prompt Repository** (and any other sections you need) under **Governance → Users → Workspace Access**.
2. After they save, **Logout** and sign in again.

**Expected result**

- Sidebar appears with **Prompt Repository** at minimum.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Still no sections after IT insists they fixed it | IT verifies role (`user` vs custom) and `allowed_sections` JSON on your user. |

---

## 4. Prompt Repository — day-to-day

Prompt Repository is where you **select an approved template**, configure run settings, and **chat in the playground**. URL: **`/workspace/prompt-repo`**.

### 4.1 Understand the layout

| Area | Purpose |
|------|---------|
| **Library / Your prompts** (left) | Folders and prompt names IT assigned to you. |
| **Chat column** (left, below prompts) | **New Chat**, **Chat History** threads for the selected prompt. |
| **Playground** (center) | Conversation with the model. |
| **Settings & Keys** (right, optional) | Virtual key, provider, model, skill, parameters. |
| **Message input** (bottom) | Type prompts, **Send**, **Stop**, attach files when enabled. |

Typical **user** role: you **run** prompts; you do **not** edit the library unless IT gave author rights (Section 5).

---

### 4.2 Select a prompt from Your prompts

**Prerequisites**

- Signed in; at least one prompt repository assigned to your user.
- Sidebar on **Prompt Repository**.

**Steps**

1. In the left panel, locate **Your prompts**.
2. Click folder rows to expand until prompt names appear.
3. Click the **prompt** you need. The playground loads template context for that prompt.
4. If the center says **Select a prompt from Your prompts in the sidebar**, no prompt is selected—repeat step 3.

**Expected result**

- Playground header shows the prompt name. You can open Settings and send messages.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| **No prompts assigned. Ask your admin to allow prompt repositories on your user** | See [Section 4.9](#49-no-prompts-assigned--admin-path). |
| **No prompts available** in main area | Same as above—IT must link repositories under Governance → Users. |
| Prompt opens but messages fail immediately | Configure virtual key and model (Section 4.5). |

---

### 4.3 Start New Chat

**Prerequisites**

- A prompt selected (Section 4.2).

**Steps**

1. In the left chat column for that prompt, click **New Chat**.
2. Confirm the message list in the playground is empty for a fresh thread.

**Expected result**

- New thread starts. **Chat History** will list this thread after you send the first message (naming may be automatic or first-line based).

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Old messages still visible | Ensure you clicked **New Chat** while the correct prompt was selected; select another prompt and back. |
| New Chat missing | You may be in a read-only view—ask IT if your role allows playground use. |

---

### 4.4 Resume Chat History

**Prerequisites**

- Prior conversations exist for the selected prompt.

**Steps**

1. With the prompt selected, find **Chat History** in the left column.
2. Click the thread title or row you want.
3. Wait for messages to load in the playground.

**Expected result**

- Full prior conversation appears. You can continue sending messages in that thread.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| History empty though you chatted before | You may be on a different prompt or a different user account. |
| Thread load error | Refresh page; if repeats, note time and prompt name for IT. |

---

### 4.5 Settings — virtual key, provider, model, skill

**Prerequisites**

- Prompt selected.
- IT assigned at least one **virtual key** you may use (or policy allows provider API keys—rare for employees).

**Steps**

1. In the playground header, click **Show Settings panel** (settings control).
2. The right panel opens **Settings & Keys**.
3. **Virtual key:** Open the dropdown and select the key IT assigned. If only one key exists, it may be pre-selected. The dropdown must show a **real** selection—not an empty preview-only state.
4. **Provider and model:** Choose the **provider** and **model** your company allows for that key. Greyed-out or missing models mean no entitlement—ask IT.
5. **Skill (optional):** If **Active skill** appears, pick a skill (often shown as `skill --- <name>`). Skills add instructions for **this run only** (Section 6).
6. Adjust temperature, max tokens, or other parameters only if policy allows; when unsure, leave defaults.
7. Click **Hide Settings panel** when finished.

**Expected result**

- Send button works. No toast **Virtual Key or API Key Required**.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Toast **Virtual Key or API Key Required** | Re-open Settings; pick a virtual key and model explicitly. |
| No keys in dropdown | IT must assign a virtual key to your user or team. |
| Model not marked vision-capable with image attached | Pick a vision-capable model or remove the image (Section 4.8). |
| **No MCP servers attached to this key** in Settings | MCP tools need IT configuration in MCP Catalog—not your task unless you are an integrator. |

---

### 4.6 Send and Stop

**Prerequisites**

- Valid virtual key and model selected.
- Prompt selected.

**Steps**

1. Click the message box at the bottom of the playground.
2. Type your input for the template (user message).
3. Send using **Send** (tooltip **Send (Enter)**) or press **Enter** (unless IT documented Shift+Enter for new lines).
4. While the model streams, click **Stop** (aria-label **Stop**) to cancel remaining output.
5. Continue the conversation with follow-up messages in the same thread.

**Expected result**

- Assistant message appears (possibly streamed). Usage is logged and may count against organizational budgets.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Send disabled | Open Settings; select key and model. |
| Immediate error banner | Read text—often guardrail block, budget exceeded, or model error. Screenshot for IT. |
| Stop has no effect | Wait a few seconds; network may finish current chunk. |

---

### 4.7 Attach files (drop, paste, picker)

When **attachments** are enabled for your prompt and model, you can add images, documents, or audio supported by your deployment.

**Prerequisites**

- Model supports the attachment type (vision for images; audio may be transcribed when possible).
- Policy allows uploading the file content class you need.

**Steps**

1. With the playground open, drag files from your desktop onto the **message input** area or the playground.
2. When dragging, a dashed overlay shows **Drop files to attach**.
3. Alternatively use the attachment control (paperclip) in the message input if visible, or paste files from clipboard where supported.
4. Wait for attachment badges to appear (a spinner shows while files process).
5. For images, ensure a **vision-capable** model is selected or you may see a warning that the model cannot read the image.
6. For voice attachments, a note may say audio will be transcribed when possible.
7. Send the message as in Section 4.6.

**Expected result**

- Files appear as chips/badges above the input. The model response uses attachment content per policy.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Drop overlay never appears | Attachments may be disabled for this prompt—ask IT. |
| Upload fails or badge stuck spinning | Retry smaller file; check network; report time and file type to IT. |
| Guardrail blocked content | Remove sensitive data from files or use an approved internal template. |

---

### 4.8 Data handling reminders

- Playground traffic flows through YP-Raksha **gateway guardrails**—do not paste regulated data unless policy explicitly allows.
- **Browser Guard** on your laptop may separately enforce rules on vendor websites—using only Prompt Repository does not disable Guard on public AI sites.

---

### 4.9 No prompts assigned — admin path

**Prerequisites**

- You see **No prompts assigned** or **No prompts available**.

**Steps (for you)**

1. Confirm you are signed in as the correct user.
2. Email or ticket to IT/manager with your **username** and request access to specific prompt folders.
3. Ask IT to open **Governance → Users** (`/workspace/governance/users`), edit your user, and set **Allowed Prompt Repositories (Optional)** to the folders you need.
4. After IT saves, **Logout**, sign in again, reopen **Prompt Repository**.

**Steps (for IT — share this with your admin)**

1. Governance → Users → select user → edit.
2. Set **Allowed Prompt Repositories** to required folder IDs/names.
3. Ensure the user’s role includes Prompt Repository workspace access.
4. Save; ask user to re-login.

**Expected result**

- **Your prompts** lists folders and templates.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Still empty after re-login | IT verifies repository exists and user assignment saved; check typo in username. |

---

## 5. Create prompts, folders, and versions (when permitted)

**Important:** A typical **user** role does **not** see **New Prompt**, **New Folder**, **Save Session**, or **Commit Version**. If those controls are absent, you are a **member/run-only** user—skip this section.

Authors and operators see extra header and tree actions.

### 5.1 Create a new folder

**Prerequisites**

- Author/operator rights in Prompt Repository.

**Steps**

1. Go to **Prompt Repository**.
2. In the library sidebar, use **New Folder** (often near the tree header or actions menu).
3. Enter a folder name and confirm.

**Expected result**

- Folder appears in the tree. You can place prompts inside.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| **New Folder** not visible | You lack permission—request elevated Prompt Repository role from IT. |
| Name rejected | Follow naming rules IT configured; avoid duplicate names in same parent. |

---

### 5.2 Create a new prompt

**Prerequisites**

- Author/operator rights; target folder exists.

**Steps**

1. Select the destination folder.
2. Click **New Prompt**.
3. Enter prompt name and template body in the editor.
4. Save using the header save action before navigating away.

**Expected result**

- Prompt appears under the folder. Members with assignment can run it.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Unsaved changes lost | Always save before switching prompts. |
| Members cannot see prompt | IT must assign repository to users (Section 4.9). |

---

### 5.3 Save Session

**Prerequisites**

- Operator rights; active playground conversation worth keeping.

**Steps**

1. Run the conversation in the playground.
2. Click **Save Session** in the header.
3. Enter a session name if prompted.

**Expected result**

- Named session appears under **Chat History** for that prompt.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Button missing | Run-only member role. |

---

### 5.4 Commit Version

**Prerequisites**

- Operator/author rights; edited template text needing audited version.

**Steps**

1. Finish editing prompt template body.
2. Click **Commit Version**.
3. Add a version note if the sheet requests it.
4. Confirm **Commit Version** (button may show **Committing…**).

**Expected result**

- New immutable version recorded for audit/rollback. Members run the latest published version per IT policy.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Commit fails validation | Fix template errors shown on screen. |
| Members still see old behavior | IT may need to pin version—admin manual. |

---

## 6. Skills Repository

### 6.1 Browse skills (when granted)

**Prerequisites**

- **Skills Repository** in sidebar (`/workspace/skills-repo`).

**Steps**

1. Click **Skills Repository** in the sidebar.
2. Expand folders and read skill names and descriptions.
3. Note skills relevant to your task.

**Expected result**

- You understand available skills; you do not automatically apply them until attached in playground Settings.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Sidebar entry missing | Request **Skills Repository** Workspace Access from IT. |

---

### 6.2 Attach a skill in Prompt Repository Settings

**Prerequisites**

- Prompt open; skills configured for your environment.

**Steps**

1. Open playground **Settings & Keys** (Section 4.5).
2. Under **Active skill**, choose a skill from the dropdown.
3. Send messages as usual.

**Expected result**

- Skill markdown is injected as system context for **that run** (combined with template).

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| No **Active skill** dropdown | No skills for this role/prompt—admin may attach skills to virtual key or prompt server-side. |
| Unexpected model behavior | Clear skill selection (empty) and retry; read skill description for scope. |

---

## 7. Virtual Key API usage

Developers, analysts with automation needs, and integrators use a **virtual key** from IT—a long secret token. The playground uses the same keys through Settings; this section is for **scripts, CI jobs, and SDKs**.

### 7.1 Treat the key like a password

- Never commit the secret to Git, wikis, screenshots, Slack, or tickets.
- Never share it with coworkers—each person or app should have its own key from IT.
- Store keys in company-approved secret managers when available.
- If exposure is possible, ask IT to **rotate** or **revoke** immediately.

---

### 7.2 Base URL, Bearer token, and chat completions

IT provides a **gateway host** (example: `raksha.yourcompany.com`).

| Item | Value |
|------|--------|
| Base URL | `https://<gateway-host>/v1` |
| Authorization | `Authorization: Bearer <your-virtual-key>` |
| Common endpoint | `POST /v1/chat/completions` |

Use **HTTPS** unless IT documents a lab exception. Use **model IDs from the company catalog** only. Unless IT documents `x-api-key` or other headers, **Bearer** is the default.

**Prerequisites**

- Virtual key issued to you or your application.
- Network path to the gateway (VPN if required).

**Steps**

1. Copy the virtual key from IT’s secure channel—not from chat email.
2. Set base URL to `https://<gateway-host>/v1`.
3. Send requests with `Authorization: Bearer <virtual-key>` header.
4. Parse JSON responses like standard OpenAI-compatible APIs.

**Expected result**

- HTTP 200 with assistant message in JSON for valid requests.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| `401` / `403` | Wrong, expired, or revoked key—verify with IT; never send the secret in the ticket. |
| Model not found | Model string not on your key’s allow list. |
| Timeout | Network/firewall—IT checks gateway reachability. |

---

### 7.3 Example — curl

```bash
curl -s "https://<gateway-host>/v1/chat/completions" \
  -H "Authorization: Bearer YOUR_VIRTUAL_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "model": "gpt-4o-mini",
    "messages": [{"role": "user", "content": "Summarize our Q3 goals in three bullets."}]
  }'
```

Replace `<gateway-host>` and `YOUR_VIRTUAL_KEY`. Replace `model` with an allowed catalog id.

**Expected result**

- JSON with `choices[0].message.content` populated.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| `curl: (60) SSL certificate problem` | Corporate TLS inspection—trust IT root CA on the machine running curl. |
| Empty choices | Inspect JSON `error` field; include message in IT ticket. |

---

### 7.4 Example — Python (OpenAI SDK)

```python
from openai import OpenAI

client = OpenAI(
    api_key="YOUR_VIRTUAL_KEY",
    base_url="https://<gateway-host>/v1",
)

response = client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[
        {"role": "user", "content": "Hello from a governed YP-Raksha virtual key."}
    ],
)

print(response.choices[0].message.content)
```

Install the official `openai` package version IT supports. The **api_key** is your virtual key; **base_url** must include `/v1`.

**Expected result**

- Printed assistant text; request appears in **LLM Logs** if IT granted you access to verify.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| `AuthenticationError` | Key typo or wrong base URL path (missing `/v1`). |
| Rate limit errors | Organizational quota—contact IT or reduce call volume. |

---

---

## 8. MCP authentication in the browser

**Model Context Protocol (MCP)** connects approved tools (calendars, repositories, ticket systems) to AI clients through YP-Raksha. You often **never** open MCP admin pages—you only complete browser steps when a client shows an authentication link.

Common paths:

- OAuth: `/workspace/mcp-sessions/auth?flow=<id>`
- Per-user headers: `/workspace/mcp-sessions/auth?flow=<id>&kind=headers`
- Success: `/workspace/mcp-sessions/auth-success`
- Failure: `/workspace/mcp-sessions/auth-failed`

---

### 8.1 OAuth — Authenticate or Re-authenticate

**Prerequisites**

- You initiated a tool action in an approved MCP client (IDE, agent, or gateway-backed app).
- Browser opened the auth link with a valid `flow` parameter.

**Steps**

1. Read the page heading: **Authenticate with** *ClientName* or **Re-authenticate with** *ClientName* when refreshing an existing credential.
2. Review the detail box: **MCP client**, **Bound to** (your user or virtual key binding), **Flow expires**.
3. Click **Authenticate** or **Re-authenticate**.
4. Complete the provider’s sign-in/consent screen in the redirected browser window.
5. On success, land on **Authentication successful**—text states your credential was stored and you **can close this tab**.
6. Close the tab and return to the MCP client; retry the action if it did not auto-continue.

**Expected result**

- Client proceeds without further login for that tool until expiry or revocation.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| **Missing flow identifier** | Link truncated—retrigger auth from the client. |
| **This authentication flow has expired or been completed** | Start the client action again to mint a new flow. |
| **This authentication flow isn't yours** | The teammate who triggered the request must complete auth, or you trigger a fresh request under your identity. |
| Redirect to **Authentication failed** (`/workspace/mcp-sessions/auth-failed`) | Read the `error` query text; close tab; retry from client; contact IT if unexpected. |
| **Failed to start authentication** toast | Network or server issue—note time and client name for IT. |

---

### 8.2 Per-user headers form

Some tools use **headers** (API tokens in named fields) instead of OAuth.

**Prerequisites**

- Link includes `kind=headers` and `flow=<id>`.

**Steps**

1. Page loads header inputs defined by IT (for example `Authorization`, `X-Api-Key`).
2. Enter values IT told you to use—often personal tokens from the upstream system.
3. Submit the form (button label per deployment).
4. On success, see **Headers saved**—YP-Raksha verified the connection and stored credentials. Close the tab.

**Expected result**

- Original MCP client action succeeds on retry.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Validation error on empty header | Fill every required key. |
| Verification failed | Token invalid upstream—regenerate at source system. |
| 401 invalid link | Link expired—retrigger from client. |

---

### 8.3 Security hygiene for MCP pages

- Click **Authenticate** only for tools **you** started.
- On **Re-authenticate**, note that completing the flow **replaces** the prior credential.
- Deny consent screens that request unexpected scopes.
- Report unfamiliar **Authentication failed** pages to IT with screenshot and time.

---

## 9. Browser Guard on Windows

**YP-Raksha Browser Guard** is a desktop agent IT may require on Windows laptops that use public AI sites. It is **not** a full VPN. It connects to the company backend for rules, runs a **local proxy on this PC only** (`127.0.0.1:18104`), and applies prompt/Enter/Send DLP via MITM for monitored sites. It does **not** require Docker on your PC or direct database access.

IT distributes **`YP_Raksha_Windows.zip`** (internal portal or **Browser AI → Setup** in the admin console).

---

### 9.1 Install from ZIP

**Prerequisites**

- Administrator rights on the laptop if the installer requires them.
- ZIP from IT, not an unknown source.

**Steps**

1. Save **`YP_Raksha_Windows.zip`** (for example to Downloads).
2. **Extract completely:** Right-click the ZIP → **Extract All…** → choose a folder → **Extract**.  
   **Do not** run the installer while the executable is still **inside** the ZIP archive.
3. Open the extracted folder and double-click **`YP_Raksha_Setup.exe`** (Setup).
4. Follow the wizard. Leave **Launch YP Raksha** checked so protection starts immediately.
5. Finish installation. YP-Raksha configures **startup at login** and runs in the background.
6. Open supported AI websites (ChatGPT, Claude, Gemini, etc.) as usual.

**Expected result**

- Agent runs at login. Monitored sites route through local policy. Logs write to `%LOCALAPPDATA%\YP\Raksha\yp_raksha.log`.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Installer will not run from ZIP | Extract fully first (step 2). |
| Setup blocked by policy | Contact IT endpoint team to approve package. |

---

### 9.2 Antivirus and whitelist paths

Corporate antivirus may quarantine **`YP_Raksha.exe`**.

**Prerequisites**

- Permission to add exclusions or IT helpdesk access.

**Steps**

1. Open **Windows Security** or your company antivirus console.
2. Under **Protection history** / **Quarantined threats**, choose **Allow on device** or **Restore** for YP Raksha components.
3. Add an exclusion/whitelist for:  
   `%LOCALAPPDATA%\Programs\YP\Raksha\YP_Raksha.exe`
4. If the laptop is Intune/CrowdStrike-managed, ask IT to approve YP Raksha in the central portal.

**Expected result**

- Agent starts without quarantine loops.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Repeated quarantine after exclusion | IT signs binaries or updates hash allow lists. |

---

### 9.3 Certificate warnings on AI sites

**Prerequisites**

- Guard installed; MITM CA must be trusted.

**Steps**

1. If the browser shows **certificate warnings** on ChatGPT or other monitored sites, **stop** browsing that site.
2. Tell IT immediately. Do not click through warnings.

**Expected result**

- IT distributes/trusts the enterprise root CA. Status may be recorded in:  
  `%LOCALAPPDATA%\YP\Raksha\ca_install_status.txt`

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| ca_install_status shows failure | IT reruns CA deployment (GPO/MDM). |

---

### 9.4 What Browser Guard does and does not do (Windows)

| Does | Does not |
|------|----------|
| Enforces company DLP on **monitored AI websites** | Replace full-disk encryption or universal web filtering |
| Logs policy outcomes for IT (Prompt Logs when configured) | Read unrelated personal browsing at large scale beyond monitored targets |
| Runs local proxy bound to localhost | Require you to install the YP-Raksha **server** on your laptop |
| Starts at user login via scheduled startup | Monitor arbitrary desktop apps unless IT enabled desktop coverage |

Prompt/Enter/Send DLP is **MITM-only (fast)**; **Input Monitoring is not required** on Windows for standard browser flows per employee documentation.

---

### 9.5 Logs path

When IT asks for diagnostics, attach:

`%LOCALAPPDATA%\YP\Raksha\yp_raksha.log`

Include approximate **time**, **username**, and what you attempted on which AI site.

---

### 9.6 Uninstall

**Prerequisites**

- **Company uninstall key** from IT (**Browser AI → Setup**) unless IT disabled the key requirement.

**Steps**

1. **Settings → Apps → Installed apps** (or **Apps & features**).
2. Select **YP Raksha** → **Uninstall**,  
   **or** **Start Menu → YP Raksha → Uninstall**.
3. Enter the **company uninstall key** when prompted.
4. Reboot if IT instructs; reopen browsers.

**Expected result**

- Guard removed; proxy/PAC cleared; policy may still require reinstall—confirm with IT before uninstalling.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Uninstall without key blocked | Expected when IT enforces key—request key first. |
| Policy violation concern | Unauthorized removal may violate company policy—get written approval. |

---

## 10. Browser Guard on macOS

IT may ship **`YP_Raksha_Setup.pkg`** (preferred) and/or **`YP_Raksha_macOS.zip`** containing **`Install_YP_Raksha.command`**, **`Turn_On_YP_Raksha.command`**, **`Turn_Off_YP_Raksha.command`**, **`Uninstall_YP_Raksha.command`**, and **`YP_Raksha.app`**. Follow the package your IT email specifies.

Guard connects to the company gateway for rules, runs **local proxy** (`127.0.0.1:18104`), sets **system Auto Proxy URL (PAC)**, starts at login via **LaunchAgent**, and pairs with browser extensions on **localhost** port **18196** for health/handshake.

---

### 10.1 Install with PKG (preferred)

**Prerequisites**

- macOS version IT supports; admin password for install.

**Steps**

1. Double-click **`YP_Raksha_Setup.pkg`**.
2. Complete installer prompts; approve **Keychain** or administrator dialogs so the Guard **TLS certificate** is trusted.
3. Fully **quit** browsers (**Cmd+Q**): Safari, Chrome, Edge, Firefox, Brave.
4. Reopen browsers.
5. **Safari → Settings → Extensions** → enable **YP-Raksha**.
6. **Chrome / Edge / Brave:** Extensions → **Developer mode ON** → **Load unpacked** → select:  
   `~/Library/Application Support/Gateway/Guard/extension`
7. **Safari users:** **System Settings → Apple ID → iCloud → Private Relay → Off** (required for corporate intercept).
8. Optional desktop AI apps: **System Settings → Privacy & Security → Accessibility** → enable **YP Raksha**.  
   **Do not** add **Input Monitoring**—prompt Enter/Send DLP is MITM-only; Input Monitoring is **not** required.

**Expected result**

- Extension popup moves from SEARCHING to **ACTIVE** when **`/Applications/YP_Raksha.app`** is running.
- Health page responds (Section 10.4).

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Extension OFF | Launch **YP_Raksha.app**; wait 10 seconds; refresh extensions health. |
| Private Relay on | Safari traffic may bypass PAC—turn Private Relay off. |

---

### 10.2 Install with ZIP and Install_YP_Raksha.command

**Prerequisites**

- Full ZIP extracted; all files remain in **one folder** (do not move **`YP_Raksha.app`** alone).

**Steps**

1. If IT instructs, remove conflicting filters: **System Settings → Network → VPN & Filters → Filters**.
2. Unzip **`YP_Raksha_macOS.zip`** into a single folder.
3. Double-click **`Install_YP_Raksha.command`**.
4. If macOS blocks: **Right-click → Open → Open**, or **System Settings → Privacy & Security → Open Anyway**.
5. **Cmd+Q** all browsers; reopen.
6. Complete Safari extension and Chrome **Load unpacked** steps as in Section 10.1.
7. Turn **Private Relay** off; grant **Accessibility** only if IT requests desktop app coverage—not **Input Monitoring**.

**Expected result**

- Same as PKG path; install guide **`INSTALL_MACOS.txt`** inside ZIP has supplemental detail.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Script cannot be opened | Right-click Open workaround (step 4). |
| Load unpacked path missing | Run **Install** first so `~/Library/Application Support/Gateway/Guard/extension` exists. |

---

### 10.3 Turn Off / Turn On (keep installed)

**Prerequisites**

- Helper commands from IT ZIP in a known folder.

**Turn Off steps**

1. Double-click **`Turn_Off_YP_Raksha.command`**.
2. Extension popup should show clear **OFF**.

**Turn On steps**

1. Double-click **`Turn_On_YP_Raksha.command`**.
2. Extension reconnects; PAC URL may be shown (for example `http://127.0.0.1:18196/...`).

**Expected result**

- IT-directed pause without full uninstall.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Still ACTIVE after Turn Off | Quit browsers completely; rerun Turn Off; reopen **YP_Raksha.app**. |

---

### 10.4 Health check

**Prerequisites**

- Guard app running.

**Steps**

1. Open `http://127.0.0.1:18196/` in a browser.
2. Confirm **`proxy_port`** (and overall status) is **OK**, not **FAIL**.
3. Extension status endpoint (if IT directed): `http://127.0.0.1:18196/extension/status` → **connected** when healthy.

**Expected result**

- JSON or status page shows healthy local agent.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| FAIL | Run **Turn Off** then **Turn On**, or reopen **`/Applications/YP_Raksha.app`**, wait 10s, refresh. |
| Connection refused | App not running—open from Applications or login item. |

---

### 10.5 Logs path

`~/Library/Application Support/Gateway/Guard/gateway_guard.log`

Send this file to IT with timestamp and username when requested.

---

### 10.6 Uninstall

**Prerequisites**

- **Company uninstall key** from IT unless requirement disabled.

**Steps**

1. Double-click **`Uninstall_YP_Raksha.command`** (if blocked: **Right-click → Open → Open**).
2. Enter company uninstall key when prompted.
3. Wait for success dialog—Guard stops, proxy/PAC cleared, app removed.
4. **Cmd+Q** and reopen browsers.

**Expected result**

- Guard fully removed. Remote admin uninstall from Browser AI may also disable Guard on next heartbeat—same net effect without local key.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Key rejected | Verify with IT (**Browser AI → Setup**). |

---

### 10.7 What Guard does not do on macOS

Guard does **not** replace your corporate VPN for all traffic, require Docker or database access on the laptop, or require **Input Monitoring** for standard browser MITM DLP. Desktop AI app coverage may need **Accessibility** if IT enabled it.

---

## 11. Viewing logs (when IT granted access)

Log screens are sensitive. You see them only with **Observability** and/or **Browser AI** workspace grants.

---

### 11.1 LLM Logs

**Prerequisites**

- Sidebar: **Observability → LLM Logs** (`/workspace/logs`).

**Steps**

1. Open **LLM Logs**.
2. Set **time range** to bracket your test (today, last hour, custom).
3. Filter by **user**, **virtual key**, **model**, **status**, or correlation fields your role exposes.
4. Click a row for metadata; content may be **redacted** per policy.
5. Export only when policy allows—exports may still contain sensitive data.

**Expected result**

- You can confirm whether an API call or playground run reached the gateway and how guardrails responded.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Empty list | Widen time range; verify you used the correct virtual key or user filter. |
| No menu | Request Observability grant. |

---

### 11.2 MCP Logs

**Prerequisites**

- **Observability → MCP Logs** (`/workspace/mcp-logs`).

**Steps**

1. Open **MCP Logs**.
2. Filter by time, MCP client, tool name, virtual key, or session id as available.
3. Inspect outcomes for failed tool auth or upstream errors.

**Expected result**

- Trace linking MCP client errors to gateway tool executions.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| 403 on page | IT grants MCP Logs section. |

---

### 11.3 Browser AI — Prompt Logs

**Prerequisites**

- **Browser AI → Prompt Logs** (Browser AI page, logs tab—often `?tab=logs`).

**Steps**

1. Expand **Browser AI** in sidebar; click **Prompt Logs**.
2. Filter by **user**, **site**, **rule outcome** (Allowed, Blocked, Warned, Redacted), or time.
3. Open a row to read intercepted prompt metadata subject to `browser.prompt_guard` retention.

**Expected result**

- Visibility into Guard-enforced browser AI sessions you are permitted to audit.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| No rows after test | Confirm Guard running, extension ACTIVE, and test was on a **monitored** site. |

---

### 11.4 Browser AI — Search Logs

**Prerequisites**

- **Browser AI → Search Logs**.

**Steps**

1. Open **Search Logs**.
2. Narrow by user, site, query text fragment (if shown), time, and disposition.
3. Use pagination controls at bottom for large result sets.

**Expected result**

- Audit trail for search activity on monitored sites.

**If something goes wrong**

| Symptom | What to do |
|---------|------------|
| Feature disabled | IT may turn off search logging—ask before assuming breakage. |

---

### 11.5 When you lack log access

Provide IT: **username**, **approximate UTC/local time**, **application** (playground, curl, Guard site), **virtual key name** (never secret), **screenshot** of error, and **log file path** from Sections 9.5 or 10.5 if Guard-related.

---

## 12. FAQ, glossary, and how to get help

### 12.1 Frequently asked questions

**1. Why must I use YP-Raksha instead of chat.openai.com directly?**  
Company policy routes AI through governed channels for data protection, spend control, and audit. Browser Guard adds protection when you still visit vendor websites.

**2. I only see Prompt Repository—is something wrong?**  
No. Standard **user** accounts default to `/workspace/prompt-repo`. Other sidebar entries need Workspace Access.

**3. What does the asterisk on Username or email mean?**  
It marks a required field. Enter either your YP-Raksha username or your registered email.

**4. I see No prompts assigned—what now?**  
Ask IT to set **Allowed Prompt Repositories** on your user under Governance → Users, then logout/login.

**5. Send is disabled or asks for key and model.**  
Open **Settings & Keys**; select **virtual key** and allowed **model**.

**6. Can I use personal API keys in the playground?**  
Only if IT enabled provider keys for your role—most employees use **virtual keys** only.

**7. My curl call returns 401.**  
Check Bearer token, `https://<host>/v1` base URL, and key rotation status with IT.

**8. Model not found in API.**  
Use exact catalog model id; key may not include that model.

**9. Browser Guard blocked my prompt.**  
Read the on-screen warning; remove or rephrase sensitive content; ticket IT if false positive.

**10. Certificate warning on ChatGPT after Guard install.**  
Stop and contact IT—do not proceed; CA trust failed.

**11. MCP asked me to authenticate—is that normal?**  
Yes for approved clients. Only authenticate tools **you** started.

**12. What is Re-authenticate?**  
Renewing a credential when one already exists; completing flow **replaces** the old token.

**13. Headers saved on MCP page—what next?**  
Close tab and retry the client action.

**14. Authentication failed page—what do I do?**  
Close tab; read error text; retry from client; report if unfamiliar.

**15. Does Guard slow all internet?**  
Generally only monitored AI traffic uses the local proxy/PAC.

**16. Can I uninstall Guard without IT?**  
Uninstall may require the **company uninstall key**; unauthorized removal can violate policy.

**17. Windows Defender keeps quarantining Guard.**  
Whitelist `%LOCALAPPDATA%\Programs\YP\Raksha\YP_Raksha.exe` or ask IT centrally.

**18. macOS says Install_YP_Raksha.command is damaged.**  
Use Right-click → Open; approve in Privacy & Security.

**19. Safari extension not ACTIVE.**  
Ensure YP_Raksha.app is running and Private Relay is off.

**20. Do I need Input Monitoring on macOS?**  
**No** for standard browser MITM DLP; Accessibility is optional for desktop AI apps only.

**21. Where is Guard health?**  
`http://127.0.0.1:18196/`

**22. Can I share my virtual key with a teammate?**  
No—request separate keys from IT.

**23. I rotated keys—do I update scripts?**  
Yes—update Bearer token everywhere; old key stops working after rotation.

**24. LLM Logs show redacted content.**  
Policy intentionally masks sensitive fields.

**25. SSO login loops.**  
Contact IT with browser, time, and whether private/incognito works.

---

### 12.2 Glossary

| Term | Meaning |
|------|---------|
| **Virtual Key** | A secret token representing your API access through YP-Raksha with budgets, models, and guardrails applied. |
| **Prompt** | An approved template in Prompt Repository combining system instructions and workflow for a task. |
| **Browser Guard** | YP-Raksha desktop agent enforcing DLP on monitored AI websites via local proxy and browser extensions. |
| **MCP** | Model Context Protocol—standard for connecting tools to AI clients through governed gateways. |
| **Workspace Access** | IT-assigned list of sidebar sections (Skills, Observability, Browser AI, etc.). |
| **Playground** | Chat UI inside Prompt Repository for a selected prompt. |
| **PAC** | Proxy Auto-Configuration file telling the OS/browser to route specific sites through Guard. |
| **MITM (in Guard context)** | Local TLS inspection to apply policy on HTTPS AI sites after trusting the enterprise CA. |
| **Observability** | Log areas (LLM, MCP) for gateway traffic review. |

---

### 12.3 How to get help — checklist for IT tickets

Before opening a ticket, collect:

| Item | Example | Notes |
|------|---------|-------|
| **Username** | `jane.doe` | Never send password. |
| **Time of issue** | `2025-12-07 14:32 IST` | Include timezone. |
| **Workspace URL** | `https://raksha.company.com` | No secrets in URL. |
| **Virtual key name** | `team-marketing-key` | **Not** the secret token. |
| **Screenshot** | Login error or Guard block | Redact unrelated data. |
| **Exact error text** | Copy from banner | Include HTTP status for API. |
| **Client/app** | Prompt Repository, curl, VS Code MCP | Version if known. |
| **Browser & OS** | Chrome 131 on Windows 11 | For UI/Guard issues. |
| **Guard log path** | Windows or macOS path from Sections 9.5/10.5 | Attach when asked. |
| **What you tried** | Logout/login, new virtual key model | Short numbered list. |

**Who to contact**

| Need | Contact |
|------|---------|
| Password, lockout, SSO | Corporate IT service desk |
| Prompt assignment, keys, models | YP-Raksha platform admin / AI team |
| Guard ZIP, CA trust, uninstall key | IT endpoint team |
| Approved AI content classes | Manager or information security |

---

*Document version **1.5** — YP-Raksha. For platform configuration and deployment, administrators should use the YP-Raksha Administrator Manual.*