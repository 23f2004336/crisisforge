"""C10 Command co-location.

Question: are several command or coordination facilities exposed to the same hazard, or so close together that one
flood could take them out at once?
Method: verified facilities whose name or statement names a command role (city hall, police, fire, command centre,
emergency operations, dispatch, sheriff) are tested exactly as in C1. Facilities within `co_location_m` of each
other are grouped. Command places the plan names but that have no verified location are listed, not guessed.
"""

from __future__ import annotations

import itertools
import re

from shapely.geometry import Point

from crisisforge_core.checks import common, confidence, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity, Trial

CHECK_ID = "C10"
VERSION = "c10-1"
TITLE = "Command facilities exposed together"
COMMAND = re.compile(r"\b(city hall|police|fire station|fire department|command cent(?:er|re)|"
                     r"emergency operations|\beoc\b|dispatch|sheriff)", re.I)


def run(ctx: Context) -> list[Draft]:
    p = ctx.params
    command = [a for a in ctx.assumptions if COMMAND.search(f"{a.subject} {a.statement}")]
    located = [a for a in command if a.location is not None and a.kind in ("critical_facility", "shelter", "staging_area")]
    located_names = {common.norm(a.subject) for a in located}
    unlocated = sorted({pl for a in command if a.location is None for pl in a.places
                        if COMMAND.search(pl) and common.norm(pl) not in located_names})
    if not located:
        if command:
            ctx.skip(CHECK_ID, None, "no command facility has a verified location")
        return []

    pts = {a.id: ctx.point(a.location.lon, a.location.lat) for a in located}
    prints = {a.id: common.footprint(ctx, pts[a.id], a.location.source_ref)[0] for a in located}
    area = common.union(prints.values())
    hz, variants = common.local_variants(ctx, area.buffer(p["shift_m"]))

    def exposed(geoms: dict, h) -> str:
        names = [a.subject for a in located if common.exposure(geoms[a.id], h, 0.0) == "inside"]
        return "exposed: " + (", ".join(sorted(names)) if names else "none")

    baseline = exposed(prints, hz)
    trials = []
    for name, dx, dy in robustness.SHIFTS:
        moved = {a.id: common.footprint(ctx, Point(pts[a.id].x + dx * p["shift_m"], pts[a.id].y + dy * p["shift_m"]),
                                        a.location.source_ref)[0] for a in located}
        trials.append(Trial(perturbation=f"all locations {p['shift_m']:g} m {name}", verdict=exposed(moved, hz)))
    for name, h in variants.items():
        trials.append(Trial(perturbation=name, verdict=exposed(prints, h)))
    rob = robustness.summarise(baseline, trials)

    n_in = sum(common.exposure(prints[a.id], hz, 0.0) == "inside" for a in located)
    pairs = []
    for a, b in itertools.combinations(located, 2):
        d = prints[a.id].distance(prints[b.id])
        if d <= p["co_location_m"]:
            pairs.append((a, b, d))
    phrase = common.hazard_phrase(ctx.hazard)
    if n_in >= 2:
        severity, lead = Severity.CRITICAL, f"{n_in} of {len(located)} located command facilities are inside {phrase}"
    elif n_in == 1:
        severity, lead = Severity.HIGH, f"1 of {len(located)} located command facilities is inside {phrase}"
    else:
        severity, lead = Severity.INFO, f"None of the {len(located)} located command facilities is inside {phrase}"
    if pairs:
        a, b, d = min(pairs, key=lambda t: t[2])
        lead += f"; {a.subject} and {b.subject} are {d:,.0f} m apart"
        if n_in == 0 and severity == Severity.INFO:
            severity = Severity.MEDIUM

    measurements = [m("command facilities located", len(located)), m("command facilities inside the hazard", n_in)]
    for a in located:
        measurements.append(m(f"{a.subject}: distance to hazard edge", ctx.hazard.distance(prints[a.id]), "m"))
    for a, b, d in pairs:
        measurements.append(m(f"distance {a.subject} to {b.subject}", d, "m"))
    measurements.append(m("command places named in the plan without a verified location",
                          "; ".join(unlocated) if unlocated else "none"))

    inputs = [ctx.assumptions_input(located), *ctx.hazard_inputs(), ctx.dataset("osm_basemap")]
    downgrades = sorted({d for a in located for d in confidence.location_downgrades(a.location.method)})
    if unlocated:
        downgrades.append("some command places named in the plan have no verified location, so the picture is partial")
    feats = [(hz.geometry, {"role": "hazard"})]
    feats += [(prints[a.id], {"role": "footprint", "label": a.subject}) for a in located]
    return [Draft(
        key="C10:command", severity=severity, verdict=baseline, headline=lead, sources=located,
        measurements=measurements,
        method=Method(summary="Each verified command facility is tested as in C1; facilities closer than "
                              f"{p['co_location_m']:g} m are reported as co-located.",
                      formula="exposed = footprint ∩ hazard ≠ ∅; co-located if distance(footprint_i, footprint_j) ≤ "
                              f"{p['co_location_m']:g} m",
                      parameters={k: p[k] for k in ("co_location_m", "shift_m", "hazard_buffer_m", "stage_delta_m")}),
        inputs=inputs, decisive=inputs[:-1], robustness=rob, downgrades=downgrades, pages=sorted({a.page for a in located}),
        geometry=ctx.geojson(feats),
        limitations=[*common.hazard_limitations(ctx.hazard),
                     "Which facilities have a command role is decided by their names (a fixed word list), not by the "
                     "plan's organisation chart.",
                     "Road access to the facilities is not tested until the network engine (C4)."])]
