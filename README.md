# CrisisForge

**Stress-test a written flood emergency plan against open geographic data.** Claude reads the plan and records what
it assumes (each assumption tied to a verbatim, machine-checked quote). A person verifies those assumptions. Then
deterministic, versioned code checks them against FEMA flood zones, the OpenStreetMap road network and Census
population, and produces findings anyone can reproduce with one command. Claude can draft fixes and summaries, but
every number in them must cite a finding, and only a person can accept a change to the plan.

> **A screening aid for plan review.** Not a flood forecast, not an evacuation-time study, and not a certified
> emergency-management system. The synthetic water-stage scenario is a demonstration, labelled as such everywhere.

| 1 · Verify what Claude extracted | 2 · Findings with evidence |
|---|---|
| ![Verify](docs/screenshots/1-verify.png) | ![Findings](docs/screenshots/2-findings.png) |
| **3 · Fix, re-run, compare** | **Printable report** |
| ![Compare](docs/screenshots/3-fix-and-compare.png) | ![Report](docs/screenshots/4-report.png) |

Demo plan: City of Leon Valley, TX, *Flood Emergency Response Plan* v3.2 (2025, 21 pages, public document).
Screenshots come from a throwaway demo database in which a scripted "Demo Reviewer" made the human decisions
(`scripts/demo_setup.py`); they show how the tool works, not a planner's review of that city's plan.
Personal names, phone numbers and emails in the plan are redacted on screen and in reports.

**How the trust boundary works** (the "three keys"): every finding needs (1) a human-verified source assumption with
its page and quote, (2) evidence computed from pinned, hashed datasets, and (3) a named, versioned method. The
schema refuses a finding without all three. Claude reaches the system only through an MCP server whose tools can
read, *propose* and *trigger runs*; none can verify, place, edit, delete or write a finding.

**Zero API cost:** all Claude reasoning runs in Claude Code on your own subscription, through the plugin in
`plugin/` (skills `/crisisforge:extract`, `/crisisforge:stress-test`, `/crisisforge:propose-fixes`). No API key.

More: [written description](docs/SUBMISSION.md) · [demo video script](docs/VIDEO_SCRIPT.md)

## Quick start (demo)
```powershell
python -m venv $HOME\.venvs\crisisforge
& $HOME\.venvs\crisisforge\Scripts\python -m pip install -e ".[dev]"
python scripts/fetch_data.py      # download and pin the open datasets + the plan PDF (~200 MB; hashes in data/manifest.yaml)
python scripts/build_hand.py      # synthetic water-stage layer (~1 min)
python scripts/ingest_plan.py     # plan PDF -> SQLite (words with their positions)
python scripts/load_seed.py       # Claude's 91 extracted assumptions, re-checked by the same gates (or extract afresh, M2)
cd frontend; npm install; npm run build; cd ..
python scripts/serve.py --demo-copy --port 8732   # keeps running; throwaway copy of the database: http://127.0.0.1:8732/app/
python scripts/demo_setup.py      # in a second terminal: fills the demo copy (about 1 minute)
```
`scripts/demo_setup.py` (run while the demo-copy server is up) makes the demo's human decisions as "Demo Reviewer",
runs the checks, and submits two Claude-style amendments and narratives; add `--accept` to also accept them and
re-run. It refuses to run against port 8731, the server for the real database.

## Setup
```powershell
python -m venv C:\Users\<you>\.venvs\crisisforge
C:\Users\<you>\.venvs\crisisforge\Scripts\python -m pip install -e ".[dev]"
python scripts/fetch_data.py        # M0: download and pin the Leon Valley datasets (one run at a time)
python scripts/validate_data.py     # M0 acceptance checks -> data/reports/leon_valley_tx_m0_report.md
python scripts/ingest_plan.py       # M1: plan PDF -> SQLite (words, boxes, page kinds)
python -m pytest                    # data tests skip if data is not fetched
uvicorn crisisforge_api.main:app --host 127.0.0.1 --port 8731
```

