"""Road network engine (M6): the OSM drive graph, its flood-adjusted versions, routing and route matching.

Terms used in this package:
  * edge: one directed road segment between two intersections (OSMnx u, v, key); its id is "u-v-key".
  * flooded edge: a non-bridge edge with at least `min_flooded_m` of its length inside the hazard. It is removed.
  * hazard bridge: a bridge edge (OSM bridge=yes) that crosses the hazard. It is never silently removed: results
    are computed with it open and again with it closed, and a result that differs is reported as depending on bridges.
"""
