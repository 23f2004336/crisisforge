"""Network engine: flood pruning, routing, bridges and route matching, on small networks with known answers."""

import json

import networkx as nx
import pytest
import shapely
from hypothesis import given, settings
from hypothesis import strategies as st
from pyproj import Transformer
from shapely.geometry import LineString, Point, box

from crisisforge_core.ingest import store
from crisisforge_core.network import match, prune, route
from crisisforge_core.network.graph import Edge, RoadNetwork, edge_id

CRS = "EPSG:32614"
X0, Y0 = 537000.0, 3260000.0


def net_from(nodes: dict, roads: list, speed: float = 10.0, sha: str = "net1") -> RoadNetwork:
    """roads: (u, v, name, bridge, oneway). Coordinates are metres from (X0, Y0)."""
    edges = []
    for u, v, name, bridge, oneway in roads:
        for a, b in [(u, v)] if oneway else [(u, v), (v, u)]:
            g = LineString([(X0 + nodes[a][0], Y0 + nodes[a][1]), (X0 + nodes[b][0], Y0 + nodes[b][1])])
            edges.append(Edge(edge_id(a, b, 0), a, b, 0, g.length, g.length / speed, name, "residential", bridge, g))
    return RoadNetwork(edges, {n: Point(X0 + x, Y0 + y) for n, (x, y) in nodes.items()}, CRS, sha)


# A ladder: two parallel streets joined by three rungs. A creek covers the middle rung and the middle of the south street.
#   4 ---- 5 ---- 6        north street (y = 400)
#   |      |      |        rungs: west (x = 0), middle (x = 500, a bridge), east (x = 1000)
#   1 ---- 2 ---- 3        south street (y = 0)
NODES = {1: (0, 0), 2: (500, 0), 3: (1000, 0), 4: (0, 400), 5: (500, 400), 6: (1000, 400), 9: (3000, 3000), 10: (3100, 3000)}
ROADS = [(1, 2, "South St", False, False), (2, 3, "South St", False, False), (4, 5, "North St", False, False),
         (5, 6, "North St", False, False), (1, 4, "West Rd", False, False), (2, 5, "Creek Bridge", True, False),
         (3, 6, "East Rd", False, False), (9, 10, "Island Ln", False, False)]
CREEK = box(X0 + 400, Y0 - 50, X0 + 600, Y0 + 350)       # covers 2 and 200 m of South St; most of the bridge


@pytest.fixture()
def ladder():
    return net_from(NODES, ROADS)


def test_flooded_edges_bridges_and_open_roads(ladder):
    st_, inside = prune.status(ladder, CREEK, 1.0)
    assert st_["1-2-0"] == st_["2-1-0"] == st_["2-3-0"] == prune.FLOODED       # 100 m each inside the creek
    assert inside["1-2-0"] == pytest.approx(100.0)
    assert st_["2-5-0"] == st_["5-2-0"] == prune.BRIDGE                         # never counted as flooded
    assert st_["4-5-0"] == st_["1-4-0"] == prune.OPEN


def test_bridges_are_never_silently_removed(ladder):
    st_, _ = prune.status(ladder, CREEK, 1.0)
    kept = prune.pruned(ladder, st_, bridges_open=True)
    assert kept.has_edge(2, 5) and kept.has_edge(5, 2) and not kept.has_edge(1, 2)
    closed = prune.pruned(ladder, st_, bridges_open=False)
    assert not closed.has_edge(2, 5) and closed.has_edge(4, 5)


