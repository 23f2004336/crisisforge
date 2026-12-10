"""The road network under one run's hazard, and under each robustness variant of it, computed once per run."""

from __future__ import annotations

from functools import cached_property

import networkx as nx
import shapely

from crisisforge_core.network import prune, route
from crisisforge_core.network.graph import RoadNetwork

BASELINE = "baseline"


class FloodNetwork:
    def __init__(self, ctx):
        self.ctx = ctx

    @cached_property
    def net(self) -> RoadNetwork:
        sha = self.ctx.datasets.get("osm_roads_drive", {}).get("sha256", "")
        return RoadNetwork.from_gpkg(self.ctx.gpkg, self.ctx.crs, sha)

    @cached_property
    def _edges(self) -> prune.EdgeHazard:
        return prune.EdgeHazard(self.net, self.ctx.hazard.geometry)

    @cached_property
    def variant_names(self) -> list[str]:
        p, h = self.ctx.params, self.ctx.hazard
        names = [f"hazard edge {d:+g} m" for d in (p["hazard_buffer_m"], -p["hazard_buffer_m"])]
        if h.kind == "synthetic_hand":
            names += [f"stage {h.stage_m + d:.2f} m ({d:+.2f})" for d in (p["stage_delta_m"], -p["stage_delta_m"])]
        return names

    @cached_property
    def _lengths(self) -> dict[str, dict[str, float]]:
        p, h = self.ctx.params, self.ctx.hazard
        out = {BASELINE: self._edges.lengths(0.0)}
        for d in (p["hazard_buffer_m"], -p["hazard_buffer_m"]):
            out[f"hazard edge {d:+g} m"] = self._edges.lengths(d)
        if h.kind == "synthetic_hand":
            for d in (p["stage_delta_m"], -p["stage_delta_m"]):
                out[f"stage {h.stage_m + d:.2f} m ({d:+.2f})"] = prune.lengths_inside(self.net, h.at_stage(h.stage_m + d).geometry)
        return out

    def lengths(self, variant: str = BASELINE) -> dict[str, float]:
        return self._lengths[variant]

    def status(self, variant: str = BASELINE) -> dict[str, str]:
        key = ("status", variant)
        if key not in self.__dict__.setdefault("_cache", {}):
            self._cache[key] = prune.classify(self.net, self.lengths(variant), self.ctx.params["min_flooded_m"])
        return self._cache[key]

    def graph(self, variant: str | None = BASELINE, bridges_open: bool = True) -> nx.MultiDiGraph:
        """variant=None gives the baseline network with nothing removed."""
        if variant is None:
            return self.net.graph
        key = ("graph", variant, bridges_open)
        cache = self.__dict__.setdefault("_cache", {})
        if key not in cache:
            cache[key] = prune.pruned(self.net, self.status(variant), bridges_open)
        return cache[key]

    def dry_nodes(self, variant: str = BASELINE, bridges_open: bool = True) -> list[int]:
        """Intersections of the main network none of whose roads is cut: where people can still start a drive."""
        key = ("dry", variant, bridges_open)
        cache = self.__dict__.setdefault("_cache", {})
        if key not in cache:
            st = self.status(variant)
            cut = {prune.FLOODED} if bridges_open else {prune.FLOODED, prune.BRIDGE}
            wet = {n for e in self.net.edges if st[e.id] in cut for n in (e.u, e.v)}
            cache[key] = [n for n in self.net.main_nodes if n not in wet]
        return cache[key]

    def nearest_dry(self, pt, variant: str = BASELINE, bridges_open: bool = True) -> tuple[int, float] | None:
        key = ("drytree", variant, bridges_open)
        cache = self.__dict__.setdefault("_cache", {})
        if key not in cache:
            nodes = self.dry_nodes(variant, bridges_open)
            cache[key] = (nodes, shapely.STRtree([self.net.nodes[n] for n in nodes]) if nodes else None)
        nodes, tree = cache[key]
        if tree is None:
            return None
        n = nodes[int(tree.nearest(pt))]
        return n, float(pt.distance(self.net.nodes[n]))

    def times(self, node: int, variant: str | None = BASELINE, bridges_open: bool = True,
              reverse: bool = False) -> dict[int, float]:
        """Travel time (s) from `node` to every node it can reach (reverse=True: to `node` from every node)."""
        key = ("times", node, variant, bridges_open, reverse)
        cache = self.__dict__.setdefault("_cache", {})
        if key not in cache:
            g = self.graph(variant, bridges_open)
            if node not in g:
                cache[key] = {}
            else:
                cache[key] = nx.single_source_dijkstra_path_length(g.reverse(copy=False) if reverse else g, node,
                                                                   weight=route._weight)
        return cache[key]

    def hazard_bridges(self, variant: str = BASELINE) -> list[str]:
        st = self.status(variant)
        return sorted({self.net.by_id[i].name or "(unnamed)" for i, s in st.items() if s == prune.BRIDGE})
