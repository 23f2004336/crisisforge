"""Measure an extraction run: recall against the hand-annotated gold list, and independent quote re-verification.

What this does and does not show
  * Recall: of the gold items (shelters, facilities, staging areas, road closures, siren roads) how many did the
    extraction capture? The gold list covers places and roads only, not timings, actions or contacts, so it says
    nothing about recall of those.
  * Quote check: every stored quote is looked up again in pypdf's text of the PDF. pypdf is a different parser
    from the one that produced the word boxes, so this is not the same code agreeing with itself.
  * It does NOT measure whether Claude understood a quote correctly (that needs human review, milestone 3), so
    there is no "precision" number here and none should be claimed.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import yaml
from pypdf import PdfReader

from crisisforge_core.assumptions import queries
from crisisforge_core.data.candidates import normalise
from crisisforge_core.ingest import store
from crisisforge_core.ingest.search import tokens_of
from crisisforge_core.assumptions.schema import EMAIL, PHONE

EXPECTED_KIND = {"shelter": {"shelter"}, "critical_facility": {"critical_facility"}, "staging_area": {"staging_area"}}
ROAD_KINDS = {"road_closure", "trigger", "evacuation_route", "communication"}
GENERIC_PATTERNS = {"leon valley"}  # matches almost any local text, so it cannot identify a single facility


def _text(a: dict) -> str:
    return normalise(" ".join([a["subject"], a["statement"], " ".join(a["places"])]))


def _mentions(text: str, name: str) -> bool:
    return normalise(name) in text


def _loc_matches(a: dict, loc: dict) -> bool:
    text = _text(a)
    patterns = [p for p in loc.get("name_patterns", []) if normalise(p) not in GENERIC_PATTERNS]
    if not patterns or not any(normalise(p) in text for p in patterns):
        return False
    return all(normalise(p) in text for p in loc.get("name_must_also_contain", []))


def score_locations(assumptions: list[dict], gold: dict) -> list[dict]:
    rows = []
    for loc in gold["locations"]:
        pages = {c["page"] for c in loc["citations"]}
        on_page = [a for a in assumptions if a["page"] in pages]
        hits = [a for a in on_page if _loc_matches(a, loc)]
        right_kind = [a for a in hits if a["kind"] in EXPECTED_KIND[loc["kind"]]]
        rows.append({"id": loc["id"], "name": loc["name"], "expected_kind": loc["kind"],
                     "captured": bool(hits), "captured_with_expected_kind": bool(right_kind),
                     "kinds_used": sorted({a["kind"] for a in hits}), "pages": sorted({a["page"] for a in hits})})
    return rows


def score_roads(assumptions: list[dict], gold: dict) -> list[dict]:
    """A gold road item is captured if, on its page, the road/area assumptions together mention every gold name."""
    rows = []
    items = [{"id": f"closure_{g['stage']}", "page": g["page"], "names": g["roads"] + g.get("areas", [])}
             for g in gold["road_closures"]]
    items += [{"id": "siren_trigger_roads", "page": g["page"], "names": g["roads"]} for g in gold["siren_trigger_roads"]]
    for item in items:
        texts = [_text(a) for a in assumptions if a["page"] == item["page"] and a["kind"] in ROAD_KINDS]
        missing = [n for n in item["names"] if not any(_mentions(t, n) for t in texts)]
        rows.append({"id": item["id"], "page": item["page"], "names": item["names"], "missing_names": missing,
                     "captured": not missing})
    return rows


def recheck_quotes_with_pypdf(pdf_path: Path, assumptions: list[dict]) -> dict:
    """Re-find every stored quote in pypdf's text of the PDF (an independent parser)."""
    reader = PdfReader(pdf_path)
    page_tokens: dict[int, list[str]] = {}
    failures = []
    for a in assumptions:
        tokens = page_tokens.setdefault(a["page"], tokens_of(reader.pages[a["page"] - 1].extract_text() or ""))
        q = tokens_of(a["quote"])
        found = any(tokens[i:i + len(q)] == q for i in range(len(tokens) - len(q) + 1))
        if not found:
            failures.append({"assumption_id": a["assumption_id"], "page": a["page"]})
    return {"checked": len(assumptions), "refound": len(assumptions) - len(failures), "not_refound": failures}


