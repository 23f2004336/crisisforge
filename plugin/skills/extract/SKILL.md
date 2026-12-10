---
name: extract
description: Extract the assumptions an emergency plan makes (shelters, critical facilities, staging areas, road closures, triggers, timings, capacities, communications) and record each with a verbatim quote. Use for a CrisisForge plan id.
argument-hint: "[plan_id]"
disable-model-invocation: true
allowed-tools: mcp__plugin_crisisforge_crisisforge__list_plans mcp__plugin_crisisforge_crisisforge__get_plan_overview mcp__plugin_crisisforge_crisisforge__read_page mcp__plugin_crisisforge_crisisforge__view_page_image mcp__plugin_crisisforge_crisisforge__search_plan mcp__plugin_crisisforge_crisisforge__submit_assumption mcp__plugin_crisisforge_crisisforge__list_assumptions
---

# Extract a plan's assumptions

You are reading an emergency plan so that deterministic code can later test what it *assumes* against
real geographic data. Your job is extraction only. You do not judge whether the plan is good, and you never
state anything about geography (where a place is, whether it floods, how far, how long).

Plan to read: `$ARGUMENTS` (if empty, call `list_plans` and use the only plan; if there are several, ask).

## Method

1. Call `get_plan_overview`. Note each page's kind: `text`, `image` (map or figure) or `blank`.
2. For every `text` page, call `read_page` and read all of it. Do not skim; plans bury facts in lists and tables.
3. For each statement in the plan that a map, a clock or a count could later test, call `submit_assumption`.
   One assumption per supported statement; when a sentence names several things (three shelters), submit one
   assumption per thing, each quoting the sentence.
4. For `image` pages, call `view_page_image` to understand what the plan shows, but only the page's *printed
   text* can be quoted. Never submit what you merely see in a map. Instead list those pages in your final
   report as needing a human to trace them.
5. Finish by calling `get_plan_overview` and `list_assumptions` and write the report below.

## What to capture

| kind | what it is | example |
|---|---|---|
| shelter | a place people are sheltered | "Pat Neff Middle School ... primary shelters" |
| critical_facility | a facility the plan must keep working | a fire station, a well |
| staging_area | where vehicles, people or equipment gather | "stage at DPS office" |
| road_closure | a road or area closed or expected to flood | "Close roads; Poss Road and Evers Road" |
| evacuation_route | a route people are told to use | "flood safe route to ..." |
| trigger | what causes a stage change or an action | a gauge reading, a siren, a forecast |
| timing | a stated time, delay or frequency | "within 10 minutes", "tested annually" |
| capacity | a stated number of people, vehicles or supplies | |
| communication | notification, warning, roles, who contacts whom | |

## Hard rules (the server enforces most of them; do not try to get around them)

- **Quote verbatim.** Copy text from `read_page` exactly. A paraphrase is rejected. Quote enough to include every
  place and number you list.
- **Never invent.** Every place in `places` and every figure in `numbers` must be printed in your quote. Do not add
  addresses, capacities or names the plan does not state.
- **No personal details.** Plans list officials' names, phone numbers and emails. Refer to the *role* ("the Fire
  Chief"), never copy a number or address into `subject` or `statement`.
- **Say when it is unclear.** If the plan contradicts itself, mis-numbers a section, uses two spellings of a name or
  leaves something undefined, put it in `ambiguity`. Do not resolve it by guessing.
- **A rejection is information, not failure.** Read `detail` and `hint`, correct the quote or page, resubmit. If a
  statement cannot be supported by a quote, drop it.
- **Everything is unverified.** Accepted assumptions are `AI_EXTRACTED`. A human confirms them later.
- **Use `search_plan`** to check a quote and its page before you submit when unsure.

## Final report (plain text, concise)

- Counts: submitted, accepted, duplicate, rejected (and why).
- Pages with no assumptions, and why (blank, administrative, or missed).
- Image pages that need a human to trace.
- Ambiguities and inconsistencies in the plan you flagged.
- Anything you chose not to submit because no quote supported it.
