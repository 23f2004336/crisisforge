"""The Claude Code plugin: every skill names only real CrisisForge MCP tools, and none can bypass a person."""

import json
import re
from pathlib import Path

from test_mcp_server import EXPECTED_TOOLS

PLUGIN = Path(__file__).resolve().parents[2] / "plugin"
PREFIX = "mcp__plugin_crisisforge_crisisforge__"


def test_skills_reference_real_tools_and_are_user_invoked():
    skills = sorted(PLUGIN.glob("skills/*/SKILL.md"))
    assert {p.parent.name for p in skills} == {"extract", "stress-test", "propose-fixes"}
    for path in skills:
        text = path.read_text(encoding="utf-8")
        front = text.split("---")[1]
        assert re.search(rf"^name: {path.parent.name}$", front, re.M)
        assert "disable-model-invocation: true" in front
        tools = re.search(r"^allowed-tools: (.+)$", front, re.M).group(1).split()
        assert tools and all(t.startswith(PREFIX) and t[len(PREFIX):] in EXPECTED_TOOLS for t in tools), path
        assert "personal" in text.lower() or "phone" in text.lower()


def test_manifest_and_server_config():
    meta = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert meta["name"] == "crisisforge"
    assert json.loads((PLUGIN / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["crisisforge"]["args"] == \
        ["-m", "crisisforge_mcp"]
