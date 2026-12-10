"""The finding record. A finding exists only with all three keys: a source assumption (page + quote, verified by a
person), computed evidence, and a named, versioned method. Pydantic refuses a finding that lacks any required field.

Findings are serialised canonically (sorted keys, fixed rounding, no timestamps) so that re-running the same inputs
gives byte-identical findings.
"""

from __future__ import annotations

import json
import math
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    INFO = "info"


class Level(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceAssumption(Strict):
    assumption_id: int
    page: int
    quote: str = Field(min_length=1)
    statement: str = Field(min_length=1)       # the effective statement (a person's correction if there is one)
    status: str
    reviewer: str
    amendment: str | None = None               # "A-3": the statement or location comes from an accepted amendment

    @field_validator("status")
    @classmethod
    def _verified(cls, v: str) -> str:
        if v != "HUMAN_VERIFIED":
            raise ValueError("only HUMAN_VERIFIED assumptions can feed a finding")
        return v


class Measurement(Strict):
    name: str
    value: float | int | str | bool | None
    unit: str = ""


class Evidence(Strict):
    measurements: list[Measurement] = Field(min_length=1)
    geometry: dict | None = None               # GeoJSON FeatureCollection in EPSG:4326, or None for text findings
    pages: list[int] = Field(default_factory=list)


class Method(Strict):
    summary: str = Field(min_length=10)
    formula: str = Field(min_length=3)
    parameters: dict[str, Any]


class InputRecord(Strict):
    layer: str
    provenance: str
    source: str
    licence: str
    sha256: str
    retrieved_at: str = ""


class Confidence(Strict):
    level: Level
    reasons: list[str] = Field(min_length=1)


class Trial(Strict):
    perturbation: str
    verdict: str


class Robustness(Strict):
    status: str                                # stable | sensitive: borderline | not applicable
    baseline_verdict: str
    trials: list[Trial]


class Finding(Strict):
    finding_id: str
    number: int                                # display order within its run: F-01, F-02, ...
    key: str                                   # what it is about, stable across runs (for before/after diffs)
    check_id: str
    check_title: str
    check_version: str
    run_id: str
    severity: Severity
    verdict: str                               # machine-readable outcome, e.g. "inside", "no_capacity_stated"
    headline: str = Field(min_length=10)
    source_assumptions: list[SourceAssumption] = Field(min_length=1)
    evidence: Evidence
    method: Method
    inputs: list[InputRecord] = Field(min_length=1)
    confidence: Confidence
    robustness: Robustness
    limitations: list[str] = Field(min_length=1)
    reproduce: dict[str, str]


def _clean(v: Any) -> Any:
    """Round floats so the bytes do not depend on floating-point noise."""
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
        r = round(v, 6)
        return 0.0 if r == 0 else r
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return v


def canonical_json(obj: Any) -> str:
    if isinstance(obj, BaseModel):
        obj = obj.model_dump(mode="json")
    return json.dumps(_clean(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
