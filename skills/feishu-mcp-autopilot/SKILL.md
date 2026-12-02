---
name: feishu-mcp-autopilot
description: >-
  End-to-end automated setup and verification runbook for connecting any AI
  Agent (Antigravity, Cursor, Claude Code/Desktop, Codex, Trae, Gemini CLI) to
  Feishu/Lark Cloud Docs via the official `@larksuiteoapi/lark-mcp` server.
  Uses browser automation to click through Feishu Developer Console setup
  (app creation, bot capability, redirect URL, user scopes, version publish),
  runs a 1-second `code=21001` tenant policy pre-flight, auto-opens the OAuth
  consent page so the human only scans QR to log in and clicks Authorize,
  verifies granted scopes via `whoami`, and safely writes cross-platform MCP
  configs (`npx.cmd` on Windows / `npx` on macOS & Linux). Use whenever a user
  asks to connect Feishu/Lark MCP, authorize Feishu Docs, or troubleshoot
  Feishu `21001` / OAuth / scope errors.
---

# Feishu Official MCP Autopilot (`feishu-mcp-autopilot`)

Connect any AI Agent to **Feishu / Lark Cloud Docs** via the official `@larksuiteoapi/lark-mcp` MCP server while reducing human effort to **only two explicit confirmations**:

1. Signing into `open.feishu.cn` (selecting an **Enterprise or Free Self-Created Team** tenant — not an unverified personal shell).
2. Clicking **"同意授权 / Authorize"** when the browser automatically pops open the OAuth consent page.

> **Human-in-the-Loop Safety Boundary**: Never bypass logins, QR codes, CAPTCHAs, or OAuth consent screens. Automate Developer Console form clicking, API pre-flights, browser URL opening, scope verification, and MCP config wiring; always hand identity login and final consent to the human user.

---

## Progressive Disclosure

- Console deep-links, Chinese/English button labels, browser click sequence & troubleshooting matrix: [Feishu Console Autopilot Guide](references/feishu-console-autopilot.md)
- Zero-dependency cross-platform Python stdlib setup helper CLI: [feishu_mcp_helper.py](scripts/feishu_mcp_helper.py)
- High-speed 2K local image batch uploader, aspect-ratio calibrator & public permission hardener: [feishu_docx_media.py](scripts/feishu_docx_media.py)

---

## 5-Step Autopilot Runbook

### Step 0 — Environment & Port `:3000` Pre-Flight
Run the zero-dependency helper before touching the browser:

```bash
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py check-env --port 3000
```

- Verifies `node >= 18.20` and `npx` / `npx.cmd`.
- Verifies `localhost:3000` is free (`EADDRINUSE` causes `lark-mcp login` to fail immediately).

### Step 1 — Enterprise / Free Team Tenant Check (Prevents `code=21001`)
Unverified personal accounts (e.g., personal-only or third-party-linked personal shells) are blocked by Feishu's OpenAPI gateway with **`code=21001: Access denied due to platform policy`**.
- Tell the user upfront to select an **Enterprise or Free Self-Created Team** tenant when signing into `open.feishu.cn` (creating a free 1-person team inside the Feishu app takes ~1 minute).

### Step 2 — Browser Autopilot in Feishu Developer Console
Read [references/feishu-console-autopilot.md](references/feishu-console-autopilot.md) for exact deep-links and UI targets. Using your browser automation tool (built-in browser subagent, Chrome DevTools MCP, Playwright, or Computer Use):

1. Open `https://open.feishu.cn/app` (or `https://open.larksuite.com/app` for international Lark).
2. **Hand off to human**: Pause while the user scans QR / logs in and selects their Enterprise/Team tenant.
3. **Auto-click create app**: Click **创建企业自建应用 (Create Custom App)** (e.g., `FeishuDocMCP`), open `/app/<app_id>/baseinfo`, and read `App ID` (`cli_...`) and `App Secret`.
4. **Immediate 1-second credential & tenant policy pre-flight**:
   ```bash
   python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py preflight-auth \
     --app-id "<APP_ID>" --app-secret "<APP_SECRET>"
   ```
   - Require `code == 0` and `has_token == true`.
   - If `code == 21001`, **stop immediately** — the selected tenant is a policy-blocked personal shell; ask the user to switch to an Enterprise/Team tenant before clicking anything else.
5. **Auto-click capability**: Navigate to `/app/<app_id>/capability` -> click **+ 添加** on **机器人 (Bot)**.
6. **Auto-click OAuth redirect URL**: Navigate to `/app/<app_id>/safe` -> under **重定向 URL (Redirect URL)** add `http://localhost:3000/callback` -> Save.
7. **Auto-click user permissions**: Navigate to `/app/<app_id>/auth` -> **MUST switch to the「用户身份权限 (User Permissions)」tab** (not App Permissions only) -> enable:
   - `offline_access` (long-lived refresh token)
   - `docx:document` (create, read & edit cloud docs)
   - `drive:drive` (cloud drive access & Markdown import)
   - `search:docs:read` (search cloud docs)
   - *(Optional)* `wiki:wiki` (if operating Wiki spaces)
