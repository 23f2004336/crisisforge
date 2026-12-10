"""C4 Critical facility cut off by flooded roads.

Question: once flooded roads are removed, can each critical facility still drive to, and be reached from, the plan's
shelters, and how much of the population at risk can it still reach?
Method: the facility and each shelter are attached to their nearest intersection on the OpenStreetMap drive network.
Non-bridge road segments with at least `min_flooded_m` (or half their length) in the hazard are removed. Free-flow
shortest travel times are compared before and after, in both directions (one-way streets matter). A trip with no route
left is "cut off"; one that grows by at least `detour_min_s` seconds and `detour_share` of its time is a "detour".
"""

from __future__ import annotations

from shapely.geometry import Point

from crisisforge_core.checks import access, common, confidence, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity, Trial
from crisisforge_core.network.flood import BASELINE

CHECK_ID = "C4"
VERSION = "c4-1"
TITLE = "Critical facility cut off by flooded roads"
SEVERITY = {access.CUT_OFF: Severity.HIGH, access.DETOUR: Severity.MEDIUM, access.REACHABLE: Severity.INFO}
PARAMS = ("min_flooded_m", "detour_min_s", "detour_share", "shift_m", "hazard_buffer_m", "stage_delta_m")


def network_method(ctx: Context, extra: str = "") -> Method:
    p = ctx.params
    return Method(
        summary="Free-flow shortest travel times on the OpenStreetMap drive network, before and after removing "
                "road segments in the hazard; both driving directions. " + extra,
        formula=f"segment removed if length inside hazard ≥ {p['min_flooded_m']:g} m or ≥ 50% of its length (bridges "
                f"kept, and tested closed separately); detour if Δt ≥ max({p['detour_min_s']:g} s, "
                f"{p['detour_share']:.0%} × baseline)",
        parameters={k: p[k] for k in PARAMS})


def network_limitations(ctx: Context) -> list[str]:
    return [*common.hazard_limitations(ctx.hazard),
            "Free-flow speeds from OpenStreetMap (tagged limits, else typical speeds for the road class): no traffic, "
            "debris, signals or water depth. A screening estimate, not an evacuation-time study.",
            "Places are attached to their nearest intersection; a facility whose driveway joins a different street "
            "may differ (the 15 m location shifts test this).",
            "OpenStreetMap roads are community data: a missing or mis-tagged road or one-way changes routes."]


