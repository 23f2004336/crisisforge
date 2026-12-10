"""The checks that run in this engine version, in report order."""

from __future__ import annotations

from crisisforge_core.checks import (c1_facility_exposure, c2_route, c3_capacity, c4_facility_access,
                                     c5_evacuation_time, c6_contacts, c7_staging, c8_closures, c9_document,
                                     c10_command)

CHECKS = {mod.CHECK_ID: mod for mod in (c1_facility_exposure, c2_route, c3_capacity, c4_facility_access,
                                        c5_evacuation_time, c6_contacts, c7_staging, c8_closures, c9_document,
                                        c10_command)}
NOT_YET: dict[str, str] = {}


def versions() -> dict[str, str]:
    return {cid: mod.VERSION for cid, mod in CHECKS.items()}
