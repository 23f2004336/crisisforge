"""Fetchers for every Milestone-0 dataset.

Each fetcher downloads raw bytes into data/raw/, fingerprints them, records a manifest entry
(publisher, licence, exact request, SHA-256) and returns the path. Processing into the analysis
GeoPackage happens in ``crisisforge_core.data.process``.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import geopandas as gpd
import requests
from pypdf import PdfReader
from shapely.geometry import Polygon, mapping, shape
from shapely.ops import unary_union

from crisisforge_core.config import DATA_DIR, RAW_DIR, AreaOfInterest
from crisisforge_core.data.http import download, is_reachable, sha256_file
from crisisforge_core.data.manifest import DatasetRecord, Manifest, now_utc

TIGERWEB_PLACES = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/MapServer"
TIGERWEB_PLACES_LAYER = 4  # "Incorporated Places" in the current-vintage group (verified 2026-12-09)
FEMA_NFHL = "https://hazards.fema.gov/arcgis/rest/services/public/NFHL/MapServer"
ESRI_FLOOD_MIRROR = (
    "https://services.arcgis.com/P3ePLMYs2RVChkJx/ArcGIS/rest/services/"
    "USA_Flood_Hazard_Reduced_Set_gdb/FeatureServer/0"
)
ESRI_FLOOD_MIRROR_ITEM = "https://www.arcgis.com/home/item.html?id=2b245b7f816044d7a779a61a5844be23"
TIGER2020_BLOCKS = "https://www2.census.gov/geo/tiger/TIGER2020/TABBLOCK20/tl_2020_{state}_tabblock20.zip"
TIGERWEB_BLOCKS = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Tracts_Blocks/MapServer"
TIGERWEB_BLOCKS_2020_LAYER = 12  # group "Census 2020" > "Census Blocks" (verified 2026-12-09)
USGS_3DEP_IMAGESERVER = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer"
TNM_PRODUCTS = "https://tnmaccess.nationalmap.gov/api/v1/products"


def _rel(path: Path) -> str:
    return path.relative_to(DATA_DIR).as_posix()


# --------------------------------------------------------------------------------------------- plan
def fetch_plan(session: requests.Session, aoi: AreaOfInterest, manifest: Manifest) -> Path:
    dest = RAW_DIR / "plan" / f"{aoi.area_id}_ferp.pdf"
    digest = download(session, aoi.plan_url, dest)
    reader = PdfReader(dest)
    text_pages = sum(1 for page in reader.pages if (page.extract_text() or "").strip())
    manifest.add(DatasetRecord(
        key="plan_pdf",
        title="Leon Valley Flood Emergency Response Plan (FERP) v3.2 (2025)",
        provenance="PLAN_STATED",
        publisher="City of Leon Valley, Texas",
        source_url=aoi.plan_url,
        licence="Public municipal document. Not redistributed: fetched from the publisher and pinned by SHA-256.",
        path=_rel(dest), sha256=digest, retrieved_at=now_utc(),
        notes=[f"{len(reader.pages)} pages; {text_pages} with a text layer",
               "Contains officials' names and contact details: redact in screenshots and demos."],
    ))
    return dest


# ----------------------------------------------------------------------------------------- boundary
def fetch_city_boundary(session: requests.Session, aoi: AreaOfInterest, manifest: Manifest) -> Path:
    url = f"{TIGERWEB_PLACES}/{TIGERWEB_PLACES_LAYER}/query"
    params = {
        "where": f"BASENAME='{aoi.place_name}' AND STATE='{aoi.state_fips}'",  # NAME is "Leon Valley city"
        "outFields": "NAME,BASENAME,GEOID,STATE,PLACE,FUNCSTAT,AREALAND,AREAWATER,LSADC",
        "returnGeometry": "true", "outSR": "4326", "f": "geojson",
    }
    resp = session.get(url, params=params, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    if len(data.get("features", [])) != 1:
        raise RuntimeError(f"expected exactly one place named {aoi.place_name!r}, got {len(data.get('features', []))}")
    layer_info = session.get(f"{TIGERWEB_PLACES}/{TIGERWEB_PLACES_LAYER}", params={"f": "json"}, timeout=60).json()
    dest = RAW_DIR / "boundary" / f"{aoi.area_id}_city_boundary.geojson"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    manifest.add(DatasetRecord(
        key="city_boundary",
        title=f"Census TIGERweb incorporated place boundary: {aoi.place_name}",
        provenance="AUTHORITATIVE",
        publisher="U.S. Census Bureau (TIGERweb)",
        source_url=url,
        licence="U.S. federal government work (17 U.S.C. 105); no copyright in the U.S.",
        path=_rel(dest), sha256=sha256_file(dest), retrieved_at=now_utc(),
        request={"layer_id": TIGERWEB_PLACES_LAYER, "layer_name": layer_info.get("name"),
                 "parent_group": (layer_info.get("parentLayer") or {}).get("name"), **params},
        notes=["Boundary vintage is the TIGERweb current-vintage group; may differ from the city's own GIS."],
    ))
    return dest


def build_aoi_polygon(boundary_path: Path, aoi: AreaOfInterest) -> gpd.GeoDataFrame:
    """Analysis area = city boundary buffered by ``aoi.buffer_m`` metres (computed in the metre CRS)."""
    city = gpd.read_file(boundary_path).to_crs(aoi.measure_crs)
    buffered = city.geometry.union_all().buffer(aoi.buffer_m)
    return gpd.GeoDataFrame({"area_id": [aoi.area_id], "buffer_m": [aoi.buffer_m]},
                            geometry=[buffered], crs=aoi.measure_crs).to_crs("EPSG:4326")


# -------------------------------------------------------------------------------------- flood zones
def _esri_rings_to_geom(rings: list) -> Polygon | None:
    """Convert Esri JSON polygon rings (outer rings clockwise, holes counter-clockwise) to shapely."""
    shells, holes = [], []
    for ring in rings:
        poly = Polygon(ring)
        if not poly.is_valid:
            poly = poly.buffer(0)
        signed = sum((x2 - x1) * (y2 + y1) for (x1, y1), (x2, y2) in zip(ring, ring[1:]))
        (shells if signed > 0 else holes).append(poly)  # clockwise => positive in this formula
    if not shells:
        return None
    geom = unary_union(shells)
    if holes:
        geom = geom.difference(unary_union(holes))
    return geom


def _query_features_paged(session: requests.Session, layer_url: str, bbox: tuple, page_size: int) -> list[dict]:
    """Envelope query with stable paging. Prefers GeoJSON; falls back to Esri JSON conversion."""
    features: list[dict] = []
    offset = 0
    while True:
        params = {
            "where": "1=1", "geometry": ",".join(f"{v:.7f}" for v in bbox),
            "geometryType": "esriGeometryEnvelope", "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects", "outFields": "*", "outSR": "4326",
            "returnGeometry": "true", "orderByFields": "OBJECTID", "resultOffset": offset,
            "resultRecordCount": page_size, "f": "geojson",
        }
        resp = session.get(f"{layer_url}/query", params=params, timeout=180)
        resp.raise_for_status()
        data = resp.json()
        if data.get("type") == "FeatureCollection":
            batch = data.get("features", [])
            more = bool(data.get("exceededTransferLimit") or (data.get("properties") or {}).get("exceededTransferLimit"))
        else:  # Esri JSON
            params["f"] = "json"
            data = session.get(f"{layer_url}/query", params=params, timeout=180).json()
            batch = []
            for feat in data.get("features", []):
                geom = _esri_rings_to_geom(feat["geometry"]["rings"])
                if geom is not None:
                    batch.append({"type": "Feature", "properties": feat["attributes"], "geometry": mapping(geom)})
            more = bool(data.get("exceededTransferLimit"))
        features.extend(batch)
        if not batch or not more:
            return features
        offset += len(batch)


def fetch_flood_zones(session: requests.Session, aoi: AreaOfInterest, manifest: Manifest,
                      aoi_gdf: gpd.GeoDataFrame) -> Path:
    bbox = tuple(aoi_gdf.total_bounds)
    ok, detail = is_reachable(session, f"{FEMA_NFHL}?f=json")
    manifest.log_access("FEMA NFHL", FEMA_NFHL, ok, detail)
    if ok:
        service = session.get(FEMA_NFHL, params={"f": "json"}, timeout=60).json()
        layer_id = next(lyr["id"] for lyr in service["layers"] if lyr["name"].strip().lower() == "flood hazard zones")
        layer_url = f"{FEMA_NFHL}/{layer_id}"
        features = _query_features_paged(session, layer_url, bbox, page_size=1000)
        source_key, provenance, publisher = "fema_nfhl", "AUTHORITATIVE", "FEMA National Flood Hazard Layer"
        licence = "U.S. federal government work (17 U.S.C. 105); no copyright in the U.S."
        notes = ["Live NFHL query; regulatory flood zones, not an event forecast or a depth map."]
    else:
        layer_url = ESRI_FLOOD_MIRROR
        features = _query_features_paged(session, layer_url, bbox, page_size=250)
        source_key, provenance = "esri_nfhl_mirror", "AUTHORITATIVE_MIRROR"
        publisher = "Esri Living Atlas 'USA Flood Hazard Areas' (derived from FEMA NFHL S_Fld_Haz_Ar, 2025-05-07)"
        licence = ("Underlying FEMA data: U.S. federal government work. This hosted copy: Esri Master License "
                   "Agreement terms of use. Not redistributed; fetched per user.")
        notes = [
            f"FEMA NFHL was unreachable from this network ({detail}); mirror used instead.",
            f"Mirror item: {ESRI_FLOOD_MIRROR_ITEM}",
            "Mirror is a reduced set: zones 'Area Not Included', 'Open Water', 'D', 'NP' and "
            "Zone X 'Area of Minimal Flood Hazard' were removed by Esri.",
            "Mirror snapshot date 2025-05-07; FEMA may have issued later revisions (LOMRs) for this area.",
            "Mirror is in Esri 'mature support' (retiring Dec 2027).",
            "Re-run from a network that can reach hazards.fema.gov to use the primary source.",
        ]
    if not features:
        raise RuntimeError("flood-zone query returned no features for the analysis area")
    dest = RAW_DIR / "flood" / f"{aoi.area_id}_{source_key}_flood_zones.geojson"
    dest.parent.mkdir(parents=True, exist_ok=True)
    features.sort(key=lambda f: (f["properties"].get("OBJECTID") or 0))
    dest.write_text(json.dumps({"type": "FeatureCollection", "features": features}, sort_keys=True), encoding="utf-8")
    manifest.add(DatasetRecord(
        key="flood_zones", title="FEMA flood hazard zones (S_Fld_Haz_Ar)", provenance=provenance,
        publisher=publisher, source_url=layer_url, licence=licence,
        path=_rel(dest), sha256=sha256_file(dest), retrieved_at=now_utc(),
        request={"bbox_wgs84": [round(v, 7) for v in bbox], "spatialRel": "intersects"},
        notes=notes + [f"{len(features)} polygons intersect the analysis-area bounding box"],
    ))
    return dest


# ---------------------------------------------------------------------------------- census blocks
def fetch_census_blocks(session: requests.Session, aoi: AreaOfInterest, manifest: Manifest,
                        aoi_gdf: gpd.GeoDataFrame) -> Path:
    """2020 Census blocks with POP100/HU100 for the analysis area, from TIGERweb.

    The TIGER/Line 2020 block file is published per state (Texas: ~746 MB), so the TIGERweb
    'Census 2020 > Census Blocks' layer is queried by bounding box instead.
    """
    layer_url = f"{TIGERWEB_BLOCKS}/{TIGERWEB_BLOCKS_2020_LAYER}"
    layer = session.get(layer_url, params={"f": "json"}, timeout=60).json()
    if (layer.get("parentLayer") or {}).get("name") != "Census 2020":
        raise RuntimeError(f"layer {TIGERWEB_BLOCKS_2020_LAYER} is not the Census 2020 block layer: {layer.get('name')}")
    features = _query_features_paged(session, layer_url, tuple(aoi_gdf.total_bounds), page_size=2000)
    if not features:
        raise RuntimeError("no census blocks returned")
    features.sort(key=lambda f: f["properties"].get("GEOID") or "")
    dest = RAW_DIR / "census" / f"{aoi.area_id}_census2020_blocks.geojson"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"type": "FeatureCollection", "features": features}, sort_keys=True), encoding="utf-8")
    manifest.add(DatasetRecord(
        key="census_blocks_2020",
        title="2020 Census tabulation blocks with POP100 / HU100 (TIGERweb)",
        provenance="AUTHORITATIVE", publisher="U.S. Census Bureau (TIGERweb)",
        source_url=layer_url, licence="U.S. federal government work (17 U.S.C. 105); no copyright in the U.S.",
        path=_rel(dest), sha256=sha256_file(dest), retrieved_at=now_utc(),
        request={"layer_id": TIGERWEB_BLOCKS_2020_LAYER, "bbox_wgs84": [round(float(v), 7) for v in aoi_gdf.total_bounds]},
        notes=[f"{len(features)} blocks intersect the analysis-area bounding box",
               "POP100 = 2020 Census total population; HU100 = housing units (P.L. 94-171).",
               f"Equivalent bulk file: {TIGER2020_BLOCKS.format(state=aoi.state_fips)} (statewide)."],
    ))
    return dest


# ------------------------------------------------------------------------------------- elevation
def fetch_dem(session: requests.Session, aoi: AreaOfInterest, manifest: Manifest,
              aoi_gdf: gpd.GeoDataFrame, resolution_m: float = 2.0, tile_px: int = 1500) -> Path:
    """Export a clipped 3DEP elevation raster in the metre CRS from the USGS ImageServer."""
    minx, miny, maxx, maxy = aoi_gdf.to_crs(aoi.measure_crs).total_bounds
    snap = lambda v, f: f(v / resolution_m) * resolution_m  # noqa: E731 - align to the pixel grid
    minx, miny, maxx, maxy = snap(minx, math.floor), snap(miny, math.floor), snap(maxx, math.ceil), snap(maxy, math.ceil)
    epsg = aoi.measure_crs.split(":")[1]
    base = {"bboxSR": epsg, "imageSR": epsg, "format": "tiff", "pixelType": "F32", "noData": "-9999",
            "noDataInterpretation": "esriNoDataMatchAny", "interpolation": "RSP_BilinearInterpolation", "f": "image"}
    # The service times out (HTTP 504) on one ~4000 px export, so request a grid of tiles and mosaic them.
    tile_m = tile_px * resolution_m
    tile_dir = RAW_DIR / "dem" / "tiles"
    tile_paths, tile_hashes = [], {}
    y = miny
    while y < maxy:
        x = minx
        while x < maxx:
            x1, y1 = min(x + tile_m, maxx), min(y + tile_m, maxy)
            w, h = int(round((x1 - x) / resolution_m)), int(round((y1 - y) / resolution_m))
            path = tile_dir / f"{aoi.area_id}_{resolution_m:g}m_{int(x)}_{int(y)}.tif"
            params = {**base, "bbox": f"{x},{y},{x1},{y1}", "size": f"{w},{h}"}
            download(session, f"{USGS_3DEP_IMAGESERVER}/exportImage", path, params=params, timeout=600)
            _ensure_georeferenced(path, (x, y, x1, y1), w, h, aoi.measure_crs)
            tile_paths.append(path)
            tile_hashes[path.name] = sha256_file(path)
            x = x1
        y = y1
    dest = RAW_DIR / "dem" / f"{aoi.area_id}_3dep_{resolution_m:g}m.tif"
    _mosaic(tile_paths, dest)
    service = session.get(USGS_3DEP_IMAGESERVER, params={"f": "json"}, timeout=60).json()
    manifest.add(DatasetRecord(
        key="dem_3dep", title=f"USGS 3DEP elevation, resampled to {resolution_m:g} m",
        provenance="AUTHORITATIVE", publisher="U.S. Geological Survey, 3D Elevation Program",
        source_url=f"{USGS_3DEP_IMAGESERVER}/exportImage",
        licence="U.S. federal government work (17 U.S.C. 105); no copyright in the U.S.",
        path=_rel(dest), sha256=sha256_file(dest), retrieved_at=now_utc(),
        request={**base, "bbox": [minx, miny, maxx, maxy], "resolution_m": resolution_m, "tile_px": tile_px,
                 "tile_sha256": tile_hashes},
        notes=[f"Service copyright text: {service.get('copyrightText')}",
               "Dynamic best-available 3DEP mosaic, bilinearly resampled; source lidar resolution may be finer.",
               f"Mosaic of {len(tile_paths)} exported tiles.",
               "Elevation in metres (NAVD88 per 3DEP)."],
    ))
    return dest


def _mosaic(paths: list[Path], dest: Path) -> None:
    import rasterio
    from rasterio.merge import merge

    sources_ = [rasterio.open(p) for p in paths]
    try:
        data, transform = merge(sources_, nodata=-9999.0)
        profile = sources_[0].profile
    finally:
        for src in sources_:
            src.close()
    profile.update(driver="GTiff", height=data.shape[1], width=data.shape[2], transform=transform,
                   nodata=-9999.0, compress="deflate", predictor=3, tiled=True)
    with rasterio.open(dest, "w", **profile) as dst:
        dst.write(data)


def _ensure_georeferenced(path: Path, bounds: tuple, width: int, height: int, crs: str) -> None:
    import rasterio
    from rasterio.transform import from_bounds

    with rasterio.open(path) as src:
        if src.crs is not None and src.transform != rasterio.Affine.identity():
            return
        profile, data = src.profile, src.read()
    profile.update(crs=crs, transform=from_bounds(*bounds, width, height), nodata=-9999.0)
    with rasterio.open(path, "w", **profile) as dst:
        dst.write(data)


def fetch_dem_1m_listing(session: requests.Session, aoi: AreaOfInterest, manifest: Manifest,
                         aoi_gdf: gpd.GeoDataFrame) -> Path:
    """List (not download) the native 1 m 3DEP DEM tiles covering the area: evidence of 1 m coverage."""
    bbox = ",".join(f"{v:.6f}" for v in aoi_gdf.total_bounds)
    params = {"datasets": "Digital Elevation Model (DEM) 1 meter", "bbox": bbox, "outputFormat": "JSON", "max": 100}
    resp = session.get(TNM_PRODUCTS, params=params, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    items = [{k: it.get(k) for k in ("title", "publicationDate", "lastUpdated", "sizeInBytes", "downloadURL", "boundingBox")}
             for it in data.get("items", [])]
    dest = RAW_DIR / "dem" / f"{aoi.area_id}_tnm_1m_products.json"
    dest.write_text(json.dumps({"total": data.get("total"), "items": items}, indent=2, sort_keys=True), encoding="utf-8")
    manifest.add(DatasetRecord(
        key="dem_1m_listing", title="USGS TNM listing of native 1 m DEM tiles intersecting the area",
        provenance="AUTHORITATIVE", publisher="U.S. Geological Survey, The National Map",
        source_url=TNM_PRODUCTS, licence="U.S. federal government work (17 U.S.C. 105)",
        path=_rel(dest), sha256=sha256_file(dest), retrieved_at=now_utc(), request=params,
        notes=[f"{len(items)} product records returned (total reported: {data.get('total')})."],
    ))
    return dest


# --------------------------------------------------------------------------- OpenStreetMap (OSMnx)
OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api",
    "https://maps.mail.ru/osm/tools/overpass/api",
    "https://overpass.kumi.systems/api",
)
OSM_LICENCE = "ODbL 1.0. Attribution: '(c) OpenStreetMap contributors', https://www.openstreetmap.org/copyright"

OSM_FEATURE_TAGS = {
    "amenity": ["school", "place_of_worship", "fire_station", "police", "townhall", "community_centre",
                "hospital", "clinic", "social_facility", "shelter"],
    "man_made": ["water_well", "water_works", "pumping_station", "water_tower", "storage_tank"],
    "office": ["government"],
    "addr:housenumber": True,
}


def _with_overpass_fallback(fn, manifest: Manifest):
    import osmnx as ox

    errors = []
    for endpoint in OVERPASS_ENDPOINTS:
        ox.settings.overpass_url = endpoint
        try:
            result = fn()
            manifest.log_access("Overpass", endpoint, True, "ok")
            return result, endpoint
        except Exception as exc:  # noqa: BLE001 - try the next public mirror
            detail = f"{type(exc).__name__}: {exc}"[:300]
            errors.append(f"{endpoint}: {detail}")
            manifest.log_access("Overpass", endpoint, False, detail)
    raise RuntimeError("all Overpass endpoints failed:\n" + "\n".join(errors))


def configure_osmnx() -> None:
    import osmnx as ox

    from crisisforge_core.config import USER_AGENT

    ox.settings.use_cache = True
    ox.settings.cache_folder = str(RAW_DIR / "osm" / "osmnx_cache")
    ox.settings.http_user_agent = USER_AGENT
    ox.settings.log_console = False
    ox.settings.requests_timeout = 300


def fetch_osm_roads(aoi: AreaOfInterest, manifest: Manifest, aoi_gdf: gpd.GeoDataFrame) -> Path:
    import osmnx as ox

    configure_osmnx()
    polygon = aoi_gdf.geometry.iloc[0]
    graph, endpoint = _with_overpass_fallback(
        lambda: ox.graph_from_polygon(polygon, network_type="drive", simplify=True, retain_all=False,
                                      truncate_by_edge=True), manifest)
    graph = ox.routing.add_edge_speeds(graph)        # fills missing maxspeed from road-type averages
    graph = ox.routing.add_edge_travel_times(graph)  # seconds = length / speed
    dest = RAW_DIR / "osm" / f"{aoi.area_id}_drive.graphml"
    dest.parent.mkdir(parents=True, exist_ok=True)
    ox.io.save_graphml(graph, dest)
    manifest.add(DatasetRecord(
        key="osm_roads_drive", title="OpenStreetMap drivable road network (OSMnx graph)",
        provenance="COMMUNITY", publisher="OpenStreetMap contributors via Overpass API",
        source_url=endpoint, licence=OSM_LICENCE, path=_rel(dest), sha256=sha256_file(dest),
        retrieved_at=now_utc(),
        request={"network_type": "drive", "simplify": True, "truncate_by_edge": True, "osmnx": ox.__version__},
        notes=[f"{graph.number_of_nodes()} nodes, {graph.number_of_edges()} edges",
               "Speeds: OSM maxspeed where tagged, otherwise OSMnx per-highway-type mean imputation."],
    ))
    return dest


def fetch_osm_features(aoi: AreaOfInterest, manifest: Manifest, aoi_gdf: gpd.GeoDataFrame) -> Path:
    import osmnx as ox

    configure_osmnx()
    polygon = aoi_gdf.geometry.iloc[0]
    features, endpoint = _with_overpass_fallback(lambda: ox.features_from_polygon(polygon, OSM_FEATURE_TAGS), manifest)
    keep = [c for c in ("name", "amenity", "man_made", "office", "building", "religion", "denomination",
                        "addr:housenumber", "addr:street", "addr:city", "addr:postcode", "operator") if c in features]
    out = features[keep + ["geometry"]].copy().reset_index()
    out["osm_ref"] = out["element"].astype(str) + "/" + out["id"].astype(str)
    out["geom_type"] = out.geometry.geom_type
    dest = RAW_DIR / "osm" / f"{aoi.area_id}_features.geojson"
    out.drop(columns=["element", "id"]).to_file(dest, driver="GeoJSON")
    manifest.add(DatasetRecord(
        key="osm_features", title="OpenStreetMap facilities and addressed features in the analysis area",
        provenance="COMMUNITY", publisher="OpenStreetMap contributors via Overpass API",
        source_url=endpoint, licence=OSM_LICENCE, path=_rel(dest), sha256=sha256_file(dest),
        retrieved_at=now_utc(), request={"tags": {k: v for k, v in OSM_FEATURE_TAGS.items()}},
        notes=[f"{len(out)} features"],
    ))
    return dest


OSM_BASEMAP_TAGS = {"waterway": ["river", "stream", "canal", "drain", "ditch"], "building": True}


def fetch_osm_basemap(aoi: AreaOfInterest, manifest: Manifest, aoi_gdf: gpd.GeoDataFrame) -> Path:
    """Waterways and building footprints for the map's own basemap (no third-party tiles).

    Queried over the analysis area's bounding box, the same extent as the DEM, so mapped creeks can be compared with
    the elevation-derived drainage network right up to the DEM edge."""
    import osmnx as ox
    from shapely.geometry import box

    configure_osmnx()
    extent = box(*aoi_gdf.to_crs(4326).total_bounds)
    features, endpoint = _with_overpass_fallback(lambda: ox.features_from_polygon(extent, OSM_BASEMAP_TAGS), manifest)
    features = features.reset_index()
    features["osm_ref"] = features["element"].astype(str) + "/" + features["id"].astype(str)
    keep = [c for c in ("osm_ref", "name", "waterway", "building", "intermittent", "tunnel", "layer") if c in features]
    out = features[keep + ["geometry"]].copy()
    for col in keep:
        out[col] = out[col].map(lambda v: None if v is None or (isinstance(v, float) and v != v) else str(v))
    dest = RAW_DIR / "osm" / f"{aoi.area_id}_basemap.geojson"
    out.to_file(dest, driver="GeoJSON")
    n_water = int(out["waterway"].notna().sum()) if "waterway" in out else 0
    n_build = int(out["building"].notna().sum()) if "building" in out else 0
    manifest.add(DatasetRecord(
        key="osm_basemap", title="OpenStreetMap waterways and building footprints (basemap)",
        provenance="COMMUNITY", publisher="OpenStreetMap contributors via Overpass API",
        source_url=endpoint, licence=OSM_LICENCE, path=_rel(dest), sha256=sha256_file(dest),
        retrieved_at=now_utc(), request={"tags": OSM_BASEMAP_TAGS, "extent": "analysis-area bounding box",
                                         "bbox_wgs84": [round(v, 6) for v in extent.bounds]},
        notes=[f"{n_water} waterway features, {n_build} building features",
               "Community-mapped: completeness is not guaranteed; used for display and as a cross-check only."],
    ))
    return dest
