"""Plan ingestion API.

    POST /plans/{id}/assumptions         submit an assumption (passes the trust gates or is rejected, with reasons)
    GET  /plans/{id}/assumptions         list accepted assumptions with highlight rectangles
    GET  /plans/{id}/assumptions/{n}     one assumption
    GET  /plans/{id}/coverage            per page: kind and how many assumptions cite it
    GET  /plans/{id}/rejections          recent rejected submissions and counts by reason code
    POST /plans                          upload a PDF (multipart field "file")
    GET  /plans                          list stored plans
    GET  /plans/{id}                     plan + per-page summary
    GET  /plans/{id}/pages/{n}           page text and word boxes (PDF points, origin top-left)
    GET  /plans/{id}/pages/{n}/image     the page rendered as PNG
    GET  /plans/{id}/search?q=...        where a phrase appears, as highlight rectangles
    (workbench routes: see review_routes.py; hazard scenarios: scenario_routes.py; the built UI is served at /app/)

Every rectangle is returned twice: in PDF points and as fractions of the page, so a UI can draw it over the
page image at any zoom (left = x0/width, top = top/height, ...).

Security notes: the client's filename is stored as metadata only and never used in a path; files are accepted
only if they start with the PDF magic bytes and are within the size limit; run the server on 127.0.0.1.
"""

from __future__ import annotations

import hashlib
import sqlite3
import uuid
from collections.abc import Iterator
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Path as PathParam, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from crisisforge_core import __version__
from crisisforge_core.assumptions import gates, queries
from crisisforge_core.config import (DB_PATH, DEFAULT_AOI, MAX_UPLOAD_BYTES, PAGE_CACHE_DIR, PLAN_STORE_DIR,
                                     MANIFEST_PATH, PROCESSED_DIR, PROJECT_ROOT)
from crisisforge_core.data.process import gpkg_path
from crisisforge_core.ingest import store
from crisisforge_core.ingest.pdf import IngestError, render_page_png
from crisisforge_core.ingest.search import Match, Rect

PDF_MAGIC = b"%PDF-"
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def _rect_json(rect: Rect, width: float, height: float) -> dict:
    return {
        "points": {"x0": rect.x0, "top": rect.top, "x1": rect.x1, "bottom": rect.bottom},
        "fraction": {"left": round(rect.x0 / width, 5), "top": round(rect.top / height, 5),
                     "right": round(rect.x1 / width, 5), "bottom": round(rect.bottom / height, 5)},
    }


def _match_json(match: Match, width: float, height: float) -> dict:
    return {"page_no": match.page_no, "start_word": match.start_word, "end_word": match.end_word,
            "text": match.text, "rects": [_rect_json(r, width, height) for r in match.rects]}


def _default_geocoder(bounds):
    from crisisforge_core.data.http import make_session
    from crisisforge_core.review.locate import nominatim_geocoder

    return nominatim_geocoder(make_session(), DEFAULT_AOI, bounds)


