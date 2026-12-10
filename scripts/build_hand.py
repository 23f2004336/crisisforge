"""Build the SYNTHETIC HAND water-stage model (Scenario B) from the pinned DEM, and report how it compares with FEMA.

    python scripts/build_hand.py

Writes data/processed/<area>_hand.{tif,json} and <area>_hand_display.png, records the model in data/manifest.yaml
(provenance SYNTHETIC) and writes data/reports/<area>_m4_hand.md. Deterministic: re-running with the same inputs gives
byte-identical files.
"""

from __future__ import annotations

import sys
import time

from crisisforge_core.config import DEFAULT_AOI, MANIFEST_PATH, PROCESSED_DIR, REPORTS_DIR
from crisisforge_core.data.manifest import DatasetRecord, Manifest, now_utc
from crisisforge_core.data.process import gpkg_path
from crisisforge_core.scenario import model


def report(meta: dict, aoi) -> str:
    fit = meta["fit_to_fema_1pct"]
    best = fit["best"]
    q = meta["quality"]
    p = meta["params"]
    row = {r["stage_m"]: r for r in meta["area_curve"]}
    lines = [
        f"# M4: synthetic water-stage model (HAND) for {aoi.display_name}",
        "",
        f"> **{meta['label']}**",
        "",
        "## What it is",
        "HAND (Height Above Nearest Drainage) is, for every 2 m ground cell, its height above the stream cell its water",
        "drains to. Choosing a stage *h* floods every cell with HAND <= *h*. It has no rainfall, discharge, channel capacity,",
        "culverts, levees or timing; it is a screening surface for asking \"what if the water were higher?\", nothing more.",
        "",
        f"Method: {meta['method']}",
        "",
        "## Parameters",
        f"* Streams: upstream area >= {p['stream_threshold_km2']} km^2"
        + (f", plus mapped creeks (OSM river/stream, not culverted) with >= {p['channel_min_area_km2']} km^2 upstream"
           if p["mapped_channels"] else ""),
        f"* Grid: {meta['grid']['crs']}, {meta['grid']['cell_m']:.1f} m cells, {meta['grid']['width']} x {meta['grid']['height']}",
        f"* Map image: {p['display_resolution_m']} m pixels in EPSG:3857, nearest-neighbour",
        "",
        "## Fit to the FEMA 1% annual-chance zone",
        f"Domain: {fit['domain']}. Reference: {fit['reference']}.",
        "",
        "| | Value |",
        "|---|---|",
        f"| Best-matching stage | **{best['stage_m']:.1f} m** |",
        f"| CSI (critical success index) | **{best['csi']:.3f}** |",
        f"| Hit rate (FEMA 1% cells reached) | {best['hit_rate']:.3f} |",
        f"| False alarm ratio (flooded cells outside FEMA 1%) | {best['false_alarm_ratio']:.3f} |",
        "",
        "CSI = hits / (hits + false alarms + misses); 1 is a perfect match, 0 no overlap.",
        "",
        f"**Caveat:** {fit['caveat']}",
        "",
        "Sensitivity to the stream threshold (each row at its own best stage):",
        "",
        "| Stream threshold (km^2) | Best stage (m) | CSI | Hit rate | False alarm ratio |",
        "|---|---|---|---|---|",
    ]
    for s in fit["sensitivity"]:
        lines.append(f"| {s['stream_threshold_km2']} | {s['stage_m']:.1f} | {s['csi']:.3f} | {s['hit_rate']:.3f} | "
                     f"{s['false_alarm_ratio']:.3f} |")
    lines += [
        "",
        "## Flooded area inside the city by stage (synthetic)",
        "",
        "| Stage (m) | Acres | Share of city |",
        "|---|---|---|",
    ]
    for s in (0.5, 1.0, 2.0, best["stage_m"], 5.0, 10.0):
        r = row.get(round(s, 1))
        if r:
            lines.append(f"| {s:.1f} | {r['city_acres']:.1f} | {r['city_share']:.1%} |")
    lines += [
        "",
        "## Data quality",
        f"* Cells whose drainage leaves the elevation data before meeting a stream (no HAND value, never flooded): "
        f"{q['undetermined_share_city']:.1%} of the city, {q['undetermined_share_analysis_area']:.1%} of the analysis area.",
        f"* Pit cells lower than the stream they drain to, set to HAND 0: {q['pit_cells_set_to_zero']:,}.",
        "",
        "## Inputs and outputs (SHA-256)",
    ]
    for k, v in sorted({**meta["inputs"], **meta["outputs"]}.items()):
        lines.append(f"* {k}: `{v}`")
    lines += ["", "Reproduce: `python scripts/build_hand.py` (same inputs -> byte-identical outputs).", ""]
    return "\n".join(lines)


def main() -> int:
    aoi = DEFAULT_AOI
    manifest = Manifest.load(MANIFEST_PATH, aoi.area_id)
    for key in ("dem_3dep", "flood_zones", "analysis_geopackage"):
        if key not in manifest.records:
            print(f"missing {key}: run scripts/fetch_data.py first", file=sys.stderr)
            return 1
    inputs = {f"{k}_sha256": manifest.records[k].sha256 for k in ("dem_3dep", "flood_zones", "city_boundary", "osm_basemap")
              if k in manifest.records}
    paths = model.ModelPaths.for_area(PROCESSED_DIR, aoi.area_id)
    started = time.monotonic()
    meta = model.build(manifest.abs_path("dem_3dep"), gpkg_path(aoi), paths, inputs)
    print(f"built in {time.monotonic() - started:.0f}s: {paths.tif.name}, {paths.png.name}, {paths.meta.name}")
    manifest.add(DatasetRecord(
        key="hand_model", title="Synthetic water-stage model (HAND), Scenario B", provenance="SYNTHETIC",
        publisher="CrisisForge (computed)", source_url="scripts/build_hand.py",
        licence="Derived from USGS 3DEP (public domain) and OSM waterways (ODbL).",
        path=paths.tif.relative_to(paths.tif.parents[1]).as_posix(), sha256=meta["outputs"]["hand_tif_sha256"],
        retrieved_at=now_utc(), request={"params": meta["params"], "algorithm": meta["algorithm"]},
        notes=[meta["label"], f"display PNG sha256 {meta['outputs']['display_png_sha256']}"],
    ))
    manifest.save()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORTS_DIR / f"{aoi.area_id}_m4_hand.md"
    out.write_text(report(meta, aoi), encoding="utf-8")
    best = meta["fit_to_fema_1pct"]["best"]
    print(f"fit to FEMA 1%: stage {best['stage_m']:.1f} m, CSI {best['csi']:.3f}; report {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
