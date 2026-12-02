#!/usr/bin/env python3
"""Automated test suite & open-source hygiene audit for feishu-mcp-autopilot.

Run with:
    python tests/test_feishu_mcp_skill.py
"""

from __future__ import annotations

import ast
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "feishu-mcp-autopilot"
SCRIPTS_DIR = SKILL_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import feishu_mcp_helper as helper  # noqa: E402


class TestFeishuMcpAutopilot(unittest.TestCase):
    def test_all_python_files_parse_cleanly(self) -> None:
        py_files = list(REPO_ROOT.rglob("*.py"))
        self.assertGreaterEqual(len(py_files), 2)
        for p in py_files:
            ast.parse(p.read_text(encoding="utf-8"), filename=str(p))

    def test_skill_frontmatter_and_relative_links(self) -> None:
        skill_md = SKILL_DIR / "SKILL.md"
        text = skill_md.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"), "SKILL.md must start with YAML frontmatter")
        fm = text.split("---", 2)[1]
        self.assertIn("name: feishu-mcp-autopilot", fm)
        self.assertIn("description:", fm)

        link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
        for md_path in REPO_ROOT.rglob("*.md"):
            content = md_path.read_text(encoding="utf-8")
            for target in link_re.findall(content):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                target_clean = target.split("#", 1)[0]
                resolved = (md_path.parent / target_clean).resolve()
                self.assertTrue(
                    resolved.exists(),
                    f"Broken link in {md_path.relative_to(REPO_ROOT)}: {target} -> {resolved}",
                )

    def test_node_version_and_platform_npx_cmd(self) -> None:
        self.assertEqual(helper.parse_node_version("v22.23.5"), (22, 23, 5))
        self.assertEqual(helper.parse_node_version("v18.20.8"), (18, 20, 8))
        self.assertEqual(helper.parse_node_version("invalid"), (0, 0, 0))
        self.assertEqual(helper.get_npx_cmd("Windows"), "npx.cmd")
        self.assertEqual(helper.get_npx_cmd("Darwin"), "npx")
        self.assertEqual(helper.get_npx_cmd("Linux"), "npx")

    def test_whoami_parser_detects_missing_vs_complete_scopes(self) -> None:
        sample_partial = """
📱 App ID: cli_demo12345
⌚️ AccessToken Expired: false
🔐 Token Info:
{
  "token": "u-abc",
  "scopes": ["auth:user.id:read"]
}
"""
        r1 = helper.parse_whoami_output(sample_partial, expected_app_id="cli_demo12345", required_scopes=["docx:document", "drive:drive"])
        self.assertFalse(r1["ok"])
        self.assertEqual(r1["missing_scopes"], ["docx:document", "drive:drive"])

        sample_full = """
📱 App ID: cli_demo12345
⌚️ AccessToken Expired: false
🔐 Token Info:
{
  "token": "u-xyz",
  "scopes": [
    "auth:user.id:read",
    "docx:document",
    "drive:drive",
    "offline_access",
    "search:docs:read"
  ]
}
"""
        r2 = helper.parse_whoami_output(
            sample_full,
            expected_app_id="cli_demo12345",
            required_scopes=["offline_access", "docx:document", "drive:drive", "search:docs:read"],
        )
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["missing_scopes"], [])

    def test_merge_mcp_config_preserves_existing_servers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "mcp_config.json"
            cfg.write_text(json.dumps({"mcpServers": {"existing-tool": {"command": "echo"}}}), encoding="utf-8")

            entry = helper.build_mcp_server_entry("cli_test0001", "secret_demo", system_name="Windows")
            self.assertEqual(entry["command"], "npx.cmd")
            self.assertIn("--scope", entry["args"])
            self.assertIn("--oauth", entry["args"])

            res = helper.merge_mcp_config(cfg, entry)
            self.assertTrue(res["ok"])
            self.assertEqual(res["servers"], ["existing-tool", "lark-mcp"])

            reloaded = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertIn("existing-tool", reloaded["mcpServers"])
            self.assertEqual(reloaded["mcpServers"]["lark-mcp"]["args"][4], "cli_test0001")

    def test_zero_secrets_and_no_private_paths(self) -> None:
        forbidden = [
            re.compile(r"[A-Za-z]:\\_All_Project", re.IGNORECASE),
            re.compile(r"C:\\Users\\", re.IGNORECASE),
            re.compile(r"E:\\DevTools", re.IGNORECASE),
            re.compile(r"192\.168\.\d+\.\d+"),
            re.compile(r"\bpc-a\b", re.IGNORECASE),
            re.compile(r"@gmail\.com", re.IGNORECASE),
            re.compile(r"cli_ab9a", re.IGNORECASE),
            re.compile(r"PZlFXC"),
            re.compile(r"9EFMdS"),
            re.compile(r"N0gq5D"),
            re.compile(r"讯逊迅"),
            re.compile(r"zcn766pq1ftp", re.IGNORECASE),
            re.compile(r"QMxjdykuvoUT"),
        ]
        for ext in ("*.py", "*.md", "*.json"):
            for p in REPO_ROOT.rglob(ext):
                if p.resolve() == Path(__file__).resolve():
                    continue
                content = p.read_text(encoding="utf-8")
                for rx in forbidden:
                    self.assertIsNone(
                        rx.search(content),
                        f"Forbidden private/secret pattern {rx.pattern!r} found in {p.relative_to(REPO_ROOT)}",
                    )


if __name__ == "__main__":
    unittest.main(verbosity=2)
