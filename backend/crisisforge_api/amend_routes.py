"""Fix-and-re-run routes (M7): plan versions, amendments, run diffs and Gate-3-linted narratives.

    GET  /plans/{plan_id}/versions                     versions, oldest first
    GET  /plans/{plan_id}/versions/{n}                 one version with its assumption records
    POST /plans/{plan_id}/versions/snapshot            freeze the current review state (+ accepted amendments)
    GET  /plans/{plan_id}/amendments                   proposals and decisions (?finding_key=)
    POST /plans/{plan_id}/amendments                   propose a change (Claude: must answer a finding, Gate 3)
    POST /plans/{plan_id}/amendments/{id}/decision     a person accepts (-> version N+1) or rejects
    GET  /runs/{run_a}/diff/{run_b}                    findings before -> after
    POST /runs/{run_id}/narratives                     submit a narrative; linted, kept either way
    GET  /runs/{run_id}/narratives
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Point

from crisisforge_core.checks import diff
from crisisforge_core.narrative import store as narratives
from crisisforge_core.plans import versions


class LocationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lon: float | None = Field(default=None, ge=-180, le=180)
    lat: float | None = Field(default=None, ge=-90, le=90)
    label: str | None = Field(default=None, max_length=200)
    source_ref: str | None = Field(default=None, max_length=80)


class ChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str
    assumption_id: int | None = None
    statement: str | None = None
    subject: str | None = None
    kind: str | None = None
    page: int | None = None
    places: list[str] | None = None
    numbers: list[versions.Number] | None = None
    location: LocationIn | None = None


class ProposeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    change: ChangeIn
    wording: str = Field(min_length=1, max_length=2000)
    rationale: str = Field(min_length=1, max_length=2000)
    proposed_by: str = Field(min_length=1, max_length=80)
    run_id: str | None = None
    finding_key: str | None = None


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accept: bool
    reviewer: str = Field(min_length=1, max_length=80)
    note: str | None = Field(default=None, max_length=1000)


class SnapshotBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    created_by: str = Field(min_length=1, max_length=80)


class NarrativeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=20000)
    author: str = Field(min_length=1, max_length=80)


def build_router(get_conn: Callable, gpkg: Path) -> APIRouter:
    router = APIRouter()

    @lru_cache(maxsize=1)
    def area():
        if not gpkg.exists():
            raise HTTPException(503, "analysis data not built: run scripts/fetch_data.py")
        return gpd.read_file(gpkg, layer="analysis_area").to_crs("EPSG:4326").geometry.union_all()

    @lru_cache(maxsize=1)
    def gazetteer_static() -> tuple[str, ...]:
        """Road and mapped-feature names: what the linter treats as place names."""
        if not gpkg.exists():
            return ()
        import pyogrio

        from crisisforge_core.review import locate

        names: set[str] = set()
        try:   # a missing layer only narrows the list; capitalised place phrases are still checked
            roads = pyogrio.read_dataframe(gpkg, layer="roads_edges", columns=["name"], read_geometry=False)
            for v in roads["name"].dropna():
                names.update(x.strip(" []'\"") for x in str(v).split(";"))
        except Exception:  # noqa: BLE001
            pass
        try:
            names.update(str(n) for n in locate.features(gpkg)["name"].dropna())
        except Exception:  # noqa: BLE001
            pass
        return tuple(sorted(n for n in names if len(n.split()) >= 2))

    def gazetteer(conn, plan_id: str) -> tuple[str, ...]:
        plan_places = set()
        for row in conn.execute("SELECT places_json FROM assumptions WHERE plan_id = ?", (plan_id,)):
            plan_places.update(json.loads(row["places_json"]))
        return gazetteer_static() + tuple(sorted(plan_places))

    def resolve_location(loc: LocationIn | None, by: str) -> versions.NewLocation | None:
        """Claude may only point at a mapped feature (source_ref): it never supplies coordinates."""
        if loc is None:
            return None
        if loc.lon is not None and loc.lat is not None:
            if versions.is_claude(by):
                raise HTTPException(422, "Claude cannot propose coordinates: give the source_ref of a mapped "
                                         "feature (search_map_features), or ask a person to place it")
            if not area().contains(Point(loc.lon, loc.lat)):
                raise HTTPException(422, "that point is outside the analysis area")
            return versions.NewLocation(lon=loc.lon, lat=loc.lat, label=loc.label or "placed on the map",
                                        source_ref=loc.source_ref)
        if not loc.source_ref:
            raise HTTPException(422, "a location needs lon and lat, or the source_ref of a mapped feature")
        from crisisforge_core.review import locate

        feats = locate.features(gpkg)
        hit = feats[feats["osm_ref"] == loc.source_ref]
        if hit.empty:
            raise HTTPException(422, f"no mapped feature {loc.source_ref!r}")
        g = hit.iloc[0].geometry
        if not area().contains(g):
            raise HTTPException(422, f"{loc.source_ref} is outside the analysis area")
        return versions.NewLocation(lon=round(g.x, 7), lat=round(g.y, 7), label=str(hit.iloc[0]["name"]),
                                    source_ref=loc.source_ref)

    def guarded(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except versions.LintRejected as e:
            raise HTTPException(422, {"message": str(e), "gate": "citation linter (Gate 3)",
                                      "problems": e.problems}) from e
        except (versions.AmendError, diff.DiffError, narratives.NarrativeError, ValueError) as e:
            raise HTTPException(422, str(e)) from e

    def plan_exists(conn, plan_id: str) -> None:
        if conn.execute("SELECT 1 FROM plans WHERE plan_id = ?", (plan_id,)).fetchone() is None:
            raise HTTPException(404, f"no plan {plan_id!r}")

    @router.get("/plans/{plan_id}/versions")
    def list_versions(plan_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_exists(conn, plan_id)
        items = versions.list_versions(conn, plan_id)
        return {"count": len(items), "versions": items}

    @router.get("/plans/{plan_id}/versions/{version_no}")
    def one_version(plan_id: str, version_no: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        v = versions.get_version(conn, plan_id, version_no)
        if v is None:
            raise HTTPException(404, f"plan {plan_id} has no version {version_no}")
        return v

    @router.post("/plans/{plan_id}/versions/snapshot")
    def snapshot(plan_id: str, body: SnapshotBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_exists(conn, plan_id)
        if versions.is_claude(body.created_by):
            raise HTTPException(422, "only a person can freeze a plan version")
        return guarded(versions.snapshot_review, conn, plan_id, body.created_by)

    @router.get("/plans/{plan_id}/amendments")
    def list_amendments(plan_id: str, finding_key: str | None = None,
                        conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_exists(conn, plan_id)
        items = versions.list_amendments(conn, plan_id, finding_key)
        return {"count": len(items), "amendments": items}

    @router.post("/plans/{plan_id}/amendments")
    def propose(plan_id: str, body: ProposeBody, conn: sqlite3.Connection = Depends(get_conn)):
        plan_exists(conn, plan_id)
        raw = body.change.model_dump(exclude={"location"}, exclude_none=True)
        loc = resolve_location(body.change.location, body.proposed_by)
        change = guarded(versions.Change, **raw, **({"location": loc} if loc else {}))
        return JSONResponse(guarded(versions.propose, conn, plan_id, change=change, wording=body.wording,
                                    rationale=body.rationale, proposed_by=body.proposed_by, run_id=body.run_id,
                                    finding_key=body.finding_key, gazetteer=gazetteer(conn, plan_id)),
                            status_code=201)

    @router.post("/plans/{plan_id}/amendments/{amendment_id}/decision")
    def decide(plan_id: str, amendment_id: int, body: DecisionBody, conn: sqlite3.Connection = Depends(get_conn)):
        plan_exists(conn, plan_id)
        return guarded(versions.decide, conn, plan_id, amendment_id, accept=body.accept, reviewer=body.reviewer,
                       note=body.note)

    @router.get("/runs/{run_a}/diff/{run_b}")
    def run_diff(run_a: str, run_b: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        try:
            return diff.diff_runs(conn, run_a, run_b)
        except diff.DiffError as e:
            raise HTTPException(404 if str(e).startswith("no run") else 422, str(e)) from e

    @router.post("/runs/{run_id}/narratives")
    def submit_narrative(run_id: str, body: NarrativeBody, conn: sqlite3.Connection = Depends(get_conn)):
        r = conn.execute("SELECT plan_id FROM check_runs WHERE run_id = ?", (run_id,)).fetchone()
        if r is None:
            raise HTTPException(404, f"no run {run_id!r}")
        out = guarded(narratives.submit, conn, run_id, body.text, body.author, gazetteer(conn, r["plan_id"]))
        return JSONResponse(out, status_code=201 if out["accepted"] else 422)

    @router.get("/runs/{run_id}/narratives")
    def list_narratives(run_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        items = narratives.for_run(conn, run_id)
        return {"count": len(items), "narratives": items}

    return router
