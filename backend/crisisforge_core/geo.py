"""Small geometry helpers with guard rails.

Rule: never measure lengths or areas in longitude/latitude degrees. Every measurement goes through
``to_measure_crs``, which refuses geographic coordinate systems.
"""

from __future__ import annotations

import geopandas as gpd
from pyproj import CRS

SQ_M_PER_ACRE = 4046.8564224  # international acre, exact


class CRSError(ValueError):
    pass


def require_projected(crs) -> CRS:
    crs = CRS.from_user_input(crs)
    if not crs.is_projected:
        raise CRSError(f"{crs.to_string()} is geographic (degrees); use a metre-based projected CRS to measure")
    units = {axis.unit_name for axis in crs.axis_info}
    if units != {"metre"}:
        raise CRSError(f"{crs.to_string()} uses units {units}, expected metres")
    return crs


def to_measure_crs(gdf: gpd.GeoDataFrame, measure_crs: str) -> gpd.GeoDataFrame:
    if gdf.crs is None:
        raise CRSError("GeoDataFrame has no CRS; refusing to guess")
    return gdf.to_crs(require_projected(measure_crs))


def sq_m_to_acres(area_m2: float) -> float:
    return area_m2 / SQ_M_PER_ACRE


def area_acres(gdf: gpd.GeoDataFrame, measure_crs: str) -> float:
    """Area of the union of all geometries (overlaps counted once), in acres."""
    if gdf.empty:
        return 0.0
    projected = to_measure_crs(gdf, measure_crs)
    return sq_m_to_acres(projected.geometry.union_all().area)
