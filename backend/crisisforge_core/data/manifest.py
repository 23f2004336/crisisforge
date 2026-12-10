"""The data manifest: one record per dataset saying where it came from, under which licence,
when it was retrieved and its SHA-256 fingerprint. It is committed to git; the data files are not.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import yaml

from crisisforge_core.config import DATA_DIR

PROVENANCE_TIERS = ("AUTHORITATIVE", "AUTHORITATIVE_MIRROR", "PLAN_STATED", "COMMUNITY", "DERIVED", "SYNTHETIC")


@dataclass
class DatasetRecord:
    key: str
    title: str
    provenance: str  # one of PROVENANCE_TIERS
    publisher: str
    source_url: str
    licence: str
    path: str  # relative to DATA_DIR
    sha256: str
    retrieved_at: str
    request: dict = field(default_factory=dict)  # exact query parameters, for reproducibility
    notes: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.provenance not in PROVENANCE_TIERS:
            raise ValueError(f"unknown provenance tier {self.provenance!r}")


def _plain(value):
    """Convert numpy scalars/arrays and tuples to plain YAML-safe Python values."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if hasattr(value, "tolist"):  # numpy scalar (-> Python scalar) or array (-> nested list)
        return value.tolist()
    return value


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class Manifest:
    def __init__(self, path: Path, area_id: str) -> None:
        self.path = path
        self.area_id = area_id
        self.records: dict[str, DatasetRecord] = {}
        self.access_log: list[dict] = []

    @classmethod
    def load(cls, path: Path, area_id: str) -> "Manifest":
        manifest = cls(path, area_id)
        if path.exists():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for key, rec in (raw.get("datasets") or {}).items():
                manifest.records[key] = DatasetRecord(key=key, **rec)
            manifest.access_log = raw.get("access_log") or []
        return manifest

    def add(self, record: DatasetRecord) -> None:
        self.records[record.key] = record

    def log_access(self, source: str, url: str, ok: bool, detail: str) -> None:
        self.access_log.append({"at": now_utc(), "source": source, "url": url, "reachable": ok, "detail": detail})

    def abs_path(self, key: str) -> Path:
        return DATA_DIR / self.records[key].path

    def save(self) -> None:
        payload = _plain({
            "area_id": self.area_id,
            "generated_at": now_utc(),
            "datasets": {k: {kk: vv for kk, vv in asdict(r).items() if kk != "key"} for k, r in sorted(self.records.items())},
            "access_log": self.access_log[-50:],
        })
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
