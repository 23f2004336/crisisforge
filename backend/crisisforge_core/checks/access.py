"""Shared network logic for C2, C4, C5 and C7: who can still drive where once flooded roads are removed.

Every result is computed twice, once with the bridges that cross the hazard assumed passable and once with them
assumed closed. When the two differ the finding says so and its confidence drops: bridges are never silently treated
as open or as flooded.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import shapely

from crisisforge_core.checks.common import m
from crisisforge_core.network import route
from crisisforge_core.network.flood import BASELINE

CUT_OFF, DETOUR, REACHABLE = "cut off", "detour", "reachable"


@dataclass(frozen=True)
class Target:
    label: str
    node: int


@dataclass(frozen=True)
class TripResult:
    direction: str          # "to" | "from"
    target: str
    base_s: float | None
    flood_s: float | None


def is_detour(base: float, flood: float, p: dict) -> bool:
    return flood - base >= max(p["detour_min_s"], p["detour_share"] * base)


def node_of(ctx, pt) -> tuple[int, float]:
    return ctx.flood_net.net.snap(pt)


def shelter_targets(ctx, exclude_id: int | None = None) -> list[tuple[object, Target]]:
    out = []
    for a in ctx.of_kind("shelter"):
        if a.location is None or a.id == exclude_id:
            continue
        node, _ = node_of(ctx, ctx.point(a.location.lon, a.location.lat))
        out.append((a, Target(a.subject, node)))
    return out


def trips(ctx, src: int, targets: list[Target], variant: str, bridges_open: bool) -> list[TripResult]:
    fn = ctx.flood_net
    out_0, back_0 = fn.times(src, None), fn.times(src, None, reverse=True)
    out_f, back_f = fn.times(src, variant, bridges_open), fn.times(src, variant, bridges_open, reverse=True)
    rows = []
    for t in targets:
        rows.append(TripResult("to", t.label, out_0.get(t.node), out_f.get(t.node)))
        rows.append(TripResult("from", t.label, back_0.get(t.node), back_f.get(t.node)))
    return rows


def access_verdict(rows: list[TripResult], p: dict) -> str:
    if any(r.flood_s is None for r in rows):
        return CUT_OFF
    if any(r.base_s is not None and is_detour(r.base_s, r.flood_s, p) for r in rows):
        return DETOUR
    return REACHABLE


def describe(rows: list[TripResult]) -> list:
    """One measurement per trip: baseline and flooded travel time in minutes."""
    out = []
    for r in rows:
        name = f"drive {r.direction} {r.target}" if r.direction == "to" else f"drive from {r.target}"
        base = None if r.base_s is None else round(r.base_s / 60, 1)
        flood = "no route" if r.flood_s is None else round(r.flood_s / 60, 1)
        out.append(m(f"{name}: baseline / flooded", f"{base} / {flood}", "min"))
    return out


def variants(ctx) -> list[str]:
    return ctx.flood_net.variant_names


def bridge_note(ctx, verdict_open: str, verdict_closed: str) -> tuple[list, list[str]]:
    """Measurements and downgrades describing how bridges over the hazard affect a verdict."""
    names = ctx.flood_net.hazard_bridges()
    meas = [m("bridges crossing the hazard (kept open in the main result)", "; ".join(names) or "none"),
            m("verdict if those bridges are closed", verdict_closed)]
    down = []
    if verdict_open != verdict_closed:
        down.append("the result depends on whether bridges over the hazard stay passable (needs local knowledge)")
    return meas, down


def route_geometry(ctx, src: int, targets: list[Target], variant: str = BASELINE) -> list[tuple[object, dict]]:
    """Baseline and flooded paths to and from each target, for the evidence map and the animation."""
    fn, net = ctx.flood_net, ctx.flood_net.net
    items = []
    for t in targets:
        for direction, a, b in (("to", src, t.node), ("from", t.node, src)):
            base = route.shortest(fn.graph(None), a, b)
            flood = route.shortest(fn.graph(variant), a, b)
            label = f"{direction} {t.label}"
            if base is not None:
                role = "baseline route"
                items.append((net.line(base.edges), {"role": role, "label": label, "minutes": round(base.time_s / 60, 1)}))
                if flood is None:
                    items.append((net.line(base.edges), {"role": "blocked route", "label": label}))
            if flood is not None and (base is None or flood.edges != base.edges):
                items.append((net.line(flood.edges), {"role": "flood route", "label": label,
                                                      "minutes": round(flood.time_s / 60, 1)}))
    return items


def flooded_edges_on(ctx, edge_ids, variant: str = BASELINE, kinds=("flooded",)) -> list[str]:
    st = ctx.flood_net.status(variant)
    return [e for e in edge_ids if st[e] in kinds]


# ---- residents of the hazard area ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Origin:
    block: str
    people: float           # areal-weighted residents of the block inside the hazard (as in C3)
    point: object           # a point inside the block's part of the city


def at_risk_origins(ctx) -> list[Origin]:
    """2020 Census blocks inside the city with residents in the hazard (areal weighting, as C3)."""
    blocks = ctx.layer("census_blocks_2020")
    geoms = blocks.geometry.values
    pop = blocks["POP100"].astype(float).to_numpy()
    area = shapely.area(geoms)
    in_city = shapely.intersection(geoms, ctx.city)
    in_hz = shapely.intersection(in_city, ctx.city_hazard.geometry)
    w = np.divide(shapely.area(in_hz), area, out=np.zeros_like(area), where=area > 0)
    people = pop * w
    ids = blocks["GEOID"].astype(str).to_numpy() if "GEOID" in blocks else np.array([str(i) for i in range(len(blocks))])
    out = [Origin(ids[i], float(people[i]), shapely.point_on_surface(in_city[i]))
           for i in np.argsort(ids, kind="stable") if people[i] >= 0.5]
    return out
