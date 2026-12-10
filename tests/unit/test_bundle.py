"""Per-finding reproducibility bundle and the read-only re-derivation."""

import hashlib
import io
import json
import zipfile

from fastapi.testclient import TestClient
from test_checks import PID, world  # noqa: F401  (world is a fixture)

from crisisforge_api.main import create_app


def test_bundle_contents_hashes_and_reproduction(world):  # noqa: F811
    client = TestClient(create_app(db_path=world["dir"] / "db.sqlite", gpkg=world["kw"]["gpkg"],
                                   model_dir=world["kw"]["model_dir"], manifest_path=world["kw"]["manifest_path"],
                                   frontend_dir=None))
    rid = client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "Tester"}).json()["run_id"]
    run = client.get(f"/runs/{rid}").json()
    geo = next(f for f in run["findings"] if f["evidence"].get("geometry"))
    r = client.get(f"/runs/{rid}/findings/{geo['number']}/bundle")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(r.content))
    files = {n.split("/", 1)[1]: z.read(n) for n in z.namelist()}
    assert {"README.md", "finding.json", "run_basis.json", "datasets.json", "reproduce.py", "evidence.geojson",
            "hazard_nearby.geojson", "SHA256SUMS"} <= set(files)
    for line in files["SHA256SUMS"].decode().splitlines():
        digest, name = line.split("  ")
        assert hashlib.sha256(files[name]).hexdigest() == digest
    assert json.loads(files["finding.json"]) == geo                           # the stored finding, unchanged
    assert json.loads(files["run_basis.json"])["engine"] == geo["reproduce"]["engine"]
    assert "Not a flood forecast" in files["README.md"].decode()
    assert r.content == client.get(f"/runs/{rid}/findings/{geo['number']}/bundle").content   # deterministic zip

    rep = client.get(f"/runs/{rid}/findings/{geo['number']}/reproduce").json()
    assert rep["status"] == "reproduced" and rep["finding_identical"] and rep["whole_run_identical"]
    assert client.get(f"/runs/{rid}/findings/999/bundle").status_code == 404
    assert client.get("/runs/nope/findings/1/reproduce").status_code == 404


def test_review_state_change_is_reported_not_hidden(world):  # noqa: F811
    client = TestClient(create_app(db_path=world["dir"] / "db.sqlite", gpkg=world["kw"]["gpkg"],
                                   model_dir=world["kw"]["model_dir"], manifest_path=world["kw"]["manifest_path"],
                                   frontend_dir=None))
    rid = client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "Tester"}).json()["run_id"]
    a = client.get(f"/plans/{PID}/assumptions").json()["assumptions"]
    verified = next(x for x in a if x["status"] == "HUMAN_VERIFIED")
    assert client.post(f"/plans/{PID}/assumptions/{verified['assumption_id']}/reopen",
                       json={"reviewer": "Tester", "note": "test"}).status_code == 200
    rep = client.get(f"/runs/{rid}/findings/1/reproduce").json()
    assert rep["status"] == "inputs changed" and "assumptions" in rep["changed"]
    assert "review state changed" in rep["detail"]
