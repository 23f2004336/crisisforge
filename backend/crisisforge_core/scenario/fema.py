"""Scenario A: FEMA flood hazard zones (AUTHORITATIVE, here via a mirror).

These are regulatory zones: the 1% zone is land with a 1-in-100 chance of flooding in any year. They are not a forecast
of a particular storm and carry no depth.
"""

from __future__ import annotations

ZONE_CLASSES = ("floodway", "1pct", "0.2pct", "1pct_future", "other")
SCENARIO_ZONES = {
    "fema_1pct": ("floodway", "1pct"),
    "fema_0_2pct": ("floodway", "1pct", "0.2pct"),
}


def zone_class(row) -> str:
    """One display/scenario class per NFHL polygon, from FLD_ZONE / ZONE_SUBTY / SFHA_TF."""
    subty = str(row.get("ZONE_SUBTY") or "")
    if "floodway" in subty.lower():
        return "floodway"
    if row.get("SFHA_TF") == "T":
        return "1pct"
    if "0.2" in subty:
        return "0.2pct"
    if "future" in subty.lower():
        return "1pct_future"
    return "other"


def scenario_zones(flood_gdf, scenario: str):
    """The polygons a FEMA scenario treats as flooded."""
    classes = flood_gdf.apply(zone_class, axis=1)
    return flood_gdf[classes.isin(SCENARIO_ZONES[scenario])]
