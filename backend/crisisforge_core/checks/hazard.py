"""A run's hazard as polygons in the area's metre CRS, for either scenario kind.

Scenario A (FEMA) uses the zone polygons for its classes. Scenario B (synthetic) turns HAND <= stage into polygons on
the 2 m grid. Both give the same object, so every check measures them the same way, and both can be perturbed for the
robustness test: grown or shrunk by a distance, and (synthetic only) re-cut at a different stage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import shape

from crisisforge_core.scenario import fema
from crisisforge_core.scenario import hand as hand_mod


@dataclass
class Hazard:
    kind: str                       # fema_1pct | fema_0_2pct | synthetic_hand
    geometry: object                # shapely (Multi)Polygon in the measure CRS
    crs: str
    stage_m: float | None = None
    description: str = ""
    _raster: tuple | None = field(default=None, repr=False)   # (hand array, transform) for re-cutting synthetic stages

    @property
    def provenance(self) -> str:
        return "SYNTHETIC" if self.kind == "synthetic_hand" else "AUTHORITATIVE_MIRROR"

    @cached_property
    def prepared(self):
        shapely.prepare(self.geometry)
        return self.geometry

    def buffered(self, metres: float) -> "Hazard":
        g = self.geometry.buffer(metres, quad_segs=4) if metres else self.geometry
        return Hazard(self.kind, g, self.crs, self.stage_m, f"{self.description}, {metres:+g} m", self._raster)

    def at_stage(self, stage_m: float) -> "Hazard":
        if self._raster is None:
            raise ValueError("only a synthetic hazard has a stage")
        hand, transform = self._raster
        return synthetic_from_raster(hand, transform, self.crs, max(0.0, stage_m))

    def window(self, geom, margin_m: float) -> "Hazard":
        """The hazard clipped to a box around `geom`, so the robustness variants of a single facility take
        milliseconds instead of re-buffering the whole city. Results inside the box are unchanged as long as the
        margin exceeds every perturbation distance (the box edge is the only new boundary)."""
        minx, miny, maxx, maxy = geom.bounds
        box = shapely.box(minx - margin_m, miny - margin_m, maxx + margin_m, maxy + margin_m)
        raster = None
        if self._raster is not None:
            from rasterio.windows import from_bounds

            hand, transform = self._raster
            win = from_bounds(*box.bounds, transform=transform).round_offsets().round_lengths()
            r0, c0 = max(0, int(win.row_off)), max(0, int(win.col_off))
            r1, c1 = min(hand.shape[0], r0 + int(win.height) + 1), min(hand.shape[1], c0 + int(win.width) + 1)
            raster = (hand[r0:r1, c0:c1], transform @ transform.translation(c0, r0))
        return Hazard(self.kind, self.geometry.intersection(box), self.crs, self.stage_m, self.description, raster)

    def overlap(self, geom) -> tuple[float, float]:
        """(area inside the hazard in m^2, share of the geometry's area)"""
        inter = self.geometry.intersection(geom)
        a = inter.area
        return a, (a / geom.area if geom.area else 0.0)

    def distance(self, geom) -> float:
        if self.geometry.is_empty:
            return float("inf")
        return 0.0 if self.prepared.intersects(geom) else float(self.geometry.distance(geom))


def fema_hazard(gpkg, kind: str, crs: str) -> Hazard:
    flood = gpd.read_file(gpkg, layer="flood_zones").to_crs(crs)
    zones = fema.scenario_zones(flood, kind)
    geom = shapely.union_all(shapely.make_valid(zones.geometry.values))
    label = {"fema_1pct": "FEMA floodway + 1% annual-chance zones", "fema_0_2pct": "FEMA floodway + 1% + 0.2% zones"}[kind]
    return Hazard(kind, geom, crs, None, label)


def synthetic_from_raster(hand: np.ndarray, transform, crs: str, stage_m: float) -> Hazard:
    from rasterio.features import shapes

    wet = hand_mod.flooded(hand, stage_m).astype("uint8")
    polys = [shape(g) for g, _ in shapes(wet, mask=wet.astype(bool), transform=transform, connectivity=8)]
    geom = shapely.union_all(polys) if polys else shapely.Polygon()
    return Hazard("synthetic_hand", geom, crs, round(stage_m, 2), f"synthetic water stage {stage_m:.2f} m (HAND <= stage)",
                  (hand, transform))


def synthetic_hazard(hand_tif, stage_m: float) -> Hazard:
    import rasterio

    with rasterio.open(hand_tif) as src:
        return synthetic_from_raster(src.read(1), src.transform, str(src.crs), stage_m)
