"""Robustness by perturbation: re-run a verdict with the inputs nudged and see whether it changes.

Nudges (Phase 4 of the blueprint): the location shifted 15 m north, east, south and west; the hazard edge moved
out and in by 10 m; and for the synthetic scenario the water stage raised and lowered by 0.25 m. A verdict that
never changes is "stable"; one that changes in any trial is "sensitive: borderline", and the trials show which
nudge flipped it.
"""

from __future__ import annotations

from typing import Callable

from shapely import affinity

from crisisforge_core.checks.schema import Robustness, Trial

SHIFTS = (("north", 0, 1), ("east", 1, 0), ("south", 0, -1), ("west", -1, 0))
STABLE = "stable"
SENSITIVE = "sensitive: borderline"
NOT_APPLICABLE = "not applicable"


def summarise(baseline: str, trials: list[Trial]) -> Robustness:
    status = STABLE if all(t.verdict == baseline for t in trials) else SENSITIVE
    return Robustness(status=status, baseline_verdict=baseline, trials=trials)


def not_applicable(baseline: str, why: str) -> Robustness:
    return Robustness(status=f"{NOT_APPLICABLE}: {why}", baseline_verdict=baseline, trials=[])


def shifted(geom, metres: float, dx: int, dy: int):
    return affinity.translate(geom, dx * metres, dy * metres)


def perturb(baseline: str, verdict: Callable[[object, object], str], probe, hazard, variants: dict, shift_m: float) -> Robustness:
    """`verdict(probe_geometry, hazard)` -> verdict string. `probe` is the baseline geometry, or a callable
    (dx, dy) -> geometry when moving the point changes the geometry itself (e.g. a different building)."""
    trials = []
    for name, dx, dy in SHIFTS:
        g = probe(dx * shift_m, dy * shift_m) if callable(probe) else shifted(probe, shift_m, dx, dy)
        trials.append(Trial(perturbation=f"location {shift_m:g} m {name}", verdict=verdict(g, hazard)))
    base_geom = probe(0.0, 0.0) if callable(probe) else probe
    for name, h in variants.items():
        trials.append(Trial(perturbation=name, verdict=verdict(base_geom, h)))
    return summarise(baseline, trials)
