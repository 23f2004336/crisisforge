"""Ingestion of a hand-built PDF with text at known coordinates: extraction, coordinate system and storage."""

import pytest

from crisisforge_core.ingest import store
from crisisforge_core.ingest.pdf import IngestError, extract_pages, render_page_png
from crisisforge_core.ingest.search import find_phrase

from conftest import dark_fraction

PAGE_W, PAGE_H = 612, 792
BASELINE_Y = 700  # PDF space (bottom-left origin) -> 792 - 700 = 92 from the top


@pytest.fixture()
def pdf_file(tmp_path, make_pdf):
    path = tmp_path / "two_page.pdf"
    path.write_bytes(make_pdf([
        [(72, BASELINE_Y, "Hello shelter world", 14), (72, 650, "Second line of text", 14)],
        [(300, 400, "Pat Neff Middle School", 14)],
    ]))
    return path


@pytest.fixture()
def conn(tmp_path):
    connection = store.connect(tmp_path / "test.sqlite")
    yield connection
    connection.close()


def test_pages_words_and_sizes_are_extracted(pdf_file):
    pages = extract_pages(pdf_file)
    assert [(p.page_no, p.width, p.height) for p in pages] == [(1, PAGE_W, PAGE_H), (2, PAGE_W, PAGE_H)]
    assert [w.text for w in pages[0].words] == ["Hello", "shelter", "world", "Second", "line", "of", "text"]
    assert [w.text for w in pages[1].words] == ["Pat", "Neff", "Middle", "School"]


def test_coordinates_use_a_top_left_origin(pdf_file):
    """Text drawn with its baseline 700 pt up from the bottom must be reported ~92 pt down from the top."""
    hello = extract_pages(pdf_file)[0].words[0]
    assert hello.x0 == pytest.approx(72, abs=1.0)
    baseline_from_top = PAGE_H - BASELINE_Y
    assert hello.top < baseline_from_top <= hello.bottom + 1.0
    second = extract_pages(pdf_file)[0].words[3]
    assert second.top > hello.bottom  # a lower line has a larger top value


def test_word_boxes_land_on_the_ink_in_the_rendered_page(pdf_file):
    """The decisive alignment test: a word's box covers dark pixels, and blank page areas are white."""
    scale = 2.0
    png = render_page_png(pdf_file, 1, scale)
    [match] = find_phrase(extract_pages(pdf_file)[0].words, "Hello shelter world")
    r = match.rects[0]
    assert dark_fraction(png, (r.x0, r.top, r.x1, r.bottom), scale) > 0.04
    assert dark_fraction(png, (300, 400, 560, 600), scale) == 0.0  # nothing is printed there
    # a box mirrored to the wrong (bottom-left-origin) position would hit blank paper
    mirrored = (r.x0, PAGE_H - r.bottom, r.x1, PAGE_H - r.top)
    assert dark_fraction(png, mirrored, scale) == 0.0


def test_render_size_follows_scale(pdf_file):
    from PIL import Image
    import io

    assert Image.open(io.BytesIO(render_page_png(pdf_file, 1, 2.0))).size == (PAGE_W * 2, PAGE_H * 2)
    assert Image.open(io.BytesIO(render_page_png(pdf_file, 1, 1.0))).size == (PAGE_W, PAGE_H)


def test_rendering_a_missing_page_raises(pdf_file):
    with pytest.raises(IndexError):
        render_page_png(pdf_file, 3)


def test_ingest_is_idempotent_and_ids_are_content_hashes(conn, pdf_file):
    first = store.ingest_plan(conn, pdf_file, title="Test plan")
    second = store.ingest_plan(conn, pdf_file)
    assert first.created and not second.created
    assert first.plan_id == second.plan_id == store.sha256_of(pdf_file)[:12]
    assert conn.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM words").fetchone()[0] == 11


def test_force_replaces_rather_than_duplicates(conn, pdf_file):
    store.ingest_plan(conn, pdf_file)
    again = store.ingest_plan(conn, pdf_file, force=True)
    assert again.created
    assert conn.execute("SELECT COUNT(*) FROM words").fetchone()[0] == 11
    assert conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 2


def test_search_across_the_plan_reports_the_page(conn, pdf_file):
    plan_id = store.ingest_plan(conn, pdf_file).plan_id
    [match] = store.search_plan(conn, plan_id, "Pat Neff")
    assert match.page_no == 2
    assert store.search_plan(conn, plan_id, "Pat Neff", page_no=1) == []


def test_deleting_a_plan_removes_its_pages_and_words(conn, pdf_file):
    plan_id = store.ingest_plan(conn, pdf_file).plan_id
    conn.execute("DELETE FROM plans WHERE plan_id = ?", (plan_id,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM words").fetchone()[0] == 0


def test_a_failed_ingest_leaves_nothing_behind(conn, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4\nthis is not really a pdf")
    with pytest.raises(IngestError):
        store.ingest_plan(conn, bad)
    assert conn.execute("SELECT COUNT(*) FROM plans").fetchone()[0] == 0


def test_title_skips_the_running_header(conn, tmp_path, make_pdf):
    header = "Flood Response and Evacuation Plan"
    path = tmp_path / "titled.pdf"
    path.write_bytes(make_pdf([[(72, 750, header), (72, 700, "FLOOD EMERGENCY RESPONSE PLAN", 18)],
                               [(72, 750, header), (72, 700, "Purpose of the plan")]]))
    plan = store.get_plan(conn, store.ingest_plan(conn, path).plan_id)
    assert plan["title"] == "FLOOD EMERGENCY RESPONSE PLAN"


@pytest.mark.parametrize("n_words,n_images,n_graphics,expected", [
    (11, 0, 1, "blank"),     # header and page number only
    (11, 0, 40, "text"),     # few words but a drawn table or chart: not blank
    (57, 1, 1, "image"),     # a map page with a caption
    (98, 1, 1, "text"),      # a text page that happens to carry a logo
    (400, 0, 2, "text"),
])
def test_page_classification(n_words, n_images, n_graphics, expected):
    assert store.classify_page(n_words, n_images, n_graphics) == expected