def test_detour_and_isolation_match_a_hand_computation(ladder):
    st_, _ = prune.status(ladder, CREEK, 1.0)
    base = route.shortest(ladder.graph, 1, 3)
    assert base.time_s == pytest.approx(100.0) and base.edges == ("1-2-0", "2-3-0")      # 1 km at 10 m/s
    flooded = prune.pruned(ladder, st_, bridges_open=True)
    detour = route.shortest(flooded, 1, 3)
    assert detour.time_s == pytest.approx(180.0)                                            # 400 + 1000 + 400 m
    assert detour.edges == ("1-4-0", "4-5-0", "5-6-0", "6-3-0")
    # node 2 still has its bridge: reachable via the north street; with the bridge closed it is isolated
    assert route.shortest(flooded, 1, 2).time_s == pytest.approx(130.0)                     # 400 + 500 + 400 m
    closed = prune.pruned(ladder, st_, bridges_open=False)
    assert route.shortest(closed, 1, 2) is None
    comps = sorted(len(c) for c in nx.strongly_connected_components(closed))
    assert comps == [1, 2, 5]                                                                # node 2; island; the rest


def test_nearest_target_and_times_to_nearest(ladder):
    t, p = route.nearest_target(ladder.graph, 1, [3, 6])
    assert t == 3 and p.time_s == pytest.approx(100.0)
    times = route.times_to_nearest(ladder.graph, [3, 6])
    assert times[4] == pytest.approx(100.0) and times[3] == 0.0 and 9 not in times


def test_snapping_never_uses_a_disconnected_fragment(ladder):
    assert 9 not in ladder.main_nodes and 10 not in ladder.main_nodes
    node, d = ladder.snap(Point(X0 + 3050, Y0 + 3000))
    assert node in ladder.main_nodes and d > 1000


def test_one_way_streets_are_respected():
    net = net_from({1: (0, 0), 2: (100, 0), 3: (100, 100)}, [(1, 2, "A", False, True), (2, 3, "B", False, False),
                                                             (3, 1, "C", False, True)])
    assert route.shortest(net.graph, 1, 2).time_s == pytest.approx(10.0)
    assert route.shortest(net.graph, 2, 1).edges == ("2-3-0", "3-1-0")


def test_paths_are_deterministic_between_equal_routes():
    square = net_from({1: (0, 0), 2: (100, 0), 3: (100, 100), 4: (0, 100)},
                      [(1, 2, "S", False, False), (2, 3, "E", False, False), (1, 4, "W", False, False), (4, 3, "N", False, False)])
    first = route.shortest(square.graph, 1, 3)
    assert all(route.shortest(square.graph, 1, 3) == first for _ in range(5))


@settings(max_examples=60, deadline=None)
@given(st.integers(5, 14), st.data())
def test_removing_roads_never_makes_a_trip_faster(n, data):
    """The blueprint's property: cutting road segments can only keep or lengthen the shortest travel time."""
    pairs = data.draw(st.lists(st.tuples(st.integers(0, n - 1), st.integers(0, n - 1), st.floats(1, 500)),
                               min_size=n, max_size=4 * n))
    g = nx.MultiDiGraph()
    g.add_nodes_from(range(n))
    for k, (u, v, t) in enumerate(pairs):
        if u != v:
            g.add_edge(u, v, key=k, id=f"{u}-{v}-{k}", time=t, length=t)
    removed = data.draw(st.sets(st.sampled_from([(u, v, k) for u, v, k in g.edges(keys=True)]) if g.number_of_edges() else st.nothing()))
    h = g.copy()
    h.remove_edges_from(removed)
    src, dst = data.draw(st.integers(0, n - 1)), data.draw(st.integers(0, n - 1))
    before, after = route.shortest(g, src, dst), route.shortest(h, src, dst)
    if before is None:
        assert after is None
    elif after is not None:
        assert after.time_s >= before.time_s - 1e-9


