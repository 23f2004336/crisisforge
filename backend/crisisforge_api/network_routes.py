"""Road network routes: tracing a plan route onto the road graph, and each road's status under a hazard scenario.

    POST   /plans/{plan_id}/assumptions/{assumption_id}/route/match   preview a tracing (stores nothing)
    PUT    /plans/{plan_id}/assumptions/{assumption_id}/route         confirm a tracing (human action, audited)
    GET    /plans/{plan_id}/assumptions/{assumption_id}/route         the confirmed route, or null
    DELETE /plans/{plan_id}/assumptions/{assumption_id}/route         remove it (audited)
    GET    /map/road-status?kind=...&stage_m=...                      flooded roads and hazard bridges

The server recomputes every path from the waypoints; a path sent by a client is never accepted.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import shapely
import yaml
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from pyproj import Transformer
from shapely.geometry import mapping

from crisisforge_core.assumptions import queries
from crisisforge_core.checks.hazard import fema_hazard, synthetic_hazard
from crisisforge_core.config import MANIFEST_PATH, AreaOfInterest
from crisisforge_core.network import match, prune
from crisisforge_core.network.graph import RoadNetwork
from crisisforge_core.scenario import store as scenario_store
from crisisforge_core.scenario.model import ModelPaths

MIN_FLOODED_M = 1.0   # same rule as the checks (engine.DEFAULT_PARAMS["min_flooded_m"])


class MatchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    waypoints: list[tuple[float, float]] = Field(min_length=2, max_length=match.MAX_WAYPOINTS)


class ConfirmBody(MatchBody):
    reviewer: str = Field(min_length=1, max_length=80)
    note: str | None = Field(default=None, max_length=1000)


def build_router(get_conn: Callable, gpkg: Path, aoi: AreaOfInterest, model_dir: Path,
                 manifest_path: Path = MANIFEST_PATH) -> APIRouter:
    router = APIRouter()
    lock = threading.Lock()
    to_measure = Transformer.from_crs("EPSG:4326", aoi.measure_crs, always_xy=True)
    to_wgs84 = Transformer.from_crs(aoi.measure_crs, "EPSG:4326", always_xy=True)

    @lru_cache(maxsize=1)
    def network() -> RoadNetwork:
        if not Path(gpkg).exists():
            raise HTTPException(503, "analysis data not built: run scripts/fetch_data.py")
        manifest = yaml.safe_load(Path(manifest_path).read_text(encoding="utf-8"))
        sha = manifest["datasets"].get("osm_roads_drive", {}).get("sha256", "")
        return RoadNetwork.from_gpkg(Path(gpkg), aoi.measure_crs, sha)

    def lonlat(geom):
        return mapping(shapely.set_precision(shapely.transform(geom, lambda x, y: to_wgs84.transform(x, y),
                                                               interleaved=False), 1e-7))

    def route_kind(conn, plan_id: str, assumption_id: int) -> str:
        a = queries.get_assumption(conn, plan_id, assumption_id)
        if a is None:
            raise HTTPException(404, f"no assumption {assumption_id} in plan {plan_id}")
        if a["effective_kind"] not in match.ROUTE_KINDS:
            raise HTTPException(422, f"a {a['effective_kind']} assumption has no route to trace")
        return a["effective_kind"]

    def do_match(waypoints) -> dict:
        try:
            return match.match(network(), [tuple(w) for w in waypoints], to_measure, to_wgs84)
        except match.MatchError as e:
            raise HTTPException(422, str(e)) from e

    @router.post("/plans/{plan_id}/assumptions/{assumption_id}/route/match")
    def preview(plan_id: str, assumption_id: int, body: MatchBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        route_kind(conn, plan_id, assumption_id)
        return do_match(body.waypoints)

    @router.put("/plans/{plan_id}/assumptions/{assumption_id}/route")
    def confirm(plan_id: str, assumption_id: int, body: ConfirmBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        kind = route_kind(conn, plan_id, assumption_id)
        result = do_match(body.waypoints)
        with lock:
            try:
                match.save(conn, plan_id, assumption_id, kind, body.waypoints, result, body.reviewer, body.note)
            except match.MatchError as e:
                raise HTTPException(422, str(e)) from e
        return get_route(plan_id, assumption_id, conn)

    @router.get("/plans/{plan_id}/assumptions/{assumption_id}/route")
    def get_route(plan_id: str, assumption_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        r = match.get(conn, assumption_id)
        if r is None:
            return {"route": None}
        net = network()
        current = r["network_sha256"] == net.sha256 and all(e in net.by_id for e in r["edges"])
        geometry = lonlat(net.line(r["edges"])) if current else None
        return {"route": {**r, "geometry": geometry, "current_network": current}}

    @router.delete("/plans/{plan_id}/assumptions/{assumption_id}/route")
    def remove(plan_id: str, assumption_id: int, reviewer: str = Query(..., min_length=1),
               conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        route_kind(conn, plan_id, assumption_id)
        try:
            match.remove(conn, plan_id, assumption_id, reviewer)
        except match.MatchError as e:
            raise HTTPException(422, str(e)) from e
        return {"route": None}

    @lru_cache(maxsize=8)
    def road_status(kind: str, stage_m: float | None) -> dict:
        manifest = yaml.safe_load(Path(manifest_path).read_text(encoding="utf-8"))
        paths = ModelPaths.for_area(Path(model_dir), aoi.area_id)
        try:
            scenario_store.build_config(kind, aoi.area_id, stage_m=stage_m,
                                        flood_sha256=manifest["datasets"].get("flood_zones", {}).get("sha256"),
                                        hand_meta=None if not paths.meta.exists() else
                                        json.loads(paths.meta.read_text(encoding="utf-8")))
        except scenario_store.ScenarioError as e:
            raise HTTPException(422, str(e)) from e
        hz = synthetic_hazard(paths.tif, stage_m) if kind == "synthetic_hand" else fema_hazard(gpkg, kind, aoi.measure_crs)
        net = network()
        st, inside = prune.status(net, hz.geometry, MIN_FLOODED_M)
        feats = []
        for e in net.edges:
            if st[e.id] == prune.OPEN:
                continue
            feats.append({"type": "Feature", "geometry": lonlat(e.geometry),
                          "properties": {"id": e.id, "name": e.name, "status": st[e.id],
                                         "inside_m": round(inside.get(e.id, 0.0), 1)}})
        return {"type": "FeatureCollection", "features": feats,
                "crisisforge": {"kind": kind, "stage_m": stage_m, "min_flooded_m": MIN_FLOODED_M,
                                "flooded": sum(1 for s in st.values() if s == prune.FLOODED),
                                "hazard_bridges": sum(1 for s in st.values() if s == prune.BRIDGE),
                                "edges": len(net.edges)}}

    @router.get("/map/road-status")
    def roads(kind: str, stage_m: float | None = None) -> dict:
        with lock:
            return road_status(kind, None if stage_m is None else round(stage_m, 2))

    return router
