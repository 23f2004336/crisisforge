"""C7 Staging-area access.

Question: is each staging location outside the hazard, and can it still be driven to and from the shelters, at the
plan stage that activates it?
Method: C1's footprint test and C4's network test applied to verified, located staging assumptions. The plan stage
is read from the page as in C8 and reported; the plan's creek-gauge stages cannot be converted into a hazard
scenario, so the result is for the scenario chosen for the run.
"""

from __future__ import annotations

from shapely.geometry import Point

from crisisforge_core.checks import access, c4_facility_access as c4, c8_closures, common, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Severity, Trial

CHECK_ID = "C7"
VERSION = "c7-1"
TITLE = "Staging area in the hazard or cut off"
RANK = ["inside hazard", access.CUT_OFF, access.DETOUR, "near hazard", "usable"]
SEVERITY = {"inside hazard": Severity.HIGH, access.CUT_OFF: Severity.HIGH, access.DETOUR: Severity.MEDIUM,
            "near hazard": Severity.MEDIUM, "usable": Severity.INFO}


def combine(exposure: str, acc: str) -> str:
    if exposure == "inside":
        return "inside hazard"
    if acc in (access.CUT_OFF, access.DETOUR):
        return acc
    return "near hazard" if exposure == "near" else "usable"


def assess(ctx: Context, a, stages: dict[int, str]) -> Draft:
    p = ctx.params
    base = c4.assess(ctx, a, "staging area")                 # network part, with its own trials
    pt = ctx.point(a.location.lon, a.location.lat)
    geom, how, _ = common.footprint(ctx, pt, a.location.source_ref)
    hz, hz_variants = common.local_variants(ctx, geom.buffer(p["shift_m"]))
    exposure = common.exposure(geom, hz, p["near_m"])
    area, share = hz.overlap(geom)
    dist = ctx.hazard.distance(geom)
    verdict = combine(exposure, base.verdict)

    trials = []
    by_name = {t.perturbation: t.verdict for t in base.robustness.trials}
    for name, dx, dy in robustness.SHIFTS:
        g = common.footprint(ctx, Point(pt.x + dx * p["shift_m"], pt.y + dy * p["shift_m"]), a.location.source_ref)[0]
        label = f"location {p['shift_m']:g} m {name}"
        trials.append(Trial(perturbation=label, verdict=combine(common.exposure(g, hz, p["near_m"]), by_name[label])))
    for name, h in hz_variants.items():
        trials.append(Trial(perturbation=name, verdict=combine(common.exposure(geom, h, p["near_m"]), by_name[name])))
    rob = robustness.summarise(verdict, trials)

    stage = stages.get(a.page)
    phrase = common.hazard_phrase(ctx.hazard)
    when = f", used at the {stage} stage" if stage else ""
    if verdict == "inside hazard":
        what = f"{share:.0%} of its footprint is inside {phrase}"
    elif verdict == "near hazard":
        what = f"it is {dist:,.0f} m from {phrase}"
    elif verdict == "usable":
        what = f"it is outside {phrase} and keeps road access to the shelters"
    else:
        what = base.headline.split(": ", 1)[1]
    headline = f"Staging area {a.subject} (p.{a.page}{when}): {what}"

    measurements = [m("plan stage that activates it (read from the page)", stage or "not stated"),
                    m("footprint source", how), m("share of footprint inside hazard", share * 100, "%"),
                    m("footprint area inside hazard", area, "m²"), m("distance from footprint to hazard edge", dist, "m"),
                    m("road access verdict (C4 method)", base.verdict), *base.measurements]
    return Draft(key=f"{CHECK_ID}:a{a.id}", severity=SEVERITY[verdict], verdict=verdict, headline=headline,
                 sources=base.sources, measurements=measurements,
                 method=c4.network_method(ctx, "Plus C1's footprint test: the staging site's footprint intersected "
                                               "with the hazard."),
                 inputs=base.inputs + ([ctx.dataset("osm_basemap")] if "OSM" in how else []),
                 decisive=base.decisive, robustness=rob, downgrades=base.downgrades,
                 geometry=_merge(ctx, base.geometry, [(hz.geometry, {"role": "hazard"}),
                                                      (geom, {"role": "footprint", "label": a.subject})]),
                 pages=base.pages,
                 limitations=[*base.limitations,
                              "The plan's stages are creek-gauge levels; they are not converted into a hazard "
                              "scenario, so the run's scenario stands in for the stage named."])


def _merge(ctx: Context, fc: dict | None, items) -> dict:
    extra = ctx.geojson(items)
    return {"type": "FeatureCollection", "features": extra["features"] + (fc or {"features": []})["features"]}


def run(ctx: Context) -> list[Draft]:
    staging = ctx.of_kind("staging_area")
    if not staging:
        return []
    if not access.shelter_targets(ctx):
        for a in staging:
            ctx.skip(CHECK_ID, a, "no verified shelter has a location to test access against")
        return []
    stages = c8_closures.page_stages(ctx)
    out = []
    for a in staging:
        if a.location is None:
            ctx.skip(CHECK_ID, a, "verified, but no location has been placed for it")
        else:
            out.append(assess(ctx, a, stages))
    return out
