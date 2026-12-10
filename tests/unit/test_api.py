"""The ingestion API, exercised with FastAPI's test client against a temporary database."""

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from crisisforge_api.main import create_app


@pytest.fixture()
def pdf_bytes(make_pdf):
    return make_pdf([[(72, 700, "Hello shelter world", 14)], [(300, 400, "Pat Neff Middle School", 14)]])


@pytest.fixture()
def dirs(tmp_path):
    return {"db_path": tmp_path / "db" / "t.sqlite", "plan_dir": tmp_path / "plans", "cache_dir": tmp_path / "cache"}


@pytest.fixture()
def client(dirs):
    return TestClient(create_app(**dirs))


def upload(client, content, name="plan.pdf", **form):
    return client.post("/plans", files={"file": (name, content, "application/pdf")}, data=form)


def test_health(client):
    assert client.get("/health").json()["status"] == "ok"


def test_upload_then_fetch(client, pdf_bytes):
    created = upload(client, pdf_bytes, title="My plan")
    assert created.status_code == 201
    plan = created.json()
    assert plan["title"] == "My plan" and plan["page_count"] == 2
    # The fixture pages hold only 3-4 words, i.e. header-sized, so the word-count rule calls them "blank".
    assert [p["kind"] for p in plan["pages"]] == ["blank", "blank"]
    assert client.get(f"/plans/{plan['plan_id']}").json()["sha256"] == plan["sha256"]
    assert [p["plan_id"] for p in client.get("/plans").json()] == [plan["plan_id"]]


def test_uploading_the_same_file_again_returns_the_same_plan(client, pdf_bytes):
    first, second = upload(client, pdf_bytes), upload(client, pdf_bytes)
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json()["plan_id"] == second.json()["plan_id"]
    assert len(client.get("/plans").json()) == 1


def test_page_returns_text_and_word_boxes(client, pdf_bytes):
    plan_id = upload(client, pdf_bytes).json()["plan_id"]
    page = client.get(f"/plans/{plan_id}/pages/2").json()
    assert page["width"] == 612 and page["height"] == 792
    assert [w["text"] for w in page["words"]] == ["Pat", "Neff", "Middle", "School"]
    assert "words" not in client.get(f"/plans/{plan_id}/pages/2", params={"include_words": False}).json()


def test_page_image_is_a_png_of_the_right_size_and_is_cached(client, pdf_bytes, dirs):
    plan_id = upload(client, pdf_bytes).json()["plan_id"]
    resp = client.get(f"/plans/{plan_id}/pages/1/image")
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(resp.content)).size == (1224, 1584)
    assert (dirs["cache_dir"] / plan_id / "p001_x2.png").exists()
    small = client.get(f"/plans/{plan_id}/pages/1/image", params={"scale": 1.0})
    assert Image.open(io.BytesIO(small.content)).size == (612, 792)
    snapped = client.get(f"/plans/{plan_id}/pages/1/image", params={"scale": 1.2})  # snaps to 1.0
    assert Image.open(io.BytesIO(snapped.content)).size == (612, 792)


def test_search_returns_rectangles_in_points_and_fractions(client, pdf_bytes):
    plan_id = upload(client, pdf_bytes).json()["plan_id"]
    body = client.get(f"/plans/{plan_id}/search", params={"q": "pat neff"}).json()
    assert body["count"] == 1
    match = body["matches"][0]
    assert match["page_no"] == 2 and match["text"] == "Pat Neff"
    rect = match["rects"][0]
    assert rect["points"]["x0"] == pytest.approx(300, abs=1)
    frac = rect["fraction"]
    assert 0 < frac["left"] < frac["right"] < 1 and 0 < frac["top"] < frac["bottom"] < 1
    assert frac["left"] == pytest.approx(rect["points"]["x0"] / 612, abs=1e-4)
    assert client.get(f"/plans/{plan_id}/search", params={"q": "pat neff", "page": 1}).json()["count"] == 0


def test_not_found_cases(client, pdf_bytes):
    assert client.get("/plans/nope").status_code == 404
    plan_id = upload(client, pdf_bytes).json()["plan_id"]
    assert client.get(f"/plans/{plan_id}/pages/3").status_code == 404
    assert client.get(f"/plans/{plan_id}/pages/3/image").status_code == 404
    assert client.get(f"/plans/{plan_id}/search", params={"q": "x", "page": 9}).status_code == 404
    assert client.get("/plans/nope/search", params={"q": "x"}).status_code == 404


def test_invalid_parameters_are_rejected(client, pdf_bytes):
    plan_id = upload(client, pdf_bytes).json()["plan_id"]
    assert client.get(f"/plans/{plan_id}/pages/0").status_code == 422
    assert client.get(f"/plans/{plan_id}/pages/1/image", params={"scale": 9}).status_code == 422
    assert client.get(f"/plans/{plan_id}/search", params={"q": ""}).status_code == 422
    assert client.get(f"/plans/{plan_id}/search", params={"q": "!!!"}).status_code == 422


def test_non_pdf_uploads_are_refused(client):
    assert upload(client, b"<html>not a pdf</html>").status_code == 400
    assert upload(client, b"").status_code == 400
    assert client.get("/plans").json() == []


def test_oversized_uploads_are_refused_and_leave_no_file(dirs, pdf_bytes):
    small = TestClient(create_app(**dirs, max_upload_bytes=200))
    assert upload(small, pdf_bytes).status_code == 413
    assert list(dirs["plan_dir"].glob("*")) == []


def test_a_corrupt_pdf_is_refused_and_not_kept(client, dirs):
    resp = upload(client, b"%PDF-1.4\nthis is not really a pdf")
    assert resp.status_code == 422
    assert list(dirs["plan_dir"].glob("*")) == []
    assert client.get("/plans").json() == []


def test_client_filename_is_never_used_as_a_path(client, dirs, pdf_bytes):
    plan = upload(client, pdf_bytes, name="../../evil.pdf").json()
    assert plan["original_filename"] == "evil.pdf"
    stored = list(dirs["plan_dir"].glob("*.pdf"))
    assert [p.name for p in stored] == [f"{plan['sha256']}.pdf"]
    assert not (dirs["plan_dir"].parent.parent / "evil.pdf").exists()
