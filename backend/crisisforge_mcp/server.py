"""MCP server (stdio). A thin client of the CrisisForge HTTP API, so SQLite has exactly one writer (the API).

What Claude can do here:   read plans and pages, look at page images, search, *submit* assumptions, trigger the
                           verification engine and read its findings, compare two runs, *propose* plan amendments
                           and *submit* narratives.
What Claude cannot do:     edit or delete anything, mark anything verified, accept an amendment, give coordinates, or
                           write geographic findings: a finding is produced only by the deterministic engine, from
                           human-verified assumptions. Narratives and amendment rationales must pass the citation
                           linter (Gate 3): every number and place must come from a finding they cite.
Every submission goes through the same trust gates as the HTTP API; a rejection is returned as a normal
result (with the reason) so Claude can correct the quote and retry. There is deliberately no tool that
creates a finding, a verification or a location.

stdout carries the MCP protocol: this module must never print to it.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated, Any

import httpx
from mcp.server.mcpserver import Image, MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

API_URL = os.environ.get("CRISISFORGE_API_URL", "http://127.0.0.1:8731").rstrip("/")
PROJECT_ROOT = Path(__file__).resolve().parents[2]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
SUBMIT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

INSTRUCTIONS = """\
CrisisForge reads an emergency plan and records what it ASSUMES, so deterministic code can later test those
assumptions against real geographic data. You extract; you never decide geography.

Rules: quote the page verbatim (copy, do not paraphrase); one assumption per quote-supported statement; never
invent places, numbers, names or facts; do not copy phone numbers or emails into a statement; if the plan is
unclear or contradicts itself, say so in `ambiguity` instead of guessing. Submissions that fail a gate are
rejected with a reason: fix the quote and resubmit. Nothing you submit is trusted until a human verifies it.

