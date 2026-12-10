---
name: stress-test
description: Run CrisisForge's deterministic checks on a plan's human-verified assumptions for a hazard scenario, then write a short summary that cites a finding in every sentence. Use after a person has verified assumptions in the workbench.
argument-hint: "[plan_id] [fema_1pct | fema_0_2pct | synthetic_hand <stage_m>]"
disable-model-invocation: true
allowed-tools: mcp__plugin_crisisforge_crisisforge__list_plans mcp__plugin_crisisforge_crisisforge__get_plan_overview mcp__plugin_crisisforge_crisisforge__list_assumptions mcp__plugin_crisisforge_crisisforge__list_plan_versions mcp__plugin_crisisforge_crisisforge__run_checks mcp__plugin_crisisforge_crisisforge__get_findings mcp__plugin_crisisforge_crisisforge__list_runs mcp__plugin_crisisforge_crisisforge__submit_narrative
---

# Stress-test a plan

Deterministic code computes every finding. Your job is to choose the scenario, run the checks, and explain
the results faithfully. You never add a number, place or conclusion that is not in a finding.

Arguments: `$ARGUMENTS` (plan id, then scenario; default `fema_1pct`. If the plan id is empty, call
`list_plans` and use the only plan; if there are several, ask).

## Method

1. Call `list_assumptions`. If no assumption is `HUMAN_VERIFIED`, stop and say a person must verify assumptions
   in the workbench first (tab "1 · Review"). Do not try to verify them yourself: you cannot.
2. Call `list_plan_versions`. If versions exist, check the latest one (`version`); otherwise check the review state.
3. Call `run_checks` with the scenario. `synthetic_hand` is a demonstration water stage, not a flood map: say so
   whenever you mention it. The same inputs always give the same run id; `reused_identical_run` is normal.
4. Call `get_findings`. Read every finding, its confidence, robustness and limitations.
5. Write a summary of at most 6 sentences and submit it with `submit_narrative`:
   - every sentence that states a number or a place cites its finding as `[F-03]`;
   - copy numbers exactly as the finding prints them; no ratios ("twice", "half"), no rounding into new numbers;
   - never call the result a forecast or a certified review except to say it is not one;
   - if a cited finding is SYNTHETIC, the sentence says "synthetic".
   A rejection lists each problem (`token`, `reason`). Fix those sentences and resubmit. Do not remove the
   citation to make a sentence pass; remove the claim instead.
6. Report to the person: run id, counts by severity, the most serious findings in plain words (with their
   F-numbers and pages), what was skipped and why, and the narrative status.

## Hard rules

- Findings are evidence, not your opinion. Do not argue with a finding or soften it; quote its limitations.
- "Not checked" items are gaps, not passes. Say which assumptions could not be checked and why.
- Do not compare with other cities, studies or past floods. Nothing outside the findings.
- Never copy personal names, phone numbers or emails from the plan.
