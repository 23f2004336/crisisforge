"""Area-of-interest configuration and project paths.

Every number here is a deliberate, documented choice so that a run can be reproduced.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
REPORTS_DIR = DATA_DIR / "reports"
MANIFEST_PATH = DATA_DIR / "manifest.yaml"

# Application state (all git-ignored): the SQLite database, stored plan PDFs and rendered page images.
# CRISISFORGE_STATE_DIR relocates all three (used by tests so they never touch real data).
_state_override = os.environ.get("CRISISFORGE_STATE_DIR")
STATE_DIR = Path(_state_override).resolve() if _state_override else None
DB_PATH = (STATE_DIR / "db" if STATE_DIR else DATA_DIR / "db") / "crisisforge.sqlite"
PLAN_STORE_DIR = STATE_DIR / "plans" if STATE_DIR else RAW_DIR / "plans"
PAGE_CACHE_DIR = STATE_DIR / "pages" if STATE_DIR else DATA_DIR / "cache" / "pages"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024

# Identifies the application without personal details (Nominatim's usage policy asks for an identifying
# User-Agent). The "Mozilla/5.0 (compatible; ...)" prefix is the standard form for non-browser clients;
# the Leon Valley city website's firewall drops requests whose User-Agent lacks it (tested 2026-12-09).
USER_AGENT = "Mozilla/5.0 (compatible; CrisisForge/0.0.1)"

STORAGE_CRS = "EPSG:4326"  # everything is stored as longitude/latitude


@dataclass(frozen=True)
class AreaOfInterest:
    area_id: str
    display_name: str
    state_fips: str
    county_fips: str
    place_name: str  # as named in the Census TIGERweb "Incorporated Places" layer
    measure_crs: str  # metre-based CRS used for every length/area calculation
    buffer_m: float  # analysis area = city boundary + this buffer (shelters/routes may sit outside city limits)
    plan_url: str
    published_floodplain_acres: float  # city-published figure used as a sanity check
    published_floodplain_source: str
    gold_facts_file: str  # hand-annotated plan facts (page + quote), relative to DATA_DIR
    sanity_tolerance: float = 0.10


LEON_VALLEY = AreaOfInterest(
    area_id="leon_valley_tx",
    display_name="Leon Valley, Texas, USA",
    state_fips="48",
    county_fips="029",  # Bexar County
    place_name="Leon Valley",
    measure_crs="EPSG:32614",  # WGS 84 / UTM zone 14N (covers 102W-96W; Leon Valley is ~98.6W)
    buffer_m=2000.0,
    plan_url=(
        "https://www.leonvalleytexas.gov/sites/default/files/fileattachments/"
        "planning_amp_zoning/page/2412/2.08a_ferp_2025_version_3.2.pdf"
    ),
    published_floodplain_acres=319.0,
    published_floodplain_source="https://leonvalleytexas.gov/node/2392",
    gold_facts_file="gold/leon_valley_ferp_v3.2.yaml",
)

DEFAULT_AOI = LEON_VALLEY
