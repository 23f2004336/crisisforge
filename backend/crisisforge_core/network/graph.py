"""The baseline road graph, built from the pinned OSM drive network in the analysis GeoPackage.

Every edge keeps its OSMnx identity (u, v, key), length (m), free-flow travel time (s), name, road class, bridge flag
and geometry in the metre CRS. Snapping uses only nodes of the largest strongly connected component, so a place is
never attached to a dead-end fragment cut off by the edge of the downloaded area.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import shapely
from shapely.geometry import LineString, Point


def edge_id(u, v, k) -> str:
    return f"{int(u)}-{int(v)}-{int(k)}"


def names_of(value) -> list[str]:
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
    return str(value).lower() not in ("", "none", "nan", "no", "false")


@dataclass(frozen=True)
class Edge:
    id: str
    u: int
    v: int
    key: int
    length: float          # metres
    time: float            # seconds, free flow
    name: str              # "; "-joined OSM names, "" if unnamed
    highway: str
    bridge: bool
    geometry: object       # LineString in the metre CRS


class RoadNetwork:
    def __init__(self, edges: list[Edge], nodes: dict[int, Point], crs: str, sha256: str = ""):
        self.crs = crs
        self.sha256 = sha256
        self.edges = sorted(edges, key=lambda e: e.id)
        self.by_id = {e.id: e for e in self.edges}
        self.nodes = nodes
        g = nx.MultiDiGraph()
        g.add_nodes_from(sorted(nodes))
        for e in self.edges:
            g.add_edge(e.u, e.v, key=e.key, id=e.id, time=e.time, length=e.length)
        self.graph = g

    @classmethod
    def from_gpkg(cls, gpkg: Path, crs: str, sha256: str = "") -> "RoadNetwork":
        e = gpd.read_file(gpkg, layer="roads_edges").to_crs(crs)
        n = gpd.read_file(gpkg, layer="roads_nodes").to_crs(crs)
        edges = [Edge(id=edge_id(r.u, r.v, r.key), u=int(r.u), v=int(r.v), key=int(r.key), length=float(r.length),
                      time=float(r.travel_time), name="; ".join(names_of(r.name)), highway=str(r.highway),
                      bridge=is_bridge(getattr(r, "bridge", None)), geometry=r.geometry)
                 for r in e.itertuples()]
        nodes = {int(r.osmid): r.geometry for r in n.itertuples()}
        return cls(edges, nodes, crs, sha256)

    # ---- snapping ------------------------------------------------------------------------------------------------
    @cached_property
    def main_nodes(self) -> list[int]:
        comp = max(nx.strongly_connected_components(self.graph), key=lambda c: (len(c), min(c)))
        return sorted(comp)

    @cached_property
    def _node_tree(self):
        return shapely.STRtree([self.nodes[n] for n in self.main_nodes])

    def snap(self, pt: Point, allowed: set[int] | None = None) -> tuple[int, float]:
        """(nearest node of the main component, distance in m). `allowed` restricts the choice further."""
        if allowed is None:
            i = int(self._node_tree.nearest(pt))
            node = self.main_nodes[i]
            return node, float(pt.distance(self.nodes[node]))
        cands = [n for n in self.main_nodes if n in allowed]
        if not cands:
            raise ValueError("no node to snap to")
        d = np.array([pt.distance(self.nodes[n]) for n in cands])
        i = int(np.argmin(d))
        return cands[i], float(d[i])

    @cached_property
    def _edge_tree(self):
        return shapely.STRtree([e.geometry for e in self.edges])

    def nearest_edge(self, pt: Point) -> tuple[Edge, float]:
        i = int(self._edge_tree.nearest(pt))
        e = self.edges[i]
        return e, float(pt.distance(e.geometry))

    def line(self, edge_ids) -> LineString | None:
        """One line through the given edges in driving order (each edge's geometry turned to run from u to v)."""
        coords: list = []
        for eid in edge_ids:
            e = self.by_id[eid]
            pts = list(e.geometry.coords)
            if pts and Point(pts[0]).distance(self.nodes[e.u]) > Point(pts[-1]).distance(self.nodes[e.u]):
                pts.reverse()
            coords += pts if not coords else pts[1:]
        return LineString(coords) if len(coords) >= 2 else None

    def edges_near(self, geom) -> list[Edge]:
        return [self.edges[i] for i in sorted(self._edge_tree.query(geom, predicate="intersects").tolist())]
