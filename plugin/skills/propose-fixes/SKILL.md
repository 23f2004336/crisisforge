---
name: propose-fixes
description: Draft plan amendments that answer CrisisForge findings (move a staging area, restate a timing, add or remove an assumption). Each is only a proposal a person must accept; after acceptance, re-run the checks and compare runs to show whether it helped. Use after a stress-test run.
argument-hint: "[run_id]"
disable-model-invocation: true
allowed-tools: mcp__plugin_crisisforge_crisisforge__list_plans mcp__plugin_crisisforge_crisisforge__list_runs mcp__plugin_crisisforge_crisisforge__get_findings mcp__plugin_crisisforge_crisisforge__list_assumptions mcp__plugin_crisisforge_crisisforge__list_plan_versions mcp__plugin_crisisforge_crisisforge__search_map_features mcp__plugin_crisisforge_crisisforge__read_page mcp__plugin_crisisforge_crisisforge__search_plan mcp__plugin_crisisforge_crisisforge__propose_amendment mcp__plugin_crisisforge_crisisforge__run_checks mcp__plugin_crisisforge_crisisforge__compare_runs
---

# Propose fixes for a plan's findings

You draft changes to the plan's wording. You do not decide anything: a person accepts or rejects each
proposal in the workbench (tab "3 · Fix & compare"), and only the re-run checks can say whether a fix works.

Run to answer: `$ARGUMENTS` (if empty, use the newest run from `list_runs`).

## Method

1. `get_findings` for the run. Pick at most 3 findings, most severe first, where a change of plan wording
   could plausibly help. Skip findings about data the plan cannot change (for example where a creek floods).
2. For each, read the source page (`read_page`) so the new wording fits the plan's style.
3. Choose one action:
   - **restate**: the plan's own number or statement is contradicted by the finding (for example a time the
     route cannot be driven in). Give the new `statement` and `wording`.
   - **relocate**: a place is inside a hazard zone or makes a trip unreasonable. Find candidates with
     `search_map_features` and pass a result's `source_ref`. You cannot give coordinates. Finding a feature
     says nothing about whether it is safe.
   - **add** / **remove**: only when the finding shows something missing or obsolete.
4. Call `propose_amendment` with `run_id`, `finding` (F-03), `wording` and a `rationale`. The rationale is checked
   like a narrative (Gate 3): only numbers and places from that finding or from your proposed wording. If it is
   rejected, read the problems, fix the text, resubmit.
5. Tell the person, for each proposal: its id (A-1), the finding it answers, the change, and that they must
   accept or reject it in the workbench. Stop there.

## After the person decides (if they ask you to continue)

6. `list_plan_versions`: find the new version made by accepting.
7. `run_checks` on that version with the same scenario, then `compare_runs` (old run → new run).
8. Report exactly what the diff says: resolved, better, worse, new, unchanged. A **dropped** finding was not
   checked again and is **not** fixed. If a fix did not help, say so plainly and suggest nothing you cannot
   back with a finding.

## Hard rules

- Never claim a proposal fixes anything before a re-run shows it.
- Never invent a place, address, capacity or time not given by a finding, the plan, or a mapped feature.
- Never copy personal names, phone numbers or emails from the plan.