def create_app(db_path: Path = DB_PATH, plan_dir: Path = PLAN_STORE_DIR, cache_dir: Path = PAGE_CACHE_DIR,
               max_upload_bytes: int = MAX_UPLOAD_BYTES, gpkg: Path | None = None,
               geocoder_factory=_default_geocoder, frontend_dir: Path | None = FRONTEND_DIST,
               model_dir: Path = PROCESSED_DIR, manifest_path: Path = MANIFEST_PATH) -> FastAPI:
    app = FastAPI(title="CrisisForge API", version=__version__,
                  description="Screening tool for emergency-plan review. Not a forecast; not a certified review.")
    from fastapi.middleware.gzip import GZipMiddleware

    app.add_middleware(GZipMiddleware, minimum_size=2048)

    def get_conn() -> Iterator[sqlite3.Connection]:
        conn = store.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    def plan_or_404(conn: sqlite3.Connection, plan_id: str) -> dict:
        plan = store.get_plan(conn, plan_id)
        if plan is None:
            raise HTTPException(404, f"no plan {plan_id!r}")
        return plan

    def page_or_404(conn: sqlite3.Connection, plan_id: str, page_no: int) -> dict:
        plan_or_404(conn, plan_id)
        page = store.get_page(conn, plan_id, page_no)
        if page is None:
            raise HTTPException(404, f"plan {plan_id} has no page {page_no}")
        return page

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.post("/plans")
    def upload_plan(file: UploadFile = File(...), title: str | None = Form(None),
                    conn: sqlite3.Connection = Depends(get_conn)) -> JSONResponse:
        plan_dir.mkdir(parents=True, exist_ok=True)
        tmp = plan_dir / f".upload-{uuid.uuid4().hex}.part"
        digest, size = hashlib.sha256(), 0
        try:
            head = file.file.read(len(PDF_MAGIC))
            if head != PDF_MAGIC:
                raise HTTPException(400, "not a PDF (missing %PDF- header)")
            with open(tmp, "wb") as out:
                chunk = head
                while chunk:
                    size += len(chunk)
                    if size > max_upload_bytes:
                        raise HTTPException(413, f"file exceeds the {max_upload_bytes // (1024 * 1024)} MB limit")
                    digest.update(chunk)
                    out.write(chunk)
                    chunk = file.file.read(1 << 20)
            final = plan_dir / f"{digest.hexdigest()}.pdf"
            already_stored = final.exists()
            if already_stored:
                tmp.unlink()
            else:
                tmp.replace(final)
            try:
                result = store.ingest_plan(conn, final, title=title,
                                           original_filename=Path(file.filename or "plan.pdf").name[:200])
            except IngestError as exc:
                if not already_stored:
                    final.unlink(missing_ok=True)  # do not keep a file we could not read
                raise HTTPException(422, str(exc)) from exc
        finally:
            tmp.unlink(missing_ok=True)
        plan = store.get_plan(conn, result.plan_id)
        return JSONResponse(plan, status_code=201 if result.created else 200)

    @app.get("/plans")
    def plans(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict]:
        return store.list_plans(conn)

    @app.get("/plans/{plan_id}")
    def plan(plan_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        return plan_or_404(conn, plan_id)

    @app.get("/plans/{plan_id}/pages/{page_no}")
    def page(plan_id: str, page_no: int = PathParam(ge=1), include_words: bool = True,
             conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        row = page_or_404(conn, plan_id, page_no)
        if include_words:
            row["words"] = [vars(w) for w in store.get_words(conn, plan_id, page_no)]
        return row

    @app.get("/plans/{plan_id}/pages/{page_no}/image")
    def page_image(plan_id: str, page_no: int = PathParam(ge=1), scale: float = Query(2.0, ge=0.5, le=4.0),
                   redact: bool = Query(False, description="black out phone numbers, emails and personal names"),
                   conn: sqlite3.Connection = Depends(get_conn)) -> FileResponse:
        page_or_404(conn, plan_id, page_no)
        scale = round(scale * 2) / 2  # half-steps only, so the on-disk cache stays small
        cached = cache_dir / plan_id / f"p{page_no:03d}_x{scale:g}{'_redacted' if redact else ''}.png"
        if not cached.exists():
            pdf_path = store.resolve_pdf_path(plan_or_404(conn, plan_id)["pdf_path"])
            cached.parent.mkdir(parents=True, exist_ok=True)
            png = render_page_png(pdf_path, page_no, scale)
            if redact:
                from crisisforge_core.ingest.redact import pii_indices, redact_png

                words = store.get_words(conn, plan_id, page_no)
                hide = pii_indices([w.text for w in words])
                png = redact_png(png, [(w.x0, w.top, w.x1, w.bottom) for i, w in enumerate(words) if i in hide], scale)
            tmp = cached.with_suffix(f".{uuid.uuid4().hex}.part")
            tmp.write_bytes(png)
            tmp.replace(cached)
        return FileResponse(cached, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/plans/{plan_id}/search")
    def search(plan_id: str, q: str = Query(min_length=1, max_length=500), page: int | None = Query(None, ge=1),
               limit: int = Query(50, ge=1, le=200), conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_or_404(conn, plan_id)
        if page is not None:
            page_or_404(conn, plan_id, page)
        try:
            matches = store.search_plan(conn, plan_id, q, page_no=page, limit=limit)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        sizes = {r["page_no"]: (r["width"], r["height"]) for r in conn.execute(
            "SELECT page_no, width, height FROM pages WHERE plan_id = ?", (plan_id,))}
        return {"query": q, "count": len(matches),
                "matches": [_match_json(m, *sizes[m.page_no]) for m in matches]}

    @app.post("/plans/{plan_id}/assumptions")
    def submit_assumption(plan_id: str, body: dict = Body(...), conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        # The plan in the URL is authoritative; a body naming a different plan is refused, not silently overridden.
        if body.get("plan_id", plan_id) != plan_id:
            raise HTTPException(422, "plan_id in the body does not match the URL")
        plan_or_404(conn, plan_id)
        outcome = gates.submit(conn, {**body, "plan_id": plan_id}, source="api")
        return outcome.as_dict()

    @app.get("/plans/{plan_id}/assumptions")
    def assumptions(plan_id: str, page: int | None = Query(None, ge=1), kind: str | None = None,
                    conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_or_404(conn, plan_id)
        items = queries.list_assumptions(conn, plan_id, page=page, kind=kind)
        return {"count": len(items), "assumptions": items}

    @app.get("/plans/{plan_id}/assumptions/{assumption_id}")
    def assumption(plan_id: str, assumption_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_or_404(conn, plan_id)
        found = queries.get_assumption(conn, plan_id, assumption_id)
        if found is None:
            raise HTTPException(404, f"no assumption {assumption_id} in plan {plan_id}")
        return found

    @app.get("/plans/{plan_id}/coverage")
    def coverage(plan_id: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_or_404(conn, plan_id)
        return {"pages": queries.coverage(conn, plan_id)}

    @app.get("/plans/{plan_id}/rejections")
    def rejections(plan_id: str, limit: int = Query(100, ge=1, le=500),
                   conn: sqlite3.Connection = Depends(get_conn)) -> dict:
        plan_or_404(conn, plan_id)
        return {"by_code": queries.rejection_summary(conn, plan_id),
                "recent": queries.list_rejections(conn, plan_id, limit)}

    from crisisforge_api.review_routes import build_router

    app.include_router(build_router(get_conn, gpkg or gpkg_path(DEFAULT_AOI), DEFAULT_AOI, geocoder_factory))
    from crisisforge_api.scenario_routes import build_router as build_scenario_router

    app.include_router(build_scenario_router(get_conn, gpkg or gpkg_path(DEFAULT_AOI), DEFAULT_AOI, model_dir,
                                             manifest_path))
    from crisisforge_api.checks_routes import build_router as build_checks_router

    app.include_router(build_checks_router(get_conn, gpkg or gpkg_path(DEFAULT_AOI), DEFAULT_AOI, model_dir,
                                           manifest_path))
    from crisisforge_api.network_routes import build_router as build_network_router

    app.include_router(build_network_router(get_conn, gpkg or gpkg_path(DEFAULT_AOI), DEFAULT_AOI, model_dir,
                                            manifest_path))
    from crisisforge_api.amend_routes import build_router as build_amend_router

    app.include_router(build_amend_router(get_conn, gpkg or gpkg_path(DEFAULT_AOI)))
    if frontend_dir is not None and (frontend_dir / "index.html").exists():
        from fastapi.staticfiles import StaticFiles

        class Workbench(StaticFiles):
            """index.html must be revalidated so a rebuilt workbench is picked up; hashed assets can be cached."""

            async def get_response(self, path, scope):
                response = await super().get_response(path, scope)
                if not path.startswith("assets/"):
                    response.headers["Cache-Control"] = "no-cache"
                return response

        app.mount("/app", Workbench(directory=frontend_dir, html=True), name="workbench")
    return app


app = create_app()
