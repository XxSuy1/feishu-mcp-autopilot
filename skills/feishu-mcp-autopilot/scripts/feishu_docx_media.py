#!/usr/bin/env python3
"""High-speed Feishu/Lark Docx 2K image batch uploader, replacer & public-permission helper.

Bridges the gap in official ``@larksuiteoapi/lark-mcp`` (which currently omits binary
multipart ``drive/v1/medias/upload_all``) using 100% documented Feishu OpenAPI endpoints.

Key production optimizations baked in:
- Full-resolution 2K/4K visually lossless JPEG optimization (``quality=95, subsampling=0``
  when Pillow is installed; falls back cleanly to original file with zero hard pip deps).
- Anti-stall ``curl`` multipart upload (``--http1.1``, ``-H "Expect:"`` to avoid proxy
  ``100-continue`` hangs, short 25s timeout + automatic retries on TLS/connection resets),
  with pure Python stdlib ``urllib`` fallback when ``curl`` is unavailable.
- Controlled parallel uploads (default 2 workers) + rate-limit-safe serialized block PATCH.
- Automatic native ``width``/``height`` calibration on ``replace_image`` so replaced blocks
  never stay stretched to an earlier image's dimensions.
- Optional temporary bot collaborator grant (``--grant-temp-editor``) via ``lark-mcp`` UAT,
  auto-revoked in ``finally`` by default for least privilege — or kept permanently on active
  working drafts with ``--keep-bot-editor``.

Subcommands:
- ``list-images``        : Inspect all image blocks (and optional placeholder text) in a docx.
- ``apply-plan``         : Execute a declarative JSON manifest (replace / insert / delete).
- ``harden-public-perm`` : Set safe public read-only (or tenant-only) link-sharing permissions.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

DEFAULT_DOMAIN = "https://open.feishu.cn"
FEISHU_URL_RE = re.compile(r"/(docx|wiki|doc|sheets|base|slides|mindnote)/([A-Za-z0-9]+)")


def parse_feishu_doc_ref(ref: str, explicit_type: str = "auto") -> Tuple[str, str]:
    """Extract ``(token, perm_type)`` from either a bare token or full Feishu/Lark URL.

    Auto-detects ``/wiki/<node_token>`` vs ``/docx/<doc_token>`` so public permission
    hardening targets the exact permission layer (moving a docx into a Wiki Space wraps it
    in a ``/wiki/<node_token>`` whose ``type='wiki'`` permission resets to tenant-only).
    """
    m = FEISHU_URL_RE.search(ref.strip())
    if m:
        raw_kind, tok = m.group(1), m.group(2)
        kind_map = {"docx": "docx", "wiki": "wiki", "doc": "doc", "sheets": "sheet", "base": "bitable", "slides": "slides", "mindnote": "mindnote"}
        detected = kind_map.get(raw_kind, "docx")
        return tok, (detected if explicit_type == "auto" else explicit_type)
    return ref.strip(), ("docx" if explicit_type == "auto" else explicit_type)


def get_npx_cmd(system_name: Optional[str] = None) -> str:
    sys_n = (system_name or platform.system()).lower()
    return "npx.cmd" if sys_n.startswith("win") else "npx"


def get_curl_bin(system_name: Optional[str] = None) -> Optional[str]:
    sys_n = (system_name or platform.system()).lower()
    if sys_n.startswith("win"):
        return shutil.which("curl.exe") or shutil.which("curl")
    return shutil.which("curl")


def read_image_dimensions(path: Path) -> Tuple[int, int]:
    """Read (width, height) of PNG or JPEG using pure Python stdlib (no Pillow required)."""
    data = path.read_bytes()
    # PNG signature + IHDR chunk
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    # JPEG SOF0/SOF1/SOF2 marker scan
    if len(data) >= 4 and data[:2] == b"\xff\xd8":
        i = 2
        n = len(data)
        while i + 4 < n:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", data[i : i + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    h, w = struct.unpack(">HH", data[i + 3 : i + 7])
                    return int(w), int(h)
            i += seg_len
    # Fallback to Pillow if installed (e.g., WebP/BMP)
    try:
        from PIL import Image  # type: ignore

        with Image.open(path) as im:
            return int(im.size[0]), int(im.size[1])
    except Exception as exc:
        raise ValueError(f"Unsupported or unreadable image dimensions for {path}: {exc}") from exc


def prepare_upload_image(
    src_path: Path,
    tmp_dir: Path,
    *,
    encode: str = "jpg95",
    upload_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Prepare image file for upload, preserving full native resolution.

    When ``encode == 'jpg95'`` and Pillow is available, converts heavy PNGs to visually
    lossless ``JPEG quality=95, subsampling=0`` (typically 6-8x smaller while keeping exact
    2K/4K pixel resolution). Falls back gracefully to the original file if Pillow is absent.
    """
    if not src_path.is_file():
        raise FileNotFoundError(f"Image not found: {src_path}")

    orig_w, orig_h = read_image_dimensions(src_path)
    ext = src_path.suffix.lower()

    if encode == "jpg95" and ext in (".png", ".bmp", ".tif", ".tiff", ".webp"):
        try:
            from PIL import Image  # type: ignore

            stem = Path(upload_name).stem if upload_name else src_path.stem
            out_name = f"{stem}.jpg"
            out_path = tmp_dir / f"{uuid.uuid4().hex[:8]}_{out_name}"
            with Image.open(src_path) as im:
                rgb = im.convert("RGB")
                rgb.save(out_path, "JPEG", quality=95, subsampling=0, optimize=True)
            return {
                "path": out_path,
                "file_name": out_name,
                "mime": "image/jpeg",
                "width": orig_w,
                "height": orig_h,
                "size": out_path.stat().st_size,
                "reencoded": True,
            }
        except ImportError:
            pass

    mime = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
    final_name = upload_name or src_path.name
    return {
        "path": src_path,
        "file_name": final_name,
        "mime": mime,
        "width": orig_w,
        "height": orig_h,
        "size": src_path.stat().st_size,
        "reencoded": False,
    }


