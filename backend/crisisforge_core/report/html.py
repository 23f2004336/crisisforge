"""Print-ready HTML report of one run (open in a browser, then Print / Save as PDF).

Every number in it is copied from stored findings, the manifest or the diff: the report computes nothing new.
Its layout borrows the after-action report / improvement plan (AAR/IP) habit of pairing each issue with a
corrective action; here a corrective action is shown only if a person accepted an amendment for that finding.
"""

from __future__ import annotations

import html
import math
from datetime import datetime, timezone

from crisisforge_core.ingest.redact import pii_indices

SEV_COLOUR = {"critical": "#991b1b", "high": "#c2410c", "medium": "#a16207", "info": "#475569"}
ROLE_COLOUR = {"hazard": "#93c5fd", "footprint": "#f97316", "flooded road": "#dc2626", "unlisted road": "#dc2626",
               "closed road": "#dc2626", "listed road": "#15803d", "bridge": "#7c3aed", "plan route": "#111827",
               "baseline route": "#2563eb", "flood route": "#16a34a", "blocked route": "#dc2626",
               "location": "#b91c1c", "shelter": "#15803d"}
STATUS_TEXT = {"resolved": "resolved", "new": "new problem", "worse": "worse", "better": "better",
               "changed": "changed", "unchanged": "unchanged", "dropped": "no longer checked (not shown fixed)",
               "added": "new, no problem"}


def e(x) -> str:
    return html.escape("" if x is None else str(x))


def redact_text(text: str) -> str:
    words = text.split(" ")
    hide = pii_indices(words)
    return " ".join("█████" if i in hide else w for i, w in enumerate(words))


# ---- a tiny GeoJSON -> SVG renderer for evidence maps ------------------------------------------------------------

def _coords(geom: dict):
    t, c = geom.get("type"), geom.get("coordinates")
    if t == "Point":
        yield [c]
    elif t in ("LineString", "MultiPoint"):
        yield c
    elif t in ("Polygon", "MultiLineString"):
        yield from c
    elif t == "MultiPolygon":
        for poly in c:
            yield from poly
    elif t == "GeometryCollection":
        for g in geom.get("geometries", []):
            yield from _coords(g)


