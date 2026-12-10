# Demo video script (about 3 minutes)

**Before recording**
1. Terminal 1: `python scripts/serve.py --demo-copy --port 8732` (a fresh throwaway copy every start).
2. Terminal 2: `python scripts/demo_setup.py` (do **not** pass `--accept`: you accept the fixes on camera).
3. Open http://127.0.0.1:8732/app/ in a browser window at about 1440×900, and type "Demo Reviewer" as the
   reviewer. Make sure **Redact personal details** is ticked.
4. Close other tabs and notifications. Optionally prepare a second tab with Claude Code showing the plugin.

| Time | Screen | Say |
|---|---|---|
| 0:00 | Title or the plan's cover page (tab 1) | "Cities write flood emergency plans as PDFs: where to shelter, which route to take, how many minutes each step takes. They are almost never tested against the map. CrisisForge does that, without letting the AI make anything up." |
| 0:15 | Tab 1, list on the left, page in the middle | "Claude read this 21-page plan and recorded 91 assumptions. Each is tied to a quote the server found word for word on the page. You can see it highlighted. Nothing the AI extracted counts until a person verifies it." |
| 0:35 | Click "All" → "Leon Valley Fire Station" (p.16) | "Here a reviewer verified the fire station and placed it on the map from OpenStreetMap. Notice the black boxes: names, phone numbers and emails in the plan are redacted for this demo." |
| 0:50 | Tab 2 · Findings. Point at the scenario: FEMA 1% | "Now deterministic code checks only the verified assumptions against FEMA flood zones, the road network and Census population. 21 findings. Claude did not write any of them." |
| 1:05 | Click F-01 (critical) | "Both command facilities, the fire station and city hall, are inside the 1% annual-chance zone. Every finding shows its source quote, the evidence, the method, a confidence level and its limitations." |
| 1:20 | Click F-04 → "Show evidence on the map" | "The plan's flood-safe route only exists as a map image, so a person traced it. The route crosses the flood zone for 253 metres on two streets, shown in red. Bridges are tested both open and closed." |
| 1:30 | Scroll down in F-04 → click "Re-derive now" (about 20 s; keep talking) | "Any finding can be re-derived from scratch, and downloaded as a bundle with its exact inputs and data hashes." When it shows "Reproduced … byte-identical", move on. |
| 1:35 | Scroll to the timing finding (F-11) | "The plan allows 5 minutes to confirm that route. Even at free-flow speed it takes 9.7 minutes to drive." |
| 1:45 | Tab 3 · Fix & compare. Point at A-1 and A-2 | "Claude, through MCP, proposed two fixes. Each must cite the finding it answers, and its reasoning passed a citation check. Claude cannot accept them. Only a person can." |
| 2:00 | Accept A-2, then A-1. "Check a version" → v3 → Run | "I accept both. That freezes a new plan version, and the checks re-run on it." |
| 2:15 | Diff appears: drag the swipe slider, click the "resolved" row | "Finding by finding: the timing is resolved. But moving the staging area made one trip longer, from 12.7 to 14.7 minutes. The two shelters sit on opposite sides of the flooded creek. CrisisForge reports a fix that doesn't work as plainly as one that does." |
| 2:35 | Tab 2, pick the v1 run in the run list, then the narratives box (rejected count) | "Claude's summaries are checked too. This draft said '4,200 residents' and 'twice as often'. Neither is in any finding, so it was rejected. The accepted one cites a finding in every sentence." |
| 2:45 | Click "Printable report" | "Everything goes into a printable report: the improvement plan, the evidence maps, reproduce commands, and every dataset with its licence." |
| 2:55 | Back to the banner at the top | "It's a screening aid, not a forecast and not a certified system. Each finding can be checked, reproduced and traced back to the plan's own words. All the Claude reasoning ran on my own Claude subscription, with no API costs." |

**Tips**
* If you re-record, restart terminal 1 (a fresh copy) and re-run `demo_setup.py`. The run ids come out the same every
  time.
* Keep the cursor still while talking about a finding. Zoom the browser (Ctrl +) if text is small in the recording.
* Free recorders: Windows Snipping Tool (screen recording) or the Xbox Game Bar (Win+G), or OBS Studio.
