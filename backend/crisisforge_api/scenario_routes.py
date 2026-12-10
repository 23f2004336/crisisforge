"""Hazard scenario routes.

    GET  /scenarios/hand               the SYNTHETIC HAND model: label, parameters, hashes, area curve, fit to FEMA 1%
    GET  /scenarios/hand/display.png   one byte per pixel, Web Mercator; decoding rules in the JSON above
    GET  /scenarios/hand/at?lon&lat    HAND (metres) at a point: the lowest synthetic stage that floods it
    GET  /scenarios/fema/summary       acres of each FEMA scenario inside the city and the analysis area
    GET  /scenarios                    saved scenario configurations
    POST /scenarios                    save one (content-addressed; same configuration -> same id)
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from crisisforge_core.config import MANIFEST_PATH, AreaOfInterest
from crisisforge_core.scenario import fema, model
from crisisforge_core.scenario import store as scenarios

SQM_PER_ACRE = 4046.8564224


class ScenarioBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    created_by: str
    stage_m: float | None = None


def build_router(get_conn: Callable, gpkg: Path, aoi: AreaOfInterest, model_dir: Path,
                 manifest_path: Path = MANIFEST_PATH) -> APIRouter:
    router = APIRouter()
    paths = model.ModelPaths.for_area(model_dir, aoi.area_id)

    def loaded() -> model.LoadedModel | None:
        # reload when the model files change on disk (rebuilt by scripts/build_hand.py)
        stamp = tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in (paths.meta, paths.tif, paths.png))
        return _load(stamp)

    @lru_cache(maxsize=1)
    def _load(_stamp):
        return model.load(paths)

    def require_model() -> model.LoadedModel:
        m = loaded()
        if m is None:
            raise HTTPException(503, "HAND model not built: run scripts/build_hand.py")
        return m

    def flood_sha() -> str | None:
        try:
            from crisisforge_core.data.manifest import Manifest

            rec = Manifest.load(manifest_path, aoi.area_id).records.get("flood_zones")
            return rec.sha256 if rec else None
        except FileNotFoundError:
            return None

    @lru_cache(maxsize=1)
    def fema_summary() -> dict:
        if not gpkg.exists():
            raise HTTPException(503, "analysis data not built: run scripts/fetch_data.py")
        crs = aoi.measure_crs
        flood = gpd.read_file(gpkg, layer="flood_zones").to_crs(crs)
        city = gpd.read_file(gpkg, layer="city_boundary").to_crs(crs).geometry.union_all()
        area = gpd.read_file(gpkg, layer="analysis_area").to_crs(crs).geometry.union_all()
        out = {}
        for kind in fema.SCENARIO_ZONES:
            zones = fema.scenario_zones(flood, kind).geometry.union_all()
            out[kind] = {"city_acres": round(zones.intersection(city).area / SQM_PER_ACRE, 1),
                         "city_share": round(zones.intersection(city).area / city.area, 4),
                         "analysis_area_acres": round(zones.intersection(area).area / SQM_PER_ACRE, 1)}
        return {"provenance": "AUTHORITATIVE", "label": scenarios.FEMA_LABEL, "flood_zones_sha256": flood_sha(),
                "published_city_floodplain_acres": aoi.published_floodplain_acres, "scenarios": out,
                "method": f"vector intersection in {crs}"}

    @router.get("/scenarios/hand")
    def hand_meta() -> dict:
        return require_model().meta

    @router.get("/scenarios/hand/display.png")
    def hand_png() -> FileResponse:
        m = require_model()
        return FileResponse(m.paths.png, media_type="image/png",
                            headers={"Cache-Control": "no-cache", "ETag": m.meta["outputs"]["display_png_sha256"]})

    @router.get("/scenarios/hand/at")
    def hand_at(lon: float = Query(..., ge=-180, le=180), lat: float = Query(..., ge=-90, le=90)) -> dict:
        m = require_model()
        value = m.hand_at(lon, lat)
        return {"lon": lon, "lat": lat, "hand_m": value, "provenance": "SYNTHETIC", "label": m.meta["label"],
                "meaning": ("the lowest synthetic stage that reaches this cell" if value is not None else
                            "no value here (outside the analysis area, or its drainage leaves the elevation data)")}

    @router.get("/scenarios/fema/summary")
    def fema_route() -> dict:
        return fema_summary()

    @router.get("/scenarios")
    def list_scenarios(conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        return {"scenarios": scenarios.list_all(conn, aoi.area_id)}

    @router.post("/scenarios")
    def save_scenario(body: ScenarioBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        m = loaded() if body.kind == "synthetic_hand" else None
        try:
            return scenarios.save(conn, body.kind, aoi.area_id, created_by=body.created_by, stage_m=body.stage_m,
                                  flood_sha256=flood_sha() if body.kind.startswith("fema") else None,
                                  hand_meta=m.meta if m else None)
        except scenarios.ScenarioError as exc:
            raise HTTPException(422, str(exc)) from exc

    return router
