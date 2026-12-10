"""C5 Evacuation distance and travel time.

Questions:
  (a) For residents of the hazard area, how much longer is the drive to the nearest plan shelter once flooded roads
      are removed, and who has no route left?
  (b) Where the plan states how long a traced route takes, does even a free-flow drive of that route fit?
Method (a): residents per 2020 Census block by areal weighting (as C3). Each block starts at the intersection nearest
a point inside it; after flooding, at the nearest intersection none of whose roads is flooded (people walk out to
it). One multi-source search from all located shelters on the reversed network gives every start's time to its
nearest shelter, before and after. Times are population-weighted.
Method (b): free-flow time of the reviewer-confirmed route compared with a verified timing statement on the same page.
"""

from __future__ import annotations

import re

import numpy as np

from crisisforge_core.checks import access, c4_facility_access as c4, common, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity, Trial
from crisisforge_core.network import route
from crisisforge_core.network.flood import BASELINE

CHECK_ID = "C5"
VERSION = "c5-1"
TITLE = "Evacuation travel time to shelters"
MINUTES = re.compile(r"^\s*(min|mins|minute|minutes)\b", re.I)


def _weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float | None:
    if values.size == 0 or weights.sum() <= 0:
        return None
    order = np.argsort(values, kind="stable")
    v, w = values[order], weights[order]
    cum = np.cumsum(w) / w.sum()
    return float(v[min(int(np.searchsorted(cum, q)), len(v) - 1)])


def evaluate(ctx: Context, origins, shelter_nodes, variant: str, bridges_open: bool = True) -> dict:
    fn, p = ctx.flood_net, ctx.params
    g0, g = fn.graph(None), fn.graph(variant, bridges_open)
    t0 = route.times_to_nearest(g0, shelter_nodes)
    tf = route.times_to_nearest(g, shelter_nodes)
    rows = []
    for o in origins:
        n0, _ = fn.net.snap(o.point)
        hit = fn.nearest_dry(o.point, variant, bridges_open)
        nf, walk = (None, None) if hit is None else hit
        rows.append((o, n0, t0.get(n0), nf, walk, None if nf is None else tf.get(nf)))
    cut = sum(o.people for o, *_, f in rows if f is None)
    slower = sum(o.people for o, _, b, _, _, f in rows if f is not None and b is not None and f - b > p["slower_s"])
    moved = sum(o.people for o, n0, _, nf, _, _ in rows if nf is not None and nf != n0)
    verdict = "cut off" if round(cut) >= 1 else ("slower" if round(slower) >= 1 else "no material change")
    return {"rows": rows, "cut": cut, "slower": slower, "moved": moved, "verdict": verdict}


def residents(ctx: Context) -> list[Draft]:
    p = ctx.params
    pairs = access.shelter_targets(ctx)
    origins = access.at_risk_origins(ctx)
    if not pairs or not origins:
        return []
    shelters = [a for a, _ in pairs]
    nodes = [t.node for _, t in pairs]
    res = evaluate(ctx, origins, nodes, BASELINE)
    closed = evaluate(ctx, origins, nodes, BASELINE, bridges_open=False)
    trials = [Trial(perturbation=v, verdict=evaluate(ctx, origins, nodes, v)["verdict"]) for v in access.variants(ctx)]
    rob = robustness.summarise(res["verdict"], trials)

    rows = res["rows"]
    total = sum(o.people for o, *_ in rows)
    ok = [(o, b, f) for o, _, b, _, _, f in rows if b is not None and f is not None]
    w = np.array([o.people for o, _, _ in ok])
    base = np.array([b for _, b, _ in ok]) / 60
    flood = np.array([f for _, _, f in ok]) / 60
    delta = flood - base
    phrase = common.hazard_phrase(ctx.hazard)

    if res["verdict"] == "cut off":
        headline = (f"About {round(res['cut'])} of {round(total)} residents in {phrase} have no road route left to any of "
                    f"the plan's {len(pairs)} located shelters")
        severity = Severity.HIGH
    elif res["verdict"] == "slower":
        headline = (f"About {round(res['slower'])} of {round(total)} residents in {phrase} face a drive to the nearest "
                    f"shelter more than {p['slower_s'] / 60:g} min longer once flooded roads are removed")
        severity = Severity.MEDIUM
    else:
        headline = (f"Residents in {phrase} (about {round(total)}) keep a route to a shelter without a material "
                    "delay once flooded roads are removed")
        severity = Severity.INFO

    q = lambda arr, x: None if arr.size == 0 else round(_weighted_quantile(arr, w, x), 1)
    measurements = [m("residents in the hazard area inside the city (areal-weighted 2020 Census)", round(total), "people"),
                    m("Census blocks with residents at risk", len(origins)),
                    m("located shelters used as destinations", ", ".join(a.subject for a in shelters)),
                    m("residents with no route to any shelter", round(res["cut"]), "people"),
                    m(f"residents whose drive grows by more than {p['slower_s'] / 60:g} min", round(res["slower"]), "people"),
                    m("residents whose nearest intersection is flooded (start from the nearest dry one)", round(res["moved"]), "people"),
                    m("median drive to nearest shelter: baseline / flooded", f"{q(base, 0.5)} / {q(flood, 0.5)}", "min"),
                    m("90th percentile drive: baseline / flooded", f"{q(base, 0.9)} / {q(flood, 0.9)}", "min"),
                    m("largest increase for any block", None if delta.size == 0 else round(float(delta.max()), 1), "min")]
    bmeas, bdown = access.bridge_note(ctx, res["verdict"], closed["verdict"])
    measurements += bmeas

    # the most affected blocks, drawn as baseline and flooded routes for the evidence map and animation
    def impact(r):
        o, _, b, _, _, f = r
        return (-(o.people * (1e6 if f is None else (f - (b or 0)))), o.block)
    fn = ctx.flood_net
    items = []
    for o, n0, b, nf, _, f in sorted(rows, key=impact)[:8]:
        if b is None:
            continue
        pb = route.path_to_nearest(fn.graph(None), n0, nodes)
        items.append((fn.net.line(pb.edges), {"role": "baseline route", "label": f"block {o.block[-4:]}",
                                              "minutes": round(pb.time_s / 60, 1)}))
        pf = None if nf is None else route.path_to_nearest(fn.graph(BASELINE), nf, nodes)
        if pf is None:
            items.append((fn.net.line(pb.edges), {"role": "blocked route", "label": f"block {o.block[-4:]}"}))
        else:
            items.append((fn.net.line(pf.edges), {"role": "flood route", "label": f"block {o.block[-4:]}",
                                                  "minutes": round(pf.time_s / 60, 1)}))
        items.append((o.point, {"role": "residents", "label": f"block {o.block[-4:]}: about {round(o.people)} at risk"}))
    items += [(ctx.point(a.location.lon, a.location.lat), {"role": "shelter", "label": a.subject}) for a in shelters]

    inputs = [ctx.assumptions_input(shelters), *ctx.hazard_inputs(), ctx.dataset("osm_roads_drive"),
              ctx.dataset("census_blocks_2020"), ctx.dataset("city_boundary"),
              ctx.params_input(["min_flooded_m", "slower_s"])]
    return [Draft(key=f"{CHECK_ID}:residents", severity=severity, verdict=res["verdict"], headline=headline,
                  sources=shelters, measurements=measurements,
                  method=Method(summary="Residents at risk (areal-weighted Census blocks) to their nearest located "
                                        "shelter, free-flow travel time before and after removing flooded roads.",
                                formula="t(block) = min over shelters of shortest time from the block's start "
                                        "intersection; cut off if no shelter reachable; slower if Δt > "
                                        f"{p['slower_s']:g} s",
                                parameters={k: p[k] for k in ("min_flooded_m", "slower_s", "hazard_buffer_m",
                                                               "stage_delta_m")}),
                  inputs=inputs, decisive=inputs[:4], robustness=rob, downgrades=bdown,
                  geometry=ctx.geojson(items), pages=sorted({a.page for a in shelters}),
                  limitations=[*c4.network_limitations(ctx),
                               "Each block's residents start from one point; walking to a dry intersection is not "
                               "timed.",
                               "Shelters are destinations whether or not C1 finds them in the hazard; read with C1.",
                               "Census 2020 residents at home; no daytime population, vehicles or departure timing."])]