When you describe findings, cite them as [F-03] in each sentence, and use only numbers and place names that appear
in the findings you cite: no rounding, no ratios ("twice"), no outside knowledge. Say "synthetic" when a cited
finding is from a synthetic scenario. These are screening checks, never a forecast or a certification."""

mcp = MCPServer("crisisforge", instructions=INSTRUCTIONS)
_client: httpx.Client | None = None
_spawned: subprocess.Popen | None = None


def _log(message: str) -> None:
    print(f"[crisisforge-mcp] {message}", file=sys.stderr, flush=True)


def _healthy(client: httpx.Client) -> bool:
    try:
        return client.get("/health", timeout=2).json().get("status") == "ok"
    except (httpx.HTTPError, ValueError):
        return False


def ensure_api(client: httpx.Client, wait_s: float = 25.0) -> None:
    """Start the local API if it is not already running. Only ever binds 127.0.0.1."""
    global _spawned
    if _healthy(client):
        return
    host, _, port = API_URL.removeprefix("http://").partition(":")
    if host != "127.0.0.1" or not port.isdigit():
        raise RuntimeError(f"the CrisisForge API at {API_URL} is not reachable (auto-start only works for "
                           "http://127.0.0.1:<port>)")
    _log(f"starting API on {API_URL}")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    _spawned = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "crisisforge_api.main:app", "--host", "127.0.0.1", "--port", port,
         "--log-level", "warning"],
        cwd=PROJECT_ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=flags)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if _healthy(client):
            return
        if _spawned.poll() is not None:
            raise RuntimeError("the CrisisForge API process exited during start-up; run "
                               f"`{sys.executable} -m uvicorn crisisforge_api.main:app` to see why")
        time.sleep(0.4)
    raise RuntimeError("the CrisisForge API did not become ready in time")


def api() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(base_url=API_URL, timeout=60)
    ensure_api(_client)
    return _client


def _get(path: str, **params: Any) -> Any:
    response = api().get(path, params={k: v for k, v in params.items() if v is not None})
    if response.status_code == 404:
        raise ValueError(response.json().get("detail", "not found"))
    response.raise_for_status()
    return response


PlanId = Annotated[str, Field(description="Plan id from list_plans")]
PageNo = Annotated[int, Field(ge=1, description="1-based PDF page number")]


@mcp.tool(annotations=READ_ONLY)
def list_plans() -> list[dict]:
    """List the plans that have been ingested (id, title, page count)."""
    return _get("/plans").json()


@mcp.tool(annotations=READ_ONLY)
def get_plan_overview(plan_id: PlanId) -> dict:
    """Plan metadata plus, for every page, its kind ('text', 'image' = map/figure, 'blank'), word count and how
    many assumptions already cite it. Use it to see which pages are still unread."""
    plan = _get(f"/plans/{plan_id}").json()
    coverage = _get(f"/plans/{plan_id}/coverage").json()["pages"]
    return {"plan_id": plan["plan_id"], "title": plan["title"], "page_count": plan["page_count"],
            "extractor": plan["extractor"], "pages": coverage}


@mcp.tool(annotations=READ_ONLY)
def read_page(plan_id: PlanId, page: PageNo) -> dict:
    """The text of one page, exactly as extracted (this is the text your quotes are checked against)."""
    row = _get(f"/plans/{plan_id}/pages/{page}", include_words="false").json()
    return {"plan_id": plan_id, "page": page, "kind": row["kind"], "text": row["text"]}


@mcp.tool(annotations=READ_ONLY)
def view_page_image(plan_id: PlanId, page: PageNo,
                    scale: Annotated[float, Field(ge=0.5, le=3.0)] = 1.5) -> Image:
    """The page rendered as an image, for maps, figures and tables that text extraction cannot capture. What you
    see in a map is NOT quotable: only printed text can support an assumption."""
    data = _get(f"/plans/{plan_id}/pages/{page}/image", scale=scale).content
    return Image(data=data, format="png")


@mcp.tool(annotations=READ_ONLY)
def search_plan(plan_id: PlanId, phrase: Annotated[str, Field(min_length=1, max_length=500)],
                page: int | None = None) -> dict:
    """Find where a phrase is printed (whole-word, case/punctuation-insensitive). Use it to check a quote and its
    page before submitting."""
    body = _get(f"/plans/{plan_id}/search", q=phrase, page=page, limit=20).json()
    return {"count": body["count"], "matches": [{"page": m["page_no"], "text": m["text"]} for m in body["matches"]]}


@mcp.tool(annotations=SUBMIT)
def submit_assumption(
    plan_id: PlanId,
    page: PageNo,
    kind: Annotated[str, Field(description="shelter | critical_facility | staging_area | road_closure | "
                               "evacuation_route | trigger | timing | capacity | communication | other")],
    subject: Annotated[str, Field(description="Short name of the place, road, role or action")],
    statement: Annotated[str, Field(description="One plain-language sentence of what the plan assumes")],
    quote: Annotated[str, Field(description="Verbatim text printed on that page that supports the statement")],
    places: Annotated[list[str] | None, Field(description="Named places/roads in the statement; each must be in the quote")] = None,
    numbers: Annotated[list[dict] | None, Field(description="Stated figures: [{'value': '10', 'unit': 'minutes'}]; each value must be in the quote")] = None,
    checks: Annotated[list[str] | None, Field(description="Optional: verification checks this could feed, C1..C10")] = None,
    ambiguity: Annotated[str | None, Field(description="Anything unclear or inconsistent about this passage")] = None,
) -> dict:
    """Record one assumption. It is accepted only if the quote is on the cited page word for word, and every place
    and number you list is in the quote. On rejection read `detail` (and `hint`, the nearest real text), fix, and
    resubmit. An accepted assumption is still unverified (AI_EXTRACTED)."""
    body = {"page": page, "kind": kind, "subject": subject, "statement": statement, "quote": quote,
            "places": places or [], "numbers": numbers or [], "checks": checks or [], "ambiguity": ambiguity}
    response = api().post(f"/plans/{plan_id}/assumptions", json=body)
    if response.status_code == 404:
        return {"accepted": False, "status": "rejected", "code": "PLAN_NOT_FOUND", "detail": f"no plan {plan_id!r}"}
    response.raise_for_status()
    result = response.json()
    result["source"] = "mcp"
    return result


@mcp.tool(annotations=READ_ONLY)
def list_assumptions(plan_id: PlanId, page: int | None = None, kind: str | None = None) -> dict:
    """Assumptions already recorded (statement, quote, page, status). Check before submitting to avoid duplicates."""
    body = _get(f"/plans/{plan_id}/assumptions", page=page, kind=kind).json()
    keep = ("assumption_id", "page", "kind", "subject", "statement", "quote", "ambiguity", "status")
    return {"count": body["count"], "assumptions": [{k: a[k] for k in keep} for a in body["assumptions"]]}


RUN = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _finding_summary(f: dict) -> dict:
    return {"id": f"F-{f['number']:02d}", "check": f"{f['check_id']} {f['check_title']}", "severity": f["severity"],
            "headline": f["headline"], "confidence": f["confidence"]["level"],
            "robustness": f["robustness"]["status"], "pages": f["evidence"]["pages"],
            "source_assumptions": [s["assumption_id"] for s in f["source_assumptions"]],
            "measurements": {x["name"]: f"{x['value']} {x['unit']}".strip() for x in f["evidence"]["measurements"]},
            "limitations": f["limitations"]}


@mcp.tool(annotations=RUN)
def run_checks(plan_id: PlanId,
               kind: Annotated[str, Field(description="fema_1pct | fema_0_2pct | synthetic_hand")],
               stage_m: Annotated[float | None, Field(description="Only for synthetic_hand: water stage in metres, "
                                                      "a multiple of 0.05")] = None,
               version: Annotated[int | None, Field(ge=1, description="Plan version to check (amendments "
                                                    "applied); omit for the current review state")] = None) -> dict:
    """Run the deterministic checks on the plan's HUMAN-VERIFIED assumptions for one hazard scenario. You choose
    the scenario; you cannot choose or change the results. The same inputs always give the same run id."""
    response = api().post(f"/plans/{plan_id}/runs", json={"kind": kind, "stage_m": stage_m, "version": version,
                                                          "created_by": "Claude via MCP"}, timeout=300)
    if response.status_code in (404, 422):
        return {"ok": False, "detail": response.json().get("detail")}
    response.raise_for_status()
    r = response.json()
    return {"ok": True, "run_id": r["run_id"], "findings": r["n_findings"], "severity_counts": r["severity_counts"],
            "verified_assumptions": r["verified_assumptions"], "skipped": r["skipped"],
            "not_yet_implemented": r["not_yet_implemented"], "reused_identical_run": r["reused"]}


@mcp.tool(annotations=READ_ONLY)
def get_findings(run_id: Annotated[str, Field(description="Run id from run_checks or list_runs")]) -> dict:
    """Read a run's findings with their evidence, confidence and limitations. Quote them; never add numbers,
    places or conclusions that are not in a finding."""
    r = _get(f"/runs/{run_id}").json()
    return {"run_id": r["run_id"], "scenario": r["scenario"], "count": r["n_findings"],
            "findings": [_finding_summary(f) for f in r["findings"]]}


@mcp.tool(annotations=READ_ONLY)
def list_runs(plan_id: PlanId) -> dict:
    """Earlier verification runs for a plan (newest first)."""
    body = _get(f"/plans/{plan_id}/runs").json()
    keep = ("run_id", "scenario", "n_findings", "severity_counts", "created_by", "created_at")
    return {"count": body["count"], "runs": [{k: r[k] for k in keep} for r in body["runs"]]}


def _post(path: str, body: dict) -> dict:
    """POST and return the body; a refusal (404/422) comes back as {"ok": False, "detail": ...} so Claude can fix it."""
    response = api().post(path, json=body)
    if response.status_code in (404, 422):
        detail = response.json()
        return {"ok": False, **(detail if "detail" not in detail else {"detail": detail["detail"]})}
    response.raise_for_status()
    return {"ok": True, **response.json()}


@mcp.tool(annotations=READ_ONLY)
def compare_runs(run_before: Annotated[str, Field(description="Run id of the earlier run (e.g. plan version 1)")],
                 run_after: Annotated[str, Field(description="Run id of the later run (e.g. version 2)")]) -> dict:
    """Finding-by-finding diff of two runs: resolved, new, worse, better, changed, unchanged, dropped (no finding
    after: NOT shown to be fixed) and added. Computed from stored findings only."""
    d = _get(f"/runs/{run_before}/diff/{run_after}").json()
    rows = [{"key": r["key"], "status": r["status"], "check": f"{r['check_id']} {r['check_title']}",
             "before": r["before"] and {k: r["before"][k] for k in ("id", "severity", "headline")},
             "after": r["after"] and {k: r["after"][k] for k in ("id", "severity", "headline")},
             "measurements_changed": r["measurements_changed"]} for r in d["rows"] if r["status"] != "unchanged"]
    return {"counts": d["counts"], "warnings": d["warnings"], "amendments_between": d["amendments_between"],
            "changed_rows": rows}


@mcp.tool(annotations=READ_ONLY)
def list_plan_versions(plan_id: PlanId) -> dict:
    """Plan versions (frozen sets of verified assumptions) and every amendment with its status."""
    v = _get(f"/plans/{plan_id}/versions").json()
    a = _get(f"/plans/{plan_id}/amendments").json()
    keep = ("id", "status", "base_version", "result_version", "finding_key", "change", "wording", "proposed_by",
            "decided_by")
    return {"versions": v["versions"], "amendments": [{k: x[k] for k in keep} for x in a["amendments"]]}


@mcp.tool(annotations=READ_ONLY)
def search_map_features(query: Annotated[str, Field(min_length=2, max_length=100, description="Words of a place name, "
                                            "e.g. 'middle school' or 'church'")]) -> dict:
    """Named OpenStreetMap features in the analysis area. Use a result's source_ref to propose relocating a place.
    Finding a feature says nothing about whether it is safe: only a re-run of the checks can show that."""
    return _get("/map/features", q=query, limit=20).json()


@mcp.tool(annotations=SUBMIT)
def propose_amendment(
    plan_id: PlanId,
    run_id: Annotated[str, Field(description="The run whose finding this answers")],
    finding: Annotated[str, Field(description="The finding it answers, as F-03")],
    action: Annotated[str, Field(description="relocate | restate | add | remove")],
    wording: Annotated[str, Field(description="The amended plan text, as it would be printed in the plan")],
    rationale: Annotated[str, Field(description="Why, using only numbers and places from the finding (Gate 3)")],
    assumption_id: Annotated[int | None, Field(description="The verified assumption to change (not for add)")] = None,
    source_ref: Annotated[str | None, Field(description="relocate/add: source_ref of a mapped feature from "
                                            "search_map_features. You cannot give coordinates.")] = None,
    statement: Annotated[str | None, Field(description="restate/add: the new one-sentence assumption")] = None,
    subject: Annotated[str | None, Field(description="add: short name of the place or action")] = None,
    kind: Annotated[str | None, Field(description="add: the assumption kind")] = None,
    page: Annotated[int | None, Field(description="add: the plan page the new text belongs on")] = None,
) -> dict:
    """Draft a change to the plan that answers a finding. It is only a proposal: a person must accept it, which
    makes a new plan version; then run_checks on that version and compare_runs to see whether it really helps."""
    run = _get(f"/runs/{run_id}").json()
    match = [f for f in run["findings"] if f"F-{f['number']:02d}" == finding.strip().upper()]
    if not match:
        return {"ok": False, "detail": f"run {run_id} has no finding {finding}"}
    change = {"action": action, "assumption_id": assumption_id, "statement": statement, "subject": subject,
              "kind": kind, "page": page}
    if source_ref:
        change["location"] = {"source_ref": source_ref}
    body = {"change": {k: v for k, v in change.items() if v is not None}, "wording": wording,
            "rationale": rationale, "proposed_by": "Claude via MCP", "run_id": run_id, "finding_key": match[0]["key"]}
    out = _post(f"/plans/{plan_id}/amendments", body)
    if out.get("ok"):
        out["next"] = "A person must accept this in the workbench before it changes anything."
    return out


@mcp.tool(annotations=SUBMIT)
def submit_narrative(run_id: Annotated[str, Field(description="The run the narrative describes")],
                     text: Annotated[str, Field(min_length=1, max_length=8000,
                                                description="Plain text citing findings as [F-03] in every "
                                                            "sentence that states a number or place")]) -> dict:
    """Submit a summary of a run. The citation linter (Gate 3) checks every number and place name against the
    findings each sentence cites; a rejection lists the problems so you can fix them and resubmit. Accepted text is
    shown labelled as AI-written."""
    return _post(f"/runs/{run_id}/narratives", {"text": text, "author": "Claude via MCP"})


def main() -> None:
    try:
        mcp.run(transport="stdio")
    finally:
        if _spawned is not None and _spawned.poll() is None:
            _spawned.terminate()


if __name__ == "__main__":
    main()
