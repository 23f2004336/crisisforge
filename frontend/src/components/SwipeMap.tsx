import { useEffect, useRef, useState } from "react";
import * as maplibregl from "maplibre-gl";
import type { GeoJSONSource, LngLatBoundsLike, StyleSpecification } from "maplibre-gl";
import { api } from "../api";

const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
const STYLE: StyleSpecification = {
  version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#f3f1ec" } }],
};
const ROUTE_ROLES = ["baseline route", "flood route", "blocked route"];

interface Props {
  before: GeoJSON.FeatureCollection | null;
  after: GeoJSON.FeatureCollection | null;
  beforeLabel: string;
  afterLabel: string;
}

function bounds(fcs: (GeoJSON.FeatureCollection | null)[]): LngLatBoundsLike | null {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  const visit = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === "number") {
      const [x, y] = c as number[];
      x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
    } else if (Array.isArray(c)) c.forEach(visit);
  };
  for (const fc of fcs) {
    for (const f of fc?.features ?? []) {
      if (f.properties?.role === "hazard" || !f.geometry || f.geometry.type === "GeometryCollection") continue;
      visit((f.geometry as GeoJSON.Point).coordinates);
    }
  }
  return Number.isFinite(x0) ? [[x0, y0], [x1, y1]] : null;
}

/** Add the base layers and one finding's evidence to a map (same colours as the main map). */
function setup(m: maplibregl.Map, base: { roads: GeoJSON.FeatureCollection; city: GeoJSON.FeatureCollection }) {
  m.addSource("roads", { type: "geojson", data: base.roads });
  m.addSource("city", { type: "geojson", data: base.city });
  m.addSource("evidence", { type: "geojson", data: EMPTY });
  m.addLayer({ id: "hazard", type: "fill", source: "evidence", filter: ["==", ["get", "role"], "hazard"],
    paint: { "fill-color": "#3b82f6", "fill-opacity": 0.35 } });
  m.addLayer({ id: "roads", type: "line", source: "roads",
    paint: { "line-color": ["case", ["to-boolean", ["get", "bridge"]], "#7c3aed", "#8a8378"],
      "line-width": ["match", ["get", "highway"], ["primary", "trunk", "secondary"], 2.2, ["tertiary"], 1.4, 0.7] } });
  m.addLayer({ id: "city", type: "line", source: "city", paint: { "line-color": "#1f1b16", "line-width": 2 } });
  m.addLayer({ id: "ev-fill", type: "fill", source: "evidence",
    filter: ["all", ["in", ["geometry-type"], ["literal", ["Polygon", "MultiPolygon"]]], ["!=", ["get", "role"], "hazard"]],
    paint: { "fill-color": "#f97316", "fill-opacity": 0.55, "fill-outline-color": "#7c2d12" } });
  m.addLayer({ id: "ev-line", type: "line", source: "evidence",
    filter: ["in", ["geometry-type"], ["literal", ["LineString", "MultiLineString"]]],
    paint: {
      "line-color": ["match", ["get", "role"], "baseline route", "#2563eb", "flood route", "#16a34a", "blocked route", "#dc2626",
        "flooded road", "#dc2626", "unlisted road", "#dc2626", "closed road", "#dc2626", "listed road", "#15803d",
        "bridge", "#7c3aed", "#111827"],
      "line-width": ["match", ["get", "role"], "plan route", 5, "flooded road", 6, "blocked route", 6, 4],
      "line-opacity": 0.9,
      "line-dasharray": ["case", ["in", ["get", "role"], ["literal", ROUTE_ROLES.slice(0, 2)]], ["literal", [2, 1]], ["literal", [1, 0]]],
    } });
  m.addLayer({ id: "ev-point", type: "circle", source: "evidence", filter: ["in", ["geometry-type"], ["literal", ["Point", "MultiPoint"]]],
    paint: {
      "circle-radius": ["match", ["get", "role"], "location", 7, 5],
      "circle-color": ["match", ["get", "role"], "location", "#b91c1c", "shelter", "#15803d", "#111827"],
      "circle-stroke-color": "#fff", "circle-stroke-width": 2,
    } });
}

/**
 * Before/after swipe: two maps stacked, kept on the same view; the "after" map is revealed right of the handle.
 * Each side shows only the evidence its own finding stored.
 */
export function SwipeMap({ before, after, beforeLabel, afterLabel }: Props) {
  const leftBox = useRef<HTMLDivElement>(null);
  const rightBox = useRef<HTMLDivElement>(null);
  const maps = useRef<[maplibregl.Map, maplibregl.Map] | null>(null);
  const [ready, setReady] = useState(false);
  const [split, setSplit] = useState(50);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!leftBox.current || !rightBox.current) return;
    const opts = { style: STYLE, center: [-98.62, 29.49] as [number, number], zoom: 13, attributionControl: false as const };
    const a = new maplibregl.Map({ container: leftBox.current, ...opts });
    const b = new maplibregl.Map({ container: rightBox.current, ...opts });
    b.addControl(new maplibregl.AttributionControl({ compact: true,
      customAttribution: "© OpenStreetMap contributors (ODbL) · FEMA NFHL · U.S. Census Bureau" }));
    maps.current = [a, b];
    let syncing = false;
    const sync = (from: maplibregl.Map, to: maplibregl.Map) => () => {
      if (syncing) return;
      syncing = true;
      to.jumpTo({ center: from.getCenter(), zoom: from.getZoom(), bearing: from.getBearing(), pitch: from.getPitch() });
      syncing = false;
    };
    a.on("move", sync(a, b));
    b.on("move", sync(b, a));
    let loaded = 0;
    Promise.all([api.layer("roads"), api.layer("city_boundary")]).then(([roads, city]) => {
      for (const m of [a, b]) {
        const go = () => { setup(m, { roads, city }); if (++loaded === 2) setReady(true); };
        if (m.loaded()) go(); else m.once("load", go);
      }
    }).catch((e) => setError(e instanceof Error ? e.message : String(e)));
    return () => { a.remove(); b.remove(); maps.current = null; };
  }, []);

  useEffect(() => {
    if (!ready || !maps.current) return;
    const [a, b] = maps.current;
    (a.getSource("evidence") as GeoJSONSource).setData(before ?? EMPTY);
    (b.getSource("evidence") as GeoJSONSource).setData(after ?? EMPTY);
    const bb = bounds([before, after]);
    if (bb) requestAnimationFrame(() => { a.resize(); b.resize(); a.fitBounds(bb, { padding: 60, maxZoom: 16, duration: 0 }); });
  }, [ready, before, after]);

  return (
    <div className="swipe">
      <div ref={leftBox} className="swipe-map" />
      <div ref={rightBox} className="swipe-map" style={{ clipPath: `inset(0 0 0 ${split}%)` }} />
      <div className="swipe-handle" style={{ left: `${split}%` }} />
      <input className="swipe-range" type="range" min={0} max={100} value={split} aria-label="Before / after divider"
        onChange={(e) => setSplit(Number(e.target.value))} />
      <div className="swipe-label left">◀ Before · {beforeLabel}</div>
      <div className="swipe-label right">After · {afterLabel} ▶</div>
      {error && <div className="swipe-error">{error}</div>}
      {!before?.features.length && !after?.features.length && <div className="swipe-empty">This finding has no map evidence (a text check).</div>}
    </div>
  );
}
