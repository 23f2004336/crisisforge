"""The print-ready report: built only from stored findings, manifest and diff; redacts contacts by default."""

from fastapi.testclient import TestClient
from test_checks import PID, world  # noqa: F401  (world is a fixture)

from crisisforge_api.main import create_app
from crisisforge_core.report.html import evidence_svg, redact_text


def test_report_route_lists_every_finding_and_every_dataset(world):  # noqa: F811
    client = TestClient(create_app(db_path=world["dir"] / "db.sqlite", gpkg=world["kw"]["gpkg"],
                                   model_dir=world["kw"]["model_dir"], manifest_path=world["kw"]["manifest_path"],
                                   frontend_dir=None))
    rid = client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "Tester"}).json()["run_id"]
    run = client.get(f"/runs/{rid}").json()
    r = client.get(f"/runs/{rid}/report")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    body = r.text
    for f in run["findings"]:
        assert f"F-{f['number']:02d}" in body
    for key in ("flood_zones", "census_blocks_2020", "osm_roads_drive"):
        assert key in body or "toy" in body           # toy manifest: every dataset row is present
    assert body.count("<tr><td>") >= 6 and "Data sources and licences" in body
    assert "Not a flood forecast" in body and "Claude did not write any finding" in body
    assert "<svg" in body                              # evidence maps drawn from stored geometry
    assert client.get(f"/runs/{rid}/report", params={"compare": "nope"}).status_code == 422
    assert client.get("/runs/nope/report").status_code == 404


def test_redaction_and_svg_helpers():
    assert redact_text("Fire Chief Jane Doe – jd@example.gov – 555-123-4567") == \
        "Fire Chief █████ █████ – █████ – █████"
    svg = evidence_svg({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"role": "plan route"},
         "geometry": {"type": "LineString", "coordinates": [[-98.6, 29.5], [-98.59, 29.51]]}},
        {"type": "Feature", "properties": {"role": "location", "label": "<script>"},
         "geometry": {"type": "Point", "coordinates": [-98.6, 29.5]}}]})
    assert svg.count("<path") == 1 and svg.count("<circle") == 1 and "<script>" not in svg
    assert evidence_svg(None) == ""
