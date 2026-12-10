"""C8 Closure consistency.

Questions:
  (a) Does the plan close a road that a staging area, shelter or route it uses at the same or a later stage
      depends on?
  (b) Which named roads in the city run through the hazard but appear on none of the plan's closure or warning
      lists?
Method: set logic over verified assumptions and OpenStreetMap road segments.
  * The stage of an assumption is read from its page: the action data sheets begin "<Alert|Minor|Moderate|Major>
    Stage Flood Event"; later pages inherit it until the next sheet or section.
  * Street names are matched by their base name ("Evers Road" -> "evers"), so "EVERS", "Evers Rd" and
    "Evers Road" are the same street. The match is shown in the evidence for a person to confirm.
  * A road "runs through the hazard" if at least `road_min_length_m` of its non-bridge segments inside the city
    lie in the hazard. Roads that touch the hazard only on bridges are listed separately as needing local knowledge.
"""

from __future__ import annotations

import ast
import re

import shapely

from crisisforge_core.checks import common, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Assumption, Context
from crisisforge_core.checks.schema import Method, Severity, Trial

CHECK_ID = "C8"
VERSION = "c8-2"   # c8-2: a two-way road is counted once, not once per direction
TITLE = "Road closures against the plan's own needs and the hazard"
STAGES = ["alert", "minor", "moderate", "major"]
STAGE_HEAD = re.compile(r"^(alert|minor|moderate|major) stage flood event\b", re.I)
END_HEAD = re.compile(r"^(terminate flood event|section \d+)\b", re.I)
CLOSE = re.compile(r"\bclos(e|ed|es|ing|ure|ures)\b", re.I)
SUFFIX = {"road": "road", "rd": "road", "roads": "road", "street": "street", "st": "street", "streets": "street",
          "drive": "drive", "dr": "drive", "lane": "lane", "ln": "lane", "avenue": "avenue", "ave": "avenue",
          "boulevard": "boulevard", "blvd": "boulevard", "parkway": "parkway", "pkwy": "parkway", "way": "way",
          "court": "court", "ct": "court", "circle": "circle", "cir": "circle", "trail": "trail", "trl": "trail",
          "loop": "loop", "place": "place", "pl": "place", "highway": "highway", "hwy": "highway"}
DEPENDENT_KINDS = ("staging_area", "shelter", "evacuation_route")


def page_stages(ctx: Context) -> dict[int, str]:
    out, current = {}, None
    for page in sorted(ctx.pages):
        for line in [ln.strip() for ln in ctx.pages[page].splitlines() if ln.strip()][:6]:
            if STAGE_HEAD.match(line):
                current = STAGE_HEAD.match(line).group(1).lower()
                break
            if END_HEAD.match(line):
                current = None
                break
        if current:
            out[page] = current
    return out


def base_name(name: str) -> str:
    words = common.norm(name).split()
    while words and words[-1] in SUFFIX:
        words = words[:-1]
    return " ".join(words)


def plan_streets(text: str) -> list[str]:
    """Street names in a place string: 'EVERS AND POSS ROADS' -> ['evers', 'poss']."""
    out = []
    for part in re.split(r",|\band\b|&|/", common.norm(text)):
        b = base_name(part)
        if b and b not in common.STOP:
            out.append(b)
    return out


def road_names(value) -> list[str]:
    if value is None or (isinstance(value, float) and value != value):
        return []
    s = str(value)
    if s.startswith("["):
        try:
            return [str(x) for x in ast.literal_eval(s)]
        except (ValueError, SyntaxError):
            pass
    return sorted({x.strip() for x in s.split(";") if x.strip()})


def is_bridge(value) -> bool:
    return str(value).lower() not in ("", "none", "nan", "no")


