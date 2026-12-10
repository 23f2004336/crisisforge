"""HAND algorithm: exact answers on toy terrain, and properties that must hold for any terrain."""

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays

from crisisforge_core.scenario import hand as H
from crisisforge_core.scenario.model import ENCODING, encode_display


def valley(nr=40, nc=41, side_slope=0.5, down_slope=0.01):
    """A V-shaped valley: channel down the middle column, draining to row 0."""
    r, c = np.mgrid[0:nr, 0:nc]
    return (np.abs(c - nc // 2) * side_slope + r * down_slope).astype(np.float32)


def test_hand_in_a_v_valley_is_the_height_above_the_channel():
    dem = valley()
    res = H.compute(dem, cell_area_m2=1.0, threshold_m2=30.0)
    mid = dem.shape[1] // 2
    assert res.stream[:30, mid].all()                       # the channel is found where >= 30 cells drain to it
    assert not res.stream[:, mid + 3].any()                 # hillsides are not channels
    # near the low outer edge (row 0) hillside cells drain straight off the data: no value there (tested below)
    inner = slice(21, 30), slice(1, dem.shape[1] - 1)
    got = res.hand[inner]
    across = np.broadcast_to((np.abs(np.arange(dem.shape[1]) - mid) * 0.5)[inner[1]], got.shape)
    assert np.isfinite(got).all()
    # the height across to the channel, plus at most the 0.01 m-per-row fall along a diagonal path to it
    assert (got >= across - 1e-4).all() and (got <= across + 0.01 * (across / 0.5) + 1e-4).all()
    assert np.isnan(res.hand[1, 0]) and np.isnan(res.hand[0, :]).sum() == dem.shape[1] - 1  # edge cells are outlets


def test_pit_cells_get_hand_zero_and_are_counted():
    dem = valley()
    dem[25, 15] -= 3.0                                      # a hole on the hillside, lower than the channel beside it
    channel = np.zeros_like(dem, dtype=bool)
    channel[:, dem.shape[1] // 2] = True                    # streams = the channel only, so the hole cannot be one
    res = H.compute(dem, 1.0, threshold_m2=1e9, channel_mask=channel)
    assert not res.stream[25, 15]
    assert res.hand[25, 15] == 0.0 and res.negative_clipped >= 1


def test_cells_draining_off_the_data_without_a_stream_have_no_value():
    dem = valley()
    res = H.compute(dem, 1.0, threshold_m2=1e9)             # no cell is a stream
    assert np.isnan(res.hand).all() and res.undetermined == dem.size


def test_mapped_channel_cells_join_the_network():
    dem = valley()
    channel = np.zeros_like(dem, dtype=bool)
    channel[:, dem.shape[1] // 2] = True
    without = H.compute(dem, 1.0, threshold_m2=1e9)
    with_map = H.compute(dem, 1.0, threshold_m2=1e9, channel_mask=channel, channel_min_area_m2=0)
    assert np.isnan(without.hand).all() and np.isfinite(with_map.hand[21:39, 1:40]).all()


def test_missing_cells_are_outlets_and_stay_empty():
    dem = valley()
    dem[10:14, 5:9] = np.nan
    res = H.compute(dem, 1.0, 30.0)
    assert np.isnan(res.hand[10:14, 5:9]).all()
    assert np.isfinite(res.hand[30, 20])


def test_same_input_same_bytes():
    rng = np.random.default_rng(7)
    dem = (valley() + rng.random((40, 41), dtype=np.float32)).astype(np.float32)
    a, b = H.compute(dem, 4.0, 200.0), H.compute(dem, 4.0, 200.0)
    assert a.hand.tobytes() == b.hand.tobytes() and (a.stream == b.stream).all()


# --- properties ----------------------------------------------------------------------------------------------------

dems = arrays(np.float32, st.tuples(st.integers(2, 14), st.integers(2, 14)),
              elements=st.floats(0, 50, width=32, allow_nan=False))


@settings(max_examples=150, deadline=None)
@given(dem=dems, s1=st.floats(0, 60), s2=st.floats(0, 60), thr=st.sampled_from([1.0, 3.0, 8.0]))
def test_raising_the_water_never_shrinks_the_flooded_area(dem, s1, s2, thr):
    res = H.compute(dem, 1.0, thr)
    lo, hi = sorted((s1, s2))
    low, high = H.flooded(res.hand, lo), H.flooded(res.hand, hi)
    assert not (low & ~high).any()                          # everything wet at the lower stage is wet at the higher
    assert low.sum() <= high.sum()


@settings(max_examples=150, deadline=None)
@given(dem=dems, thr=st.sampled_from([1.0, 3.0, 8.0]))
def test_drainage_tree_and_hand_invariants(dem, thr):
    d = H.drainage(dem)
    n = dem.size
    position = np.empty(n, dtype=np.int64)
    position[d.order] = np.arange(len(d.order))
    assert len(d.order) == n                                 # every cell is processed once
    children = np.flatnonzero(d.parent >= 0)
    assert (position[d.parent[children]] < position[children]).all()  # parents come first: no cycles
    outlets = np.flatnonzero(d.parent < 0)
    assert np.isclose(d.upstream_cells.ravel()[outlets].sum(), n)     # all water leaves through the outlets
    res = H.compute(dem, 1.0, thr)
    finite = np.isfinite(res.hand)
    assert (res.hand[finite] >= 0).all()
    assert (res.hand[res.stream] == 0).all()                 # a stream cell is its own drainage


@settings(max_examples=200, deadline=None)
@given(hand=arrays(np.float32, 30, elements=st.floats(0, 12.25, width=32)), k=st.integers(0, 250))
def test_display_encoding_floods_exactly_where_the_model_does(hand, k):
    stage = k * ENCODING["step_m"]
    code = encode_display(hand, np.ones(hand.shape, dtype=bool))
    assert ((code <= k) == (hand.astype(np.float64) <= stage + H.EPS_M)).all()
    assert ((code <= k) == H.flooded(hand, stage)).all()