## M2: extraction through your own Claude subscription (no API key)
The plugin in `plugin/` bundles an MCP server and the `/crisisforge:extract` skill. The server is a thin client of the local
API; it can read plans and *submit* assumptions but has no tool to edit, delete, verify or create findings.
Every submission passes the gates in `crisisforge_core/assumptions/gates.py`: schema, quote found word for word on the
cited page, every listed place/number present in the quote, no phone/email in the restatement.
```powershell
$env:CRISISFORGE_PYTHON = "C:\Users\<you>\.venvs\crisisforge\Scripts\python.exe"
claude --plugin-dir .\plugin          # then, inside Claude Code:  /crisisforge:extract <plan_id>
python scripts/eval_extraction.py     # recall vs gold list + independent quote re-check
```
To keep a run separate from existing data, set `$env:CRISISFORGE_STATE_DIR = "$PWD\data\state_run2"` before `ingest_plan.py`,
`claude` and `eval_extraction.py`.

## M3: human verification workbench
Nothing the AI extracted is trusted until a person decides. In the workbench a reviewer verifies, verifies with a correction,
or rejects (a reason is required) each assumption, and places shelters, critical facilities and staging areas on the map.
* The AI's statement is never overwritten: a correction is stored beside it, and both stay visible.
* Location suggestions (OSM name or address match, or the Nominatim geocoder on request) are never applied automatically;
  each shows its match score, the words it lacks, and whether it only locates a street. Points outside the analysis area
  (city + 2 km) are refused.
* Every action goes to `audit_log`, which SQLite triggers make append-only.
* Later checks (M4) use only assumptions that are human-verified and placed ("ready for checks").
* The map draws only CrisisForge's own pinned layers (no third-party basemap tiles). FEMA zones are reference zones,
  not a forecast.
```powershell
cd frontend; npm install; npm run build; npm test; cd ..
python scripts/serve.py --demo-copy   # throwaway copy in data/state_demo -> http://127.0.0.1:8731/app/
python scripts/serve.py               # the real database: your decisions are recorded
```

## M4: hazard scenarios (kept strictly apart)
* **A · FEMA flood zones** (AUTHORITATIVE, via the Esri mirror): 1% and 0.2% annual-chance zones. Regulatory zones, not
  a forecast of a storm, no depths.
* **B · Synthetic water stage** (SYNTHETIC): HAND, the height of each 2 m cell above the creek it drains to, computed by
  `crisisforge_core/scenario/hand.py` (Priority-Flood drainage tree; numba, no GPL hydrology package). A stage *h* floods
  every cell with HAND <= *h*. No rainfall, discharge, culverts or timing. Its label is drawn over the map whenever the
  layer is shown and cannot be closed.
* The fit of B to FEMA's 1% zone is reported as numbers (best stage, CSI, hit rate, false alarm ratio, sensitivity) in
  `data/reports/leon_valley_tx_m4_hand.md`. The stream threshold was chosen after that comparison: a calibration, not
  an independent validation.
* Saved scenarios are content-addressed (id = hash of kind, stage and input hashes) and immutable.
* Basemap: OSM buildings and waterways fetched into the GeoPackage (no third-party tiles; no PMTiles/deck.gl needed yet).
```powershell
python scripts/fetch_data.py --only osm_basemap analysis_geopackage   # once, if the data predates M4
python scripts/build_hand.py                                           # ~1 min; byte-identical on re-run
```

## M5: verification engine v1 (checks without routing)
* `crisisforge_core/checks/`: one file per check (C1 facility in hazard, C3 shelter capacity, C6 contacts and roles,
  C8 closures, C9 document integrity, C10 command co-location), `registry.py`, `confidence.py`, `robustness.py`,
  `engine.py`.
