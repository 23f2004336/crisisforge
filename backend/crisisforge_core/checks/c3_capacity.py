"""C3 Shelter capacity against the population in the hazard area.

Question: can the plan's shelters hold the people expected to need them?
Method: residents in the hazard area inside the city are estimated from 2020 Census blocks by areal weighting
(each block's population times the share of its area in the hazard). That figure times a USER-ASSUMED share of
residents who seek public shelter is compared with the total capacity the plan states. If no verified assumption
states a shelter capacity, that absence is the finding.
"""

from __future__ import annotations

import re

import numpy as np
import shapely

from crisisforge_core.checks import common, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity, Trial

CHECK_ID = "C3"
VERSION = "c3-1"
TITLE = "Shelter capacity against population at risk"
PEOPLE = re.compile(r"\b(people|persons?|residents?|occupants?|evacuees?|beds?|cots?|capacity|spaces?)\b", re.I)
CAPACITY_WORDS = re.compile(r"\b(capacity|capacities|occupancy|occupants|cots|beds)\b", re.I)


def population_in(ctx: Context, hazard_geom) -> tuple[float, float]:
    """(people in hazard ∩ city, people in city), by areal weighting of 2020 Census blocks."""
    blocks = ctx.layer("census_blocks_2020")
    geoms = blocks.geometry.values
    pop = blocks["POP100"].astype(float).to_numpy()
    area = shapely.area(geoms)
    in_city = shapely.intersection(geoms, ctx.city)
    w_city = np.divide(shapely.area(in_city), area, out=np.zeros_like(area), where=area > 0)
    in_hz = shapely.intersection(in_city, hazard_geom)
    w_hz = np.divide(shapely.area(in_hz), area, out=np.zeros_like(area), where=area > 0)
    return float((pop * w_hz).sum()), float((pop * w_city).sum())


def stated_capacity(ctx: Context) -> tuple[float, list]:
    total, used = 0.0, []
    for a in ctx.of_kind("capacity", "shelter"):
        for value, unit in a.numbers:
            if PEOPLE.search(unit) and re.fullmatch(r"\d[\d,]*", value.strip()):
                total += float(value.replace(",", ""))
                used.append(a)
    return total, used


def run(ctx: Context) -> list[Draft]:
    shelters = ctx.of_kind("shelter")
    if not shelters:
        return []
    p = ctx.params
    rates = list(p["shelter_seeking_rates"])
    at_risk, city_pop = population_in(ctx, ctx.city_hazard.geometry)
    capacity, cap_sources = stated_capacity(ctx)
    phrase = common.hazard_phrase(ctx.hazard)
    mention_pages = sorted({pg for pg, _, line in common.page_lines(ctx) if CAPACITY_WORDS.search(line)})

    measurements = [m("residents in the hazard area inside the city (areal-weighted 2020 Census)", round(at_risk), "people"),
                    m("residents of the city (same method, for scale)", round(city_pop), "people"),
                    m("shelter assumptions verified", len(shelters)),
                    m("stated shelter capacity (sum of verified figures)", capacity if cap_sources else None, "people"),
                    m("plan pages using a capacity/occupancy word", ", ".join(map(str, mention_pages)) or "none")]
    for r in rates:
        measurements.append(m(f"people seeking public shelter if {r:.0%} do (USER-ASSUMED rate)", round(at_risk * r), "people"))

    inputs = [ctx.assumptions_input(shelters + cap_sources), ctx.plan_input(), *ctx.hazard_inputs(),
              ctx.dataset("census_blocks_2020"), ctx.dataset("city_boundary"), ctx.params_input(["shelter_seeking_rates"])]
    limitations = [*common.hazard_limitations(ctx.hazard),
                   "Areal weighting assumes people are spread evenly inside each Census block.",
                   "The shelter-seeking rates are USER-ASSUMED illustrations, not values from a study; change them "
                   "to match local experience.",
                   "Census 2020 counts residents at home, not daytime population or visitors."]
    method = Method(summary="Population at risk by areal weighting of 2020 Census blocks, times a user-assumed "
                            "shelter-seeking rate, compared with the capacity the plan states.",
                    formula="at_risk = Σ POP100_b × area(b ∩ city ∩ hazard) / area(b); demand = at_risk × rate; "
                            "verdict compares demand at the highest rate with the stated capacity",
                    parameters={"shelter_seeking_rates": rates})

    if not cap_sources:
        return [Draft(
            key="C3:capacity", severity=Severity.HIGH, verdict="no_capacity_stated",
            headline=(f"None of the plan's {len(shelters)} verified shelter statement{'s' if len(shelters) != 1 else ''} "
                      f"(p.{', '.join(map(str, sorted({a.page for a in shelters})))}) gives a capacity; about {round(at_risk):,} residents live in {phrase} inside the city"),
            sources=shelters, measurements=measurements, method=method, inputs=inputs,
            decisive=[inputs[0], inputs[1]],
            downgrades=["an absence: it relies on extraction and review having captured every capacity statement"],
            robustness=robustness.not_applicable("no_capacity_stated", "the verdict depends on the plan text only"),
            pages=sorted({a.page for a in shelters}) + [pg for pg in mention_pages if pg not in {a.page for a in shelters}],
            limitations=limitations + ["Capacity may be set out in a document outside this plan (for example the "
                                       "Red Cross shelter agreement); the finding is about this plan."])]

    top = max(rates)

    def verdict_for(hgeom) -> str:
        demand = population_in(ctx, hgeom)[0] * top
        return "sufficient" if capacity >= demand else "insufficient"

    baseline = verdict_for(ctx.city_hazard.geometry)
    rob = robustness.summarise(baseline, [Trial(perturbation=n, verdict=verdict_for(h.geometry))
                                          for n, h in ctx.hazard_variants.items()])
    demand = at_risk * top
    sev = Severity.INFO if baseline == "sufficient" else Severity.HIGH
    head = (f"Stated shelter capacity {capacity:,.0f} {'covers' if baseline == 'sufficient' else 'falls short of'} "
            f"{round(demand):,} people (USER-ASSUMED {top:.0%} of {round(at_risk):,} residents in {phrase})")
    return [Draft(key="C3:capacity", severity=sev, verdict=baseline, headline=head, sources=shelters + cap_sources,
                  measurements=measurements, method=method, inputs=inputs, decisive=inputs, robustness=rob,
                  pages=sorted({a.page for a in shelters + cap_sources}), limitations=limitations)]
