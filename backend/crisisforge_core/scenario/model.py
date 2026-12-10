"""Build and load the HAND scenario model (Scenario B, SYNTHETIC) for an area.

`build` turns the pinned DEM + mapped creeks into three files next to the analysis GeoPackage:
  <area>_hand.tif           HAND in metres on the DEM grid (UTM), NaN outside the analysis area or undetermined
  <area>_hand_display.png   the same, resampled to Web Mercator for the map, one byte per pixel (see ENCODING)
  <area>_hand.json          parameters, input/output SHA-256, flooded-area curve, fit to FEMA 1%, sensitivity table

Everything here is deterministic: the same inputs and parameters give byte-identical .tif/.png and the same numbers.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import rasterize
from rasterio.transform import array_bounds
from rasterio.warp import Resampling, calculate_default_transform, reproject

from crisisforge_core.scenario import fema
from crisisforge_core.scenario import hand as hand_mod

SQM_PER_ACRE = 4046.8564224
LABEL = "SYNTHETIC screening scenario. Not a forecast, not calibrated to any storm, not authoritative."
ENCODING = {
    "step_m": 0.05,     # pixel value v (0..250) = ceil(HAND / 0.05): HAND in ((v-1)*0.05, v*0.05], 0 means HAND == 0
    "max_code": 250,    # HAND above 12.5 m
    "above": 251,
    "undetermined": 254,  # drains off the DEM edge without meeting a stream
    "outside": 255,     # outside the analysis area
    "rule": "flooded at stage h (a multiple of 0.05 m) iff value <= round(h / 0.05); value = ceil((HAND - 1e-6) / 0.05)",
}


@dataclass(frozen=True)
class HandParams:
    stream_threshold_km2: float = 1.0      # upstream area that makes a cell a stream
    mapped_channels: bool = True           # also treat mapped creeks (OSM river/stream, not culverted) as streams
    channel_min_area_km2: float = 0.05     # ...where at least this much drains through them
    display_resolution_m: float = 4.0      # ground size of a map-image pixel
    stage_max_m: float = 10.0
    stage_step_m: float = 0.1
    sensitivity_thresholds_km2: tuple = (0.5, 1.0, 2.59)


@dataclass
class ModelPaths:
    tif: Path
    png: Path
    meta: Path

    @classmethod
    def for_area(cls, directory: Path, area_id: str) -> "ModelPaths":
        return cls(directory / f"{area_id}_hand.tif", directory / f"{area_id}_hand_display.png",
                   directory / f"{area_id}_hand.json")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _mask(gdf: gpd.GeoDataFrame, shape, transform, crs, all_touched=False) -> np.ndarray:
    gdf = gdf.to_crs(crs)
    shapes = [(g, 1) for g in gdf.geometry if g is not None and not g.is_empty]
    if not shapes:
        return np.zeros(shape, dtype=bool)
    return rasterize(shapes, out_shape=shape, transform=transform, fill=0, all_touched=all_touched,
                     dtype="uint8").astype(bool)


def mapped_channels(gpkg: Path) -> gpd.GeoDataFrame | None:
    import pyogrio

    if "waterways" not in {name for name, _ in pyogrio.list_layers(gpkg)}:
        return None
    ww = gpd.read_file(gpkg, layer="waterways")
    keep = ww["waterway"].isin(["river", "stream"])
    if "tunnel" in ww:
        keep &= ww["tunnel"].isna()
    return ww[keep]


def stage_values(params: HandParams) -> np.ndarray:
    n = int(round(params.stage_max_m / params.stage_step_m))
    return np.round(np.arange(n + 1) * params.stage_step_m, 6)


def _counts_at(sorted_values: np.ndarray, stages: np.ndarray) -> np.ndarray:
    return np.searchsorted(sorted_values.astype(np.float64), stages + hand_mod.EPS_M, side="right")


def fit_curve(hand: np.ndarray, reference: np.ndarray, domain: np.ndarray, stages: np.ndarray) -> list[dict]:
    """Agreement between HAND <= h and a reference flooded area, cell by cell, for every stage h.

    CSI (critical success index) = hits / (hits + false alarms + misses): 1 is a perfect match, 0 no overlap.
    """
    finite = np.isfinite(hand)
    ref = reference & domain
    tp = _counts_at(np.sort(hand[ref & finite]), stages)
    fp = _counts_at(np.sort(hand[~reference & domain & finite]), stages)
    total_ref = int(ref.sum())
    rows = []
    for s, a, b in zip(stages, tp, fp):
        fn = total_ref - int(a)
        denom = int(a) + int(b) + fn
        rows.append({"stage_m": float(s), "csi": round(int(a) / denom, 4) if denom else 0.0,
                     "hit_rate": round(int(a) / total_ref, 4) if total_ref else 0.0,
                     "false_alarm_ratio": round(int(b) / (int(a) + int(b)), 4) if (a + b) else 0.0})
    return rows


def area_curve(hand: np.ndarray, masks: dict[str, np.ndarray], stages: np.ndarray, cell_area: float) -> list[dict]:
    sorted_by = {k: np.sort(hand[m & np.isfinite(hand)]) for k, m in masks.items()}
    totals = {k: float(m.sum() * cell_area) for k, m in masks.items()}
    rows = []
    for i, s in enumerate(stages):
        row = {"stage_m": float(s)}
        for k, values in sorted_by.items():
            m2 = float(_counts_at(values, stages[i:i + 1])[0] * cell_area)
            row[f"{k}_acres"] = round(m2 / SQM_PER_ACRE, 1)
            row[f"{k}_share"] = round(m2 / totals[k], 4) if totals[k] else 0.0
        rows.append(row)
    return rows


def encode_display(hand: np.ndarray, inside: np.ndarray) -> np.ndarray:
    step = ENCODING["step_m"]
    code = np.full(hand.shape, ENCODING["outside"], dtype=np.uint8)
    finite = np.isfinite(hand) & inside
    with np.errstate(invalid="ignore"):  # float64 throughout: code <= k exactly when HAND <= k*step + EPS_M
        v = np.ceil((np.where(finite, hand, 0).astype(np.float64) - hand_mod.EPS_M) / step)
    v = np.clip(v, 0, ENCODING["above"])
    code[finite] = np.where(v[finite] > ENCODING["max_code"], ENCODING["above"], v[finite]).astype(np.uint8)
    code[inside & ~np.isfinite(hand)] = ENCODING["undetermined"]
    return code


def display_raster(hand: np.ndarray, inside: np.ndarray, transform, crs, resolution_m: float):
    """Warp HAND to Web Mercator (what MapLibre draws an image in) and encode it, nearest-neighbour."""
    h, w = hand.shape
    left, bottom, right, top = array_bounds(h, w, transform)
    lat = rasterio.warp.transform_bounds(crs, "EPSG:4326", left, bottom, right, top)
    mid_lat = (lat[1] + lat[3]) / 2
    res_merc = resolution_m / math.cos(math.radians(mid_lat))  # Mercator metres per ground metre at this latitude
    dst_t, dw, dh = calculate_default_transform(crs, "EPSG:3857", w, h, left, bottom, right, top, resolution=res_merc)
    src = encode_display(hand, inside)
    dst = np.full((dh, dw), ENCODING["outside"], dtype=np.uint8)
    reproject(src, dst, src_transform=transform, src_crs=crs, dst_transform=dst_t, dst_crs="EPSG:3857",
              resampling=Resampling.nearest, src_nodata=ENCODING["outside"], dst_nodata=ENCODING["outside"])
    # src_nodata must be set: otherwise GDAL nudges real 255 pixels to 254 so they are not mistaken for nodata
    l, b, r, t = array_bounds(dh, dw, dst_t)
    to_ll = lambda x, y: rasterio.warp.transform("EPSG:3857", "EPSG:4326", [x], [y])  # noqa: E731
    (west,), (north,) = to_ll(l, t)
    (east,), (south,) = to_ll(r, b)
    coords = [[west, north], [east, north], [east, south], [west, south]]
    return dst, dst_t, [[round(x, 8), round(y, 8)] for x, y in coords]


def png_bytes(code: np.ndarray) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.fromarray(code).save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def build(dem_path: Path, gpkg: Path, out: ModelPaths, inputs: dict[str, str], params: HandParams = HandParams(),
          log=print) -> dict:
    with rasterio.open(dem_path) as src:
        dem = src.read(1).astype(np.float32)
        if src.nodata is not None:
            dem[dem == src.nodata] = np.nan
        transform, crs, shape = src.transform, src.crs, src.shape
    cell_area = abs(transform.a * transform.e)
    area_gdf = gpd.read_file(gpkg, layer="analysis_area")
    inside = _mask(area_gdf, shape, transform, crs)
    city = _mask(gpd.read_file(gpkg, layer="city_boundary"), shape, transform, crs)
    flood = gpd.read_file(gpkg, layer="flood_zones")
    fema_1pct = _mask(fema.scenario_zones(flood, "fema_1pct"), shape, transform, crs)
    channels = mapped_channels(gpkg) if params.mapped_channels else None
    channel_mask = _mask(channels, shape, transform, crs, all_touched=True) if channels is not None else None
    stages = stage_values(params)

    def run(threshold_km2: float):
        return hand_mod.compute(dem, cell_area, threshold_km2 * 1e6, channel_mask=channel_mask,
                                channel_min_area_m2=params.channel_min_area_km2 * 1e6)

    log(f"HAND on {shape[1]}x{shape[0]} cells of {math.sqrt(cell_area):.1f} m")
    result = run(params.stream_threshold_km2)
    hand = np.where(inside, result.hand, np.nan).astype(np.float32)

    fit = fit_curve(hand, fema_1pct, inside, stages)
    best = max(fit, key=lambda r: (r["csi"], -r["stage_m"]))
    sensitivity = []
    for thr in params.sensitivity_thresholds_km2:
        alt = result if thr == params.stream_threshold_km2 else run(thr)
        alt_hand = np.where(inside, alt.hand, np.nan)
        b = max(fit_curve(alt_hand, fema_1pct, inside, stages), key=lambda r: (r["csi"], -r["stage_m"]))
        sensitivity.append({"stream_threshold_km2": thr, **b})

    profile = {"driver": "GTiff", "height": shape[0], "width": shape[1], "count": 1, "dtype": "float32", "crs": crs,
               "transform": transform, "nodata": np.nan, "compress": "deflate", "predictor": 3, "tiled": True}
    out.tif.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(out.tif, "w", **profile) as dst:
        dst.update_tags(CRISISFORGE_PROVENANCE="SYNTHETIC", CRISISFORGE_LABEL=LABEL,
                        CRISISFORGE_ALGORITHM=hand_mod.ALGORITHM_VERSION)
        dst.write(hand, 1)
    code, display_t, corners = display_raster(hand, inside, transform, crs, params.display_resolution_m)
    out.png.write_bytes(png_bytes(code))

    valid_inside = inside & np.isfinite(dem)
    meta = {
        "provenance": "SYNTHETIC",
        "label": LABEL,
        "algorithm": hand_mod.ALGORITHM_VERSION,
        "method": ("Height Above Nearest Drainage from a Priority-Flood drainage tree (backend/crisisforge_core/"
                   "scenario/hand.py). A cell floods at stage h when HAND <= h. No rainfall, discharge, channel "
                   "capacity, culverts, levees or timing."),
        "params": asdict(params),
        "inputs": inputs,
        "outputs": {"hand_tif_sha256": sha256_file(out.tif), "display_png_sha256": sha256_file(out.png)},
        "grid": {"crs": str(crs), "cell_m": math.sqrt(cell_area), "width": shape[1], "height": shape[0],
                 "transform": list(transform)[:6]},
        "display": {"crs": "EPSG:3857", "width": int(code.shape[1]), "height": int(code.shape[0]),
                    "coordinates": corners, "transform": list(display_t)[:6], "encoding": ENCODING},
        "quality": {
            "analysis_area_cells": int(valid_inside.sum()),
            "undetermined_share_analysis_area": round(float((inside & ~np.isfinite(result.hand)).sum()) / max(1, int(inside.sum())), 4),
            "undetermined_share_city": round(float((city & ~np.isfinite(result.hand)).sum()) / max(1, int(city.sum())), 4),
            "pit_cells_set_to_zero": result.negative_clipped,
            "stream_share_analysis_area": round(float((result.stream & inside).sum()) / max(1, int(inside.sum())), 5),
        },
        "fit_to_fema_1pct": {
            "domain": "analysis area (city + buffer), cell by cell on the DEM grid",
            "reference": "FEMA NFHL floodway + 1% annual-chance zones (via the Esri mirror)",
            "best": best,
            "curve": fit,
            "caveat": ("The stage is chosen to match FEMA's zone; the stream threshold was chosen after comparing the "
                       "settings in `sensitivity`. This is a calibration, not an independent validation."),
            "sensitivity": sensitivity,
        },
        "area_curve": area_curve(hand, {"city": city, "analysis_area": inside}, stages, cell_area),
    }
    out.meta.write_text(json.dumps(meta, indent=1, sort_keys=True), encoding="utf-8")
    return meta


@dataclass
class LoadedModel:
    meta: dict
    paths: ModelPaths
    _hand: np.ndarray | None = field(default=None, repr=False)
    _transform: object = None
    _crs: object = None

    def hand_at(self, lon: float, lat: float) -> float | None:
        """HAND at a point (nearest DEM cell). None outside the grid, the analysis area, or where undetermined."""
        if self._hand is None:
            with rasterio.open(self.paths.tif) as src:
                self._hand, self._transform, self._crs = src.read(1), src.transform, src.crs
        (x,), (y,) = rasterio.warp.transform("EPSG:4326", self._crs, [lon], [lat])
        row, col = rasterio.transform.rowcol(self._transform, x, y)
        if not (0 <= row < self._hand.shape[0] and 0 <= col < self._hand.shape[1]):
            return None
        v = float(self._hand[row, col])
        return round(v, 3) if math.isfinite(v) else None


def load(paths: ModelPaths) -> LoadedModel | None:
    if not (paths.meta.exists() and paths.tif.exists() and paths.png.exists()):
        return None
    return LoadedModel(meta=json.loads(paths.meta.read_text(encoding="utf-8")), paths=paths)
