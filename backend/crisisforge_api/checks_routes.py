"""Verification engine routes. Findings are created only by the engine; nothing here accepts a finding as input.

    POST /plans/{plan_id}/runs     run every check for one scenario (same inputs -> same run id, stored once)
    GET  /plans/{plan_id}/runs     runs for a plan, newest first (summaries)
    GET  /runs/{run_id}            one run with all its findings
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from crisisforge_core.checks import engine
from crisisforge_core.config import MANIFEST_PATH, AreaOfInterest


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    created_by: str = Field(min_length=1, max_length=80)
    stage_m: float | None = None
    version: int | None = Field(default=None, ge=1, description="plan version to check (default: the review state)")


def build_router(get_conn: Callable, gpkg: Path, aoi: AreaOfInterest, model_dir: Path,
                 manifest_path: Path = MANIFEST_PATH) -> APIRouter:
    router = APIRouter()
    lock = threading.Lock()   # one run at a time: runs are CPU-bound and share the run/finding tables

    @router.post("/plans/{plan_id}/runs")
    def run(plan_id: str, body: RunBody, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        with lock:
            try:
                return engine.execute(conn, plan_id, body.kind, body.stage_m, created_by=body.created_by, gpkg=gpkg,
                                      model_dir=model_dir, manifest_path=manifest_path, aoi=aoi, version_no=body.version)
            except engine.RunError as e:
                status = 404 if str(e).startswith("no plan") else 422
                raise HTTPException(status, str(e)) from e

    @router.get("/plans/{plan_id}/runs")
    def runs(plan_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        items = engine.list_runs(conn, plan_id)
        return {"count": len(items), "runs": items}

    @router.get("/runs/{run_id}/findings/{number}/bundle")
    def bundle(run_id: str, number: int, conn: sqlite3.Connection = Depends(get_conn)) -> Response:
        """Zip with the finding, its run basis, data sources, evidence and hazard GeoJSON and a reproduce script."""
        from crisisforge_core.report import bundle as bundles

        try:
            data = bundles.build(conn, run_id, number, gpkg=gpkg, model_dir=model_dir, manifest_path=manifest_path,
                                 measure_crs=aoi.measure_crs)
        except bundles.BundleError as e:
            raise HTTPException(404, str(e)) from e
        name = f"crisisforge_{run_id}_F-{number:02d}.zip"
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @router.get("/runs/{run_id}/findings/{number}/reproduce")
    def reproduce(run_id: str, number: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        """Re-derive one finding from scratch and compare it byte for byte with the stored one (writes nothing)."""
        from crisisforge_core.report import bundle as bundles

        with lock:
            try:
                return bundles.reproduce(conn, run_id, number, gpkg=gpkg, model_dir=model_dir,
                                         manifest_path=manifest_path)
            except bundles.BundleError as e:
                raise HTTPException(404, str(e)) from e

    @router.get("/runs/{run_id}/report")
    def report(run_id: str, compare: str | None = None, redact: bool = True,
               conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
        """Print-ready HTML report; `compare` adds a before/after section against a later run."""
        import yaml

        from crisisforge_core.checks import diff as diffs
        from crisisforge_core.narrative import store as narratives
        from crisisforge_core.plans import versions
        from crisisforge_core.report.html import render

        r = engine.get_run(conn, run_id)
        if r is None:
            raise HTTPException(404, f"no run {run_id!r}")
        plan = dict(conn.execute("SELECT plan_id, title, page_count FROM plans WHERE plan_id = ?",
                                 (r["plan_id"],)).fetchone())
        d = None
        if compare:
            try:
                d = diffs.diff_runs(conn, run_id, compare)
            except diffs.DiffError as ex:
                raise HTTPException(422, str(ex)) from ex
        manifest = yaml.safe_load(Path(manifest_path).read_text(encoding="utf-8")) if Path(manifest_path).exists() else {}
        return HTMLResponse(render(r, plan, manifest, narratives=narratives.for_run(conn, run_id),
                                   amendments=versions.list_amendments(conn, r["plan_id"]), diff=d, redact=redact))

    @router.get("/runs/{run_id}")
    def one(run_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        r = engine.get_run(conn, run_id)
        if r is None:
            raise HTTPException(404, f"no run {run_id!r}")
        return r

    return router
