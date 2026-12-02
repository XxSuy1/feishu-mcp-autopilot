# feishu-mcp-autopilot

[![Agent Skills](https://img.shields.io/badge/Agent_Skills-Compatible-2ea44f?style=flat-square)](https://agentskills.io)
[![Feishu MCP](https://img.shields.io/badge/Official-@larksuiteoapi%2Flark--mcp-3370ff?style=flat-square)](https://github.com/larksuite/lark-openapi-mcp)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)

**English** | [简体中文](README.zh-CN.md)

A universal, cross-agent [Agent Skill](https://agentskills.io) that lets **any AI Agent** (Antigravity, Claude Code, Codex, Cursor, Trae, Gemini CLI) connect a user's **Feishu / Lark Cloud Docs** via the official `@larksuiteoapi/lark-mcp` server — **so the human only scans QR to log in and clicks "Authorize"**.

Everything else — clicking through the 6 Feishu Developer Console pages, catching `code=21001` personal-tenant gateway blocks in 1 second, adding the bot capability, configuring `http://localhost:3000/callback`, enabling User Permissions (`offline_access`, `docx:document`, `drive:drive`, `search:docs:read`), publishing the app version, auto-opening the 60-second OAuth browser tab, verifying granted scopes via `whoami`, and writing cross-platform MCP JSON configs — is handled automatically by the Agent + bundled zero-dependency helper CLI.

```mermaid
flowchart LR
    U1["Human: Scan QR to Sign In<br/>(Enterprise / Free Team Tenant)"] --> A1["Agent Browser Autopilot:<br/>Create App & Read Credentials"]
    A1 --> A2["CLI Pre-Flight:<br/>Verify code=0 (Catch 21001)"]
    A2 --> A3["Agent Browser Autopilot:<br/>Bot + Callback + User Scopes + Publish"]
    A3 --> A4["CLI login-and-open:<br/>Auto-Pop Browser OAuth Tab"]
    A4 --> U2["Human: Click Authorize"]
    U2 --> A5["CLI verify-whoami & write-config:<br/>Verify Scopes + Merge MCP JSON"]
    A5 --> D["Live Feishu Cloud Docs Ready<br/>(Search / Read / Markdown Import)"]
```

---

## Install as an Agent Skill

```bash
npx skills add XxSuy1/feishu-mcp-autopilot
```

Or copy `skills/feishu-mcp-autopilot/` into your agent's skills directory (`.agents/skills/`, `.claude/skills/`, `~/.gemini/config/skills/`, etc.).

### One-Sentence Prompt Once Installed

> *"Use `feishu-mcp-autopilot` to connect my Feishu Docs to this AI client — automate all the Developer Console clicks and only pause when I need to scan QR or click Authorize."*

---

## Battle-Tested Pitfalls Eliminated Automatically

1. **Instant `code=21001` Tenant Policy Detection**: Probes `auth/v3/tenant_access_token/internal` immediately after app creation so unverified personal/third-party-linked shells are caught in 1 second instead of failing silently later.
2. **Zero Forgotten Version Publishes**: Verifies `创建版本 -> 保存 -> 确认发布` completes and the orange banner (`版本发布后，当前修改方可生效`) disappears.
3. **Explicit User Scopes on BOTH `login` & `mcp`**: Always passes `--scope "offline_access docx:document drive:drive search:docs:read"` (omitting `--scope` silently yields only `auth:user.id:read`!) and parses `lark-mcp whoami` to confirm every scope is active.
4. **Zero Missed 60-Second OAuth Windows**: Checks `localhost:3000` for `EADDRINUSE` first, then automatically opens the live `http://localhost:3000/authorize?...` URL in the user's browser the instant it is printed.
5. **Cross-OS & Non-Destructive Config Writing**: Automatically uses `npx.cmd` on Windows and `npx` on macOS/Linux, configures `--token-mode auto --oauth -t preset.doc.default,drive.v1.permissionPublic.get,drive.v1.permissionPublic.patch`, and preserves all existing entries in `mcpServers`.
6. **High-Speed 2K Local Image Batch Upload & Public Read-Only Hardening**: Bridges `@larksuiteoapi/lark-mcp`'s missing binary `drive/v1/medias/upload_all` via `feishu_docx_media.py` — full-resolution 2K `JPEG q=95` optimization (6–8x smaller than raw PNG), `-H "Expect:"` anti-stall retries, 2–3 worker parallel uploads, native aspect-ratio calibration on `replace_image`, least-privilege temporary bot editor grant/revoke (or `--keep-bot-editor` for working drafts), and 1-command hardened `anyone_readable` sharing.

---

## Standalone Zero-Dependency Helper CLI

Runs on pure Python 3.9+ stdlib (zero `pip` installs):

```bash
# 1. Verify Node >= 18.20, npx/npx.cmd, and free localhost:3000
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py check-env --port 3000

# 2. 1-second credential & tenant-policy pre-flight (catches code=21001)
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py preflight-auth \
  --app-id "<YOUR_APP_ID>" --app-secret "<YOUR_APP_SECRET>"

# 3. Launch OAuth login with explicit scopes, auto-open browser, and verify whoami
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py login-and-open \
  --app-id "<YOUR_APP_ID>" --app-secret "<YOUR_APP_SECRET>" \
  --scope "offline_access docx:document drive:drive search:docs:read"

# 4. Safely merge lark-mcp into Antigravity / Cursor / Claude Desktop / Claude Code / Trae
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py write-config \
  --client auto --app-id "<YOUR_APP_ID>" --app-secret "<YOUR_APP_SECRET>"

# 5. Batch upload/replace high-res 2K local images (auto-grants & revokes bot editor access)
python skills/feishu-mcp-autopilot/scripts/feishu_docx_media.py apply-plan \
  --app-id "<YOUR_APP_ID>" --app-secret "<YOUR_APP_SECRET>" \
  --doc-id "<DOC_ID>" --plan ./media_plan.json --encode jpg95 --workers 2

# 6. Harden public read-only sharing (anyone with link can view; no edit/copy/export/re-share)
python skills/feishu-mcp-autopilot/scripts/feishu_docx_media.py harden-public-perm \
  --app-id "<YOUR_APP_ID>" --app-secret "<YOUR_APP_SECRET>" \
  --doc-id "<DOC_ID>" --mode public-readonly
```

---

## Repository Layout

```text
feishu-mcp-autopilot/
├── README.md
├── README.zh-CN.md
├── LICENSE
├── skills/
│   └── feishu-mcp-autopilot/
│       ├── SKILL.md                               # Universal Agent Skill SOP
│       ├── references/
│       │   └── feishu-console-autopilot.md        # Console deep-links, UI targets & error matrix
│       └── scripts/
│           ├── feishu_mcp_helper.py               # Zero-dependency cross-platform MCP setup helper
│           └── feishu_docx_media.py               # High-speed 2K image batch uploader & perm hardener
└── tests/
    └── test_feishu_mcp_skill.py                   # Unit tests + AST + link & secret-leak audit
```

---

## Testing

```bash
python tests/test_feishu_mcp_skill.py
```

---

## License

MIT License — see [LICENSE](LICENSE).
