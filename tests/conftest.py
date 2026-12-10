import pytest

from crisisforge_core.config import DEFAULT_AOI, MANIFEST_PATH
from crisisforge_core.data.manifest import Manifest
from crisisforge_core.data.process import gpkg_path


def pytest_collection_modifyitems(config, items):
    """Tests marked 'data' need the fetched datasets; skip (not fail) on a fresh checkout."""
    if gpkg_path(DEFAULT_AOI).exists() and MANIFEST_PATH.exists():
        return
    skip = pytest.mark.skip(reason="datasets not fetched: run `python scripts/fetch_data.py`")
    for item in items:
        if "data" in item.keywords:
            item.add_marker(skip)


def build_pdf(pages, size=(612, 792)) -> bytes:
    """A minimal valid PDF whose text sits at known coordinates (PDF space: origin bottom-left).

    ``pages`` is a list of pages; each page is a list of (x, y, text) or (x, y, text, font_size) tuples, where
    (x, y) is the text baseline start in points. Uses the built-in Helvetica font, so no font file is embedded.
    """
    def esc(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    n = len(pages)
    bodies = [b"<< /Type /Catalog /Pages 2 0 R >>",
              f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(n))}] /Count {n} >>".encode(),
              b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, items in enumerate(pages):
        ops = "\n".join(f"BT /F1 {(it[3] if len(it) > 3 else 12)} Tf {it[0]} {it[1]} Td ({esc(it[2])}) Tj ET"
                        for it in items).encode("latin-1")
        bodies.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {size[0]} {size[1]}] "
                      f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode())
        bodies.append(b"<< /Length " + str(len(ops)).encode() + b" >>\nstream\n" + ops + b"\nendstream")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(bodies, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(bodies) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(bodies) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


@pytest.fixture(scope="session")
def make_pdf():
    return build_pdf


def dark_fraction(png_bytes: bytes, rect_points, scale: float, threshold: int = 160) -> float:
    """Fraction of pixels darker than ``threshold`` inside a rectangle given in PDF points (origin top-left)."""
    import io

    import numpy as np
    from PIL import Image

    x0, top, x1, bottom = (v * scale for v in rect_points)
    crop = Image.open(io.BytesIO(png_bytes)).convert("L").crop((int(x0), int(top), int(x1) + 1, int(bottom) + 1))
    return float((np.asarray(crop) < threshold).mean())


@pytest.fixture(scope="session")
def aoi():
    return DEFAULT_AOI


@pytest.fixture(scope="session")
def manifest(aoi):
    return Manifest.load(MANIFEST_PATH, aoi.area_id)


@pytest.fixture(scope="session")
def gpkg(aoi):
    return gpkg_path(aoi)
