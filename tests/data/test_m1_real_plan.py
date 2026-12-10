"""Milestone-1 acceptance on the real Leon Valley plan (needs `python scripts/fetch_data.py` first)."""

import io

import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image

from crisisforge_api.main import create_app
from crisisforge_core.config import DATA_DIR
from crisisforge_core.ingest import store
from crisisforge_core.ingest.pdf import render_page_png
from crisisforge_core.ingest.search import find_phrase

from conftest import dark_fraction

pytestmark = pytest.mark.data


@pytest.fixture(scope="module")
def plan_pdf(manifest):
    return manifest.abs_path("plan_pdf")


@pytest.fixture(scope="module")
def db(tmp_path_factory, plan_pdf):
    conn = store.connect(tmp_path_factory.mktemp("m1") / "plans.sqlite")
    result = store.ingest_plan(conn, plan_pdf, original_filename=plan_pdf.name)
    yield conn, result.plan_id
    conn.close()


def test_all_21_pages_are_ingested_with_text(db):
    conn, plan_id = db
    plan = store.get_plan(conn, plan_id)
    assert plan["page_count"] == 21 and len(plan["pages"]) == 21
    assert plan["title"] == "FLOOD EMERGENCY RESPONSE PLAN"
    assert all((p["width"], p["height"], p["rotation"]) == (612, 792, 0) for p in plan["pages"])


def test_page_kinds_match_what_a_human_sees(db):
    """p8 is an empty page (header only); p17-20 are map pages whose content is raster images."""
    conn, plan_id = db
    kinds = {p["page_no"]: p["kind"] for p in store.get_plan(conn, plan_id)["pages"]}
    assert kinds[8] == "blank"
    assert {n for n, k in kinds.items() if k == "image"} == {17, 18, 19, 20}
    assert {n for n, k in kinds.items() if k == "text"} == set(range(1, 22)) - {8, 17, 18, 19, 20}


def test_pat_neff_is_found_on_page_5(db):
    conn, plan_id = db
    assert 5 in {m.page_no for m in store.search_plan(conn, plan_id, "Pat Neff")}


def test_the_page_12_staging_phrase_is_located(db):
    conn, plan_id = db
    [match] = store.search_plan(conn, plan_id, "on Evers", page_no=12)
    assert match.text == "on Evers"
    assert 12 in {m.page_no for m in store.search_plan(conn, plan_id, "stage at DPS office and NISD business office on Evers")}


def test_every_gold_quote_is_located_on_its_cited_page(db, aoi):
    """The primitive behind quote verification (milestone 2): every hand-annotated quote must be locatable."""
    conn, plan_id = db
    gold = yaml.safe_load((DATA_DIR / aoi.gold_facts_file).read_text(encoding="utf-8"))
    cites = [c for loc in gold["locations"] for c in loc["citations"]]
    cites += [{"page": r["page"], "quote": r["quote"]} for r in gold["road_closures"] + gold["siren_trigger_roads"]]
    missing = [c for c in cites if not store.search_plan(conn, plan_id, c["quote"], page_no=c["page"])]
    assert not missing, missing


def test_a_quote_cited_on_the_wrong_page_is_not_found(db):
    conn, plan_id = db
    assert store.search_plan(conn, plan_id, "primary shelters", page_no=5)
    assert not store.search_plan(conn, plan_id, "primary shelters", page_no=12)


def test_all_word_boxes_are_valid_and_inside_their_page(db):
    conn, plan_id = db
    rows = conn.execute("SELECT w.x0, w.top, w.x1, w.bottom, p.width, p.height FROM words w "
                        "JOIN pages p USING (plan_id, page_no) WHERE w.plan_id = ?", (plan_id,)).fetchall()
    assert len(rows) > 4000
    for x0, top, x1, bottom, width, height in rows:
        assert x0 < x1 and top < bottom
        assert -1 <= x0 and x1 <= width + 1 and -1 <= top and bottom <= height + 1


def test_highlight_boxes_sit_on_printed_ink_in_the_real_plan(db, plan_pdf):
    """Pixel check on the real PDF: the box for 'Pat Neff' (p.5) and for 'on Evers' (p.12) covers dark ink."""
    conn, plan_id = db
    for page_no, phrase in ((5, "Pat Neff"), (12, "on Evers")):
        png = render_page_png(plan_pdf, page_no, 2.0)
        [match] = store.search_plan(conn, plan_id, phrase, page_no=page_no)
        for r in match.rects:
            assert dark_fraction(png, (r.x0, r.top, r.x1, r.bottom), 2.0) > 0.04, (page_no, phrase)
        assert dark_fraction(png, (592, 120, 610, 700), 2.0) == 0.0  # right margin is blank


def test_the_demo_through_the_http_api(tmp_path, plan_pdf):
    """Demo: upload the real plan, ask for 'on Evers' on page 12, and get a highlight over the rendered page."""
    client = TestClient(create_app(db_path=tmp_path / "d.sqlite", plan_dir=tmp_path / "plans",
                                   cache_dir=tmp_path / "cache"))
    created = client.post("/plans", files={"file": (plan_pdf.name, plan_pdf.read_bytes(), "application/pdf")})
    assert created.status_code == 201
    plan_id = created.json()["plan_id"]
    hit = client.get(f"/plans/{plan_id}/search", params={"q": "on Evers", "page": 12}).json()
    assert hit["count"] == 1
    frac = hit["matches"][0]["rects"][0]["fraction"]
    image = Image.open(io.BytesIO(client.get(f"/plans/{plan_id}/pages/12/image").content))
    assert image.size == (1224, 1584)
    box = [frac["left"] * image.width, frac["top"] * image.height, frac["right"] * image.width,
           frac["bottom"] * image.height]
    crop = image.convert("L").crop(tuple(int(v) for v in box))
    assert float((np.asarray(crop) < 160).mean()) > 0.04
