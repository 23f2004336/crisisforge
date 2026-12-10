# CrisisForge: written description

## The problem

Most cities have a written flood emergency plan: a PDF listing shelters, a flood-safe route, which roads to
close, who to call and how many minutes each step should take. These plans are reviewed by reading them, and they
rarely get tested against the geography they describe. Is the fire station that coordinates the response inside
the flood zone? Can the evacuation route be driven when the creek it crosses floods? Can it be driven in the time
the plan allows? A reviewer with GIS skills and a free week can answer that. Most small cities have neither.

## What CrisisForge does

CrisisForge stress-tests a written plan against open, pinned geographic data. The work is split so that
each part is done by the side that is good at it:

1. **Claude reads the plan** (in Claude Code, on the user's own subscription, through an MCP plugin; no API key).
   It records each testable assumption (a shelter, a staging area, a route, a timing) with a **verbatim quote**.
   The server rejects a quote that does not appear word for word on the cited page, any place or number not printed
   in the quote, and any phone number or email. On the demo plan: 91 assumptions, all 91 quotes re-found by an
   independent PDF parser, 0 contact details copied.
2. **A person verifies** each assumption in the workbench (verify, correct or reject; the AI's text is never
   overwritten) and places locations on the map from OpenStreetMap candidates. Nothing the AI extracted is used
   until a person verifies it. Every action goes to an append-only audit log.
3. **Deterministic code checks it.** Ten versioned checks (critical facility in the flood zone, route through flooded
   roads, cut-off facilities, residents with no road to a shelter, stated travel time versus a free-flow drive,
   staging areas, closures, contacts, document consistency, command co-location). They run on FEMA flood zones, the OSM
   road graph (bridges tested both open and closed), 2020 Census blocks and USGS elevation. Every dataset is hashed
   in a manifest. Each finding carries its source quote and page, computed evidence with a map, a named method,
   a confidence level computed from its weakest input, a robustness test (location moved 15 m, flood edge moved
   ±10 m), its limitations and a command that reproduces it. Same inputs give the same run id and identical bytes.
   Each finding also downloads as a **reproducibility bundle**: its exact inputs, data sources with hashes, evidence and
   hazard GeoJSON for QGIS, and a script that re-derives it and compares it byte for byte ("Re-derive now" does the
   same in the workbench).
4. **Fix and re-run.** Claude may propose an amendment that answers a finding (reword a timing, move a staging area
   to a mapped feature, never to coordinates it makes up). Only a person can accept, which creates a new frozen plan
   version. Re-running and diffing the two runs shows, finding by finding, what was resolved, what got better or
   worse, and what merely disappeared ("dropped", which is never counted as fixed).
5. **Explain without inventing.** Claude's summaries pass a citation linter: every number and place name in a sentence
   must appear in a finding that the sentence cites. Ratios, uncited figures and the word "forecast" (unless negated)
   are rejected. Every attempt is kept. A printable report gathers everything, including dataset licences, with
   personal names, phones and emails redacted.

## What the demo shows (Leon Valley, TX, FERP v3.2)

These results come from a demo database in which a script made the human decisions as "Demo Reviewer". They show
the method, not a planner's verdict on the city's plan. On the FEMA 1% annual-chance zone, the run gives 21 findings
(1 critical, 9 high, 8 medium, 3 info). Among them:
* both located command facilities (the fire station and city hall/police, 131 m apart) are inside the zone;
* the plan's flood-safe route (traced by hand from the plan's map, 9.6 km) runs 253 m through the zone;
* the route takes 9.7 min to drive even at free-flow speed, while the plan allows 5 min to confirm it.

Claude proposed two amendments. Restating the timing to 15 min **resolved** that finding after re-running. Moving the
transit staging area to a nearby school did **not** help: the trip grew from 12.7 to 14.7 min. A screen of the city's
117 named map features as alternative sites, run during development and not stored as a finding, points to the reason:
the two shelters sit on opposite sides of the flooded creek. The tool
reports a fix that does not work as plainly as one that does.

## How it was built

Python (FastAPI, SQLite with immutability triggers, shapely, geopandas, networkx/osmnx, pdfplumber + pypdfium2),
React + MapLibre for the workbench, an MCP server (stdio) that is a thin client of the local API, and a Claude Code
plugin with three skills. There are about 280 automated tests, including golden tests on a toy town and tests on the
real Leon Valley data. Claude Code was used throughout development.

## Honest limits

* A screening aid. The 1% annual-chance zones are regulatory zones, not a forecast of a storm. They include no
  depths and no timing. Travel times are free-flow estimates. The synthetic water-stage layer is labelled synthetic
  everywhere.
* Not certified, and not a substitute for an emergency manager. The demo's human decisions were scripted.
* The full plugin loop inside a logged-in Claude Code session has not been run end to end. The shipped extraction
  was made by Claude through the same local API and gates.
* Redaction is pattern-based. The extraction recall figure comes from a gold list written by the same developer, so it
  is not an independent measure.
* One plan and one city so far. The pipeline is parameterised by area, but only Leon Valley has been fetched and
  tested.
