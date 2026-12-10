"""HAND: Height Above Nearest Drainage, computed from a DEM with a small, fully documented algorithm.

What it means: for every ground cell, follow the water downhill until it reaches a stream; HAND is how far the cell sits
above that stream cell, in metres. A synthetic "water stage" h then floods every cell with HAND <= h.

How it is computed (all deterministic; no third-party hydrology package):
1. Priority-Flood (Barnes, Lehman & Mulla 2014): start from the DEM's outer edge and from cells next to missing data,
   and repeatedly take the lowest open cell (ties: first come, first served). Each newly reached neighbour records the
   cell it was reached from as its downhill "parent". Pits and flats are crossed this way, so every cell gets a
   drainage path that ends at the edge, and the order in which cells were taken is a topological order (every parent
   comes before its children).
2. Flow accumulation: walking that order backwards, each cell adds its upstream area to its parent.
3. Streams: cells with upstream area >= a threshold, optionally plus mapped channel cells (see `compute`).
4. HAND: walking the order forwards, a stream cell drains to itself; any other cell inherits its parent's drainage
   cell. HAND = elevation - elevation of that drainage cell. Cells whose path leaves the DEM without meeting a stream
   get no value (NaN): their drainage lies outside the data, so their height above it is unknown.

This is a screening surface, not a hydraulic model: it has no rainfall, discharge, channel capacity, culverts, levees
or timing. Anything built on it is SYNTHETIC.
"""

from __future__ import annotations

from dataclasses import dataclass

import numba
import numpy as np

ALGORITHM_VERSION = "hand-pf-1"
EPS_M = 1e-6  # one tolerance for "HAND <= stage" everywhere (model, acreage, map image), so they always agree
_DR = np.array([-1, -1, -1, 0, 0, 1, 1, 1], dtype=np.int64)
_DC = np.array([-1, 0, 1, -1, 1, -1, 0, 1], dtype=np.int64)


@numba.njit(cache=True)
def _less(hp, hs, a, b):
    return hp[a] < hp[b] or (hp[a] == hp[b] and hs[a] < hs[b])


@numba.njit(cache=True)
def _priority_flood(dem, valid):  # pragma: no cover - compiled; exercised through `drainage`
    nr, nc = dem.shape
    n = nr * nc
    parent = np.full(n, -1, dtype=np.int32)
    order = np.empty(n, dtype=np.int32)
    closed = ~valid.ravel()
    flat = dem.ravel()
    # binary min-heap of (priority, sequence, cell)
    hp = np.empty(n, dtype=np.float32)
    hs = np.empty(n, dtype=np.int32)
    hi = np.empty(n, dtype=np.int32)
    size = 0
    seq = 0
    # seed: valid cells on the raster edge or touching a missing cell
    for r in range(nr):
        for c in range(nc):
            k = r * nc + c
            if closed[k]:
                continue
            edge = r == 0 or c == 0 or r == nr - 1 or c == nc - 1
            if not edge:
                for d in range(8):
                    if not valid[r + _DR[d], c + _DC[d]]:
                        edge = True
                        break
            if edge:
                closed[k] = True
                # push
                j = size
                hp[j] = flat[k]; hs[j] = seq; hi[j] = k
                size += 1; seq += 1
                while j > 0:
                    p = (j - 1) // 2
                    if _less(hp, hs, j, p):
                        hp[j], hp[p] = hp[p], hp[j]; hs[j], hs[p] = hs[p], hs[j]; hi[j], hi[p] = hi[p], hi[j]
                        j = p
                    else:
                        break
    taken = 0
    while size > 0:
        level = hp[0]
        k = hi[0]
        # pop
        size -= 1
        hp[0] = hp[size]; hs[0] = hs[size]; hi[0] = hi[size]
        j = 0
        while True:
            a = 2 * j + 1
            if a >= size:
                break
            b = a + 1
            m = b if (b < size and _less(hp, hs, b, a)) else a
            if _less(hp, hs, m, j):
                hp[j], hp[m] = hp[m], hp[j]; hs[j], hs[m] = hs[m], hs[j]; hi[j], hi[m] = hi[m], hi[j]
                j = m
            else:
                break
        order[taken] = k
        taken += 1
        r = k // nc
        c = k - r * nc
        for d in range(8):
            rr = r + _DR[d]
            cc = c + _DC[d]
            if rr < 0 or cc < 0 or rr >= nr or cc >= nc:
                continue
            kk = rr * nc + cc
            if closed[kk]:
                continue
            closed[kk] = True
            parent[kk] = k
            j = size
            hp[j] = max(flat[kk], level); hs[j] = seq; hi[j] = kk
            size += 1; seq += 1
            while j > 0:
                p = (j - 1) // 2
                if _less(hp, hs, j, p):
                    hp[j], hp[p] = hp[p], hp[j]; hs[j], hs[p] = hs[p], hs[j]; hi[j], hi[p] = hi[p], hi[j]
                    j = p
                else:
                    break
    return parent, order[:taken]


