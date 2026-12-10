"""C1 Shelter or facility in the hazard area.

Question: does a shelter's or critical facility's footprint overlap the hazard?
Method: the verified location is turned into a footprint (the OSM building under it, else the nearest within 15 m,
else the mapped site outline, else a 25 m circle). The footprint is intersected with the hazard polygons; the
overlap area, its share of the footprint and the distance to the hazard edge are reported.
"""

from __future__ import annotations

from shapely.geometry import Point

from crisisforge_core.checks import common, confidence, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity

CHECK_ID = "C1"
VERSION = "c1-1"
TITLE = "Shelter or facility in the hazard area"
KINDS = {"shelter": "shelter", "critical_facility": "critical facility"}
INSIDE_SEVERITY = {"shelter": Severity.CRITICAL, "critical_facility": Severity.HIGH}


def assess_one(ctx: Context, a) -> Draft:
    p = ctx.params
    pt = ctx.point(a.location.lon, a.location.lat)
    geom, how, layer_key = common.footprint(ctx, pt, a.location.source_ref)
    hz, variants = common.local_variants(ctx, geom.buffer(p["shift_m"]))
    verdict = common.exposure(geom, hz, p["near_m"])
    area, share = hz.overlap(geom)
    dist = ctx.hazard.distance(geom)   # the whole hazard: the window may not reach the nearest edge

    def probe(dx, dy):
        return common.footprint(ctx, Point(pt.x + dx, pt.y + dy), a.location.source_ref)[0]

    rob = robustness.perturb(verdict, lambda g, h: common.exposure(g, h, p["near_m"]), probe, hz, variants, p["shift_m"])
    point_only = common.exposure(pt.buffer(1.0), hz, p["near_m"])

    phrase = common.hazard_phrase(ctx.hazard)
    label = KINDS[a.kind]
    if verdict == "inside":
        headline = f"{a.subject} ({label}, p.{a.page}) is inside {phrase}: {share:.0%} of its footprint ({area:,.0f} m²)"
        severity = INSIDE_SEVERITY[a.kind]
    elif verdict == "near":
        headline = f"{a.subject} ({label}, p.{a.page}) is outside {phrase} but only {dist:,.0f} m from its edge"
        severity = Severity.MEDIUM
    else:
        headline = f"{a.subject} ({label}, p.{a.page}) is outside {phrase} ({dist:,.0f} m from its edge)"
        severity = Severity.INFO

    measurements = [m("footprint source", how), m("footprint area", geom.area, "m²"),
                    m("footprint area inside hazard", area, "m²"), m("share of footprint inside hazard", share * 100, "%"),
                    m("distance from footprint to hazard edge", dist, "m"),
                    m("verdict for the location point alone", point_only),
                    m("location method", a.location.method)]
    if ctx.hazard.kind == "synthetic_hand":
        wet = common.first_wet_stage(hz, geom)
        measurements.append(m("lowest HAND under the footprint (stage at which water first reaches it)",
                              None if wet is None else round(wet, 2), "m"))

    inputs = [ctx.assumptions_input([a]), *ctx.hazard_inputs()]
    decisive = list(inputs)
    if layer_key:
        rec = ctx.dataset(layer_key)
        inputs.append(rec)
        if point_only != verdict:      # the footprint changed the answer, so its quality matters
            decisive.append(rec)
    downgrades = confidence.location_downgrades(a.location.method)
    if a.corrected:
        downgrades.append("the reviewer corrected the AI's extraction of this assumption")

    geometry = ctx.geojson([(hz.geometry, {"role": "hazard"}), (geom, {"role": "footprint", "label": a.subject}),
                            (pt, {"role": "location", "label": a.subject})])
    return Draft(
        key=f"C1:a{a.id}", severity=severity, verdict=verdict, headline=headline, sources=[a],
        measurements=measurements,
        method=Method(summary="Footprint of the verified location intersected with the hazard polygons, in metres "
                              f"({ctx.crs}).",
                      formula="share = area(footprint ∩ hazard) / area(footprint); inside if overlap > 0.01 m², "
                              f"near if distance ≤ {p['near_m']:g} m",
                      parameters={k: p[k] for k in ("near_m", "building_snap_m", "fallback_radius_m", "shift_m",
                                                     "hazard_buffer_m", "stage_delta_m")}),
        inputs=inputs, decisive=decisive, robustness=rob, downgrades=downgrades, geometry=geometry, pages=[a.page],
        limitations=[*common.hazard_limitations(ctx.hazard),
                     "A footprint in the zone says nothing about floor height or water depth at the building.",
                     "Building outlines come from OpenStreetMap (community data) and may be missing or out of date."])


def run(ctx: Context) -> list[Draft]:
    out = []
    for a in ctx.of_kind(*KINDS):
        if a.location is None:
            ctx.skip(CHECK_ID, a, "verified, but no location has been placed for it")
        else:
            out.append(assess_one(ctx, a))
    return out
