"""Route matching: a person traces a route the plan shows only as a picture.

The reviewer clicks waypoints in order along the route as drawn in the plan; each is snapped to the nearest road
intersection and consecutive waypoints are joined by the quickest path on the baseline (unflooded) network. The street
sequence comes back for the reviewer to compare with the plan's map, and only a route the reviewer confirms is stored
and checked (C2). The server always recomputes the path from the waypoints; it never accepts a path from the client.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import shapely
from shapely.geometry import mapping

from crisisforge_core.network import route
from crisisforge_core.network.graph import RoadNetwork

ROUTE_KINDS = {"evacuation_route"}
MAX_WAYPOINTS = 40
MAX_SNAP_M = 150.0

SQL = """
CREATE TABLE IF NOT EXISTS routes (
    assumption_id   INTEGER PRIMARY KEY REFERENCES assumptions(assumption_id) ON DELETE CASCADE,
    waypoints_json  TEXT NOT NULL,
    edges_json      TEXT NOT NULL,
    streets_json    TEXT NOT NULL,
    length_m        REAL NOT NULL,
    time_s          REAL NOT NULL,
    network_sha256  TEXT NOT NULL,
    note            TEXT,
    reviewer        TEXT NOT NULL,
    confirmed_at    TEXT NOT NULL
);
"""


class MatchError(ValueError):
    pass


def streets(net: RoadNetwork, edge_ids: list[str]) -> list[str]:
    """Street names in driving order, consecutive repeats collapsed; unnamed stretches shown as '(unnamed)'."""
    out: list[str] = []
    for eid in edge_ids:
        n = net.by_id[eid].name or "(unnamed)"
        if not out or out[-1] != n:
            out.append(n)
    return out


def match(net: RoadNetwork, waypoints_lonlat: list[tuple[float, float]], to_measure, to_wgs84) -> dict:
    if not 2 <= len(waypoints_lonlat) <= MAX_WAYPOINTS:
        raise MatchError(f"give between 2 and {MAX_WAYPOINTS} waypoints in driving order")
    snapped = []
    for lon, lat in waypoints_lonlat:
        node, d = net.snap(shapely.Point(*to_measure.transform(lon, lat)))
        if d > MAX_SNAP_M:
            raise MatchError(f"waypoint ({lon:.5f}, {lat:.5f}) is {d:.0f} m from the nearest road: click on a road")
        snapped.append((node, d))
    nodes = [n for n, _ in snapped]
    legs = []
    for a, b in zip(nodes, nodes[1:]):
        if a == b:
            continue
        p = route.shortest(net.graph, a, b)
        if p is None:
            raise MatchError("two consecutive waypoints are not connected in the driving direction")
        legs.append(p)
    edge_ids = [e for p in legs for e in p.edges]
    if not edge_ids:
        raise MatchError("the waypoints snap to a single intersection")
    line = shapely.transform(net.line(edge_ids), lambda x, y: to_wgs84.transform(x, y), interleaved=False)
    return {"edges": edge_ids, "streets": streets(net, edge_ids), "length_m": round(sum(p.length_m for p in legs), 1),
            "time_s": round(sum(p.time_s for p in legs), 1), "snap_m": [round(d, 1) for _, d in snapped],
            "network_sha256": net.sha256,
            "geometry": mapping(shapely.set_precision(line, 1e-7))}


def save(conn: sqlite3.Connection, plan_id: str, assumption_id: int, kind: str, waypoints, result: dict,
         reviewer: str, note: str | None = None) -> None:
    from crisisforge_core.review.actions import _audit  # the shared append-only audit log

    if kind not in ROUTE_KINDS:
        raise MatchError(f"a {kind} assumption has no route to trace")
    reviewer = (reviewer or "").strip()[:80]
    if not reviewer:
        raise MatchError("reviewer is required")
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with conn:
        conn.execute("INSERT OR REPLACE INTO routes VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (assumption_id, json.dumps([[round(a, 7), round(b, 7)] for a, b in waypoints]),
                      json.dumps(result["edges"]), json.dumps(result["streets"]), result["length_m"], result["time_s"],
                      result["network_sha256"], (note or "").strip()[:1000] or None, reviewer, now))
        _audit(conn, plan_id, assumption_id, "route.confirm", reviewer,
               {"waypoints": len(waypoints), "streets": result["streets"], "length_m": result["length_m"]})


def remove(conn: sqlite3.Connection, plan_id: str, assumption_id: int, reviewer: str) -> None:
    from crisisforge_core.review.actions import _audit

    reviewer = (reviewer or "").strip()[:80]
    if not reviewer:
        raise MatchError("reviewer is required")
    with conn:
        if conn.execute("DELETE FROM routes WHERE assumption_id = ?", (assumption_id,)).rowcount == 0:
            raise MatchError("no route to remove")
        _audit(conn, plan_id, assumption_id, "route.remove", reviewer, {})


def get(conn: sqlite3.Connection, assumption_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM routes WHERE assumption_id = ?", (assumption_id,)).fetchone()
    if r is None:
        return None
    d = dict(r)
    for k in ("waypoints", "edges", "streets"):
        d[k] = json.loads(d.pop(f"{k}_json"))
    return d