def build_curl_upload_cmd(
    curl_bin: str,
    *,
    domain: str,
    token: str,
    block_id: str,
    file_path: Path,
    file_name: str,
    mime: str,
    size: int,
    connect_timeout: int = 10,
    max_time: int = 25,
) -> List[str]:
    """Build hardened curl command with ``-H Expect:`` to avoid proxy 100-continue stalls."""
    url = domain.rstrip("/") + "/open-apis/drive/v1/medias/upload_all"
    return [
        curl_bin,
        "-sS",
        "--http1.1",
        "--connect-timeout",
        str(connect_timeout),
        "--max-time",
        str(max_time),
        "-X",
        "POST",
        url,
        "-H",
        f"Authorization: Bearer {token}",
        "-H",
        "Expect:",
        "-F",
        f"file_name={file_name}",
        "-F",
        "parent_type=docx_image",
        "-F",
        f"parent_node={block_id}",
        "-F",
        f"size={size}",
        "-F",
        f"file=@{file_path};filename={file_name};type={mime}",
    ]


def build_replace_image_payload(file_token: str, width: Optional[int] = None, height: Optional[int] = None) -> Dict[str, Any]:
    """Build Docx v1 ``replace_image`` PATCH payload with calibrated native dimensions."""
    inner: Dict[str, Any] = {"token": file_token}
    if width and height:
        inner["width"] = int(width)
        inner["height"] = int(height)
    return {"replace_image": inner}