def assess(ctx: Context, a, kind_label: str, exposure_of=None) -> Draft:
    """C4 for one located place against the located shelters. `exposure_of` lets C7 add the C1 footprint test."""
    p, fn = ctx.params, ctx.flood_net
    pt = ctx.point(a.location.lon, a.location.lat)
    src, snap_m = access.node_of(ctx, pt)
    pairs = access.shelter_targets(ctx, exclude_id=a.id)
    targets = [t for _, t in pairs]

    def verdict_at(node, variant=BASELINE, bridges_open=True):
        return access.access_verdict(access.trips(ctx, node, targets, variant, bridges_open), p)

    rows = access.trips(ctx, src, targets, BASELINE, True)
    verdict = access.access_verdict(rows, p)
    closed = verdict_at(src, BASELINE, False)

    trials = []
    for name, dx, dy in robustness.SHIFTS:
        node, _ = access.node_of(ctx, Point(pt.x + dx * p["shift_m"], pt.y + dy * p["shift_m"]))
        trials.append(Trial(perturbation=f"location {p['shift_m']:g} m {name}", verdict=verdict_at(node)))
    for v in access.variants(ctx):
        trials.append(Trial(perturbation=v, verdict=verdict_at(src, v)))
    rob = robustness.summarise(verdict, trials)

    # how much of the population at risk the facility can still reach (responders) - context, not the verdict
    origins = access.at_risk_origins(ctx)
    out0, outf = fn.times(src, None), fn.times(src, BASELINE)
    total = sum(o.people for o in origins)
    reach0 = sum(o.people for o in origins if access.node_of(ctx, o.point)[0] in out0)
    reachf = 0.0
    for o in origins:
        hit = fn.nearest_dry(o.point)
        if hit is not None and hit[0] in outf:
            reachf += o.people

    phrase = common.hazard_phrase(ctx.hazard)
    worst = [r for r in rows if r.flood_s is None]
    g = fn.graph(BASELINE)
    stranded = g.degree(src) == 0
    if verdict == access.CUT_OFF:
        lost_to = sorted({r.target for r in worst if r.direction == "to"})
        lost_from = sorted({r.target for r in worst if r.direction == "from"})
        if lost_to == lost_from == sorted(t.label for t in targets):
            detail = f"no road route left to or from any of the {len(targets)} located shelters"
        else:
            parts = ([f"to {', '.join(lost_to)}"] if lost_to else []) + ([f"from {', '.join(lost_from)}"] if lost_from else [])
            detail = f"no road route left {' and '.join(parts)}"
        if stranded:
            streets = sorted({n for e in fn.net.edges if src in (e.u, e.v) for n in (e.name or "(unnamed)").split("; ")})
            detail += f" (every road at its nearest intersection is cut: {', '.join(streets)})"
    elif verdict == access.DETOUR:
        r = max((r for r in rows if r.base_s is not None), key=lambda r: r.flood_s - r.base_s)
        detail = (f"the trip {r.direction} {r.target} grows from {r.base_s / 60:.1f} to {r.flood_s / 60:.1f} min")
    else:
        detail = "every trip to and from the shelters keeps a route without a material detour"
    headline = f"{a.subject} ({kind_label}, p.{a.page}) with roads in {phrase} removed: {detail}"

    measurements = [m("nearest intersection to the location", snap_m, "m"), *access.describe(rows),
                    m("residents at risk reachable from it: baseline / flooded",
                      f"{round(reach0)} / {round(reachf)} of {round(total)}", "people"),
                    m("every road at its nearest intersection is cut", "yes" if stranded else "no"),
                    m("road segments removed as flooded", sum(1 for s in fn.status().values() if s == "flooded")),
                    m("location method", a.location.method)]
    bmeas, bdown = access.bridge_note(ctx, verdict, closed)
    measurements += bmeas

    inputs = [ctx.assumptions_input([a] + [s for s, _ in pairs]), *ctx.hazard_inputs(), ctx.dataset("osm_roads_drive"),
              ctx.dataset("census_blocks_2020"), ctx.params_input(["min_flooded_m", "detour_min_s", "detour_share"])]
    decisive = inputs[:3]
    downgrades = confidence.location_downgrades(a.location.method) + bdown
    if a.corrected:
        downgrades.append("the reviewer corrected the AI's extraction of this assumption")

    geometry_items = access.route_geometry(ctx, src, targets)
    geometry_items += [(Point(pt), {"role": "location", "label": a.subject})]
    geometry_items += [(ctx.point(s.location.lon, s.location.lat), {"role": "shelter", "label": s.subject}) for s, _ in pairs]
    draft = Draft(key=f"{CHECK_ID}:a{a.id}", severity=SEVERITY[verdict], verdict=verdict, headline=headline,
                  sources=[a] + [s for s, _ in pairs], measurements=measurements, method=network_method(ctx),
                  inputs=inputs, decisive=decisive, robustness=rob, downgrades=downgrades,
                  geometry=ctx.geojson(geometry_items), pages=sorted({a.page} | {s.page for s, _ in pairs}),
                  limitations=network_limitations(ctx))
    return draft


def run(ctx: Context) -> list[Draft]:
    out = []
    facilities = ctx.of_kind("critical_facility")
    if not facilities:
        return out
    if not access.shelter_targets(ctx):
        for a in facilities:
            ctx.skip(CHECK_ID, a, "no verified shelter has a location to test access against")
        return out
    for a in facilities:
        if a.location is None:
            ctx.skip(CHECK_ID, a, "verified, but no location has been placed for it")
        else:
            out.append(assess(ctx, a, "critical facility"))
    return out
