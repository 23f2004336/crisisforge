"""Workbench routes: human review, location placement, audit history and the map's data layers.

These are human actions. The MCP server has no tool that reaches them; the API listens on 127.0.0.1 only.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import shapely
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from crisisforge_core.assumptions import queries
from crisisforge_core.config import DEFAULT_AOI, MANIFEST_PATH, AreaOfInterest
from crisisforge_core.review import actions, locate
from crisisforge_core.scenario.fema import zone_class  # noqa: F401 - re-exported for older imports

MAP_LAYERS = {
    # name: (gpkg layer, manifest key, columns kept, simplify tolerance in degrees)
    "city_boundary": ("city_boundary", "city_boundary", [], 0.0),
    "analysis_area": ("analysis_area", "analysis_geopackage", [], 0.0),
    "flood_zones": ("flood_zones", "flood_zones", ["FLD_ZONE", "ZONE_SUBTY", "SFHA_TF"], 0.000005),
    "roads": ("roads_edges", "osm_roads_drive", ["name", "highway", "bridge"], 0.00001),
    "waterways": ("waterways", "osm_basemap", ["name", "waterway", "intermittent", "tunnel"], 0.00001),
    "buildings": ("buildings", "osm_basemap", [], 0.000005),
}


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: str
    reviewer: str
    note: str | None = None
    corrected_statement: str | None = None
    corrected_kind: str | None = None


class ReopenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer: str
    note: str | None = None


class PlaceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    method: str
    reviewer: str
    source_ref: str | None = None
    label: str | None = None
    note: str | None = None




def build_router(get_conn: Callable, gpkg: Path, aoi: AreaOfInterest = DEFAULT_AOI,
                 geocoder_factory: Callable | None = None) -> APIRouter:
    router = APIRouter()

    @lru_cache(maxsize=1)
    def geoms():
        if not gpkg.exists():
            raise HTTPException(503, "analysis data not built: run scripts/fetch_data.py")
        area = gpd.read_file(gpkg, layer="analysis_area").to_crs("EPSG:4326")
        city = gpd.read_file(gpkg, layer="city_boundary").to_crs("EPSG:4326")
        return area.geometry.union_all(), city.geometry.union_all(), tuple(area.total_bounds)

    @lru_cache(maxsize=8)
    def layer_geojson(name: str) -> dict:
        import json

        import pyogrio

        layer, key, cols, tol = MAP_LAYERS[name]
        if not gpkg.exists():
            raise HTTPException(503, "analysis data not built: run scripts/fetch_data.py")
        if layer not in {n for n, _ in pyogrio.list_layers(gpkg)}:
            raise HTTPException(404, f"layer {name} is not in the analysis data; re-run scripts/fetch_data.py")
        gdf = gpd.read_file(gpkg, layer=layer).to_crs("EPSG:4326")
        if name == "flood_zones":
            gdf["zone_class"] = gdf.apply(zone_class, axis=1)
            cols = cols + ["zone_class"]
        gdf = gdf[[c for c in cols if c in gdf.columns] + ["geometry"]]
        if tol:
            gdf["geometry"] = gdf.geometry.simplify(tol, preserve_topology=True)
        gdf["geometry"] = shapely.set_precision(gdf.geometry.values, 1e-6)
        out = json.loads(gdf.to_json(drop_id=True))
        meta = {"layer": name}
        try:
            from crisisforge_core.data.manifest import Manifest

            rec = Manifest.load(MANIFEST_PATH, aoi.area_id).records.get(key)
            if rec:
                meta.update(provenance=rec.provenance, publisher=rec.publisher, licence=rec.licence,
                            source_url=rec.source_url, retrieved_at=rec.retrieved_at, sha256=rec.sha256)
        except FileNotFoundError:
            pass
        out["crisisforge"] = meta
        return out

    def one(conn, plan_id: str, assumption_id: int) -> dict:
        found = queries.get_assumption(conn, plan_id, assumption_id)
        if found is None:
            raise HTTPException(404, f"no assumption {assumption_id} in plan {plan_id}")
        return found

    def run(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except actions.NotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except actions.ReviewError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/plans/{plan_id}/review/summary")
    def review_summary(plan_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        return actions.summary(conn, plan_id)

    @router.post("/plans/{plan_id}/assumptions/{assumption_id}/review")
    def review(plan_id: str, assumption_id: int, body: ReviewBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        run(actions.review, conn, plan_id, assumption_id, **body.model_dump())
        return one(conn, plan_id, assumption_id)

    @router.post("/plans/{plan_id}/assumptions/{assumption_id}/reopen")
    def reopen(plan_id: str, assumption_id: int, body: ReopenBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        run(actions.reopen, conn, plan_id, assumption_id, **body.model_dump())
        return one(conn, plan_id, assumption_id)

    @router.get("/plans/{plan_id}/assumptions/{assumption_id}/location-candidates")
    def location_candidates(plan_id: str, assumption_id: int, geocoder: bool = False,
                            conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        a = one(conn, plan_id, assumption_id)
        area, city, bounds = geoms()
        geo = geocoder_factory(bounds) if (geocoder and geocoder_factory) else None
        try:
            found = locate.candidates(a, gpkg, area, city, geocoder=geo)
        except Exception as exc:  # the geocoder is a remote service; never let it break the workbench
            if geo is None:
                raise
            found = locate.candidates(a, gpkg, area, city)
            return {"candidates": found, "geocoder_error": f"{type(exc).__name__}: {exc}"[:200]}
        return {"candidates": found, "geocoder_used": geo is not None}

    @router.put("/plans/{plan_id}/assumptions/{assumption_id}/location")
    def place(plan_id: str, assumption_id: int, body: PlaceBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        area, city, _ = geoms()
        run(actions.place, conn, plan_id, assumption_id, area_geom=area, city_geom=city, **body.model_dump())
        return one(conn, plan_id, assumption_id)

    @router.delete("/plans/{plan_id}/assumptions/{assumption_id}/location")
    def unplace(plan_id: str, assumption_id: int, reviewer: str = Query(..., min_length=1),
                conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        run(actions.unplace, conn, plan_id, assumption_id, reviewer=reviewer)
        return one(conn, plan_id, assumption_id)

    @router.get("/plans/{plan_id}/locations")
    def locations(plan_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        feats = []
        for a in queries.list_assumptions(conn, plan_id):
            loc = a.get("location")
            if loc:
                feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [loc["lon"], loc["lat"]]},
                              "properties": {"assumption_id": a["assumption_id"], "subject": a["subject"],
                                             "kind": a["effective_kind"], "status": a["status"], "method": loc["method"],
                                             "inside_city": loc["inside_city"]}})
        return {"type": "FeatureCollection", "features": feats}

    @router.get("/plans/{plan_id}/audit")
    def audit(plan_id: str, assumption_id: int | None = None, limit: int = Query(200, ge=1, le=1000),
              conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        return {"events": actions.history(conn, plan_id, assumption_id, limit)}

    @lru_cache(maxsize=8)
    def layer_bytes(name: str) -> bytes:
        import json

        return json.dumps(layer_geojson(name), separators=(",", ":")).encode()

    @router.get("/map/layers/{name}")
    def map_layer(name: str) -> Response:
        if name not in MAP_LAYERS:
            raise HTTPException(404, f"unknown layer {name!r}; available: {sorted(MAP_LAYERS)}")
        geoms()  # 503 if the data is missing
        return Response(layer_bytes(name), media_type="application/json")

    @router.get("/map/features")
    def search_features(q: str = Query(min_length=2, max_length=100), limit: int = Query(15, ge=1, le=50)) -> dict:
        """Find named OpenStreetMap features in the analysis area, for manual placement."""
        area, city, _ = geoms()
        wanted = [w for w in locate.words(q) if w]
        if not wanted:
            return {"features": []}
        feats = locate.features(gpkg)
        hits = []
        for _, row in feats.iterrows():
            have = set(locate.words(row["name"]))
            share = sum(w in have for w in wanted) / len(wanted)
            if share > 0 and area.contains(row.geometry):
                hits.append({"label": row["name"], "lon": round(row.geometry.x, 7), "lat": round(row.geometry.y, 7),
                             "source_ref": row.get("osm_ref"), "score": round(share, 2),
                             "detail": f"amenity={row.get('amenity')}", "inside_city": bool(city.contains(row.geometry))})
        hits.sort(key=lambda h: (-h["score"], h["label"]))
        return {"features": hits[:limit]}

    return router
