"""C9 Document integrity (document findings, not geospatial).

Rules, all deterministic text logic over the plan and its verified assumptions:
  * Test cadence: a verified assumption states how often the plan is tested ("annual test"); the dates on the
    plan's test log page are read, and any gap between consecutive tests longer than the stated interval plus a
    month of grace is reported. Only dates printed in the plan are used (never today's date), so the result does
    not change with the day it is run.
  * Cross-references: a chart, map, guide, log or section that a verified quote points to must exist as a heading.
    (Lists of contacts are C6.)
  * Name variants: two verified place names that differ by a small spelling change ("Marshall" / "Marshal").
"""

from __future__ import annotations

import re
from datetime import date

from difflib import SequenceMatcher

from crisisforge_core.checks import common, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity

CHECK_ID = "C9"
VERSION = "c9-1"
TITLE = "Document integrity"
FREQUENCY = [(re.compile(r"\b(annual|annually|yearly|once a year|every year)\b", re.I), 12),
             (re.compile(r"\b(twice a year|two times per year|semi-?annual)\b", re.I), 6),
             (re.compile(r"\b(quarterly)\b", re.I), 3), (re.compile(r"\b(monthly)\b", re.I), 1)]
DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
REF = re.compile(r"((?:[A-Z][\w’'-]*\s+){1,5}(?:Chart|Map|Maps|Guide|Log|Sheets?))\b|\b(Section\s+\d+(?:\.\d+)*)\b")
def similarity(a: str, b: str) -> float:
    return 100.0 * SequenceMatcher(None, a, b, autojunk=False).ratio()


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


NAMED_KINDS = {"shelter", "critical_facility", "staging_area", "evacuation_route", "road_closure"}


def _months(a: date, b: date) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)


def _ym(months: int) -> str:
    y, mo = divmod(months, 12)
    return " ".join(x for x in (f"{y} year{'s' if y != 1 else ''}" if y else "",
                                f"{mo} month{'s' if mo != 1 else ''}" if mo else "") if x) or "0 months"


def cadence(ctx: Context) -> list[Draft]:
    rule = None
    for a in ctx.of_kind("timing", "other"):
        if re.search(r"\btest", a.text, re.I):
            for pat, months in FREQUENCY:
                if pat.search(a.text):
                    rule = (a, months, pat.search(a.text).group(1))
                    break
        if rule:
            break
    if rule is None:
        return []
    a, interval, word = rule
    log_pages = sorted({p for p, _, line in common.page_lines(ctx) if re.search(r"\btest log\b", line, re.I)})
    if not log_pages:
        ctx.skip(CHECK_ID, a, "the plan states a test frequency but has no page titled 'Test Log'")
        return []
    dates = sorted({date(int(y), int(mo), int(d)) for p in log_pages for mo, d, y in DATE.findall(ctx.pages[p])
                    if 1 <= int(mo) <= 12 and 1 <= int(d) <= 31})
    if len(dates) < 2:
        return []
    gaps = [(x, y, _months(x, y)) for x, y in zip(dates, dates[1:])]
    late = [g for g in gaps if g[2] > interval + 1]
    if not late:
        return []
    worst = max(late, key=lambda g: g[2])
    log_sources = [b for b in ctx.assumptions if b.page in log_pages]
    sources = [a, *[b for b in log_sources if b.id != a.id]]
    inputs = [ctx.assumptions_input(sources), ctx.plan_input()]
    fmt = "%m/%d/%Y"
    return [Draft(
        key="C9:test-cadence", severity=Severity.MEDIUM, verdict=f"gap_{worst[2]}_months",
        headline=f"The plan requires an {word.lower()} test (p.{a.page}), but its test log (p.{log_pages[0]}) shows "
                 f"a gap of {_ym(worst[2])} between tests ({worst[0].strftime(fmt)} to {worst[1].strftime(fmt)})",
        sources=sources,
        measurements=[m("stated test interval", interval, "months"),
                      m("test dates in the log", ", ".join(d.strftime(fmt) for d in dates)),
                      m("gaps longer than the interval + 1 month", len(late)),
                      m("longest gap", worst[2], "months")],
        method=Method(summary="Dates printed on the plan's test log page are sorted and the gaps between consecutive "
                              "tests compared with the interval the plan states.",
                      formula="late if months(date_i, date_i+1) > interval + 1",
                      parameters={"interval_months": interval, "grace_months": 1}),
        inputs=inputs, decisive=inputs, robustness=robustness.not_applicable(f"gap_{worst[2]}_months", "a text finding"),
        pages=sorted({a.page, *log_pages}),
        limitations=["Tests that happened but were not written in this log cannot be seen.",
                     "Only dates written as month/day/year are read."])]


