# Feishu Developer Console Autopilot & Troubleshooting Matrix

Reference sheet for browser-capable AI Agents automating the Feishu/Lark Developer Console (`https://open.feishu.cn` or `https://open.larksuite.com`).

---

## 1. Exact Console Deep-Links & Auto-Click Sequence

Use direct URL navigation instead of hunting through sidebar menus. Replace `<APP_ID>` with the created `cli_...` identifier and `<DOMAIN>` with `https://open.feishu.cn` (China) or `https://open.larksuite.com` (International).

| Step | Direct URL | Target UI Controls (ZH / EN) | Expected Verified State |
| :---: | :--- | :--- | :--- |
| **1. Login & App Creation** | `<DOMAIN>/app` | **Pause for human login** (ensure top-right tenant is an Enterprise or Free Team tenant, NOT a personal shell). Then click `创建企业自建应用` / `Create Custom App`, enter name (e.g. `FeishuDocMCP`) & description -> `创建` / `Create`. | Redirected into `/app/<APP_ID>/...` |
| **2. Read Credentials** | `<DOMAIN>/app/<APP_ID>/baseinfo` | Read `App ID` (`cli_...`) and click copy/reveal on `App Secret`. Immediately run `feishu_mcp_helper.py preflight-auth`. | `code=0`, `has_token=true` (if `21001`, STOP — switch to Enterprise/Team tenant!) |
| **3. Add Bot Capability** | `<DOMAIN>/app/<APP_ID>/capability` | Locate card `机器人` / `Bot` -> click `+ 添加` / `+ Add`. | `机器人` badge appears enabled in left sidebar |
| **4. Redirect URL** | `<DOMAIN>/app/<APP_ID>/safe` | Under `重定向 URL` / `Redirect URL`, input `http://localhost:3000/callback` -> click `添加` / `Add` (and `保存` if shown). | `http://localhost:3000/callback` listed verbatim |
| **5. User Permissions (Scopes)** | `<DOMAIN>/app/<APP_ID>/auth` | **CRITICAL**: Switch to tab **`用户身份权限` / `User Permissions`** (do NOT leave on App Permissions!). Search & check: `offline_access`, `docx:document`, `drive:drive`, `search:docs:read` (optional: `wiki:wiki`) -> click `批量开通` / `Add`. | All 4 scopes show under granted/pending User Permissions |
| **6. Version & Instant Publish** | `<DOMAIN>/app/<APP_ID>/version` | Click `创建版本` / `Create Version` (or top orange banner `创建版本`). Fill version `1.0.0` (increment on updates), notes `init`. Confirm `可用范围` / `Availability` includes the user (`<= 5` members = auto-approved zero review). Leave `对外共享` / `External Sharing` unchecked. Click `保存` / `Save` -> `申请线上发布` / `确认发布` / `Publish`. | Status shows **`已发布` / `Published`** AND the top orange banner (`版本发布后，当前修改方可生效`) disappears completely |

---

## 2. Human-in-the-Loop Fallback (When No Browser Tool Is Available)

If the host Agent runs in a pure CLI environment without browser automation, send the user ONLY these 4 direct deep-links in one turn:
1. Create app & copy credentials: `https://open.feishu.cn/app`
2. Add redirect `http://localhost:3000/callback`: `https://open.feishu.cn/app/<APP_ID>/safe`
3. Enable **User Permissions** (`offline_access`, `docx:document`, `drive:drive`, `search:docs:read`): `https://open.feishu.cn/app/<APP_ID>/auth`
4. Click `创建版本` -> `保存` -> `确认发布`: `https://open.feishu.cn/app/<APP_ID>/version`

Then resume with `feishu_mcp_helper.py preflight-auth` -> `login-and-open` -> `write-config`.

---

## 3. Production Troubleshooting Matrix (Verified Fixes)

