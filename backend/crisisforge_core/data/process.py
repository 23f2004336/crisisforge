"""Turn raw downloads into one analysis GeoPackage (a SQLite-based GIS file that opens in QGIS).

Layers are stored in EPSG:4326; every measurement re-projects to the area's metre CRS.
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd

from crisisforge_core.config import PROCESSED_DIR, STORAGE_CRS, AreaOfInterest
from crisisforge_core.data.manifest import DatasetRecord, Manifest, now_utc
from crisisforge_core.data.http import sha256_file

BLOCK_FIELDS = ["GEOID", "POP100", "HU100", "AREALAND", "AREAWATER", "UR"]
FLOOD_FIELDS = ["DFIRM_ID", "VERSION_ID", "FLD_AR_ID", "STUDY_TYP", "FLD_ZONE", "ZONE_SUBTY", "SFHA_TF",
                "STATIC_BFE", "V_DATUM", "DEPTH", "LEN_UNIT", "SOURCE_CIT"]


def gpkg_path(aoi: AreaOfInterest) -> Path:
    return PROCESSED_DIR / f"{aoi.area_id}.gpkg"


def _write(gdf: gpd.GeoDataFrame, path: Path, layer: str) -> None:
    gdf.to_crs(STORAGE_CRS).to_file(path, layer=layer, driver="GPKG")


def build_geopackage(aoi: AreaOfInterest, manifest: Manifest, aoi_gdf: gpd.GeoDataFrame) -> Path:
    import osmnx as ox

    out = gpkg_path(aoi)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    area = aoi_gdf.geometry.iloc[0]

    city = gpd.read_file(manifest.abs_path("city_boundary"))
    _write(city, out, "city_boundary")
    _write(aoi_gdf, out, "analysis_area")

    flood = gpd.read_file(manifest.abs_path("flood_zones"))
    flood = flood[[c for c in FLOOD_FIELDS if c in flood.columns] + ["geometry"]]
    flood = flood[flood.intersects(area)].copy()
    flood["geometry"] = flood.geometry.make_valid()
    _write(flood, out, "flood_zones")

    blocks = gpd.read_file(manifest.abs_path("census_blocks_2020")).to_crs(STORAGE_CRS)
    blocks = blocks[blocks.intersects(area)].copy()
    for col in ("POP100", "HU100"):
        if col in blocks:
            blocks[col] = blocks[col].astype("int64")
    missing = [c for c in BLOCK_FIELDS if c not in blocks.columns]
    if missing:
        raise RuntimeError(f"census block file lacks fields {missing}")
    _write(blocks[BLOCK_FIELDS + ["geometry"]], out, "census_blocks_2020")

    graph = ox.io.load_graphml(manifest.abs_path("osm_roads_drive"))
    nodes, edges = ox.convert.graph_to_gdfs(graph)
    edge_cols = [c for c in ("osmid", "name", "highway", "maxspeed", "speed_kph", "travel_time", "length",
                             "bridge", "tunnel", "oneway", "lanes") if c in edges.columns]
    edges = edges[edge_cols + ["geometry"]].reset_index()
    for col in edges.columns:  # GeoPackage cannot store Python lists (OSMnx merges tags into lists)
        if col != "geometry" and edges[col].map(lambda v: isinstance(v, list)).any():
            edges[col] = edges[col].map(lambda v: ";".join(map(str, v)) if isinstance(v, list) else v)
    _write(edges, out, "roads_edges")
    _write(nodes[["x", "y", "street_count", "geometry"]].reset_index(), out, "roads_nodes")

    feats = gpd.read_file(manifest.abs_path("osm_features"))
    points = feats.copy()
    points["geometry"] = feats.geometry.representative_point()
    _write(points, out, "osm_features_points")
    polys = feats[feats.geom_type.isin(["Polygon", "MultiPolygon"])]
    if not polys.empty:
        _write(polys, out, "osm_features_polygons")

    if "osm_basemap" in manifest.records:
        base = gpd.read_file(manifest.abs_path("osm_basemap"))
        water = base[base["waterway"].notna() & base.geom_type.isin(["LineString", "MultiLineString"])]
        _write(water[["osm_ref", "name", "waterway", "intermittent", "tunnel", "geometry"]], out, "waterways")
        build = base[base["building"].notna() & base.geom_type.isin(["Polygon", "MultiPolygon"])]
        _write(build[["osm_ref", "building", "geometry"]], out, "buildings")

    manifest.add(DatasetRecord(
        key="analysis_geopackage", title=f"Analysis GeoPackage for {aoi.display_name}",
        provenance="DERIVED", publisher="CrisisForge data pipeline", source_url="scripts/fetch_data.py",
        licence="Derived from the inputs above; OSM-derived layers remain under ODbL.",
        path=out.relative_to(out.parents[1]).as_posix(), sha256=sha256_file(out), retrieved_at=now_utc(),
        notes=["Hash changes between runs (GeoPackage embeds timestamps); raw input hashes are the reproducibility anchor."],
    ))
    return out
