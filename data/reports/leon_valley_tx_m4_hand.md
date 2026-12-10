# M4: synthetic water-stage model (HAND) for Leon Valley, Texas, USA

> **SYNTHETIC screening scenario. Not a forecast, not calibrated to any storm, not authoritative.**

## What it is
HAND (Height Above Nearest Drainage) is, for every 2 m ground cell, its height above the stream cell its water
drains to. Choosing a stage *h* floods every cell with HAND <= *h*. It has no rainfall, discharge, channel capacity,
culverts, levees or timing; it is a screening surface for asking "what if the water were higher?", nothing more.

Method: Height Above Nearest Drainage from a Priority-Flood drainage tree (backend/crisisforge_core/scenario/hand.py). A cell floods at stage h when HAND <= h. No rainfall, discharge, channel capacity, culverts, levees or timing.

## Parameters
* Streams: upstream area >= 1.0 km^2, plus mapped creeks (OSM river/stream, not culverted) with >= 0.05 km^2 upstream
* Grid: EPSG:32614, 2.0 m cells, 4240 x 4146
* Map image: 4.0 m pixels in EPSG:3857, nearest-neighbour

## Fit to the FEMA 1% annual-chance zone
Domain: analysis area (city + buffer), cell by cell on the DEM grid. Reference: FEMA NFHL floodway + 1% annual-chance zones (via the Esri mirror).

| | Value |
|---|---|
| Best-matching stage | **3.5 m** |
| CSI (critical success index) | **0.554** |
| Hit rate (FEMA 1% cells reached) | 0.760 |
| False alarm ratio (flooded cells outside FEMA 1%) | 0.328 |

CSI = hits / (hits + false alarms + misses); 1 is a perfect match, 0 no overlap.

**Caveat:** The stage is chosen to match FEMA's zone; the stream threshold was chosen after comparing the settings in `sensitivity`. This is a calibration, not an independent validation.

Sensitivity to the stream threshold (each row at its own best stage):

| Stream threshold (km^2) | Best stage (m) | CSI | Hit rate | False alarm ratio |
|---|---|---|---|---|
| 0.5 | 3.1 | 0.466 | 0.725 | 0.434 |
| 1.0 | 3.5 | 0.554 | 0.760 | 0.328 |
| 2.59 | 3.6 | 0.570 | 0.729 | 0.277 |

## Flooded area inside the city by stage (synthetic)

| Stage (m) | Acres | Share of city |
|---|---|---|
| 0.5 | 28.3 | 1.3% |
| 1.0 | 39.1 | 1.8% |
| 2.0 | 72.1 | 3.2% |
| 3.5 | 239.4 | 10.8% |
| 5.0 | 375.1 | 16.9% |
| 10.0 | 736.3 | 33.2% |

## Data quality
* Cells whose drainage leaves the elevation data before meeting a stream (no HAND value, never flooded): 0.0% of the city, 3.4% of the analysis area.
* Pit cells lower than the stream they drain to, set to HAND 0: 92,876.

## Inputs and outputs (SHA-256)
* city_boundary_sha256: `d9a11e6784601187b4de0a347814ddefbe50d802887779be2f81606902c1144a`
* dem_3dep_sha256: `86bb1f54b0ce3ad68ff8ec83806d1d2c2e5537d0932572b54b49329d5f6440db`
* display_png_sha256: `401c09da1701bd749cb118784799b91fcff60de05fb167ab307cee8e6d53aaf5`
* flood_zones_sha256: `15506d51ad2a25fc89120b5f8e569ae7e34348a46a9f9c7217daef30bab8d725`
* hand_tif_sha256: `c531266ab5050830a5116b6c03e9caa7eb034dacdc13fbc42a31b76581faec5f`
* osm_basemap_sha256: `29b0a0ed771e828ee94020814b8c47fdeec807a1eed48c649784dfb33a8381c6`

Reproduce: `python scripts/build_hand.py` (same inputs -> byte-identical outputs).