| Symptom / Error | Exact Root Cause | Immediate Fix |
| :--- | :--- | :--- |
| **`code=21001`: `Access denied due to platform policy`** | App was created inside an unverified personal account / third-party-linked personal shell restricted by Feishu's gateway policy. | Create a free 1-person Team/Enterprise organization inside Feishu (or switch to an existing Enterprise tenant), create the self-built app there, and verify `preflight-auth` returns `code=0`. |
| **`当前账号无法使用 "<App>"`** during browser OAuth | Either (a) the app version was never published (orange banner `版本发布后，当前修改方可生效` is still visible), (b) the user is not in `可用范围`, or (c) browser is signed into a different tenant than the app's tenant. | Verify tenant matches, add user to `可用范围`, click `创建版本` -> `保存` -> `确认发布` until the orange banner disappears. |
| **`whoami` shows only `["auth:user.id:read"]`** (missing `docx:document` / `drive:drive`) | `lark-mcp login` was invoked without an explicit `--scope` flag, OR scopes were only enabled under *App Permissions* instead of *User Permissions*. | Confirm scopes under **用户身份权限 (User Permissions)** + publish new version, then re-run `feishu_mcp_helper.py login-and-open --scope "offline_access docx:document drive:drive search:docs:read"`. |
| **`Error: listen EADDRINUSE :::3000`** | A previous 60-second OAuth listener (from CLI or a stale MCP server) is still bound to `localhost:3000`. | Wait up to 60 seconds or reload the MCP server; confirm `feishu_mcp_helper.py check-env --port 3000` reports `"port_free": true`. |
| **MCP tool still prompts for an old/deleted `App ID` (`code=10217`)** | The host AI client spawned `lark-mcp` before `mcp_config.json` was updated and kept the old child process alive. | Click **Refresh / Reload MCP** in the host AI client UI (or start a fresh conversation) so it spawns `lark-mcp` with the updated credentials. |
| **`docx_builtin_import` rejects `file_name`** | Feishu's `docx_builtin_import` schema enforces `maxLength: 27` characters on `file_name`. | Trim `file_name` to `<= 27` characters (full document title still goes inside Markdown `# H1`). |
| **`spawn npx ENOENT` on Windows** | Windows GUI/Node MCP hosts require `"command": "npx.cmd"` instead of bare `"npx"`. | Always write config via `feishu_mcp_helper.py write-config`, which automatically picks `npx.cmd` on Windows and `npx` on macOS/Linux. |
| **`drive.v1.media.uploadAll` missing from `lark-mcp` tools** | `@larksuiteoapi/lark-mcp` focuses on JSON endpoints and omits binary multipart image upload. | Use bundled `scripts/feishu_docx_media.py apply-plan` (official `POST /open-apis/drive/v1/medias/upload_all` + `PATCH .../blocks/{id}` `replace_image`). |
| **`code=1061004: forbidden` on `drive/v1/medias/upload_all`** | The doc was created under user identity (`useUAT: true`) and is read-only/private, so the app bot (`tenant_access_token`) is not yet a document editor. | Grant temporary `edit` collaborator access to the bot's `open_id` (`GET /open-apis/bot/v3/info`) via UAT `drive.v1.permissionMember.create`, upload, then auto-revoke (handled automatically by `feishu_docx_media.py`; pass `--keep-bot-editor` on active drafts). |
| **Replaced image appears stretched / keeps old aspect ratio** | Docx v1 `PATCH replace_image` preserves the prior block's `width` and `height` unless explicitly updated. | Always pass native `"width"` and `"height"` in `replace_image` (automated by `feishu_docx_media.py`). |
| **Slow uploads, `curl (28)/(56)`, or TLS `WinError 10054` to `open.feishu.cn`** | (a) Raw 4–5 MB PNGs stall on `Expect: 100-continue` or long timeouts, or (b) a local TUN proxy is routing domestic `open.feishu.cn` through an unstable/overseas node. | Use `feishu_docx_media.py` (`--encode jpg95` keeps full 2K/4K resolution at ~6–8x smaller size + `-H "Expect:"` + `25s` timeout + 2 workers) AND add a `DIRECT` rule for `*.feishu.cn` in the proxy client. |
| **External users lose access after doc redirects `/docx/...` -> `/wiki/...`** | Moving a cloud doc into a Feishu Wiki Space wraps it in a `/wiki/<node_token>` node (redirecting old `/docx/` URLs automatically) and resets public permissions to `type="wiki"` defaults (`external_access=false`, `tenant_readable`). | Pass the `/wiki/<node_token>` URL (or `--doc-type wiki`) to `feishu_docx_media.py harden-public-perm --mode public-readonly` — it targets `params={"type": "wiki"}` and restores `anyone_readable` without requiring extra `wiki:wiki` scopes. |
