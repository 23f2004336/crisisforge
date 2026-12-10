"""Flood status of every edge, and the graph with flooded edges removed.

    open            the edge stays (it does not run through the hazard, or only touches it for < min_flooded_m)
    flooded         a non-bridge edge with >= min_flooded_m inside the hazard: removed
    hazard_bridge   a bridge crossing the hazard: kept when bridges are assumed passable, removed when not;
                    never silently treated either way (results report both)
"""

from __future__ import annotations

from functools import cached_property

import networkx as nx
import shapely

from crisisforge_core.network.graph import RoadNetwork

OPEN, FLOODED, BRIDGE = "open", "flooded", "hazard_bridge"


def chop(geom, max_vertices: int = 256) -> list:
    """Split a large polygon into small pieces (recursive halving by rectangle clipping) so that intersecting many
    short road segments with it stays fast. The pieces cover exactly the same area."""
    if geom.is_empty:
        return []
    if shapely.get_num_coordinates(geom) <= max_vertices:
        return [geom if geom.is_valid else shapely.make_valid(geom)]
    x0, y0, x1, y1 = geom.bounds
    if x1 - x0 >= y1 - y0:
        mid = (x0 + x1) / 2
        boxes = [(x0, y0, mid, y1), (mid, y0, x1, y1)]
    else:
        mid = (y0 + y1) / 2
        boxes = [(x0, y0, x1, mid), (x0, mid, x1, y1)]
    out = []
    for b in boxes:
        out += chop(shapely.clip_by_rect(geom, *b), max_vertices)
    return out


def _line_chunks(geom, n: int = 64) -> list:
    """The hazard outline as short line pieces (at most n vertices each)."""
    out = []
    for part in shapely.get_parts(shapely.line_merge(geom) if geom.geom_type != "LineString" else geom):
        coords = list(part.coords)
        for i in range(0, len(coords) - 1, n - 1):
            seg = coords[i:i + n]
            if len(seg) >= 2:
                out.append(shapely.LineString(seg))
    return out


class EdgeHazard:
    """Where each road edge lies inside the hazard, and how that changes when the hazard edge moves by d metres.

    Moving the edge out by d adds every point within d of the outline (hazard ∪ outline.buffer(d)); moving it in
    removes them (hazard − outline.buffer(d)). Both are exact, and only the outline near each road is buffered, so
    the robustness variants cost a fraction of buffering the whole hazard."""

    def __init__(self, net: RoadNetwork, hazard_geom):
        self.net = net
        self.pieces = [p for p in chop(hazard_geom) if not p.is_empty]
        self.inside: dict[str, object] = {}
        self.hits: dict[str, list[int]] = {}
        if self.pieces:
            tree = shapely.STRtree(self.pieces)
            ei, pi = tree.query([e.geometry for e in net.edges], predicate="intersects")
            for a, b in zip(ei.tolist(), pi.tolist()):
                self.hits.setdefault(net.edges[a].id, []).append(b)
            self.inside = {k: shapely.intersection(net.by_id[k].geometry, shapely.union_all([self.pieces[i] for i in v]))
                           for k, v in self.hits.items()}
        self._geom = hazard_geom

    @cached_property
    def outline(self) -> list:
        return _line_chunks(self._geom.boundary) if not self._geom.is_empty else []

    @cached_property
    def _tree(self):
        return shapely.STRtree(self.outline) if self.outline else None

    def lengths(self, d: float = 0.0) -> dict[str, float]:
        if d == 0 or self._tree is None:
            return {k: g.length for k, g in self.inside.items()}
        near_idx, chunk_idx = self._tree.query([e.geometry for e in self.net.edges], predicate="dwithin", distance=abs(d))
        band: dict[str, list] = {}
        for a, b in zip(near_idx.tolist(), chunk_idx.tolist()):
            band.setdefault(self.net.edges[a].id, []).append(b)
        used = sorted({i for v in band.values() for i in v})
        rings = dict(zip(used, shapely.buffer([self.outline[i] for i in used], abs(d), quad_segs=8)))
        out = {}
        for e in self.net.edges:
            base = self.inside.get(e.id)
            if e.id not in band:
                if base is not None:
                    out[e.id] = base.length
                continue
            ring = shapely.union_all([rings[i] for i in band[e.id]])
            local = shapely.union_all([self.pieces[i] for i in self.hits.get(e.id, [])]) if e.id in self.hits else None
            if d > 0:
                area = ring if local is None else shapely.union(local, ring)
            else:
                area = None if local is None else shapely.difference(local, ring)
            g = None if area is None else shapely.intersection(e.geometry, area)
            if g is not None and not g.is_empty:
                out[e.id] = g.length
        return out


def classify(net: RoadNetwork, inside: dict[str, float], min_flooded_m: float) -> dict[str, str]:
    st = {}
    for e in net.edges:
        L = inside.get(e.id, 0.0)
        if L >= min_flooded_m or (L > 0 and L >= 0.5 * e.length):
            st[e.id] = BRIDGE if e.bridge else FLOODED
        else:
            st[e.id] = OPEN
    return st


def lengths_inside(net: RoadNetwork, hazard_geom) -> dict[str, float]:
    return EdgeHazard(net, hazard_geom).lengths()


def status(net: RoadNetwork, hazard_geom, min_flooded_m: float) -> tuple[dict[str, str], dict[str, float]]:
    inside = lengths_inside(net, hazard_geom)
    return classify(net, inside, min_flooded_m), inside


def pruned(net: RoadNetwork, st: dict[str, str], bridges_open: bool = True) -> nx.MultiDiGraph:
    """A copy of the graph without flooded edges (and without hazard bridges if they are assumed closed)."""
    drop = {FLOODED} if bridges_open else {FLOODED, BRIDGE}
    g = net.graph.copy()
    g.remove_edges_from([(e.u, e.v, e.key) for e in net.edges if st.get(e.id, OPEN) in drop])
    return g