8. **Auto-click create version & publish (Critical!)**:
   - Navigate to `/app/<app_id>/version` -> click **创建版本 (Create Version)** (`1.0.0`, notes `initial`).
   - Confirm **可用范围 (Availability)** includes the user (`<= 5` members publishes instantly without admin review).
   - Keep **对外共享 (External Sharing)** disabled (default).
   - Click **保存 (Save)** -> **申请线上发布 / 确认发布 (Publish)** and verify the top orange warning banner (`版本发布后，当前修改方可生效`) disappears.

*(If no browser automation tool is available in the current environment, walk the user through the 4 deep-links listed in [references/feishu-console-autopilot.md](references/feishu-console-autopilot.md) and continue from Step 3.)*

### Step 3 — One-Click OAuth Login (Auto-Opens Browser & Verifies Scopes)
**NEVER omit `--scope`** on `lark-mcp login` — omitting `--scope` only returns `["auth:user.id:read"]` even when document scopes are published!

Run:
```bash
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py login-and-open \
  --app-id "<APP_ID>" \
  --app-secret "<APP_SECRET>" \
  --scope "offline_access docx:document drive:drive search:docs:read"
```

- Spawns `lark-mcp login`, captures the live `http://localhost:3000/authorize?...` URL immediately, and **auto-opens the user's browser** so they never miss the 60-second timeout.
- **Hand off to human**: User clicks **"同意授权 / Authorize"** once in the popped browser tab.
- Automatically runs `lark-mcp whoami` afterwards and verifies `AccessToken Expired: false` plus every requested scope is granted.

### Step 4 — Write Cross-Platform MCP Client Configuration
Merge `lark-mcp` cleanly without overwriting existing MCP servers (auto-selects `npx.cmd` on Windows vs `npx` on macOS/Linux, configures `--token-mode auto --oauth -t preset.doc.default --scope "..."`):

```bash
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py write-config \
  --client auto \
  --app-id "<APP_ID>" \
  --app-secret "<APP_SECRET>" \
  --scope "offline_access docx:document drive:drive search:docs:read"
```

Supported `--client` targets: `auto`, `antigravity`, `cursor`, `claude-desktop`, `claude-code`, `trae`, or `custom --config-path <path>`.

### Step 5 — Reload MCP & End-to-End Verification
1. Ask the user to click **Refresh / Reload MCP** (or open a fresh session) so the AI client spawns `lark-mcp` with the updated config.
2. Verify live user-identity access by calling `docx_builtin_search` with `useUAT: true`.
3. When creating new Feishu docs from Markdown via `docx_builtin_import`, strictly keep **`len(file_name) <= 27`** (Feishu API hard limit) and pass `useUAT: true`.

### Step 6 — Optional: High-Speed 2K Local Image Batch Upload & Public Read-Only Hardening
Official `@larksuiteoapi/lark-mcp` currently omits binary multipart `drive/v1/medias/upload_all`. Whenever a user asks to insert or replace local high-res / 2K images inside a Feishu cloud document (or harden public link-sharing permissions):

1. **Inspect image block IDs**:
   ```bash
   python skills/feishu-mcp-autopilot/scripts/feishu_docx_media.py list-images \
     --app-id "<APP_ID>" --app-secret "<APP_SECRET>" --doc-id "<DOC_ID>"
   ```
2. **Apply declarative replace/insert/delete manifest** (`--encode jpg95` preserves full 2K/4K resolution at `JPEG quality=95, subsampling=0` ~6–8x smaller than raw PNG, disables `Expect: 100-continue`, uses `25s` fast retries + 2-worker parallel uploads, and calibrates native `width`/`height` on `replace_image`):
   ```bash
   python skills/feishu-mcp-autopilot/scripts/feishu_docx_media.py apply-plan \
     --app-id "<APP_ID>" --app-secret "<APP_SECRET>" --doc-id "<DOC_ID>" \
     --plan ./media_plan.json --encode jpg95 --workers 2
   ```
   - **Least-privilege default**: Automatically grants the app bot temporary `edit` collaborator access via UAT `drive.v1.permissionMember.create` and **auto-revokes it in `finally`** when done (safest for published/public docs).
   - **Long-lived working drafts**: Pass `--keep-bot-editor` if the user wants the bot to stay an editor permanently for frequent revisions.
   - **Proxy tip**: If TLS resets (`WinError 10054` / `curl 56` / `curl 28`) occur on `open.feishu.cn`, route `*.feishu.cn` via `DIRECT` in the local proxy client.
3. **One-command hardened public sharing** (`anyone_readable`, external viewers cannot edit/copy/export/re-share; auto-detects `/wiki/...` vs `/docx/...` URLs — critical when a doc is moved into a Wiki Space, which redirects `/docx/` -> `/wiki/` and resets `type="wiki"` permissions back to tenant-only):
   ```bash
   python skills/feishu-mcp-autopilot/scripts/feishu_docx_media.py harden-public-perm \
     --app-id "<APP_ID>" --app-secret "<APP_SECRET>" \
     --doc-id "<DOC_OR_WIKI_URL_OR_TOKEN>" --mode public-readonly
   ```