* Only HUMAN_VERIFIED assumptions are read. Every finding has a source assumption (page + quote), computed evidence
  and a named, versioned method; the schema refuses one without them. Claude can trigger a run (`run_checks`) and read
  findings (`get_findings`) over MCP but has no tool that writes one.
* Confidence is computed from the weakest decisive input plus written downgrades. Robustness re-runs each geographic
  verdict with the location moved 15 m four ways, the hazard edge moved ±10 m and (synthetic) the stage ±0.25 m.
* The run id hashes the engine and check versions, the plan, the verified assumptions and locations, the scenario and
  data hashes and the parameters; findings carry no timestamps, so a re-run is byte-identical (checked on every re-run).
  Runs and findings are immutable (SQLite triggers).
* C3's shelter-seeking rates (5/10/20%) are USER-ASSUMED illustrations, not research values.
```powershell
python scripts/run_checks.py --kind fema_1pct --markdown data/reports/findings.md
python scripts/run_checks.py --kind synthetic_hand --stage 3.5
```
In the workbench: "2 · Findings" → choose a scenario → Run checks. A plan nobody has reviewed gives no findings.

## M6: road network engine
* `crisisforge_core/network/`: `graph.py` (the pinned OSM drive graph, snapping to its largest strongly connected
  part), `prune.py` (which segments the hazard cuts), `route.py` (deterministic free-flow shortest paths), `flood.py`
  (the network under a run's hazard and each robustness variant), `match.py` (route tracing).
* A segment is cut if at least 1 m of it, or half of it, lies in the hazard. Bridges (OSM `bridge=yes`) are never cut
  silently: results are computed with them open and again with them closed. A result that changes says so, and its
  confidence drops.
* New checks: C2 (does the plan's flood-safe route use flooded roads), C4 (can critical facilities still drive to and
  from the shelters), C5 (residents' drive to the nearest shelter, plus the plan's stated route time against a
  free-flow drive of the traced route), C7 (staging areas: in the hazard, or cut off).
* The plan shows its flood-safe route only as a map image (p.18), so a person must trace it. Open the route assumption,
  then "Trace route", and click along it on the map. The server joins the points by shortest paths and lists the
  streets for comparison with the plan. Only a confirmed route is checked. The browser never sends a path; the
  server recomputes it from the waypoints.
* Map: "Roads cut by this hazard" (legend checkbox) and "▶ Play evacuation" on network findings (blue = routes before
  the flood, green = reroutes, red = no route left).
* C8 fix: a two-way road was counted once per direction; lengths are now counted once (check version c8-2).

## M7: fix and re-run
* **Plan versions** (`crisisforge_core/plans/versions.py`): a version is a frozen copy of the plan's verified
  assumptions, with their locations and traced routes. "Freeze the review state" makes version 1. Versions cannot
  be edited or deleted.
* **Amendments**: proposals to move a place, reword an assumption and its figures, add one or remove one.
  * Anyone can propose, including Claude through the MCP tool `propose_amendment`.
  * Only a person can accept or reject. Accepting makes version N+1. An amendment proposed against an older version
    is accepted only if the assumption it changes is untouched since, so a later change is never silently
    overwritten.
  * Claude must say which finding it answers, may only point at a mapped feature (never coordinates), and its
    rationale must pass the citation check.
  * An amended assumption keeps the plan's original quote and page. Findings show "amended by A-n".
* **Re-run and diff**: run the checks on a version (`run_checks.py --version N`, or "Check a version" in the
  workbench), then compare two runs (`checks/diff.py`). Findings are matched by key and each gets one status:
  resolved, new, worse, better, changed, unchanged, dropped or added. **Dropped** means the finding disappeared
  because its assumption was removed; that is never counted as fixed.
* **Narratives and Gate 3** (`crisisforge_core/narrative/lint.py`). Claude submits a summary with `submit_narrative`.
  Every number and place name in a sentence must appear in a finding that the sentence cites, for example [F-03].
  The check rejects:
  * rounded numbers and ratio words such as "twice";
  * an un-negated "forecast" or "certified";
  * a synthetic finding cited without saying "synthetic".

  Every submission is kept, accepted or rejected. Accepted text is shown as "AI narrative". The check cannot judge
  reasoning or units.
* **Workbench**: tab "3 · Fix & compare" holds versions, amendments to decide, "Check a version", and the run
  diff with a before/after swipe map. Each finding has a "Fix it" panel.

## M8: report, redaction, commands, demo
* **Redaction** (`crisisforge_core/ingest/redact.py`): phone numbers (including ones split over a line), emails and
  personal names in the forms plans use (after a job title, in parentheses, initial + surname in sign-off lists) are
  blacked out on page images (`?redact=true`, the workbench default, toggle "Redact personal details") and in reports.
  Pattern-based: check what you show. The stored plan and the checks are unchanged.
* **Printable report** (`crisisforge_core/report/html.py`): `GET /runs/{id}/report[?compare=<later run>]`, linked from
  the findings rail and the compare view, or `python scripts/export_report.py --run <id> --out report.html`.
  Summary, the accepted AI narrative (labelled), an improvement-plan table (issue → page → accepted amendment →
  status after re-run), every finding with its quote, an evidence map, measurements, method, confidence, limitations
  and its reproduce command, then the datasets with licences and hashes from the manifest. It computes nothing new.
* **Claude Code commands**: `/crisisforge:stress-test [plan] [scenario]` runs the checks and submits a cited summary;
  `/crisisforge:propose-fixes [run]` drafts amendments for a person to accept, then re-runs and compares.
* **Reproducibility bundle** (`crisisforge_core/report/bundle.py`): every finding has "Download reproducibility bundle"
  (`GET /runs/{id}/findings/{n}/bundle`), a zip with the stored finding, the run basis (the exact verified assumptions,
  scenario, data hashes, versions and parameters), the data sources with licences and hashes, the evidence and nearby
  hazard as GeoJSON (open in QGIS), SHA256SUMS and a `reproduce.py`. "Re-derive now" (`GET .../reproduce`, or
  `python scripts/reproduce_finding.py --run <id> --finding F-04 [--bundle out.zip]`) rebuilds the run from the pinned
  data, checks the run id and compares the finding byte for byte. It writes nothing. If the review state changed
  since a run that was not on a frozen version, it says so instead of reporting a match.
* **Moved places are named**: after an accepted relocation, headlines read "DPS office, moved to Leon Valley Elementary
  School by A-1", so the plan's old name never stands for the new site (engine-4).
* **Seed** (`data/seed/`, `scripts/load_seed.py`): the AI extraction, without any human decision, so a fresh clone can
  run the demo. Every item passes the gates again against the downloaded PDF.

## Not yet verified
* The plugin path inside a logged-in Claude Code session. The plugin validates (`claude plugin validate plugin --strict`) and
  loads, and the MCP server is tested over real stdio, but a full `/crisisforge:extract` run has not completed. The
  shipped extraction (`data/seed/`) was made by Claude in a Claude Code session calling the same local HTTP API and
  gates (source `claude_session_api`), not through the plugin's MCP tools.
* The demo's human decisions (35 verifications, 5 placements, the traced p.18 route, accepting two amendments) were
  made by a script for demonstration. A planner who knows Leon Valley should review them before any finding is used.
* Recall numbers in the M2 report come from a session that also wrote the gold list; they are not independent.

## Data, licences, privacy
Third-party data is fetched, hashed in `data/manifest.yaml`, and never committed. OSM data: ODbL, (c) OpenStreetMap
contributors. Flood zones: FEMA NFHL via an Esri mirror (FEMA's server refused this network); the manifest says so.
The plan PDF names officials with phone numbers and emails: redact them in any demo; extraction never copies them.
PDF stack is pdfplumber + pypdfium2 (permissive), not PyMuPDF (AGPL).