def evidence_svg(fc: dict | None, width: int = 520, height: int = 300) -> str:
    if not fc or not fc.get("features"):
        return ""
    feats = [f for f in fc["features"] if f.get("geometry")]
    focus = [f for f in feats if (f.get("properties") or {}).get("role") != "hazard"] or feats
    pts = [p for f in focus for ring in _coords(f["geometry"]) for p in ring]
    if not pts:
        return ""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    lat0 = (min(ys) + max(ys)) / 2
    kx = math.cos(math.radians(lat0))
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    span = max((x1 - x0) * kx, y1 - y0, 0.002) * 1.15
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    scale = min(width, height) / span

    def xy(p):
        return (width / 2 + (p[0] - cx) * kx * scale, height / 2 - (p[1] - cy) * scale)

    def path(rings, close):
        out = []
        for ring in rings:
            q = [xy(p) for p in ring]
            out.append("M" + " L".join(f"{a:.1f},{b:.1f}" for a, b in q) + (" Z" if close else ""))
        return " ".join(out)

    parts = []
    order = {"hazard": 0, "footprint": 1}
    for f in sorted(feats, key=lambda f: order.get((f.get("properties") or {}).get("role"), 2)):
        g, role = f["geometry"], (f.get("properties") or {}).get("role", "")
        col = ROLE_COLOUR.get(role, "#111827")
        title = f"<title>{e((f.get('properties') or {}).get('label') or role)}</title>"
        if g["type"] in ("Polygon", "MultiPolygon"):
            op = "0.45" if role == "hazard" else "0.7"
            parts.append(f'<path d="{path(list(_coords(g)), True)}" fill="{col}" fill-opacity="{op}" '
                         f'stroke="{col}" stroke-width="0.6" fill-rule="evenodd">{title}</path>')
        elif g["type"] in ("LineString", "MultiLineString"):
            w = 3 if role in ("plan route", "flooded road", "blocked route") else 2
            dash = ' stroke-dasharray="6 3"' if role in ("baseline route", "flood route") else ""
            parts.append(f'<path d="{path(list(_coords(g)), False)}" fill="none" stroke="{col}" stroke-width="{w}"'
                         f'{dash} stroke-linecap="round">{title}</path>')
        else:
            for ring in _coords(g):
                for p in ring:
                    a, b = xy(p)
                    parts.append(f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4" fill="{col}" stroke="#fff">{title}</circle>')
    roles = sorted({(f.get("properties") or {}).get("role", "") for f in feats} - {""})
    legend = " · ".join(f'<span style="color:{ROLE_COLOUR.get(r, "#111827")}">■</span> {e(r)}' for r in roles)
    km = span / 1000 * 111.32
    return (f'<figure class="map"><svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            f'role="img" aria-label="evidence map"><rect width="100%" height="100%" fill="#f8f7f4"/>{"".join(parts)}'
            f'</svg><figcaption>{legend} · frame about {km:.1f} km across · roads, buildings © OpenStreetMap '
            f'contributors (ODbL)</figcaption></figure>')


# ---- the report ------------------------------------------------------------------------------------------------

CSS = """
body{font:14px/1.45 system-ui,Segoe UI,Arial,sans-serif;color:#1f1b16;max-width:900px;margin:24px auto;padding:0 18px}
h1{font-size:24px;margin:0 0 4px} h2{font-size:18px;border-bottom:2px solid #1f1b16;padding-bottom:3px;margin-top:28px}
h3{font-size:15px;margin:18px 0 4px} .muted{color:#57534e} .small{font-size:12px}
.note{border:1px solid #f59e0b;background:#fffbeb;padding:8px 10px;border-radius:6px;font-size:13px}
.ai{border:1px solid #c4b5fd;background:#f5f3ff;padding:8px 10px;border-radius:6px}
table{border-collapse:collapse;width:100%;font-size:12.5px} th,td{border:1px solid #d6d3d1;padding:4px 6px;vertical-align:top;text-align:left}
th{background:#f5f5f4} .sev{color:#fff;font-weight:700;font-size:10.5px;padding:1px 5px;border-radius:3px;text-transform:uppercase}
.finding{page-break-inside:avoid;border-top:1px solid #d6d3d1;padding-top:6px} blockquote{margin:4px 0;padding:3px 8px;border-left:3px solid #a8a29e;background:#fafaf9}
code{font-size:11.5px;background:#f5f5f4;padding:1px 3px;word-break:break-all} figure.map{margin:6px 0} figcaption{font-size:11px;color:#57534e}
.pb{page-break-before:always} @media print{body{margin:0;max-width:none} a{color:inherit;text-decoration:none}}
"""


def render(run: dict, plan: dict, manifest: dict, *, narratives: list[dict] = (), amendments: list[dict] = (),
           diff: dict | None = None, redact: bool = True) -> str:
    red = redact_text if redact else (lambda s: s)
    sc = run.get("scenario") or {}
    stage = f", stage {sc['stage_m']:.2f} m" if sc.get("stage_m") is not None else ""
    version = f"plan version {run['plan_version']}" if run.get("plan_version") else "review state at run time"
    counts = run.get("severity_counts", {})
    out = [f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>CrisisForge findings: {e(plan['title'])}"
           f"</title><style>{CSS}</style></head><body>",
           f"<h1>Plan stress-test findings</h1><div class='muted'>{e(plan['title'])} · {plan.get('page_count')} pages · "
           f"plan {e(plan['plan_id'])}</div>",
           f"<p class='small'>Run <code>{e(run['run_id'])}</code> · {e(version)} · scenario <b>{e(sc.get('label') or sc.get('kind'))}"
           f"</b>{e(stage)} ({e(sc.get('provenance'))}) · engine {e(run['engine_version'])} · "
           f"{run['n_findings']} findings from {run['verified_assumptions']} human-verified assumptions · findings "
           f"SHA-256 <code>{e(run['findings_sha256'][:16])}…</code> · run by {e(run['created_by'])}, "
           f"{e(run['created_at'][:16].replace('T', ' '))} UTC</p>",
           "<p class='note'><b>Screening aid for plan review.</b> Not a flood forecast, not an evacuation-time study and "
           "not a certified emergency-management review. Every finding was computed by deterministic code from plan "
           "assumptions a person verified; Claude did not write any finding. Travel times are free-flow estimates. "
           "Findings marked SYNTHETIC come from a demonstration water stage, not from a published flood map."
           + (" Personal contact details are redacted." if redact else "") + "</p>",
           "<h2>Summary</h2><p>" + " · ".join(
               f"<span class='sev' style='background:{SEV_COLOUR[s]}'>{counts.get(s, 0)} {s}</span>"
               for s in ("critical", "high", "medium", "info")) + "</p>"]
    acc = [n for n in narratives if n["status"] == "accepted"]
    if acc:
        n = acc[0]
        who = "AI narrative (Claude)" if n.get("ai_written") else f"Narrative by {n['author']}"
        out.append(f"<div class='ai'><div class='small'><b>{e(who)}</b>, summarising {e(', '.join(n['cited']))}. "
                   f"Every number and place in it matched a cited finding ({e(n['lint_version'])}); the reasoning "
                   f"is not machine-checked.</div><p>{e(red(n['text']))}</p></div>")
    by_key = {}
    for a in amendments:
        if a["status"] == "accepted" and a.get("finding_key"):
            by_key.setdefault(a["finding_key"], []).append(a)
    status = {r["key"]: r["status"] for r in (diff or {}).get("rows", [])}
    out.append("<h2>Improvement plan</h2><table><tr><th>#</th><th>Severity</th><th>Issue (finding)</th>"
               "<th>Plan reference</th><th>Corrective action (accepted amendment)</th>"
               + ("<th>After re-run</th>" if diff else "") + "</tr>")
    for f in run["findings"]:
        if f["severity"] == "info":
            continue
        pages = ", ".join(f"p.{p}" for p in sorted({s["page"] for s in f["source_assumptions"]}))
        fixes = "<br>".join(f"{e(a['id'])}: {e(red(a['wording']))} <span class='muted'>(accepted by "
                            f"{e(a['decided_by'])})</span>" for a in by_key.get(f["key"], [])) or \
            "<span class='muted'>none yet: for the planning team to decide</span>"
        out.append(f"<tr><td>F-{f['number']:02d}</td><td><span class='sev' style='background:{SEV_COLOUR[f['severity']]}'>"
                   f"{e(f['severity'])}</span></td><td>{e(red(f['headline']))}</td><td>{e(pages)}</td><td>{fixes}</td>"
                   + (f"<td>{e(STATUS_TEXT.get(status.get(f['key']), '—'))}</td>" if diff else "") + "</tr>")
    out.append("</table>")
    if diff:
        c = diff["counts"]
        out.append(f"<h2>Before and after</h2><p>Compared with run <code>{e(diff['after']['run_id'])}</code> "
                   f"({'plan version ' + str(diff['after']['plan_version']) if diff['after'].get('plan_version') else 'review state'}): "
                   + ", ".join(f"{c[s]} {STATUS_TEXT[s]}" for s in STATUS_TEXT if c.get(s)) + ".</p>")
        for w in diff["warnings"]:
            out.append(f"<p class='note'>{e(w)}</p>")
        out.append("<table><tr><th>Status</th><th>Before</th><th>After</th></tr>")
        for r in diff["rows"]:
            if r["status"] == "unchanged" and not r["measurements_changed"]:
                continue
            b, a = r["before"], r["after"]
            out.append(f"<tr><td>{e(STATUS_TEXT[r['status']])}</td><td>{e(red(b['headline'])) if b else '—'}</td>"
                       f"<td>{e(red(a['headline'])) if a else '—'}</td></tr>")
        out.append("</table>")
    out.append("<h2 class='pb'>Findings</h2>")
    for f in run["findings"]:
        out.append(f"<div class='finding'><h3>F-{f['number']:02d} · <span class='sev' style='background:"
                   f"{SEV_COLOUR[f['severity']]}'>{e(f['severity'])}</span> {e(f['check_id'])} {e(f['check_title'])} · "
                   f"{e(f['confidence']['level'])} confidence · {e(f['robustness']['status'])}</h3>"
                   f"<p><b>{e(red(f['headline']))}</b></p>")
        for s in f["source_assumptions"]:
            tag = f" · amended by {e(s['amendment'])}" if s.get("amendment") else ""
            text = s["statement"] if s.get("amendment") else s["quote"]
            out.append(f"<div class='small'>Plan p.{s['page']}, assumption #{s['assumption_id']}, verified by "
                       f"{e(s['reviewer'])}{tag}</div><blockquote>{e(red(text))}</blockquote>")
        out.append(evidence_svg(f["evidence"].get("geometry")))
        out.append("<table>" + "".join(f"<tr><td>{e(m['name'])}</td><td>{e(red(str(m['value'])))} {e(m['unit'])}</td></tr>"
                                       for m in f["evidence"]["measurements"]) + "</table>")
        out.append(f"<p class='small'><b>Method</b> ({e(f['check_version'])}): {e(f['method']['summary'])} "
                   f"<code>{e(f['method']['formula'])}</code></p>")
        out.append("<p class='small'><b>Confidence</b>: " + e("; ".join(f["confidence"]["reasons"])) + "</p>")
        flips = [t for t in f["robustness"]["trials"] if t["verdict"] != f["robustness"]["baseline_verdict"]]
        if flips:
            out.append("<p class='small'><b>Changes under perturbation</b>: " +
                       e("; ".join(f"{t['perturbation']} → {t['verdict']}" for t in flips)) + "</p>")
        out.append("<p class='small'><b>Limitations</b>: " + e(" ".join(f["limitations"])) + "</p>")
        out.append(f"<p class='small'><b>Reproduce</b>: <code>{e(f['reproduce']['command'])}</code> · "
                   f"<a href='/runs/{e(run['run_id'])}/findings/{f['number']}/bundle'>reproducibility bundle (zip)</a>"
                   f"</p></div>")
    if run.get("skipped"):
        out.append("<h2>Not checked</h2><ul class='small'>" + "".join(
            f"<li>{e(s['check_id'])} #{e(s['assumption_id'])} {e(s['subject'])}: {e(s['reason'])}</li>"
            for s in run["skipped"]) + "</ul>")
    out.append("<h2 class='pb'>Data sources and licences</h2><table><tr><th>Dataset</th><th>Publisher · provenance</th>"
               "<th>Licence</th><th>Retrieved · SHA-256</th></tr>")
    for key, d in sorted(manifest.get("datasets", {}).items()):
        url = d.get("source_url", "")
        link = f"<a href='{e(url)}'>{e(d.get('title', key))}</a>" if str(url).startswith("http") else e(d.get("title", key))
        out.append(f"<tr><td>{link}</td><td>{e(d.get('publisher'))} · {e(d.get('provenance'))}</td>"
                   f"<td>{e(d.get('licence'))}</td><td class='small'>{e(str(d.get('retrieved_at', ''))[:10])}<br>"
                   f"<code>{e(str(d.get('sha256', ''))[:16])}…</code></td></tr>")
    out.append("</table><p class='small muted'>Map data © OpenStreetMap contributors, available under the Open "
               "Database Licence (ODbL). Flood zones: FEMA National Flood Hazard Layer. Population: U.S. Census Bureau. "
               "Elevation: USGS 3DEP. The plan document belongs to its authors and is quoted for review.</p>")
    out.append(f"<p class='small muted'>Generated by CrisisForge {e(run['engine_version'])} on "
               f"{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC from stored, immutable findings.</p>"
               "</body></html>")
    return "\n".join(x for x in out if x)