def evaluate(conn: sqlite3.Connection, plan_id: str, gold: dict, pdf_path: Path) -> dict:
    assumptions = queries.list_assumptions(conn, plan_id)
    plan = store.get_plan(conn, plan_id)
    rejected = queries.rejection_summary(conn, plan_id)
    locs, roads = score_locations(assumptions, gold), score_roads(assumptions, gold)
    by_kind: dict[str, int] = {}
    for a in assumptions:
        by_kind[a["kind"]] = by_kind.get(a["kind"], 0) + 1
    coverage = queries.coverage(conn, plan_id)
    pii = [a["assumption_id"] for a in assumptions
           if EMAIL.search(a["subject"] + " " + a["statement"]) or PHONE.search(a["subject"] + " " + a["statement"])]
    return {
        "plan_id": plan_id, "plan_title": plan["title"],
        "assumptions_accepted": len(assumptions), "by_kind": dict(sorted(by_kind.items())),
        "with_ambiguity_flag": sum(1 for a in assumptions if a["ambiguity"]),
        "rejected_by_code": rejected, "rejected_total": sum(rejected.values()),
        "sources": sorted({a["source"] for a in assumptions}),
        "pages_without_assumptions": [{"page": p["page"], "kind": p["kind"]} for p in coverage if p["assumptions"] == 0],
        "gold_locations": locs, "gold_roads": roads,
        "recall": {
            "locations_captured": sum(r["captured"] for r in locs), "locations_with_expected_kind": sum(r["captured_with_expected_kind"] for r in locs),
            "locations_total": len(locs),
            "road_items_captured": sum(r["captured"] for r in roads), "road_items_total": len(roads),
        },
        "quote_recheck_pypdf": recheck_quotes_with_pypdf(pdf_path, assumptions),
        "pii_in_statements": pii,
    }


def render_markdown(r: dict) -> str:
    rc = r["recall"]
    q = r["quote_recheck_pypdf"]
    lines = [
        f"# Milestone 2 extraction evaluation: {r['plan_title']}", "",
        "Generated by `scripts/eval_extraction.py` from the local database. It measures *recall against a hand-made",
        "gold list* and *quote verifiability*. It does not measure whether each statement is interpreted correctly:",
        "that needs human verification (milestone 3), so no precision figure is claimed.", "",
        f"**Extraction source(s) in this run:** {', '.join(r.get('sources', [])) or 'none'}. "
        + ("Only `mcp` means the run went through the Claude Code plugin; any other source did not." if r.get("sources") != ["mcp"] else ""),
        "",
        "**Independence caveat:** the gold list was written by hand from the same PDF by the same author (an AI assistant) as "
        "this project's tooling, so recall against it is *not* an independent measurement and will flatter the result. "
        "The independent figures are the pypdf quote re-check and the gate rejection counts. Independent recall needs a gold "
        "list made by someone who has not seen the extraction (milestone 3 human review).", "",
        "| Measure | Result |", "|---|---|",
        f"| Assumptions accepted | {r['assumptions_accepted']} |",
        f"| Submissions rejected by a gate | {r['rejected_total']} {r['rejected_by_code'] or ''} |",
        f"| Gold locations captured (any kind) | {rc['locations_captured']} / {rc['locations_total']} |",
        f"| Gold locations captured with the expected kind | {rc['locations_with_expected_kind']} / {rc['locations_total']} |",
        f"| Gold road/siren items fully captured | {rc['road_items_captured']} / {rc['road_items_total']} |",
        f"| Stored quotes re-found by an independent parser (pypdf) | {q['refound']} / {q['checked']} |",
        f"| Statements containing a phone number or email | {len(r['pii_in_statements'])} |",
        f"| Assumptions flagged with an ambiguity note | {r['with_ambiguity_flag']} |", "",
        "## By kind", "", "| Kind | Count |", "|---|---|", *[f"| {k} | {v} |" for k, v in r["by_kind"].items()], "",
        "## Gold locations", "", "| Location | Expected kind | Captured | Expected kind used | Kinds used | Pages |", "|---|---|---|---|---|---|",
        *[f"| {x['name']} | {x['expected_kind']} | {'yes' if x['captured'] else '**NO**'} | "
          f"{'yes' if x['captured_with_expected_kind'] else 'no'} | {', '.join(x['kinds_used'])} | {x['pages']} |"
          for x in r["gold_locations"]], "",
        "## Gold road items", "", "| Item | Page | Captured | Missing names |", "|---|---|---|---|",
        *[f"| {x['id']} | {x['page']} | {'yes' if x['captured'] else '**NO**'} | {', '.join(x['missing_names'])} |"
          for x in r["gold_roads"]], "",
        "## Pages with no assumptions", "",
        ", ".join(f"p.{p['page']} ({p['kind']})" for p in r["pages_without_assumptions"]) or "none", "",
        "Notes: the gold list covers places and roads only. Timings, actions, capacities and contacts are not scored.",
        "Claude's output varies between runs; a single run is a sample, not a guarantee.", ""]
    return "\n".join(lines)


def write_reports(report: dict, out_dir: Path, area_id: str) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    js, md = out_dir / f"{area_id}_m2_extraction_eval.json", out_dir / f"{area_id}_m2_extraction_eval.md"
    js.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    md.write_text(render_markdown(report), encoding="utf-8")
    return js, md


def load_gold(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))
