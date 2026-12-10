"""A plain Markdown rendering of one run: every number in it comes from a stored finding."""

from __future__ import annotations


def markdown(run: dict, plan_title: str) -> str:
    sc = run["scenario"] or {}
    stage = f", stage {sc['stage_m']:.2f} m" if sc.get("stage_m") is not None else ""
    lines = [f"# Findings: {plan_title}", "",
             f"Run `{run['run_id']}` · engine {run['engine_version']} · scenario `{sc.get('kind')}`{stage} "
             f"({sc.get('provenance')}) · {run['n_findings']} findings from {run['verified_assumptions']} "
             f"human-verified assumptions · findings SHA-256 `{run['findings_sha256'][:16]}…`", "",
             f"> {sc.get('label', '')}", "",
             "> Screening aid for plan review. Not a forecast and not a certified emergency-management review. "
             "Every finding was computed by deterministic code from assumptions a person verified.", ""]
    for f in run.get("findings", []):
        lines += [f"## F-{f['number']:02d} · {f['severity'].upper()} · {f['check_id']} {f['check_title']}", "",
                  f"**{f['headline']}**", "",
                  f"* Confidence: **{f['confidence']['level']}** ({'; '.join(f['confidence']['reasons'])})",
                  f"* Robustness: {f['robustness']['status']}"]
        flips = [t for t in f["robustness"]["trials"] if t["verdict"] != f["robustness"]["baseline_verdict"]]
        if flips:
            lines.append("  * changed by: " + "; ".join(f"{t['perturbation']} → {t['verdict']}" for t in flips))
        lines.append("* Source (human-verified):")
        for s in f["source_assumptions"]:
            lines.append(f"  * #{s['assumption_id']} p.{s['page']}: \"{s['quote']}\"")
        lines.append("* Evidence:")
        for x in f["evidence"]["measurements"]:
            lines.append(f"  * {x['name']}: {x['value']} {x['unit']}".rstrip())
        lines += [f"* Method: {f['method']['summary']} `{f['method']['formula']}`",
                  "* Inputs: " + "; ".join(f"{i['layer']} ({i['provenance']}, sha256 {i['sha256'][:12]}…)"
                                           for i in f["inputs"]),
                  "* Limitations:"] + [f"  * {x}" for x in f["limitations"]] + [
                  f"* Reproduce: `{f['reproduce']['command']}`", ""]
    if run.get("skipped"):
        lines += ["## Not checked", ""] + [f"* {s['check_id']} #{s['assumption_id']} {s['subject'] or ''}: {s['reason']}"
                                           for s in run["skipped"]] + [""]
    lines += ["## Checks not in this engine version", ""] + [f"* {k}: {v}" for k, v in run["not_yet_implemented"].items()]
    return "\n".join(lines) + "\n"
