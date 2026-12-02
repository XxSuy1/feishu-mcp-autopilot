#!/usr/bin/env python3
"""Zero-dependency cross-platform CLI helper for Feishu/Lark official MCP setup.

Subcommands (pure Python 3.9+ stdlib — no pip packages required):
- ``check-env``       : Verify Node >= 18.20, npx/npx.cmd binary, and localhost callback port freedom.
- ``preflight-auth``  : Probe Feishu/Lark ``tenant_access_token/internal`` (catches ``code=21001``
                        personal-tenant policy blocks in 1 second before configuring scopes).
- ``login-and-open``  : Run ``@larksuiteoapi/lark-mcp login`` with explicit ``--scope``, immediately
                        auto-open the generated ``http://localhost:3000/authorize?...`` URL in the
                        user's browser so they only click Authorize, then verify ``whoami`` scopes.
- ``verify-whoami``   : Parse ``lark-mcp whoami`` and verify all required scopes are active.
- ``write-config``    : Safely merge ``lark-mcp`` into Antigravity, Cursor, Claude Desktop, Claude
                        Code, Trae, or a custom JSON config (preserves all existing MCP servers).
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

DEFAULT_SCOPES = "offline_access docx:document drive:drive search:docs:read"
DEFAULT_TOOLS = "preset.doc.default,drive.v1.permissionPublic.get,drive.v1.permissionPublic.patch"
DEFAULT_DOMAIN = "https://open.feishu.cn"
AUTH_URL_RE = re.compile(r"(https?://(?:localhost|127\.0\.0\.1):\d+/authorize\S+)")


def get_npx_cmd(system_name: Optional[str] = None) -> str:
    sys_n = (system_name or platform.system()).lower()
    return "npx.cmd" if sys_n.startswith("win") else "npx"


def is_port_free(port: int, host: str = "127.0.0.1") -> bool:
    for family, bind_host in ((socket.AF_INET, host), (socket.AF_INET6, "::1")):
        try:
            with socket.socket(family, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((bind_host, port))
        except OSError:
            if family == socket.AF_INET:
                return False
            # IPv6 loopback may be disabled on some containers; only fail if EADDRINUSE
            try:
                with socket.socket(family, socket.SOCK_STREAM) as s2:
                    if s2.connect_ex((bind_host, port)) == 0:
                        return False
            except OSError:
                pass
    return True


def parse_node_version(raw: str) -> Tuple[int, int, int]:
    m = re.search(r"v?(\d+)\.(\d+)\.(\d+)", raw.strip())
    if not m:
        return (0, 0, 0)
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def check_environment(port: int = 3000) -> Dict:
    npx_bin = get_npx_cmd()
    node_path = shutil.which("node")
    npx_path = shutil.which(npx_bin) or shutil.which("npx")
    node_ver_str = ""
    node_ver = (0, 0, 0)
    if node_path:
        try:
            res = subprocess.run([node_path, "-v"], capture_output=True, text=True, timeout=10, check=False)
            node_ver_str = res.stdout.strip()
            node_ver = parse_node_version(node_ver_str)
        except Exception:
            pass
    port_free = is_port_free(port)
    node_ok = node_ver >= (18, 20, 0)
    return {
        "os": platform.system(),
        "node_path": node_path,
        "node_version": node_ver_str,
        "node_ok": node_ok,
        "npx_command": npx_bin,
        "npx_path": npx_path,
        "port": port,
        "port_free": port_free,
        "ready": bool(node_ok and npx_path and port_free),
    }


def preflight_tenant_auth(app_id: str, app_secret: str, domain: str = DEFAULT_DOMAIN, timeout: int = 15) -> Dict:
    """Verify App ID / App Secret against Feishu/Lark official internal tenant token endpoint."""
    url = domain.rstrip("/") + "/open-apis/auth/v3/tenant_access_token/internal"
    payload = json.dumps({"app_id": app_id, "app_secret": app_secret}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            data = json.loads(body)
        except Exception:
            data = {"code": exc.code, "msg": body}
    except Exception as exc:
        return {"ok": False, "code": -1, "msg": str(exc), "diagnosis": "Network request failed."}

    code = int(data.get("code", -1))
    msg = str(data.get("msg", ""))
    has_token = bool(data.get("tenant_access_token"))
    diagnosis = "OK: App credentials and tenant policy verified."
    if code == 21001:
        diagnosis = (
            "BLOCKED (code=21001): Feishu gateway denied this personal/unverified tenant by platform policy. "
            "Switch to an Enterprise or free self-created Team tenant and create the app there."
        )
    elif code == 10217:
        diagnosis = "ERROR (code=10217): App has been deleted. Create or select an active app."
    elif code != 0:
        diagnosis = f"ERROR (code={code}): {msg}. Verify App ID, App Secret, and domain ({domain})."

    return {
        "ok": code == 0 and has_token,
        "code": code,
        "msg": msg,
        "has_token": has_token,
        "expire": data.get("expire"),
        "diagnosis": diagnosis,
    }


def parse_whoami_output(raw: str, expected_app_id: Optional[str] = None, required_scopes: Sequence[str] = ()) -> Dict:
    """Parse ``lark-mcp whoami`` stdout to confirm token validity and granted scopes."""
    app_match = re.search(r"App ID:\s*(\S+)", raw)
    exp_match = re.search(r"AccessToken Expired:\s*(true|false)", raw, re.IGNORECASE)
    found_app = app_match.group(1) if app_match else None
    expired = (exp_match.group(1).lower() == "true") if exp_match else True

    scopes: List[str] = []
    json_match = re.search(r"\{[\s\S]*\}", raw)
    if json_match:
        try:
            tok = json.loads(json_match.group(0))
            if isinstance(tok.get("scopes"), list):
                scopes = [str(s) for s in tok["scopes"]]
        except json.JSONDecodeError:
            pass

    missing = [s for s in required_scopes if s not in scopes]
    app_ok = (expected_app_id is None) or (found_app == expected_app_id)
    ok = bool(found_app and app_ok and (not expired) and (not missing))
    return {
        "ok": ok,
        "app_id": found_app,
        "expired": expired,
        "scopes": scopes,
        "missing_scopes": missing,
    }


def run_whoami(expected_app_id: Optional[str] = None, required_scopes: Sequence[str] = ()) -> Dict:
    npx_bin = get_npx_cmd()
    res = subprocess.run(
        [npx_bin, "-y", "@larksuiteoapi/lark-mcp", "whoami"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    return parse_whoami_output(res.stdout + "\n" + res.stderr, expected_app_id=expected_app_id, required_scopes=required_scopes)


def run_login_and_open(
    app_id: str,
    app_secret: str,
    *,
    scope: str = DEFAULT_SCOPES,
    domain: str = DEFAULT_DOMAIN,
    port: int = 3000,
    auto_open: bool = True,
) -> Dict:
    """Spawn ``lark-mcp login --scope ...``, auto-open the browser consent URL, and verify whoami."""
    if not is_port_free(port):
        return {
            "ok": False,
            "error": f"Port {port} is already in use (EADDRINUSE). Wait for any previous 60s auth listener to exit or free port {port}.",
        }

    npx_bin = get_npx_cmd()
    cmd = [
        npx_bin, "-y", "@larksuiteoapi/lark-mcp", "login",
        "-a", app_id,
        "-s", app_secret,
        "-p", str(port),
        "--scope", scope,
    ]
    if domain and domain != DEFAULT_DOMAIN:
        cmd.extend(["-d", domain])

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    auth_url: Optional[str] = None
    opened = False
    lines: List[str] = []
    assert proc.stdout is not None
    for line in proc.stdout:
        lines.append(line.rstrip())
        print(line, end="", flush=True)
        if not auth_url:
            m = AUTH_URL_RE.search(line)
            if m:
                auth_url = m.group(1)
                if auto_open:
                    try:
                        if platform.system().lower().startswith("win"):
                            os.startfile(auth_url)  # type: ignore[attr-defined]
                        else:
                            webbrowser.open(auth_url, new=2)
                        opened = True
                        print(f"[feishu_mcp_helper] Auto-opened browser for human consent -> {auth_url}", flush=True)
                    except Exception as exc:
                        print(f"[feishu_mcp_helper] Could not auto-open browser ({exc}); open URL manually.", flush=True)

    rc = proc.wait(timeout=90)
    req_scopes = [s for s in re.split(r"[\s,]+", scope.strip()) if s]
    whoami = run_whoami(expected_app_id=app_id, required_scopes=req_scopes) if rc == 0 else {"ok": False}
    return {
        "ok": rc == 0 and bool(whoami.get("ok")),
        "returncode": rc,
        "auth_url": auth_url,
        "browser_opened": opened,
        "whoami": whoami,
    }


def build_mcp_server_entry(
    app_id: str,
    app_secret: str,
    *,
    tools: str = DEFAULT_TOOLS,
    scope: str = DEFAULT_SCOPES,
    token_mode: str = "auto",
    domain: str = DEFAULT_DOMAIN,
    system_name: Optional[str] = None,
) -> Dict:
    """Build cross-platform ``lark-mcp`` server entry for standard MCP JSON configs."""
    args = [
        "-y",
        "@larksuiteoapi/lark-mcp",
        "mcp",
        "-a",
        app_id,
        "-s",
        app_secret,
        "-t",
        tools,
        "--token-mode",
        token_mode,
        "--oauth",
        "--scope",
        scope,
    ]
    if domain and domain != DEFAULT_DOMAIN:
        args.extend(["-d", domain])
    return {"command": get_npx_cmd(system_name), "args": args}


def resolve_client_config_path(client: str, custom_path: Optional[Path] = None, home_dir: Optional[Path] = None) -> Path:
    if client == "custom":
        if custom_path is None:
            raise ValueError("--config-path is required when --client custom")
        return custom_path
    home = home_dir or Path.home()
    sys_n = platform.system().lower()

    candidates: Dict[str, Path] = {
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
        "cursor": home / ".cursor" / "mcp.json",
        "claude-code": Path.cwd() / ".mcp.json",
        "trae": home / ".trae" / "mcp_config.json",
        "claude-desktop": (
            (Path(os.environ.get("APPDATA", str(home / "AppData" / "Roaming"))) / "Claude" / "claude_desktop_config.json")
            if sys_n.startswith("win")
            else (
                home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
                if sys_n == "darwin"
                else home / ".config" / "Claude" / "claude_desktop_config.json"
            )
        ),
    }
    if client == "auto":
        for key in ("antigravity", "cursor", "claude-desktop", "trae", "claude-code"):
            if candidates[key].is_file():
                return candidates[key]
        return candidates["antigravity"]
    if client not in candidates:
        raise ValueError(f"Unknown client {client!r}. Choose from: auto, {', '.join(candidates)}, custom")
    return candidates[client]


def merge_mcp_config(
    config_path: Path,
    server_entry: Dict,
    *,
    server_name: str = "lark-mcp",
    dry_run: bool = False,
) -> Dict:
    """Safely merge ``server_name`` into ``mcpServers`` while preserving all existing servers."""
    if config_path.is_file():
        data = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Existing config {config_path} is not a JSON object")
    else:
        data = {}

    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(f"'mcpServers' in {config_path} is not a JSON object")
    servers[server_name] = server_entry

    if not dry_run:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"ok": True, "config_path": str(config_path), "server_name": server_name, "servers": sorted(servers.keys()), "dry_run": dry_run}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Cross-platform Feishu/Lark MCP setup & verification helper.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_env = sub.add_parser("check-env", help="Verify Node, npx, and callback port availability.")
    p_env.add_argument("--port", type=int, default=3000)

    p_pre = sub.add_parser("preflight-auth", help="Verify App ID/Secret and check for code=21001 policy blocks.")
    p_pre.add_argument("--app-id", required=True)
    p_pre.add_argument("--app-secret", required=True)
    p_pre.add_argument("--domain", default=DEFAULT_DOMAIN)

    p_log = sub.add_parser("login-and-open", help="Run lark-mcp login with explicit scopes and auto-open browser.")
    p_log.add_argument("--app-id", required=True)
    p_log.add_argument("--app-secret", required=True)
    p_log.add_argument("--scope", default=DEFAULT_SCOPES)
    p_log.add_argument("--domain", default=DEFAULT_DOMAIN)
    p_log.add_argument("--port", type=int, default=3000)
    p_log.add_argument("--no-browser", action="store_true")

    p_who = sub.add_parser("verify-whoami", help="Verify active lark-mcp user session and required scopes.")
    p_who.add_argument("--app-id", default=None)
    p_who.add_argument("--scope", default=DEFAULT_SCOPES)

    p_cfg = sub.add_parser("write-config", help="Merge lark-mcp entry safely into an AI client MCP JSON config.")
    p_cfg.add_argument("--client", default="auto", choices=("auto", "antigravity", "cursor", "claude-desktop", "claude-code", "trae", "custom"))
    p_cfg.add_argument("--config-path", type=Path, default=None)
    p_cfg.add_argument("--server-name", default="lark-mcp")
    p_cfg.add_argument("--app-id", required=True)
    p_cfg.add_argument("--app-secret", required=True)
    p_cfg.add_argument("--tools", default=DEFAULT_TOOLS)
    p_cfg.add_argument("--scope", default=DEFAULT_SCOPES)
    p_cfg.add_argument("--token-mode", default="auto", choices=("auto", "user_access_token", "tenant_access_token"))
    p_cfg.add_argument("--domain", default=DEFAULT_DOMAIN)
    p_cfg.add_argument("--dry-run", action="store_true")

    args = ap.parse_args(argv)

    if args.cmd == "check-env":
        res = check_environment(port=args.port)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["ready"] else 1

    if args.cmd == "preflight-auth":
        res = preflight_tenant_auth(args.app_id, args.app_secret, domain=args.domain)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["ok"] else 1

    if args.cmd == "login-and-open":
        res = run_login_and_open(
            args.app_id,
            args.app_secret,
            scope=args.scope,
            domain=args.domain,
            port=args.port,
            auto_open=not args.no_browser,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["ok"] else 1

    if args.cmd == "verify-whoami":
        req_scopes = [s for s in re.split(r"[\s,]+", args.scope.strip()) if s]
        res = run_whoami(expected_app_id=args.app_id, required_scopes=req_scopes)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res["ok"] else 1

    if args.cmd == "write-config":
        cfg_path = resolve_client_config_path(args.client, custom_path=args.config_path)
        entry = build_mcp_server_entry(
            args.app_id,
            args.app_secret,
            tools=args.tools,
            scope=args.scope,
            token_mode=args.token_mode,
            domain=args.domain,
        )
        res = merge_mcp_config(cfg_path, entry, server_name=args.server_name, dry_run=args.dry_run)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
