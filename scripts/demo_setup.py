"""Build the demo state on a THROWAWAY copy of the database, for screenshots and the demo video.

    python scripts/serve.py --demo-copy --port 8732      # terminal 1: a fresh copy; the real database is untouched
    python scripts/demo_setup.py                         # terminal 2: fills the copy (about 1 minute)

What it does, all through the HTTP API, as "Demo Reviewer":
  1. verifies 35 extracted assumptions and places the shelters, the two floodplain facilities and the DPS office;
  2. traces the p.18 flood-safe route (the red loop on the plan's map, as read for this demo);
  3. freezes plan version 1 and runs the checks on the FEMA 1% scenario;
  4. submits two amendments the way Claude does through MCP (each answers a finding and passes Gate 3), plus one
     narrative that Gate 3 rejects and one it accepts.
The amendments are left for you to accept on camera (tab "3 · Fix & compare"), unless you pass --accept.

These decisions are this demo's, not a planner's: in real use a person makes each of them in the workbench.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

PID = "8da3da70fbda"
VERIFY = [87, 6, 7, 8, 12, 13, 16, 18, 19, 20, 21, 23, 28, 33, 44, 48, 49, 53, 54, 58, 63, 64, 65, 66, 69, 75, 79, 80,
          81, 82, 83, 85, 86, 88, 89]
DPS = {"source_ref": "relation/20423870", "label": "Texas Department of Public Safety Driver License Mega Center",
       "lon": -98.6171216857094, "lat": 29.505342316893618}
RED_ROUTE = [[-98.614625, 29.501785], [-98.599739, 29.490215], [-98.584086, 29.504372], [-98.595008, 29.517598],
             [-98.60458, 29.518956], [-98.620892, 29.514969], [-98.616146, 29.513488]]
WHO = "Demo Reviewer"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8732", help="the demo-copy server (default port 8732)")
    ap.add_argument("--accept", action="store_true", help="also accept both amendments and re-run version 3")
    args = ap.parse_args()
    base = args.url.rstrip("/")
    if base.endswith(":8731"):
        print("Refusing: port 8731 is the normal server on the real database. Start "
              "`python scripts/serve.py --demo-copy --port 8732` and use that.", file=sys.stderr)
        return 2

    def call(method, path, body=None, ok=(200, 201)):
        req = urllib.request.Request(base + path, method=method, headers={"Content-Type": "application/json"},
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            payload = json.loads(e.read() or b"{}")
            if e.code in ok:
                return payload
            raise SystemExit(f"{method} {path} -> {e.code}: {payload}") from None

    if call("GET", f"/plans/{PID}/versions")["count"]:
        print("This copy already has plan versions: restart serve.py --demo-copy for a fresh copy.", file=sys.stderr)
        return 2
    print("1/4 verifying and placing assumptions …")
    for i in VERIFY:
        call("POST", f"/plans/{PID}/assumptions/{i}/review", {"decision": "verified", "reviewer": WHO})
    for i in (18, 19, 79, 80):
        c = [x for x in call("GET", f"/plans/{PID}/assumptions/{i}/location-candidates")["candidates"]
             if x["inside_analysis_area"]][0]
        call("PUT", f"/plans/{PID}/assumptions/{i}/location", {"lon": c["lon"], "lat": c["lat"], "method": "osm_candidate",
             "reviewer": WHO, "source_ref": c["source_ref"], "label": c["label"]})
    call("PUT", f"/plans/{PID}/assumptions/64/location", {**DPS, "method": "osm_candidate", "reviewer": WHO})
    print("2/4 tracing the p.18 route …")
    route = call("PUT", f"/plans/{PID}/assumptions/86/route", {"waypoints": RED_ROUTE, "reviewer": WHO})["route"]
    print(f"    {' → '.join(route['streets'])} ({route['length_m'] / 1000:.1f} km)")
    print("3/4 freezing version 1 and running the checks (FEMA 1%) …")
    call("POST", f"/plans/{PID}/versions/snapshot", {"created_by": WHO})
    run = call("POST", f"/plans/{PID}/runs", {"kind": "fema_1pct", "created_by": WHO, "version": 1})
    rid = run["run_id"]
    findings = call("GET", f"/runs/{rid}")["findings"]
    fid = {f["key"]: f"F-{f['number']:02d}" for f in findings}
    print(f"    run {rid}: {run['n_findings']} findings {run['severity_counts']}")
    print("4/4 Claude-style amendments and narratives …")
    a1 = call("POST", f"/plans/{PID}/amendments", {
        "change": {"action": "relocate", "assumption_id": 64, "location": {"source_ref": "way/140065158"}},
        "wording": "Request Via Transportation to stage at Leon Valley Elementary School and NISD business office on Evers.",
        "rationale": f"From the DPS office the trip from Pat Neff Middle School grows from 4.4 to 12.7 min [{fid['C7:a64']}].",
        "proposed_by": "Claude via MCP", "run_id": rid, "finding_key": "C7:a64"})
    a2 = call("POST", f"/plans/{PID}/amendments", {
        "change": {"action": "restate", "assumption_id": 87, "numbers": [{"value": "15", "unit": "minutes"}],
                   "statement": "The plan estimates 15 minutes to verify the route is clear, confirmed open during "
                                "the Silver response stage."},
        "wording": "It takes an estimated 15 minutes to verify that the route is clear and is confirmed open during "
                   "the Silver Response stage.",
        "rationale": f"Driving the traced 9.6 km route takes 9.7 min even at free-flow speed with no stops; the plan "
                     f"allows 5 min [{fid['C5:timing:a86:a87']}].",
        "proposed_by": "Claude via MCP", "run_id": rid, "finding_key": "C5:timing:a86:a87"})
    bad = call("POST", f"/runs/{rid}/narratives", {"author": "Claude via MCP", "text":
               f"About 4,200 residents depend on the flood-safe route, which floods twice as often as Bandera Road "
               f"[{fid['C2:a86']}]."}, ok=(201, 422))
    good = call("POST", f"/runs/{rid}/narratives", {"author": "Claude via MCP", "text":
                f"The plan's flood-safe route runs 253 m through the FEMA 1% annual-chance flood zone [{fid['C2:a86']}]. "
                f"Driving it takes 9.7 min, but the plan allows 5 min [{fid['C5:timing:a86:a87']}]. About 114 of 931 "
                f"residents in the zone have no road route left to the plan's 2 located shelters [{fid['C5:residents']}]. "
                "These are screening checks on free-flow roads, not a forecast."}, ok=(201, 422))
    print(f"    {a1['id']} and {a2['id']} proposed; narratives: {bad['status']} "
          f"({', '.join(p['token'] for p in bad['problems'])}), {good['status']}")
    if args.accept:
        for a in (a2, a1):
            call("POST", f"/plans/{PID}/amendments/{a['amendment_id']}/decision", {"accept": True, "reviewer": WHO})
        r3 = call("POST", f"/plans/{PID}/runs", {"kind": "fema_1pct", "created_by": WHO, "version": 3})
        d = call("GET", f"/runs/{rid}/diff/{r3['run_id']}")
        print(f"    accepted both; v3 run {r3['run_id']}: " +
              ", ".join(f"{n} {s}" for s, n in d["counts"].items() if n))
    print(f"Done. Open {base}/app/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