@numba.njit(cache=True)
def _accumulate(parent, order, n):  # pragma: no cover
    acc = np.zeros(n, dtype=np.float64)
    for t in range(order.shape[0]):
        acc[order[t]] = 1.0
    for t in range(order.shape[0] - 1, -1, -1):
        k = order[t]
        p = parent[k]
        if p >= 0:
            acc[p] += acc[k]
    return acc


@numba.njit(cache=True)
def _hand(flat_dem, parent, order, stream):  # pragma: no cover
    n = flat_dem.shape[0]
    drain = np.full(n, np.nan, dtype=np.float64)
    for t in range(order.shape[0]):
        k = order[t]
        if stream[k]:
            drain[k] = flat_dem[k]
        elif parent[k] >= 0:
            drain[k] = drain[parent[k]]
    return drain


@dataclass(frozen=True)
class Drainage:
    parent: np.ndarray        # flat index of each cell's downhill neighbour, -1 at outlets and missing cells
    order: np.ndarray         # cells in processing order (parents before children)
    upstream_cells: np.ndarray  # number of cells draining through each cell (itself included), 2-D


@dataclass(frozen=True)
class HandResult:
    hand: np.ndarray          # metres, float32, NaN where undetermined or missing
    stream: np.ndarray        # bool, 2-D
    upstream_cells: np.ndarray
    negative_clipped: int     # cells lower than their drainage cell (pits), set to 0
    undetermined: int         # valid cells whose drainage leaves the DEM without meeting a stream


def drainage(dem: np.ndarray, valid: np.ndarray | None = None) -> Drainage:
    dem = np.ascontiguousarray(dem, dtype=np.float32)
    valid = np.isfinite(dem) if valid is None else (np.ascontiguousarray(valid, dtype=np.bool_) & np.isfinite(dem))
    parent, order = _priority_flood(np.where(valid, dem, np.float32(0)), valid)
    acc = _accumulate(parent, order, dem.size)
    return Drainage(parent=parent, order=order, upstream_cells=acc.reshape(dem.shape))


def compute(dem: np.ndarray, cell_area_m2: float, threshold_m2: float, valid: np.ndarray | None = None,
            channel_mask: np.ndarray | None = None, channel_min_area_m2: float = 0.0) -> HandResult:
    """HAND for every valid cell.

    Streams are cells with upstream area >= `threshold_m2`. If `channel_mask` is given (for example mapped creeks
    rasterised onto the grid), its cells with upstream area >= `channel_min_area_m2` are streams too: this keeps a
    creek that enters from outside the DEM, whose upstream area the DEM cannot see, on the network.
    """
    dem = np.ascontiguousarray(dem, dtype=np.float32)
    valid = np.isfinite(dem) if valid is None else (np.asarray(valid, dtype=bool) & np.isfinite(dem))
    d = drainage(dem, valid)
    area = d.upstream_cells * cell_area_m2
    stream = (area >= threshold_m2) & valid
    if channel_mask is not None:
        stream |= np.asarray(channel_mask, dtype=bool) & (area >= channel_min_area_m2) & valid
    drain = _hand(dem.ravel().astype(np.float64), d.parent, d.order, stream.ravel())
    hand = dem.ravel().astype(np.float64) - drain
    hand[~valid.ravel()] = np.nan
    negative = int(np.sum(hand < 0))
    hand = np.where(hand < 0, 0.0, hand).astype(np.float32).reshape(dem.shape)
    undetermined = int(np.sum(valid & ~np.isfinite(hand)))
    return HandResult(hand=hand, stream=stream, upstream_cells=d.upstream_cells, negative_clipped=negative,
                      undetermined=undetermined)


def flooded(hand: np.ndarray, stage_m: float) -> np.ndarray:
    """Cells a synthetic water stage reaches. NaN (undetermined) never floods."""
    with np.errstate(invalid="ignore"):
        return np.isfinite(hand) & (hand.astype(np.float64) <= stage_m + EPS_M)