class Roads:
    """Named road segments inside the city, in metres, with a lookup by base name."""

    def __init__(self, ctx: Context):
        e = ctx.layer("roads_edges")
        e = e[e.intersects(ctx.city)].copy()
        e["geometry"] = shapely.intersection(e.geometry.values, ctx.city)
        e = e[~e.geometry.is_empty].copy()
        # OSM stores a two-way road as one segment per direction: count each stretch of road once
        e["_shape"] = [shapely.normalize(g).wkb for g in e.geometry.values]
        e = e.drop_duplicates("_shape")
        rows = []
        for geom, name, bridge in zip(e.geometry.values, e["name"], e["bridge"] if "bridge" in e else [None] * len(e)):
            for n in road_names(name):
                rows.append((n, base_name(n), geom, is_bridge(bridge)))
        self.rows = sorted(rows, key=lambda r: (r[0], r[2].wkb))
        self.by_base: dict[str, set[str]] = {}
        for n, b, _, _ in self.rows:
            self.by_base.setdefault(b, set()).add(n)

    def lengths_in(self, hazard_geom) -> dict[str, tuple[float, float]]:
        """name -> (non-bridge length in hazard, bridge length in hazard), in metres."""
        geoms = [r[2] for r in self.rows]
        tree = shapely.STRtree(geoms)
        hit = set(tree.query(hazard_geom, predicate="intersects").tolist())
        out: dict[str, list[float]] = {}
        for i in sorted(hit):
            n, _, g, bridge = self.rows[i]
            length = shapely.intersection(g, hazard_geom).length
            acc = out.setdefault(n, [0.0, 0.0])
            acc[1 if bridge else 0] += length
        return {n: (v[0], v[1]) for n, v in out.items()}


def conflicts(ctx: Context, stages: dict[int, str], roads: Roads) -> list[Draft]:
    closures = [a for a in ctx.of_kind("road_closure") if CLOSE.search(a.text) and a.page in stages]
    closed: dict[str, list[Assumption]] = {}
    for a in closures:
        for place in a.places or (a.subject,):
            for street in plan_streets(place):
                if street in roads.by_base:
                    closed.setdefault(street, []).append(a)
    out = []
    for d in ctx.of_kind(*DEPENDENT_KINDS):
        if d.page not in stages:
            continue
        text = " ".join([d.subject, *d.places])
        for street, by in sorted(closed.items()):
            if not common.contains_phrase(text, street):
                continue
            before = [c for c in by if STAGES.index(stages[c.page]) <= STAGES.index(stages[d.page])]
            if not before:
                continue
            first = min(before, key=lambda c: (STAGES.index(stages[c.page]), c.page))
            osm = sorted(roads.by_base[street])
            segs = [r[2] for r in roads.rows if r[1] == street]
            inputs = [ctx.assumptions_input([d, *before]), ctx.plan_input(), ctx.dataset("osm_roads_drive")]
            lengths = roads.lengths_in(ctx.city_hazard.geometry)
            in_hz = sum(lengths.get(n, (0.0, 0.0))[0] for n in osm)
            out.append(Draft(
                key=f"C8:conflict:a{d.id}:{street}", severity=Severity.HIGH, verdict="depends_on_closed_road",
                headline=(f"{d.subject} ({d.kind.replace('_', ' ')}, {stages[d.page].title()} stage, p.{d.page}) is "
                          f"described by '{street.title()}', but the plan closes {', '.join(osm)} from the "
                          f"{stages[first.page].title()} stage (p.{first.page})"),
                sources=[d, *sorted(before, key=lambda c: c.id)],
                measurements=[m("dependent place", d.subject), m("its stage", stages[d.page]),
                              m("closed street (plan text)", street), m("matched OSM road name(s)", "; ".join(osm)),
                              m("first closing stage", stages[first.page]),
                              m("length of that road inside the city", sum(g.length for g in segs), "m"),
                              m("length of that road inside the hazard (non-bridge)", in_hz, "m")],
                method=Method(summary="Stages are read from the action data sheet headings; a closure in force at "
                                      "the same or an earlier stage than a place that is described by the closed "
                                      "street is a conflict.",
                              formula="conflict = base(street) ∈ name(place) and stage(closure) ≤ stage(place)",
                              parameters={"stage_order": STAGES}),
                inputs=inputs, decisive=inputs[:2],
                downgrades=["street names are matched by text and the plan does not say which section of the road "
                            "is closed; a person should confirm the place is reached through the closed section"],
                robustness=robustness.not_applicable("depends_on_closed_road", "set logic over the plan text"),
                pages=sorted({d.page, *(c.page for c in before)}),
                geometry=ctx.geojson([(common.union(segs), {"role": "closed road", "label": "; ".join(osm)})]),
                limitations=["A closure may cover only part of a long road; the plan does not say which part.",
                             "The place may also be reachable from another street."]))
    return out


