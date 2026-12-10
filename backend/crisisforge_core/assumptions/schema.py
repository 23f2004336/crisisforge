"""Gate 1: the shape of an assumption submission (Pydantic). Gate 2 (is the quote really on the page?) is in gates.py."""

from __future__ import annotations

import re
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator

CHECK_IDS = tuple(f"C{i}" for i in range(1, 11))  # the verification checks designed for milestones 4-5


class Kind(str, Enum):
    SHELTER = "shelter"                      # a place the plan says people will be sheltered
    CRITICAL_FACILITY = "critical_facility"  # a facility the plan must keep working
    STAGING_AREA = "staging_area"            # where vehicles/people/equipment gather
    ROAD_CLOSURE = "road_closure"            # a road or area the plan closes or expects to flood
    EVACUATION_ROUTE = "evacuation_route"    # a route people are told to use
    TRIGGER = "trigger"                      # what causes a stage change or an action (gauge, siren, forecast)
    TIMING = "timing"                        # a stated time, delay, deadline or frequency
    CAPACITY = "capacity"                    # a stated number of people, vehicles, beds or supplies
    COMMUNICATION = "communication"          # notification, warning, contact or role responsibility
    OTHER = "other"


EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)")


class NumberFact(BaseModel):
    """A figure the plan states. ``value`` must appear in the quote (Gate 2b), so numbers cannot be invented."""

    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=40, description="The figure exactly as printed, e.g. '10' or '319'.")
    unit: str | None = Field(None, max_length=40, description="e.g. 'minutes', 'acres', 'people'.")


class AssumptionSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    plan_id: str = Field(min_length=4, max_length=64)
    page: int = Field(ge=1, le=10_000, description="1-based PDF page number the quote is printed on.")
    kind: Kind
    subject: str = Field(min_length=2, max_length=120, description="Short name of the thing: a place, road, role or action.")
    statement: str = Field(min_length=10, max_length=400, description="One plain-language sentence of what the plan assumes.")
    quote: str = Field(min_length=12, max_length=800, description="Verbatim text from the page that supports the statement.")
    places: list[str] = Field(default_factory=list, max_length=12,
                              description="Named places/roads the statement relies on. Each must appear in the quote.")
    numbers: list[NumberFact] = Field(default_factory=list, max_length=12)
    checks: list[str] = Field(default_factory=list, max_length=10,
                              description="Verification checks this could feed, from C1..C10 (optional hint).")
    ambiguity: str | None = Field(None, max_length=300,
                                  description="Anything unclear or inconsistent about this passage. Do not guess; say so.")

    @field_validator("places")
    @classmethod
    def _places_nonblank(cls, v: list[str]) -> list[str]:
        cleaned = [p.strip() for p in v]
        if any(len(p) < 2 or len(p) > 120 for p in cleaned):
            raise ValueError("each place must be 2-120 characters")
        return cleaned

    @field_validator("checks")
    @classmethod
    def _known_checks(cls, v: list[str]) -> list[str]:
        bad = [c for c in v if c not in CHECK_IDS]
        if bad:
            raise ValueError(f"unknown check id(s) {bad}; allowed: {', '.join(CHECK_IDS)}")
        return sorted(set(v))

    @field_validator("quote")
    @classmethod
    def _quote_has_words(cls, v: str) -> str:
        if len(re.findall(r"[^\W_]+", v)) < 3:
            raise ValueError("quote must contain at least 3 words")
        return v
