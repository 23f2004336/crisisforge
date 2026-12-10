"""C2 Route crosses flooded roads.

Question: does the plan's flood-safe route use road segments in the hazard?
Method: the route, which the plan shows only as a drawing, is traced by a reviewer onto OpenStreetMap road segments
(waypoints joined by shortest paths) and confirmed street by street. Each segment of the confirmed route is tested
against the hazard: non-bridge segments with at least `min_flooded_m` (or half their length) inside are flooded;
bridges crossing the hazard are listed separately as needing local knowledge, never counted as flooded. If the route
is broken, the quickest alternative between its first and last point is computed on the flood-adjusted network.
"""

from __future__ import annotations

from crisisforge_core.checks import access, c4_facility_access as c4, common, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity, Trial
from crisisforge_core.network import prune, route
from crisisforge_core.network.flood import BASELINE

CHECK_ID = "C2"
VERSION = "c2-1"
TITLE = "Flood-safe route uses flooded roads"
USES, BRIDGES_ONLY, CLEAR = "uses flooded roads", "crosses the hazard only on bridges", "clear of the hazard"
SEVERITY = {USES: Severity.HIGH, BRIDGES_ONLY: Severity.MEDIUM, CLEAR: Severity.INFO}


def verdict_for(ctx: Context, edges: list[str], variant: str) -> str:
    st = ctx.flood_net.status(variant)
    kinds = {st[e] for e in edges}
    if prune.FLOODED in kinds:
        return USES
    return BRIDGES_ONLY if prune.BRIDGE in kinds else CLEAR


def assess(ctx: Context, a) -> Draft:
    fn, net, p = ctx.flood_net, ctx.flood_net.net, ctx.params
    edges = a.route["edges"]
    verdict = verdict_for(ctx, edges, BASELINE)
    rob = robustness.summarise(verdict, [Trial(perturbation=v, verdict=verdict_for(ctx, edges, v))
                                         for v in access.variants(ctx)])
    st, inside = fn.status(), fn.lengths()
    flooded = [e for e in edges if st[e] == prune.FLOODED]
    bridges = [e for e in edges if st[e] == prune.BRIDGE]
    flooded_m = sum(inside.get(e, 0.0) for e in flooded)
    flooded_streets = sorted({net.by_id[e].name or "(unnamed)" for e in flooded})
    bridge_streets = sorted({net.by_id[e].name or "(unnamed)" for e in bridges})

    start, end = net.by_id[edges[0]].u, net.by_id[edges[-1]].v
    alt = route.shortest(fn.graph(BASELINE), start, end) if flooded else None
    base_trip = route.shortest(fn.graph(None), start, end)
    phrase = common.hazard_phrase(ctx.hazard)
    if verdict == USES:
        g = fn.graph(BASELINE)
        cut_ends = [f"{label} ({', '.join(_streets_at(net, n))})" for label, n in (("start", start), ("end", end))
                    if g.degree(n) == 0]
        if cut_ends:
            tail = "every road at its " + " and its ".join(cut_ends) + " is cut"
        elif alt is None:
            tail = "no alternative road route connects its start and end"
        else:
            tail = f"the quickest dry alternative from its start to its end takes {alt.time_s / 60:.1f} min"
        headline = (f"The plan's flood-safe route ({a.subject}, p.{a.page}) runs {flooded_m:,.0f} m through {phrase} "
                    f"on {', '.join(flooded_streets)}; {tail}")
    elif verdict == BRIDGES_ONLY:
        headline = (f"The plan's flood-safe route ({a.subject}, p.{a.page}) crosses {phrase} only on bridges "
                    f"({', '.join(bridge_streets)}): passable only if those bridges stay open")
    else:
        headline = f"The plan's flood-safe route ({a.subject}, p.{a.page}) stays clear of {phrase}"

    measurements = [m("route length", a.route["length_m"], "m"), m("route free-flow drive time", a.route["time_s"] / 60, "min"),
                    m("streets in order", " → ".join(a.route["streets"])),
                    m("route segments", len(edges)), m("segments flooded", len(flooded)),
                    m("route length inside the hazard (flooded segments)", flooded_m, "m"),
                    m("flooded streets", ", ".join(flooded_streets) or "none"),
                    m("bridges on the route crossing the hazard (needs local knowledge)", ", ".join(bridge_streets) or "none"),
                    m("start → end, quickest drive on the baseline network",
                      None if base_trip is None else round(base_trip.time_s / 60, 1), "min"),
                    m("start → end, quickest drive with flooded roads removed",
                      None if not flooded else ("no route" if alt is None else round(alt.time_s / 60, 1)), "min"),
                    m("route traced and confirmed by", a.route["reviewer"])]

    geometry = [(net.line(edges), {"role": "plan route", "label": a.subject})]
    geometry += [(net.by_id[e].geometry, {"role": "flooded road", "label": net.by_id[e].name or "(unnamed)"}) for e in flooded]
    geometry += [(net.by_id[e].geometry, {"role": "bridge", "label": net.by_id[e].name or "(unnamed)"}) for e in bridges]
    if alt is not None:
        geometry.append((net.line(alt.edges), {"role": "flood route", "label": "dry alternative",
                                               "minutes": round(alt.time_s / 60, 1)}))

    inputs = [ctx.assumptions_input([a]), *ctx.hazard_inputs(), ctx.dataset("osm_roads_drive"),
              ctx.params_input(["min_flooded_m"])]
    downgrades = ["the route was traced by hand from the plan's map image"]
    if a.corrected:
        downgrades.append("the reviewer corrected the AI's extraction of this assumption")
    if verdict == BRIDGES_ONLY:
        downgrades.append("the result depends on whether bridges over the hazard stay passable (needs local knowledge)")
    return Draft(key=f"{CHECK_ID}:a{a.id}", severity=SEVERITY[verdict], verdict=verdict, headline=headline,
                 sources=[a], measurements=measurements,
                 method=Method(summary="Each road segment of the reviewer-confirmed route intersected with the hazard "
                                       "polygons in metres; a dry alternative found by shortest free-flow time.",
                               formula=f"flooded if length(segment ∩ hazard) ≥ {p['min_flooded_m']:g} m or ≥ 50% of "
                                       "the segment, unless the segment is a bridge",
                               parameters={k: p[k] for k in ("min_flooded_m", "hazard_buffer_m", "stage_delta_m")}),
                 inputs=inputs, decisive=inputs[:3], robustness=rob, downgrades=downgrades,
                 geometry=ctx.geojson(geometry), pages=[a.page],
                 limitations=[*c4.network_limitations(ctx)[:2],
                              "The route is the reviewer's tracing of a drawing; check the street list against the "
                              "plan's map.",
                              "A segment counts as flooded if it crosses the hazard; water depth on the road is not "
                              "known."])


def _streets_at(net, node: int) -> list[str]:
    return sorted({n for e in net.edges if node in (e.u, e.v) for n in (e.name or "(unnamed)").split("; ")})


def run(ctx: Context) -> list[Draft]:
    out = []
    for a in ctx.of_kind("evacuation_route"):
        if not a.route:
            ctx.skip(CHECK_ID, a, "verified, but no route has been traced and confirmed for it")
        elif a.route["network_sha256"] != ctx.flood_net.net.sha256:
            ctx.skip(CHECK_ID, a, "the route was traced on a different version of the road network: trace it again")
        elif any(e not in ctx.flood_net.net.by_id for e in a.route["edges"]):
            ctx.skip(CHECK_ID, a, "the traced route uses road segments that are not in this network")
        else:
            out.append(assess(ctx, a))
    return out
