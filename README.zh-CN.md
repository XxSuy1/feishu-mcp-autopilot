# feishu-mcp-autopilot（飞书官方 MCP 半自动打通通用 Skill）

[![Agent Skills](https://img.shields.io/badge/Agent_Skills-Compatible-2ea44f?style=flat-square)](https://agentskills.io)
[![Feishu MCP](https://img.shields.io/badge/Official-@larksuiteoapi%2Flark--mcp-3370ff?style=flat-square)](https://github.com/larksuite/lark-openapi-mcp)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square)](LICENSE)

[English](README.md) | **简体中文**

一套可丢给**任意 AI Agent**（Antigravity、Claude Code、Codex、Cursor、Trae、Gemini CLI 等）使用的通用开源 [Agent Skill](https://agentskills.io)，用来自动打通**飞书 / Lark 官方云文档 MCP（`@larksuiteoapi/lark-mcp`）**——**全程用户只需扫码登录 + 点一下「同意授权」即可完成！**

飞书开放平台 6 个页面的繁琐点击（建应用、加机器人能力、配回调地址、切「用户身份权限」勾全 4 项文档权限、创建版本并发布消掉橙色横幅）、1 秒预检 `code=21001` 个人号策略拦截、3000 端口冲突检测、自动弹浏览器打开 60 秒授权页、`whoami` 权限校验，以及跨系统无损写入 MCP 配置文件，全部交由 Agent + 内置零依赖 Python 脚本自动完成。

```mermaid
flowchart LR
    U1["用户：扫码登录飞书开放平台<br/>（选择企业/免费自建团队）"] --> A1["Agent 浏览器自动点击：<br/>创建自建应用 & 读取凭证"]
    A1 --> A2["脚本 1 秒预检：<br/>验证 code=0（提前拦截 21001）"]
    A2 --> A3["Agent 浏览器自动点击：<br/>机器人 + 回调URL + 用户权限 + 发布版本"]
    A3 --> A4["脚本 login-and-open：<br/>自动弹浏览器打开授权页"]
    A4 --> U2["用户：点击「同意授权」"]
    U2 --> A5["脚本 verify-whoami & write-config：<br/>核验 4 项权限 + 无损写入 MCP 配置"]
    A5 --> D["直接读写/搜索/导入飞书云文档"]
```

---

## 一键安装 Skill

```bash
npx skills add XxSuy1/feishu-mcp-autopilot
```

或直接将 `skills/feishu-mcp-autopilot/` 文件夹拷贝到任意支持 [Agent Skills](https://agentskills.io) 规范的 AI 工具技能目录（`.agents/skills/`、`.claude/skills/`、`~/.gemini/config/skills/` 等）。

### 扔给 AI Agent 的一句话指令

> *「按 `feishu-mcp-autopilot` 帮我打通飞书官方云文档 MCP：后台配置你自动帮我点，只在需要我扫码登录和点同意授权的时候喊我。」*

---

## 为什么这套 Skill 能一次打通？（已内置 7 个真实踩坑免疫）

1. **1 秒拦截个人号/豆包号 `code=21001` 策略封锁**：拿到凭证立刻直连 `tenant_access_token/internal` 预检，若命中 `21001` 立即提示切至企业/免费 1 人团队租户，不白费半小时。
2. **杜绝漏点「创建版本发布」**：自动检查 `保存 -> 确认发布` 直到顶部橙条「版本发布后，当前修改方可生效」消失；`<= 5` 人自用范围免审核秒过。
3. **强制显式传 `--scope`**：`lark-mcp login` 漏传 `--scope` 时飞书默认只给 `auth:user.id:read`（导致拿不到文档权限）；内置脚本强制带上 `offline_access docx:document drive:drive search:docs:read` 并解析 `whoami` 自动复核。
4. **告别 60 秒 OAuth 链接超时与 `EADDRINUSE`**：先验 `localhost:3000` 空闲状态，拉起登录瞬间自动在默认浏览器弹出授权页，用户无需复制链接，直接点同意。
5. **跨平台零破坏写入配置**：Windows 自动写 `npx.cmd`，macOS/Linux 自动写 `npx`，采用官方推荐 `--token-mode auto --oauth -t preset.doc.default,drive.v1.permissionPublic.get,drive.v1.permissionPublic.patch`，无损保留已有其他 MCP 服务。
6. **内置飞书 API 隐坑提示**：提醒客户端刷新 MCP 替换旧进程，并提示 `docx_builtin_import` 文件名上限为 `27` 字符。
7. **2K 本地高清图批量秒传 & 公开只读权限一键加固**：补齐官方 `lark-mcp` 缺失的二进制 `drive/v1/medias/upload_all` 传图短板——通过 `feishu_docx_media.py` 实现满分辨率 2K `JPEG q=95`（体积缩 6–8 倍、肉眼无损）+ 关闭 `Expect: 100-continue` 快速重试 + 2–3 路并发上传 + `replace_image` 原生宽高校准 + 自动临时授予/收回机器人编辑权限（频繁改动的草稿可加 `--keep-bot-editor` 常驻保留）+ 一键锁定外部只读防复制/导出。

---

## 独立辅助脚本用法（纯 Python 3.9+ 标准库，零 pip 依赖）

```bash
# 1. 环境与 localhost:3000 端口预检
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py check-env --port 3000

# 2. 1 秒凭证与租户策略预检（立即识别 code=21001）
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py preflight-auth \
  --app-id "<你的App_ID>" --app-secret "<你的App_Secret>"

# 3. 带完整文档 Scope 拉起 OAuth、自动弹浏览器授权并核验 whoami
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py login-and-open \
  --app-id "<你的App_ID>" --app-secret "<你的App_Secret>" \
  --scope "offline_access docx:document drive:drive search:docs:read"

# 4. 跨平台无损合并写入 Antigravity / Cursor / Claude / Trae 配置
python skills/feishu-mcp-autopilot/scripts/feishu_mcp_helper.py write-config \
  --client auto --app-id "<你的App_ID>" --app-secret "<你的App_Secret>"

# 5. 批量高速上传/替换 2K 本地渲染图（默认自动临时授权并在传完后收回，草稿可加 --keep-bot-editor）
python skills/feishu-mcp-autopilot/scripts/feishu_docx_media.py apply-plan \
  --app-id "<你的App_ID>" --app-secret "<你的App_Secret>" \
  --doc-id "<文档Token>" --plan ./media_plan.json --encode jpg95 --workers 2

# 6. 一键加固公开只读分享（外人免申请查看、禁止编辑/复制/导出/转分享）
python skills/feishu-mcp-autopilot/scripts/feishu_docx_media.py harden-public-perm \
  --app-id "<你的App_ID>" --app-secret "<你的App_Secret>" \
  --doc-id "<文档Token>" --mode public-readonly
```

---

## 仓库目录结构

```text
feishu-mcp-autopilot/
├── README.md                                      # 英文主文档
├── README.zh-CN.md                                # 中文说明文档
├── LICENSE                                        # MIT 协议
├── skills/feishu-mcp-autopilot/
│   ├── SKILL.md                                   # 通用跨 Agent 核心指令
│   ├── references/
│   │   └── feishu-console-autopilot.md            # 飞书后台 6 大深链、按钮定位与报错速查表
│   └── scripts/
│       ├── feishu_mcp_helper.py                   # 纯标准库跨平台预检/自动弹授权/写配置脚本
│       └── feishu_docx_media.py                   # 2K 本地配图高速批量上传/宽高校准/公开权限加固脚本
└── tests/
    └── test_feishu_mcp_skill.py                   # 单元测试 + AST + 链接与零密钥泄漏审计
```

---

## 运行自检测试

```bash
python tests/test_feishu_mcp_skill.py
```

---

## 开源协议

基于 [MIT License](LICENSE) 开源。