def cross_references(ctx: Context) -> list[Draft]:
    lines = common.page_lines(ctx)
    imgs = common.image_pages(ctx)
    out, seen = [], set()
    for a in ctx.assumptions:
        for named, section in REF.findall(a.plan_text):
            name = re.sub(r"^(?:The|A|An|On|In|See|Go To|Use)\s+", "", (named or section).strip(), flags=re.I)
            low = common.norm(name)
            if low in seen:
                continue
            seen.add(low)
            if section:
                num = low.split()[-1]
                pat = re.compile(rf"^(?:section\s+{re.escape(num)}\b|{re.escape(num)}(?: \d+)*\s+[a-z])")
            else:
                pat = re.compile(rf"^(?:\d+(?: \d+)*\s+)?{re.escape(low)}s?\b")
            if any(pat.match(common.norm(line)) for _, _, line in lines):
                continue
            users = [b for b in ctx.assumptions if low in common.norm(b.plan_text)]
            inputs = [ctx.assumptions_input(users), ctx.plan_input()]
            out.append(Draft(
                key=f"C9:ref:{low}", severity=Severity.MEDIUM, verdict="reference_not_found",
                headline=f"The plan points to '{name}' (p.{', '.join(str(b.page) for b in users)}) but no heading in "
                         f"the plan carries that name",
                sources=users,
                measurements=[m("reference", name), m("headings matching it", 0),
                              m("pages without a text layer", ", ".join(map(str, imgs)) or "none")],
                method=Method(summary="A chart, map, guide, log or section named in a verified quote must appear as a "
                                      "heading (a line starting with the name, optionally numbered).",
                              formula="found = any(line starts with [number] name)", parameters={"name": name}),
                inputs=inputs, decisive=inputs,
                downgrades=([f"pages {', '.join(map(str, imgs))} are images without text; the item could be there"]
                            if imgs else []),
                robustness=robustness.not_applicable("reference_not_found", "a text finding"),
                pages=sorted({b.page for b in users}),
                limitations=["The item may be titled differently, or exist outside this document."]))
    return out


def name_variants(ctx: Context) -> list[Draft]:
    names: dict[str, list] = {}
    for a in ctx.assumptions:
        if a.kind in NAMED_KINDS:
            for n in (a.subject, *a.places):
                key = common.norm(n)
                if len(key.split()) >= 2:
                    names.setdefault(key, []).append((n, a))
    keys = sorted(names)
    out = []
    for i, x in enumerate(keys):
        for y in keys[i + 1:]:
            tx, ty = x.split(), y.split()
            if len(tx) != len(ty) or similarity(x, y) < 90:
                continue
            diff = [(p, q) for p, q in zip(tx, ty) if p != q]
            if len(diff) != 1 or edit_distance(*diff[0]) > 2 or diff[0][0].isdigit() or diff[0][1].isdigit():
                continue
            (nx, ax), (ny, ay) = names[x][0], names[y][0]
            users = sorted({a.id: a for _, a in names[x] + names[y]}.values(), key=lambda a: a.id)
            inputs = [ctx.assumptions_input(users), ctx.plan_input()]
            out.append(Draft(
                key=f"C9:name:{x}|{y}", severity=Severity.INFO, verdict="spelling_variant",
                headline=f"The plan spells one place two ways: '{nx}' (p.{ax.page}) and '{ny}' (p.{ay.page})",
                sources=users,
                measurements=[m("first spelling", nx), m("second spelling", ny),
                              m("similarity (0-100)", round(similarity(x, y), 1)),
                              m("differing word", f"{diff[0][0]} / {diff[0][1]}")],
                method=Method(summary="Place names in verified assumptions are compared pairwise; names with the same "
                                      "word count that differ in one word by at most two letters are reported.",
                              formula="similarity(a, b) ≥ 90 (difflib ratio × 100) and one word differs with edit distance ≤ 2",
                              parameters={"min_ratio": 90, "max_edit": 2}),
                inputs=inputs, decisive=inputs,
                downgrades=["two similar names may still be two different places; a person should confirm"],
                robustness=robustness.not_applicable("spelling_variant", "a text finding"),
                pages=sorted({a.page for a in users}),
                limitations=["A misspelt name can send a responder or a geocoder to the wrong place; this check does "
                             "not say which spelling is right."]))
    return out


def run(ctx: Context) -> list[Draft]:
    return cadence(ctx) + cross_references(ctx) + name_variants(ctx)
