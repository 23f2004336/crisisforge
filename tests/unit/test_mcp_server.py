"""The MCP server over real stdio, driven by the real MCP client, against a throwaway API and database.

Covers what Claude Code will actually do: start the server, list tools, read a plan, view an image, submit
good and bad assumptions. Also checks the safety property that matters most: Claude has no tool that can
create or alter findings, and nothing it does can touch the real database.
"""

import asyncio
import base64
import json
import socket
import sys
import time

import httpx
import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

PAGE1 = [(72, 700, "Close roads; Poss Road and Evers Road."), (72, 680, "Request transport within 10 minutes.")]
EXPECTED_TOOLS = {"list_plans", "get_plan_overview", "read_page", "view_page_image", "search_plan",
                  "submit_assumption", "list_assumptions", "run_checks", "get_findings", "list_runs",
                  "compare_runs", "list_plan_versions", "search_map_features", "propose_amendment", "submit_narrative"}
# the only tools that change anything: each adds a proposal, a run or a narrative, and none can decide, edit or delete
WRITERS = {"submit_assumption", "run_checks", "propose_amendment", "submit_narrative"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def text_of(result):
    """Structured content if present, else the JSON in the first text block."""
    if getattr(result, "structured_content", None):
        sc = result.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) else sc
    return json.loads(result.content[0].text)


def run_session(tmp_path, make_pdf, scenario):
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    pdf = make_pdf([PAGE1, [(72, 700, "Pat Neff Middle School is the primary shelter.")]])
    params = StdioServerParameters(command=sys.executable, args=["-m", "crisisforge_mcp"],
                                   env={"CRISISFORGE_API_URL": url, "CRISISFORGE_STATE_DIR": str(tmp_path / "state"),
                                        "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", ""),
                                        "PATH": __import__("os").environ.get("PATH", "")})

    async def go():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await scenario(session, url, pdf)

    result = asyncio.run(asyncio.wait_for(go(), timeout=120))
    return url, result


def test_tools_are_exactly_the_safe_set_and_the_api_is_cleaned_up(tmp_path, make_pdf):
    async def scenario(session, url, pdf):
        tools = (await session.list_tools()).tools
        names = {t.name for t in tools}
        flags = {t.name: t.annotations for t in tools}
        await session.call_tool("list_plans", {})  # first call starts the API
        assert httpx.get(f"{url}/health", timeout=5).json()["status"] == "ok"
        return names, flags

    url, (names, flags) = run_session(tmp_path, make_pdf, scenario)
    assert names == EXPECTED_TOOLS
    # nothing can delete, edit, verify, place, or create/alter a finding: findings can only be read, and only the
    # deterministic engine (triggered by run_checks, which takes no results as input) writes them
    assert not any(w in n for n in names for w in ("delete", "edit", "update", "verify", "remove", "place", "create",
                                                    "write", "set_"))
    assert {n for n in names if "finding" in n} == {"get_findings"}
    assert all(flags[n].read_only_hint for n in EXPECTED_TOOLS - WRITERS)
    assert all(flags[n].destructive_hint is False for n in WRITERS)
    time.sleep(1.5)  # the MCP server stops the API it started when the session ends
    with pytest.raises(httpx.HTTPError):
        httpx.get(f"{url}/health", timeout=2)