def stated_minutes(a) -> float | None:
    for value, unit in a.numbers:
        if MINUTES.match(unit or "") and re.fullmatch(r"\d+(\.\d+)?", value.strip()):
            return float(value)
    return None


def timings(ctx: Context) -> list[Draft]:
    out = []
    timing = [t for t in ctx.of_kind("timing") if stated_minutes(t) is not None]
    for r in ctx.of_kind("evacuation_route"):
        if not r.route:
            continue
        for t in [t for t in timing if t.page == r.page]:
            stated = stated_minutes(t)
            drive = r.route["time_s"] / 60
            exceeds = drive > stated
            verdict = "exceeds stated time" if exceeds else "fits stated time"
            if exceeds:
                headline = (f"Driving the traced flood-safe route (p.{r.page}, {r.route['length_m'] / 1000:.1f} km) takes "
                            f"{drive:.1f} min even at free-flow speed with no stops; the plan allows {stated:g} min (p.{t.page})")
            else:
                headline = (f"A free-flow drive of the traced route (p.{r.page}) takes {drive:.1f} min, within the "
                            f"{stated:g} min the plan states (p.{t.page}); stops and checks are not included")
            inputs = [ctx.assumptions_input([r, t]), ctx.dataset("osm_roads_drive")]
            out.append(Draft(
                key=f"{CHECK_ID}:timing:a{r.id}:a{t.id}", severity=Severity.MEDIUM if exceeds else Severity.INFO,
                verdict=verdict, headline=headline, sources=[r, t],
                measurements=[m("traced route length", r.route["length_m"], "m"),
                              m("free-flow drive time of the traced route", round(drive, 1), "min"),
                              m("time stated in the plan", stated, "min"),
                              m("streets in order", " → ".join(r.route["streets"])),
                              m("route confirmed by", r.route["reviewer"])],
                method=Method(summary="Sum of free-flow travel times of the road segments of the reviewer-confirmed "
                                      "route, compared with the plan's stated time.",
                              formula="t = Σ length_e / speed_e over the route's segments", parameters={}),
                inputs=inputs, decisive=inputs,
                robustness=robustness.not_applicable(verdict, "depends on the traced route and road speeds, not on "
                                                             "the hazard"),
                downgrades=["the route was traced by hand from the plan's map image"],
                geometry=ctx.geojson([(ctx.flood_net.net.line(r.route["edges"]),
                                       {"role": "plan route", "label": r.subject})]),
                pages=sorted({r.page, t.page}),
                limitations=["Free-flow speeds are a lower bound on the real drive time: signals, traffic and the "
                             "checks themselves add to it.",
                             "Speeds come from OpenStreetMap tags or typical speeds for the road class."]))
    return out


def run(ctx: Context) -> list[Draft]:
    if ctx.of_kind("shelter") and not access.shelter_targets(ctx):
        ctx.skip(CHECK_ID, None, "no verified shelter has a location, so travel times to shelters cannot be computed")
    return residents(ctx) + timings(ctx)
