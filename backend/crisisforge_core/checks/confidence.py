"""Confidence is computed, not guessed.

1. Start from the weakest input the verdict depends on:
   AUTHORITATIVE, its mirror, PLAN_STATED or HUMAN_VERIFIED -> HIGH; COMMUNITY (OSM) or DERIVED -> MEDIUM;
   SYNTHETIC or USER_ASSUMED -> LOW.
2. Each downgrade (a hand-placed location, a heavy human correction, a name matched only by text, an absence that
   depends on extraction being complete, a result that depends on bridges) lowers the level one step.
3. A verdict that flips under the robustness test lowers it one more step.
Every step is written into `reasons`, so the level can be checked by hand.
"""

from __future__ import annotations

from crisisforge_core.checks.schema import Confidence, InputRecord, Level, Robustness

ORDER = [Level.LOW, Level.MEDIUM, Level.HIGH]
TIER_LEVEL = {
    "AUTHORITATIVE": Level.HIGH,
    "AUTHORITATIVE_MIRROR": Level.HIGH,
    "PLAN_STATED": Level.HIGH,
    "HUMAN_VERIFIED": Level.HIGH,
    "COMMUNITY": Level.MEDIUM,
    "DERIVED": Level.MEDIUM,
    "SYNTHETIC": Level.LOW,
    "USER_ASSUMED": Level.LOW,
}


def _down(level: Level) -> Level:
    return ORDER[max(0, ORDER.index(level) - 1)]


def assess(decisive: list[InputRecord], downgrades: list[str], robustness: Robustness | None = None) -> Confidence:
    if not decisive:
        raise ValueError("a confidence needs at least one decisive input")
    unknown = {i.provenance for i in decisive} - TIER_LEVEL.keys()
    if unknown:
        raise ValueError(f"unknown provenance tier(s): {sorted(unknown)}")
    weakest = min(decisive, key=lambda i: (ORDER.index(TIER_LEVEL[i.provenance]), i.layer))
    level = TIER_LEVEL[weakest.provenance]
    reasons = [f"weakest decisive input: {weakest.layer} ({weakest.provenance}) gives {level.value}"]
    for d in downgrades:
        level = _down(level)
        reasons.append(f"down one step: {d}")
    if robustness is not None and robustness.status.startswith("sensitive"):
        level = _down(level)
        reasons.append("down one step: the verdict changes under the robustness test")
    reasons.append(f"result: {level.value}")
    return Confidence(level=level, reasons=reasons)


def location_downgrades(method: str | None) -> list[str]:
    if method == "manual":
        return ["the location was placed by hand on the map, not matched to a mapped feature"]
    if method == "geocoder_candidate":
        return ["the location comes from a geocoder (may be street-level, not the building)"]
    return []
