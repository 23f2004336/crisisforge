"""Shortest paths by free-flow travel time, with the exact edges used, deterministically.

Ties between equal-cost paths are broken the same way every run: NetworkX explores nodes in insertion order, and the
graph is built in sorted order; between parallel edges the one with the smallest (time, id) is used.
"""

from __future__ import annotations

from dataclasses import dataclass

import networkx as nx


@dataclass(frozen=True)
class Path:
    nodes: tuple[int, ...]
    edges: tuple[str, ...]
    time_s: float
    length_m: float


def _best_edge(g: nx.MultiDiGraph, u: int, v: int) -> dict:
    return min(g[u][v].values(), key=lambda d: (d["time"], d["id"]))


def _weight(u, v, data) -> float:
    return min(d["time"] for d in data.values())


def path_of(g: nx.MultiDiGraph, nodes: list[int]) -> Path:
    edges = [_best_edge(g, a, b) for a, b in zip(nodes, nodes[1:])]
    return Path(tuple(nodes), tuple(e["id"] for e in edges), sum(e["time"] for e in edges),
                sum(e["length"] for e in edges))


def shortest(g: nx.MultiDiGraph, src: int, dst: int) -> Path | None:
    try:
        nodes = nx.dijkstra_path(g, src, dst, weight=_weight)
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None
    return path_of(g, nodes)


def nearest_target(g: nx.MultiDiGraph, src: int, targets: list[int]) -> tuple[int, Path] | None:
    """The target reached soonest from `src` (ties: smallest node id)."""
    if src not in g:
        return None
    dist, paths = nx.single_source_dijkstra(g, src, weight=_weight)
    reached = [(dist[t], t) for t in sorted(set(targets)) if t in dist]
    if not reached:
        return None
    _, t = min(reached)
    return t, path_of(g, paths[t])


def times_to_nearest(g: nx.MultiDiGraph, targets: list[int]) -> dict[int, float]:
    """Every node's travel time to its nearest target (one multi-source search on the reversed graph)."""
    present = sorted({t for t in targets if t in g})
    if not present:
        return {}
    return nx.multi_source_dijkstra_path_length(g.reverse(copy=False), present, weight=_weight)


def path_to_nearest(g: nx.MultiDiGraph, src: int, targets: list[int]) -> Path | None:
    hit = nearest_target(g, src, targets)
    return None if hit is None else hit[1]