def api_json(
    method: str,
    url: str,
    *,
    token: Optional[str] = None,
    body: Optional[Dict[str, Any]] = None,
    retries: int = 5,
    timeout: int = 20,
) -> Dict[str, Any]:
    headers = {"Connection": "close"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"

    last_err: Optional[str] = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                if res.get("code") == 99991400:
                    last_err = f"rate_limit: {res}"
                    time.sleep(1.5 * (attempt + 1))
                    continue
                return res
        except urllib.error.HTTPError as exc:
            txt = exc.read().decode("utf-8", errors="replace")
            if exc.code in (429, 500, 502, 503, 504) or "99991400" in txt:
                last_err = f"HTTP {exc.code}: {txt}"
                time.sleep(1.5 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {exc.code} {method} {url}: {txt}") from exc
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            last_err = repr(exc)
            time.sleep(1.5 * (attempt + 1))
            continue
    raise RuntimeError(f"API request failed after {retries} retries ({method} {url}): {last_err}")


def get_tenant_access_token(app_id: str, app_secret: str, domain: str = DEFAULT_DOMAIN) -> str:
    url = domain.rstrip("/") + "/open-apis/auth/v3/tenant_access_token/internal"
    res = api_json("POST", url, body={"app_id": app_id, "app_secret": app_secret})
    if res.get("code") != 0 or not res.get("tenant_access_token"):
        raise RuntimeError(f"Failed to obtain tenant_access_token: {res}")
    return str(res["tenant_access_token"])


def get_bot_open_id(token: str, domain: str = DEFAULT_DOMAIN) -> str:
    url = domain.rstrip("/") + "/open-apis/bot/v3/info"
    res = api_json("GET", url, token=token)
    open_id = res.get("bot", {}).get("open_id")
    if res.get("code") != 0 or not open_id:
        raise RuntimeError(f"Failed to resolve bot open_id (ensure Bot capability is enabled): {res}")
    return str(open_id)


def call_lark_mcp_uat(
    app_id: str,
    app_secret: str,
    tools_csv: str,
    calls: Sequence[Tuple[str, Dict[str, Any]]],
    *,
    domain: str = DEFAULT_DOMAIN,
) -> List[Dict[str, Any]]:
    """Invoke official ``@larksuiteoapi/lark-mcp`` tools in user_access_token mode via stdio JSON-RPC."""
    cmd = [
        get_npx_cmd(),
        "-y",
        "@larksuiteoapi/lark-mcp",
        "mcp",
        "-a",
        app_id,
        "-s",
        app_secret,
        "-t",
        tools_csv,
        "--token-mode",
        "user_access_token",
    ]
    if domain and domain != DEFAULT_DOMAIN:
        cmd.extend(["-d", domain])

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.stdin is not None and proc.stdout is not None

    def rpc(payload: Dict[str, Any]) -> Dict[str, Any]:
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if not line:
                err_out = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"lark-mcp exited prematurely: {err_out}")
            line = line.strip()
            if line.startswith("{"):
                return json.loads(line)

    try:
        rpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "feishu_docx_media", "version": "1.0"},
                },
            }
        )
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        proc.stdin.flush()

        outputs: List[Dict[str, Any]] = []
        for idx, (tool_name, arguments) in enumerate(calls, start=2):
            res = rpc(
                {
                    "jsonrpc": "2.0",
                    "id": idx,
                    "method": "tools/call",
                    "params": {"name": tool_name, "arguments": arguments},
                }
            )
            if "error" in res:
                raise RuntimeError(f"MCP error on {tool_name}: {res['error']}")
            content = res.get("result", {}).get("content", [])
            text = content[0].get("text", "{}") if content else "{}"
            try:
                outputs.append(json.loads(text))
            except json.JSONDecodeError:
                outputs.append({"raw": text})
        return outputs
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def upload_docx_image(
    token: str,
    block_id: str,
    prepared: Dict[str, Any],
    *,
    domain: str = DEFAULT_DOMAIN,
    connect_timeout: int = 10,
    max_time: int = 25,
    retries: int = 6,
) -> Tuple[str, float]:
    """Upload one prepared image to ``drive/v1/medias/upload_all`` with fast retries."""
    curl_bin = get_curl_bin()
    file_path: Path = prepared["path"]
    file_name: str = prepared["file_name"]
    mime: str = prepared["mime"]
    size: int = int(prepared["size"])

    last_err: Optional[str] = None
    for attempt in range(retries):
        t0 = time.time()
        if curl_bin:
            cmd = build_curl_upload_cmd(
                curl_bin,
                domain=domain,
                token=token,
                block_id=block_id,
                file_path=file_path,
                file_name=file_name,
                mime=mime,
                size=size,
                connect_timeout=connect_timeout,
                max_time=max_time,
            )
            p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
            dt = time.time() - t0
            if p.returncode == 0 and p.stdout.strip().startswith("{"):
                res = json.loads(p.stdout)
                if res.get("code") == 0 and res.get("data", {}).get("file_token"):
                    return str(res["data"]["file_token"]), dt
                if res.get("code") == 99991400:
                    last_err = str(res)
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(f"upload_all API error ({file_name}): {res}")
            last_err = f"curl rc={p.returncode} ({dt:.1f}s) stderr={p.stderr.strip()}"
            time.sleep(1.5)
        else:
            raw = file_path.read_bytes()
            boundary = f"----FeishuMedia{uuid.uuid4().hex}"
            body = bytearray()
            for k, v in (
                ("file_name", file_name),
                ("parent_type", "docx_image"),
                ("parent_node", block_id),
                ("size", str(size)),
            ):
                body.extend(f"--{boundary}\r\n".encode())
                body.extend(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
                body.extend(f"{v}\r\n".encode())
            body.extend(f"--{boundary}\r\n".encode())
            body.extend(f'Content-Disposition: form-data; name="file"; filename="{file_name}"\r\n'.encode())
            body.extend(f"Content-Type: {mime}\r\n\r\n".encode())
            body.extend(raw)
            body.extend(f"\r\n--{boundary}--\r\n".encode())
            req = urllib.request.Request(
                domain.rstrip("/") + "/open-apis/drive/v1/medias/upload_all",
                data=bytes(body),
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": f"multipart/form-data; boundary={boundary}",
                    "Connection": "close",
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=max_time) as resp:
                    res = json.loads(resp.read().decode("utf-8"))
                    dt = time.time() - t0
                    if res.get("code") == 0 and res.get("data", {}).get("file_token"):
                        return str(res["data"]["file_token"]), dt
                    if res.get("code") == 99991400:
                        last_err = str(res)
                        time.sleep(1.5 * (attempt + 1))
                        continue
                    raise RuntimeError(f"upload_all API error ({file_name}): {res}")
            except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
                last_err = repr(exc)
                time.sleep(1.5)

    raise RuntimeError(f"upload_all failed after {retries} attempts for {file_name}: {last_err}")


def list_all_blocks(token: str, doc_id: str, domain: str = DEFAULT_DOMAIN) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    page_token: Optional[str] = None
    while True:
        qs = "page_size=500" + (f"&page_token={page_token}" if page_token else "")
        url = f"{domain.rstrip('/')}/open-apis/docx/v1/documents/{doc_id}/blocks?{qs}"
        res = api_json("GET", url, token=token)
        if res.get("code") != 0:
            raise RuntimeError(f"list_all_blocks failed: {res}")
        data = res.get("data", {})
        items.extend(data.get("items", []))
        if not data.get("has_more"):
            break
        page_token = data.get("page_token")
    return items


def apply_media_plan(
    *,
    app_id: str,
    app_secret: str,
    doc_id: str,
    plan: Dict[str, Any],
    domain: str = DEFAULT_DOMAIN,
    encode: str = "jpg95",
    workers: int = 2,
    grant_temp_editor: bool = True,
    keep_bot_editor: bool = False,
    connect_timeout: int = 10,
    max_time: int = 25,
) -> Dict[str, Any]:
    """Execute a declarative replace/insert/delete image plan on a Feishu docx."""
    workers = max(1, min(int(workers), 3))
    tat = get_tenant_access_token(app_id, app_secret, domain=domain)
    bot_open_id: Optional[str] = None
    granted = False

    if grant_temp_editor:
        bot_open_id = get_bot_open_id(tat, domain=domain)
        call_lark_mcp_uat(
            app_id,
            app_secret,
            "drive.v1.permissionMember.create",
            [
                (
                    "drive_v1_permissionMember_create",
                    {
                        "path": {"token": doc_id},
                        "params": {"type": "docx", "need_notification": False},
                        "data": {
                            "member_type": "openid",
                            "member_id": bot_open_id,
                            "type": "user",
                            "perm": "edit",
                        },
                        "useUAT": True,
                    },
                )
            ],
            domain=domain,
        )
        granted = True

    results: List[Dict[str, Any]] = []
    deleted_ids: List[str] = []
    revoked = False

    try:
        with tempfile.TemporaryDirectory(prefix="feishu_2k_") as td:
            tmp_dir = Path(td)

            # 1. Optional block deletions (e.g., placeholder drag-hint lines)
            if plan.get("delete_blocks"):
                blocks = list_all_blocks(tat, doc_id, domain=domain)
                by_id = {b["block_id"]: b for b in blocks}
                for item in plan["delete_blocks"]:
                    parent_id = item["parent_id"]
                    child_id = item["block_id"]
                    pb = by_id.get(parent_id)
                    if not pb:
                        continue
                    children = list(pb.get("children", []))
                    if child_id in children:
                        idx = children.index(child_id)
                        url = f"{domain.rstrip('/')}/open-apis/docx/v1/documents/{doc_id}/blocks/{parent_id}/children/batch_delete"
                        res = api_json("DELETE", url, token=tat, body={"start_index": idx, "end_index": idx + 1})
                        if res.get("code") != 0:
                            raise RuntimeError(f"Failed to delete {child_id}: {res}")
                        children.pop(idx)
                        pb["children"] = children
                        deleted_ids.append(child_id)
                        time.sleep(0.35)

            # 2. Build upload tasks (replace existing + create new empty image blocks first)
            upload_jobs: List[Dict[str, Any]] = []
            for rep in plan.get("replace", []):
                prepared = prepare_upload_image(
                    Path(rep["file"]),
                    tmp_dir,
                    encode=encode,
                    upload_name=rep.get("name"),
                )
                upload_jobs.append({"action": "replace", "block_id": rep["block_id"], "prepared": prepared})

            for ins in plan.get("insert", []):
                parent_id = ins["parent_id"]
                idx = int(ins.get("index", -1))
                url = f"{domain.rstrip('/')}/open-apis/docx/v1/documents/{doc_id}/blocks/{parent_id}/children"
                res = api_json("POST", url, token=tat, body={"children": [{"block_type": 27, "image": {}}], "index": idx})
                if res.get("code") != 0:
                    raise RuntimeError(f"Create image block under {parent_id} failed: {res}")
                new_bid = res["data"]["children"][0]["block_id"]
                time.sleep(0.35)
                prepared = prepare_upload_image(
                    Path(ins["file"]),
                    tmp_dir,
                    encode=encode,
                    upload_name=ins.get("name"),
                )
                upload_jobs.append(
                    {"action": "insert", "parent_id": parent_id, "block_id": new_bid, "prepared": prepared}
                )

            # 3. Upload images with controlled concurrency (max 3 workers)
            def _do_upload(job: Dict[str, Any]) -> Tuple[Dict[str, Any], str, float]:
                ftok, dt = upload_docx_image(
                    tat,
                    job["block_id"],
                    job["prepared"],
                    domain=domain,
                    connect_timeout=connect_timeout,
                    max_time=max_time,
                )
                return job, ftok, dt

            uploaded: List[Tuple[Dict[str, Any], str, float]] = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = [ex.submit(_do_upload, job) for job in upload_jobs]
                for fut in futs:
                    uploaded.append(fut.result())

            # 4. Bind tokens & calibrate native width/height serially (respects 3 req/s doc write cap)
            for job, ftok, dt in uploaded:
                prep = job["prepared"]
                bid = job["block_id"]
                url = f"{domain.rstrip('/')}/open-apis/docx/v1/documents/{doc_id}/blocks/{bid}"
                payload = build_replace_image_payload(ftok, width=prep["width"], height=prep["height"])
                res = api_json("PATCH", url, token=tat, body=payload)
                if res.get("code") != 0:
                    raise RuntimeError(f"PATCH replace_image failed on {bid}: {res}")
                im = res.get("data", {}).get("block", {}).get("image", {})
                results.append(
                    {
                        "action": job["action"],
                        "block_id": bid,
                        "file_name": prep["file_name"],
                        "token": ftok,
                        "width": im.get("width", prep["width"]),
                        "height": im.get("height", prep["height"]),
                        "kb": round(prep["size"] / 1024, 1),
                        "upload_s": round(dt, 2),
                    }
                )
                time.sleep(0.35)
    finally:
        if granted and bot_open_id and (not keep_bot_editor):
            call_lark_mcp_uat(
                app_id,
                app_secret,
                "drive.v1.permissionMember.delete",
                [
                    (
                        "drive_v1_permissionMember_delete",
                        {
                            "path": {"token": doc_id, "member_id": bot_open_id},
                            "params": {"type": "docx", "member_type": "openid"},
                            "data": {"type": "user"},
                            "useUAT": True,
                        },
                    )
                ],
                domain=domain,
            )
            revoked = True

    return {
        "ok": True,
        "doc_id": doc_id,
        "images_updated": len(results),
        "deleted_blocks": deleted_ids,
        "bot_temp_editor_granted": granted,
        "bot_editor_revoked": revoked,
        "bot_editor_kept": bool(granted and keep_bot_editor),
        "results": results,
    }


def harden_public_permission(
    app_id: str,
    app_secret: str,
    doc_id: str,
    *,
    doc_type: str = "auto",
    mode: str = "public-readonly",
    allow_comments: bool = True,
    domain: str = DEFAULT_DOMAIN,
) -> Dict[str, Any]:
    """Configure hardened public or tenant-only read-only permissions via official lark-mcp UAT.

    Supports both bare tokens and full ``/docx/...`` or ``/wiki/...`` URLs.
    """
    token, perm_type = parse_feishu_doc_ref(doc_id, explicit_type=doc_type)
    if mode == "public-readonly":
        data = {
            "external_access": True,
            "link_share_entity": "anyone_readable",
            "share_entity": "only_full_access",
            "security_entity": "only_full_access",
            "comment_entity": "anyone_can_edit" if allow_comments else "anyone_can_view",
        }
    elif mode == "tenant-readonly":
        data = {
            "external_access": False,
            "link_share_entity": "tenant_readable",
            "share_entity": "only_full_access",
            "security_entity": "only_full_access",
            "comment_entity": "anyone_can_view",
        }
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    outputs = call_lark_mcp_uat(
        app_id,
        app_secret,
        "drive.v1.permissionPublic.patch,drive.v1.permissionPublic.get",
        [
            (
                "drive_v1_permissionPublic_patch",
                {"path": {"token": token}, "params": {"type": perm_type}, "data": data, "useUAT": True},
            ),
            (
                "drive_v1_permissionPublic_get",
                {"path": {"token": token}, "params": {"type": perm_type}, "useUAT": True},
            ),
        ],
        domain=domain,
    )
    return {"ok": True, "token": token, "type": perm_type, "mode": mode, "verified": outputs[-1]}


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="High-speed Feishu/Lark Docx 2K media uploader & permission hardener.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ls = sub.add_parser("list-images", help="List all image blocks in a Feishu docx.")
    p_ls.add_argument("--app-id", required=True)
    p_ls.add_argument("--app-secret", required=True)
    p_ls.add_argument("--doc-id", required=True)
    p_ls.add_argument("--domain", default=DEFAULT_DOMAIN)

    p_ap = sub.add_parser("apply-plan", help="Execute a JSON image replace/insert/delete manifest.")
    p_ap.add_argument("--app-id", required=True)
    p_ap.add_argument("--app-secret", required=True)
    p_ap.add_argument("--doc-id", required=True)
    p_ap.add_argument("--plan", type=Path, required=True, help="Path to JSON manifest.")
    p_ap.add_argument("--encode", default="jpg95", choices=("jpg95", "original"))
    p_ap.add_argument("--workers", type=int, default=2, help="Parallel media uploads (1-3).")
    p_ap.add_argument("--no-temp-editor", action="store_true", help="Skip auto-granting bot edit access.")
    p_ap.add_argument(
        "--keep-bot-editor",
        action="store_true",
        help="Keep bot as editor after upload (useful for frequently updated working drafts).",
    )
    p_ap.add_argument("--connect-timeout", type=int, default=10)
    p_ap.add_argument("--max-time", type=int, default=25)
    p_ap.add_argument("--domain", default=DEFAULT_DOMAIN)

    p_hp = sub.add_parser("harden-public-perm", help="Apply hardened public-readonly or tenant-readonly sharing.")
    p_hp.add_argument("--app-id", required=True)
    p_hp.add_argument("--app-secret", required=True)
    p_hp.add_argument("--doc-id", required=True, help="Bare doc/wiki token OR full Feishu /docx/... or /wiki/... URL.")
    p_hp.add_argument("--doc-type", default="auto", choices=("auto", "docx", "wiki", "doc", "sheet", "bitable", "slides", "mindnote"))
    p_hp.add_argument("--mode", default="public-readonly", choices=("public-readonly", "tenant-readonly"))
    p_hp.add_argument("--disable-comments", action="store_true")
    p_hp.add_argument("--domain", default=DEFAULT_DOMAIN)

    args = ap.parse_args(argv)

    if args.cmd == "list-images":
        tat = get_tenant_access_token(args.app_id, args.app_secret, domain=args.domain)
        items = list_all_blocks(tat, args.doc_id, domain=args.domain)
        imgs = [
            {
                "block_id": b["block_id"],
                "parent_id": b.get("parent_id"),
                "width": b.get("image", {}).get("width"),
                "height": b.get("image", {}).get("height"),
                "token": b.get("image", {}).get("token"),
            }
            for b in items
            if b.get("block_type") == 27
        ]
        print(json.dumps({"doc_id": args.doc_id, "total_blocks": len(items), "images": imgs}, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "apply-plan":
        plan = json.loads(args.plan.read_text(encoding="utf-8"))
        res = apply_media_plan(
            app_id=args.app_id,
            app_secret=args.app_secret,
            doc_id=args.doc_id,
            plan=plan,
            domain=args.domain,
            encode=args.encode,
            workers=args.workers,
            grant_temp_editor=not args.no_temp_editor,
            keep_bot_editor=args.keep_bot_editor,
            connect_timeout=args.connect_timeout,
            max_time=args.max_time,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    if args.cmd == "harden-public-perm":
        res = harden_public_permission(
            args.app_id,
            args.app_secret,
            args.doc_id,
            doc_type=args.doc_type,
            mode=args.mode,
            allow_comments=not args.disable_comments,
            domain=args.domain,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
