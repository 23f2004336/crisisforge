"""HTTP helpers: one polite session, retries, and streamed downloads with SHA-256 fingerprints."""

from __future__ import annotations

import hashlib
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from crisisforge_core.config import USER_AGENT


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    retry = Retry(
        total=4,
        backoff_factor=1.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET", "POST"),
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.mount("http://", HTTPAdapter(max_retries=retry))
    return session


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            digest.update(block)
    return digest.hexdigest()


def download(session: requests.Session, url: str, dest: Path, *, params: dict | None = None,
             timeout: float = 300.0) -> str:
    """Stream a URL to ``dest`` (written atomically) and return its SHA-256."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with session.get(url, params=params, stream=True, timeout=timeout) as resp:
        resp.raise_for_status()
        with open(tmp, "wb") as fh:
            for block in resp.iter_content(chunk_size=1 << 20):
                fh.write(block)
    tmp.replace(dest)
    return sha256_file(dest)


def is_reachable(session: requests.Session, url: str, timeout: float = 20.0) -> tuple[bool, str]:
    """Return (reachable, detail). Used to record *why* a primary source was not used."""
    try:
        resp = session.get(url, timeout=timeout)
        return resp.ok, f"HTTP {resp.status_code}"
    except requests.RequestException as exc:  # connection reset, DNS, TLS, timeout
        return False, f"{type(exc).__name__}: {exc}"[:300]


class RateLimiter:
    """Minimum interval between calls (Nominatim asks for at most one request per second)."""

    def __init__(self, min_interval_s: float) -> None:
        self.min_interval_s = min_interval_s
        self._last = 0.0

    def wait(self) -> None:
        delta = time.monotonic() - self._last
        if delta < self.min_interval_s:
            time.sleep(self.min_interval_s - delta)
        self._last = time.monotonic()