@settings(max_examples=40, deadline=None)
@given(st.floats(-300, 300), st.floats(5, 300), st.sampled_from([10.0, -10.0]))
def test_moving_the_hazard_edge_matches_buffering_the_hazard(x, w, d):
    """The fast hazard-edge variants equal intersecting each road with hazard.buffer(d), to within a metre."""
    net = net_from({1: (-500, 0), 2: (0, 0), 3: (500, 0), 4: (0, 300), 5: (0, -300)},
                   [(1, 2, "A", False, False), (2, 3, "A", False, False), (2, 4, "B", False, False), (2, 5, "B", False, False)])
    hz = shapely.Polygon([(X0 + x, Y0 - 200), (X0 + x + w, Y0 - 150), (X0 + x + w * 0.8, Y0 + 220), (X0 + x - 20, Y0 + 180)])
    fast = prune.EdgeHazard(net, hz).lengths(d)
    exact_area = hz.buffer(d)
    for e in net.edges:
        exact = shapely.intersection(e.geometry, exact_area).length
        assert fast.get(e.id, 0.0) == pytest.approx(exact, abs=1.0)


# ---- route matching --------------------------------------------------------------------------------------------

TO_M = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
TO_LL = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)


def ll(x, y):
    return TO_LL.transform(X0 + x, Y0 + y)


def test_matching_joins_waypoints_along_the_roads(ladder):
    r = match.match(ladder, [ll(5, 5), ll(995, 395)], TO_M, TO_LL)
    assert r["streets"] in (["South St", "East Rd"], ["West Rd", "North St"])          # both take 140 s
    r = match.match(ladder, [ll(0, 10), ll(0, 390), ll(1000, 390)], TO_M, TO_LL)       # forced up West Rd
    assert r["streets"] == ["West Rd", "North St"] and r["length_m"] == pytest.approx(1400.0, abs=0.1)
    assert r["geometry"]["type"] == "LineString" and r["network_sha256"] == "net1"


def test_matching_refuses_bad_waypoints(ladder):
    with pytest.raises(match.MatchError, match="between 2"):
        match.match(ladder, [ll(0, 0)], TO_M, TO_LL)
    with pytest.raises(match.MatchError, match="nearest road"):
        match.match(ladder, [ll(0, 0), ll(500, 1500)], TO_M, TO_LL)
    with pytest.raises(match.MatchError, match="single intersection"):
        match.match(ladder, [ll(0, 0), ll(3, 3)], TO_M, TO_LL)


def test_confirming_a_route_is_audited_and_only_for_route_assumptions(ladder, tmp_path):
    conn = store.connect(tmp_path / "db.sqlite")
    conn.execute("INSERT INTO plans VALUES ('p1', 'ab', 'Toy', NULL, 'x.pdf', 'x.pdf', 1, 'test', '2026-01-01')")
    conn.execute("INSERT INTO assumptions (assumption_id, plan_id, page_no, kind, subject, statement, quote, quote_key, "
                 "start_word, end_word, match_count, places_json, numbers_json, checks_json, status, source, created_at) "
                 "VALUES (1, 'p1', 1, 'evacuation_route', 'Route', 's', 'q', 'q', 0, 1, 1, '[]', '[]', '[]', "
                 "'AI_EXTRACTED', 'test', '2026-01-01')")
    conn.commit()
    wps = [ll(0, 10), ll(0, 390), ll(1000, 390)]
    r = match.match(ladder, wps, TO_M, TO_LL)
    with pytest.raises(match.MatchError):
        match.save(conn, "p1", 1, "shelter", wps, r, "Ann")
    with pytest.raises(match.MatchError):
        match.save(conn, "p1", 1, "evacuation_route", wps, r, "  ")
    match.save(conn, "p1", 1, "evacuation_route", wps, r, "Ann")
    got = match.get(conn, 1)
    assert got["edges"] == r["edges"] and got["reviewer"] == "Ann" and got["streets"] == ["West Rd", "North St"]
    match.remove(conn, "p1", 1, "Ann")
    assert match.get(conn, 1) is None
    actions = [row[0] for row in conn.execute("SELECT action FROM audit_log ORDER BY event_id")]
    assert actions == ["route.confirm", "route.remove"]
    assert json.loads(conn.execute("SELECT detail_json FROM audit_log LIMIT 1").fetchone()[0])["streets"] == ["West Rd", "North St"]