def test_full_read_and_submit_flow(tmp_path, make_pdf):
    async def scenario(session, url, pdf):
        assert text_of(await session.call_tool("list_plans", {})) == []
        plan = httpx.post(f"{url}/plans", files={"file": ("p.pdf", pdf, "application/pdf")}).json()
        pid = plan["plan_id"]

        listing = text_of(await session.call_tool("list_plans", {}))
        overview = text_of(await session.call_tool("get_plan_overview", {"plan_id": pid}))
        page = text_of(await session.call_tool("read_page", {"plan_id": pid, "page": 1}))
        img = await session.call_tool("view_page_image", {"plan_id": pid, "page": 1, "scale": 1.0})
        found = text_of(await session.call_tool("search_plan", {"plan_id": pid, "phrase": "poss road"}))

        good = text_of(await session.call_tool("submit_assumption", {
            "plan_id": pid, "page": 1, "kind": "road_closure", "subject": "Poss and Evers closed",
            "statement": "Poss Road and Evers Road are closed at the minor stage.",
            "quote": "Close roads; Poss Road and Evers Road.", "places": ["Poss Road", "Evers Road"]}))
        bad = text_of(await session.call_tool("submit_assumption", {
            "plan_id": pid, "page": 1, "kind": "road_closure", "subject": "Bandera closed",
            "statement": "Bandera Road is closed at the minor stage.", "quote": "Close Bandera Road at minor stage"}))
        dup = text_of(await session.call_tool("submit_assumption", {
            "plan_id": pid, "page": 1, "kind": "road_closure", "subject": "Poss and Evers closed",
            "statement": "Poss Road and Evers Road are closed at the minor stage.",
            "quote": "Close roads; Poss Road and Evers Road.", "places": ["Poss Road", "Evers Road"]}))
        unknown = text_of(await session.call_tool("submit_assumption", {
            "plan_id": "nosuchplan01", "page": 1, "kind": "other", "subject": "x y",
            "statement": "A statement that is long enough.", "quote": "Close roads; Poss Road and Evers Road."}))
        listed = text_of(await session.call_tool("list_assumptions", {"plan_id": pid}))
        after = text_of(await session.call_tool("get_plan_overview", {"plan_id": pid}))
        missing = await session.call_tool("read_page", {"plan_id": pid, "page": 99})
        return dict(listing=listing, overview=overview, page=page, img=img, found=found, good=good, bad=bad,
                    dup=dup, unknown=unknown, listed=listed, after=after, missing=missing, pid=pid)

    _, r = run_session(tmp_path, make_pdf, scenario)
    assert [p["plan_id"] for p in r["listing"]] == [r["pid"]]
    assert r["overview"]["page_count"] == 2 and [p["assumptions"] for p in r["overview"]["pages"]] == [0, 0]
    assert "Poss Road and Evers Road" in r["page"]["text"]
    block = r["img"].content[0]
    assert block.type == "image" and block.mime_type == "image/png"
    assert base64.b64decode(block.data)[:8] == b"\x89PNG\r\n\x1a\n"
    assert r["found"]["count"] == 1 and r["found"]["matches"][0]["page"] == 1
    assert r["good"]["accepted"] is True and r["good"]["status"] == "accepted"
    assert r["bad"]["accepted"] is False and r["bad"]["code"] == "QUOTE_NOT_ON_PAGE"
    assert r["dup"]["status"] == "duplicate"
    assert r["unknown"]["code"] == "PLAN_NOT_FOUND"
    assert r["listed"]["count"] == 1 and r["listed"]["assumptions"][0]["status"] == "AI_EXTRACTED"
    assert [p["assumptions"] for p in r["after"]["pages"]] == [1, 0]
    assert r["missing"].is_error  # an unknown page is a tool error, not a crash


def test_amendment_and_narrative_tools_refuse_cleanly(tmp_path, make_pdf):
    async def scenario(session, url, pdf):
        await session.call_tool("list_plans", {})  # starts the API
        pid = httpx.post(f"{url}/plans", files={"file": ("p.pdf", pdf, "application/pdf")}).json()["plan_id"]
        versions = text_of(await session.call_tool("list_plan_versions", {"plan_id": pid}))
        narrative = text_of(await session.call_tool("submit_narrative", {"run_id": "nosuchrun", "text": "x [F-01]."}))
        amend = await session.call_tool("propose_amendment", {
            "plan_id": pid, "run_id": "nosuchrun", "finding": "F-01", "action": "remove", "assumption_id": 1,
            "wording": "w", "rationale": "r"})
        return versions, narrative, amend

    _, (versions, narrative, amend) = run_session(tmp_path, make_pdf, scenario)
    assert versions == {"versions": [], "amendments": []}
    assert narrative["ok"] is False and "no run" in json.dumps(narrative)
    assert amend.is_error   # an unknown run is a tool error; nothing was stored


def test_the_throwaway_state_never_touches_the_real_database(tmp_path, make_pdf):
    from crisisforge_core.config import DATA_DIR

    real = DATA_DIR / "db" / "crisisforge.sqlite"
    before = real.stat().st_mtime_ns if real.exists() else None

    async def scenario(session, url, pdf):
        await session.call_tool("list_plans", {})  # starts the API
        httpx.post(f"{url}/plans", files={"file": ("p.pdf", pdf, "application/pdf")})

    run_session(tmp_path, make_pdf, scenario)
    assert (tmp_path / "state" / "db" / "crisisforge.sqlite").exists()
    assert (real.stat().st_mtime_ns if real.exists() else None) == before