def missing_from_lists(ctx: Context, roads: Roads) -> list[Draft]:
    listed_by = ctx.of_kind("road_closure")
    if not listed_by:
        return []
    p = ctx.params
    listed: dict[str, list[Assumption]] = {}
    unmatched = set()
    for a in listed_by:
        for place in a.places or (a.subject,):
            for street in plan_streets(place):
                if street in roads.by_base:
                    listed.setdefault(street, []).append(a)
                else:
                    unmatched.add(street)

    def missing(hgeom) -> tuple[list[str], list[str], dict]:
        lengths = roads.lengths_in(hgeom)
        through = sorted(n for n, (road, _) in lengths.items() if road >= p["road_min_length_m"])
        bridges = sorted(n for n, (road, br) in lengths.items() if road < p["road_min_length_m"] and br > 0)
        return [n for n in through if base_name(n) not in listed], through, {"lengths": lengths, "bridges": bridges}

    miss, through, extra = missing(ctx.city_hazard.geometry)
    verdict = "missing: " + (", ".join(miss) if miss else "none")
    trials = [Trial(perturbation=n, verdict="missing: " + (", ".join(missing(h.geometry)[0]) or "none"))
              for n, h in ctx.hazard_variants.items()]
    rob = robustness.summarise(verdict, trials)
    lengths = extra["lengths"]
    listed_names = sorted({n for b in listed for n in roads.by_base[b]})
    dry_listed = [n for n in listed_names if lengths.get(n, (0.0, 0.0))[0] == 0]
    phrase = common.hazard_phrase(ctx.hazard)
    on_lists = [n for n in through if base_name(n) in listed]
    headline = (f"{len(through)} named roads in the city run through {phrase} for at least "
                f"{p['road_min_length_m']:g} m; the plan's closure and warning lists name {len(on_lists)} of them")
    measurements = [m("roads through the hazard", len(through)), m("of those on the plan's lists", len(on_lists)),
                    m("not on any list", "; ".join(miss) or "none")]
    measurements += [m(f"{n}: length in hazard", lengths[n][0], "m") for n in through]
    measurements += [m("roads touching the hazard only on bridges (needs local knowledge)", "; ".join(extra["bridges"]) or "none"),
                     m("listed roads that do not touch this hazard", "; ".join(dry_listed) or "none"),
                     m("listed places that are not roads in OSM", "; ".join(sorted(unmatched)) or "none")]
    feats = []
    for r in roads.rows:
        if r[0] in through or r[0] in extra["bridges"]:
            piece = shapely.intersection(r[2], ctx.city_hazard.geometry)
            role = "bridge" if r[3] else ("listed road" if base_name(r[0]) in listed else "unlisted road")
            feats.append((piece, {"role": role, "label": r[0]}))
    sources = sorted({a.id: a for v in listed.values() for a in v}.values(), key=lambda a: a.id) or listed_by
    inputs = [ctx.assumptions_input(sources), *ctx.hazard_inputs(), ctx.dataset("osm_roads_drive"),
              ctx.dataset("city_boundary")]
    return [Draft(
        key="C8:unlisted", severity=Severity.MEDIUM if miss else Severity.INFO, verdict=verdict, headline=headline,
        sources=sources, measurements=measurements,
        method=Method(summary="OSM road segments inside the city are intersected with the hazard; each road's length "
                              "in the hazard is compared with the streets named on the plan's closure and warning "
                              "lists.",
                      formula=f"through = Σ length(segment ∩ hazard) ≥ {p['road_min_length_m']:g} m (non-bridge); "
                              "missing = through − listed",
                      parameters={k: p[k] for k in ("road_min_length_m", "hazard_buffer_m", "stage_delta_m")}),
        inputs=inputs, decisive=inputs,
        downgrades=["street names are matched by text, not confirmed by a person"],
        robustness=rob, pages=sorted({a.page for a in sources}), geometry=ctx.geojson(feats),
        limitations=[*common.hazard_limitations(ctx.hazard),
                     "Road segments come from OpenStreetMap and are tested where they are drawn, not by road "
                     "elevation; a raised road may stay dry.",
                     "Bridges and culverts are not treated as flooded; they are listed for local knowledge.",
                     "A road on no list may still be closed in practice; the finding is that the plan does not say."])]


def run(ctx: Context) -> list[Draft]:
    roads = Roads(ctx)
    stages = page_stages(ctx)
    return conflicts(ctx, stages, roads) + missing_from_lists(ctx, roads)
