import { useEffect, useRef, useState } from "react";
import * as maplibregl from "maplibre-gl";
import type { GeoJSONSource, ImageSource, LngLatBoundsLike, MapLayerMouseEvent, MapMouseEvent } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
// MapLibre 6 runs its tile worker from a separate module; let Vite emit it and tell MapLibre where it is.
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { api } from "../api";
import { paint } from "../lib/hand";
import type { Candidate, FemaSummary, HandMeta, HazardKind } from "../types";
import { Badge } from "./Badge";
import { type Hazard, HazardPanel } from "./HazardPanel";
import { SyntheticBanner } from "./HazardBanner";

interface Props {
  planId: string;
  locationsVersion: number; // bump to refetch placed locations
  selectedId: number | null;
  candidates: Candidate[];
  pending: { lon: number; lat: number } | null;
  placing: boolean;
  focus: { lon: number; lat: number; key: number } | null;
  onMapClick: (lon: number, lat: number) => void;
  reviewer: string;
  /** evidence of the selected finding, drawn on top and zoomed to; key changes force a re-zoom */
  evidence?: { fc: GeoJSON.FeatureCollection; key: number } | null;
  /** switch the hazard display (e.g. to the scenario a finding was computed for) */
  hazardRequest?: { kind: HazardKind; stage: number; key: number } | null;
  /** banner text while the map is collecting clicks */
  placingHint?: string;
  /** a route being traced (live) or the confirmed route of the selected assumption */
  trace?: { waypoints: [number, number][]; line: GeoJSON.Geometry | null; live: boolean } | null;
}

const ROUTE_ROLES = ["baseline route", "flood route", "blocked route"];
// an "ant path": the dash pattern shifts each frame so the line appears to flow in its drawing direction
const DASHES: number[][] = [
  [0, 4, 3], [0.5, 4, 2.5], [1, 4, 2], [1.5, 4, 1.5], [2, 4, 1], [2.5, 4, 0.5], [3, 4, 0],
  [0, 0.5, 3, 3.5], [0, 1, 3, 3], [0, 1.5, 3, 2.5], [0, 2, 3, 2], [0, 2.5, 3, 1.5], [0, 3, 3, 1], [0, 3.5, 3, 0.5],
];
type Phase = "static" | "before" | "after";

maplibregl.setWorkerUrl(workerUrl);

const EMPTY: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };
const ATTRIBUTION =
  "Roads, buildings, creeks &amp; features © <a href='https://www.openstreetmap.org/copyright' target='_blank' rel='noreferrer'>OpenStreetMap contributors</a> (ODbL) · " +
  "Flood zones: FEMA NFHL via Esri Living Atlas mirror · Elevation: USGS 3DEP · Boundary: U.S. Census Bureau";
const FEMA_CLASSES: Record<string, string[]> = {
  fema_1pct: ["floodway", "1pct"],
  fema_0_2pct: ["floodway", "1pct", "0.2pct"],
};

interface HandRaster {
  codes: Uint8Array;
  image: ImageData;
}

/** Decode the server's one-byte-per-pixel PNG exactly (no colour management, no premultiplication). */
async function loadHandRaster(meta: HandMeta): Promise<HandRaster> {
  const res = await fetch(api.handPng);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  const bitmap = await createImageBitmap(await res.blob(), { colorSpaceConversion: "none", premultiplyAlpha: "none" });
  const { width, height } = bitmap;
  if (width !== meta.display.width || height !== meta.display.height) throw new Error("display image does not match its metadata");
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  ctx.drawImage(bitmap, 0, 0);
  const rgba = ctx.getImageData(0, 0, width, height).data;
  const codes = new Uint8Array(width * height);
  for (let i = 0; i < codes.length; i++) codes[i] = rgba[i * 4];
  return { codes, image: new ImageData(width, height) };
}

/**
 * The map draws only CrisisForge's own pinned layers: no third-party basemap tiles are requested.
 * Scenario A (FEMA zones) and Scenario B (synthetic water stage) are never drawn as one layer.
 */
export function MapView(props: Props) {
  const { planId, locationsVersion, selectedId, candidates, pending, placing, focus, onMapClick, reviewer, evidence, hazardRequest,
    placingHint, trace } = props;
  const box = useRef<HTMLDivElement | null>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const markers = useRef<maplibregl.Marker[]>([]);
  const clickRef = useRef(onMapClick);
  const placingRef = useRef(placing);
  const hazardRef = useRef<Hazard>({ kind: "fema_1pct", stage: 1.0, compareFema: true });
  const raster = useRef<HandRaster | null>(null);
  const inspect = useRef<maplibregl.Popup | null>(null);
  const [ready, setReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hazard, setHazard] = useState<Hazard>(hazardRef.current);
  const [meta, setMeta] = useState<HandMeta | null>(null);
  const [metaError, setMetaError] = useState<string | null>(null);
  const [fema, setFema] = useState<FemaSummary | null>(null);
  const [rasterReady, setRasterReady] = useState(false);
  const [drawMs, setDrawMs] = useState<number | null>(null);
  const [showCut, setShowCut] = useState(false);
  const [cut, setCut] = useState<{ flooded: number; bridges: number; loading: boolean; error?: string } | null>(null);
  const [phase, setPhase] = useState<Phase>("static");
  const [playing, setPlaying] = useState(false);
  const hasFlows = !!evidence?.fc.features.some((f) => ROUTE_ROLES.includes(String(f.properties?.role)));
  clickRef.current = onMapClick;
  placingRef.current = placing;
  hazardRef.current = hazard;

  useEffect(() => {
    api.handMeta().then(setMeta).catch((e) => setMetaError(e instanceof Error ? e.message : String(e)));
    api.femaSummary().then(setFema).catch(() => setFema(null));
  }, []);

  useEffect(() => {
    if (!box.current) return;
    const m = new maplibregl.Map({
      container: box.current,
      style: { version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#f3f1ec" } }] },
      center: [-98.62, 29.49],
      zoom: 13,
      attributionControl: false,
    });
    m.addControl(new maplibregl.AttributionControl({ compact: false, customAttribution: ATTRIBUTION }));
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "top-right");
    map.current = m;
    m.on("click", async (e: MapMouseEvent) => {
      if (placingRef.current) return clickRef.current(e.lngLat.lng, e.lngLat.lat);
      if (hazardRef.current.kind !== "synthetic_hand") return;
      try {
        const r = await api.handAt(e.lngLat.lng, e.lngLat.lat);
        const stage = hazardRef.current.stage;
        const text = r.hand_m === null
          ? `Synthetic model: ${r.meaning}.`
          : `Synthetic: ${r.hand_m.toFixed(2)} m above nearest drainage, so it floods from a stage of ${r.hand_m.toFixed(2)} m` +
            (r.hand_m <= stage ? ` (flooded at ${stage.toFixed(1)} m).` : ` (dry at ${stage.toFixed(1)} m).`);
        inspect.current?.remove();
        inspect.current = new maplibregl.Popup({ closeButton: true, maxWidth: "260px" }).setLngLat(e.lngLat).setText(text).addTo(m);
      } catch {
        /* inspection is a convenience; ignore failures */
      }
    });

    m.on("load", async () => {
      try {
        const [area, city, flood, roads] = await Promise.all(
          ["analysis_area", "city_boundary", "flood_zones", "roads"].map((n) => api.layer(n)),
        );
        m.addSource("buildings", { type: "geojson", data: EMPTY });
        m.addSource("water", { type: "geojson", data: EMPTY });
        m.addSource("flood", { type: "geojson", data: flood });
        m.addSource("roads", { type: "geojson", data: roads });
        m.addSource("city", { type: "geojson", data: city });
        m.addSource("area", { type: "geojson", data: area });
        m.addSource("locations", { type: "geojson", data: EMPTY });
        m.addSource("evidence", { type: "geojson", data: EMPTY });
        m.addSource("road-status", { type: "geojson", data: EMPTY });
        m.addSource("trace", { type: "geojson", data: EMPTY });
        m.addLayer({ id: "buildings-fill", type: "fill", source: "buildings", minzoom: 13,
          paint: { "fill-color": "#ddd5c7", "fill-outline-color": "#cbc1b0" } });
        m.addLayer({
          id: "flood-fill", type: "fill", source: "flood",
          paint: {
            "fill-color": ["match", ["get", "zone_class"],
              "floodway", "#1d4ed8", "1pct", "#3b82f6", "0.2pct", "#93c5fd", "1pct_future", "#bfdbfe", "#ffffff"],
            "fill-opacity": ["match", ["get", "zone_class"], "floodway", 0.5, "1pct", 0.35, "0.2pct", 0.3, "1pct_future", 0.25, 0],
          },
        });
        m.addLayer({ id: "flood-outline", type: "line", source: "flood", layout: { visibility: "none" },
          filter: ["in", ["get", "zone_class"], ["literal", FEMA_CLASSES.fema_1pct]],
          paint: { "line-color": "#1d4ed8", "line-width": 1.5 } });
        m.addLayer({
          id: "water-line", type: "line", source: "water",
          paint: {
            "line-color": "#0284c7",
            "line-width": ["match", ["get", "waterway"], ["river", "stream"], 2, 1],
            "line-opacity": ["case", ["to-boolean", ["get", "tunnel"]], 0.35, 0.9],
          },
        });
        m.addLayer({
          id: "roads-line", type: "line", source: "roads",
          paint: {
            "line-color": ["case", ["to-boolean", ["get", "bridge"]], "#7c3aed", "#8a8378"],
            "line-width": ["match", ["get", "highway"], ["primary", "trunk", "secondary"], 2.2, ["tertiary"], 1.4, 0.7],
          },
        });
        m.addLayer({ id: "cut-line", type: "line", source: "road-status", layout: { visibility: "none" },
          paint: {
            "line-color": ["match", ["get", "status"], "hazard_bridge", "#7c3aed", "#dc2626"],
            "line-width": 3, "line-opacity": 0.85,
            "line-dasharray": ["match", ["get", "status"], "hazard_bridge", ["literal", [1, 1]], ["literal", [1, 0]]],
          } });
        m.addLayer({ id: "area-line", type: "line", source: "area", paint: { "line-color": "#6b6459", "line-dasharray": [2, 2], "line-width": 1 } });
        m.addLayer({ id: "city-line", type: "line", source: "city", paint: { "line-color": "#1f1b16", "line-width": 2 } });
        m.addLayer({
          id: "loc-circle", type: "circle", source: "locations",
          paint: {
            "circle-radius": ["case", ["==", ["get", "assumption_id"], selectedId ?? -1], 9, 6],
            "circle-color": ["match", ["get", "status"], "HUMAN_VERIFIED", "#15803d", "HUMAN_REJECTED", "#9ca3af", "#b45309"],
            "circle-stroke-color": "#ffffff", "circle-stroke-width": 2,
          },
        });
        // evidence of the selected finding (the hazard itself is already drawn by the scenario layers)
        m.addLayer({ id: "evidence-fill", type: "fill", source: "evidence",
          filter: ["all", ["in", ["geometry-type"], ["literal", ["Polygon", "MultiPolygon"]]], ["!=", ["get", "role"], "hazard"]],
          paint: { "fill-color": "#f97316", "fill-opacity": 0.55, "fill-outline-color": "#7c2d12" } });
        m.addLayer({ id: "evidence-line", type: "line", source: "evidence",
          filter: ["all", ["in", ["geometry-type"], ["literal", ["LineString", "MultiLineString"]]],
            ["!", ["in", ["get", "role"], ["literal", ROUTE_ROLES]]]],
          paint: {
            "line-color": ["match", ["get", "role"], "unlisted road", "#dc2626", "listed road", "#15803d", "bridge", "#7c3aed",
              "closed road", "#dc2626", "flooded road", "#dc2626", "plan route", "#111827", "#111827"],
            "line-width": ["match", ["get", "role"], "plan route", 5, "flooded road", 6, 4], "line-opacity": 0.9,
          } });
        // evacuation flows: baseline routes (blue), routes once flooded roads are removed (green), routes lost (red)
        m.addLayer({ id: "flow-blocked", type: "line", source: "evidence", filter: ["==", ["get", "role"], "blocked route"],
          paint: { "line-color": "#dc2626", "line-width": 6, "line-opacity": 0.85 } });
        m.addLayer({ id: "flow-base", type: "line", source: "evidence", filter: ["==", ["get", "role"], "baseline route"],
          layout: { "line-cap": "butt" },
          paint: { "line-color": "#2563eb", "line-width": 4, "line-opacity": 0.9, "line-dasharray": DASHES[0] } });
        m.addLayer({ id: "flow-flood", type: "line", source: "evidence", filter: ["==", ["get", "role"], "flood route"],
          paint: { "line-color": "#16a34a", "line-width": 4, "line-opacity": 0.95, "line-dasharray": DASHES[0] } });
        m.addLayer({ id: "trace-line", type: "line", source: "trace", filter: ["!=", ["geometry-type"], "Point"],
          paint: { "line-color": "#0f766e", "line-width": 5, "line-opacity": 0.85 } });
        m.addLayer({ id: "trace-point", type: "circle", source: "trace", filter: ["==", ["geometry-type"], "Point"],
          paint: {
            "circle-radius": 6, "circle-stroke-color": "#fff", "circle-stroke-width": 2,
            "circle-color": ["match", ["get", "pos"], "first", "#15803d", "last", "#b91c1c", "#0f766e"],
          } });
        m.addLayer({ id: "evidence-point", type: "circle", source: "evidence", filter: ["in", ["geometry-type"], ["literal", ["Point", "MultiPoint"]]],
          paint: { "circle-radius": 5, "circle-color": "#111827", "circle-stroke-color": "#fff", "circle-stroke-width": 2 } });
        const hover = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10 });
        const showHover = (layer: string, text: (p: Record<string, unknown>) => string | null) => {
          m.on("mouseenter", layer, (e: MapLayerMouseEvent) => {
            const p = e.features?.[0]?.properties;
            const t = p ? text(p) : null;
            if (!t) return;
            m.getCanvas().style.cursor = "pointer";
            hover.setLngLat(e.lngLat).setText(t).addTo(m);
          });
          m.on("mouseleave", layer, () => {
            m.getCanvas().style.cursor = placingRef.current ? "crosshair" : "";
            hover.remove();
          });
        };
        showHover("loc-circle", (p) => `${p.subject} · ${String(p.status).replace("_", " ").toLowerCase()} · ${p.method}`);
        showHover("water-line", (p) => (p.name ? `${p.name} (${p.waterway}, OSM)` : null));
        showHover("evidence-line", (p) => (p.label ? `${p.label} · ${p.role}` : null));
        showHover("evidence-fill", (p) => (p.label ? `${p.label} · ${p.role}` : null));
        const flowText = (p: Record<string, unknown>) => `${p.label} · ${p.role}${p.minutes != null ? ` · ${p.minutes} min` : ""}`;
        showHover("flow-base", flowText);
        showHover("flow-flood", flowText);
        showHover("flow-blocked", flowText);
        showHover("cut-line", (p) => `${p.name || "(unnamed road)"} · ${p.status === "hazard_bridge" ? "bridge over the hazard (kept open; needs local knowledge)" : `cut: ${p.inside_m} m in the hazard`}`);
        const [minx, miny, maxx, maxy] = bbox(area);
        m.fitBounds([[minx, miny], [maxx, maxy]] as LngLatBoundsLike, { padding: 24, duration: 0 });
        setReady(true);
        // basemap detail loads after the essentials so the map is usable at once
        api.layer("waterways").then((fc) => (m.getSource("water") as GeoJSONSource).setData(fc)).catch(() => undefined);
        api.layer("buildings").then((fc) => (m.getSource("buildings") as GeoJSONSource).setData(fc)).catch(() => undefined);
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      }
    });
    return () => m.remove();
    // the map is created once; later props are applied by the effects below
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // the synthetic raster is fetched the first time it is needed, then recoloured locally on every stage change
  useEffect(() => {
    const m = map.current;
    if (!ready || !m || !meta || hazard.kind !== "synthetic_hand" || raster.current) return;
    loadHandRaster(meta)
      .then((r) => {
        raster.current = r;
        m.addSource("hand", { type: "image", coordinates: meta.display.coordinates as never });
        m.addLayer({ id: "hand-raster", type: "raster", source: "hand",
          paint: { "raster-resampling": "nearest", "raster-fade-duration": 0 } }, "water-line");
        setRasterReady(true);
      })
      .catch((e) => setMetaError(e instanceof Error ? e.message : String(e)));
  }, [ready, meta, hazard.kind]);

  useEffect(() => {
    const m = map.current;
    if (!ready || !m) return;
    const synthetic = hazard.kind === "synthetic_hand";
    if (!synthetic) {
      m.setFilter("flood-fill", ["in", ["get", "zone_class"], ["literal", FEMA_CLASSES[hazard.kind]]]);
      inspect.current?.remove();
    }
    m.setLayoutProperty("flood-fill", "visibility", synthetic ? "none" : "visible");
    m.setLayoutProperty("flood-outline", "visibility", synthetic && hazard.compareFema ? "visible" : "none");
    if (m.getLayer("hand-raster")) m.setLayoutProperty("hand-raster", "visibility", synthetic ? "visible" : "none");
    if (!synthetic || !raster.current) return;
    const frame = requestAnimationFrame(() => {
      const t0 = performance.now();
      const r = raster.current!;
      paint(r.codes, hazard.stage, r.image.data);
      (m.getSource("hand") as ImageSource).updateImage({ image: r.image });
      m.once("render", () => setDrawMs(performance.now() - t0));
      m.triggerRepaint();
    });
    return () => cancelAnimationFrame(frame);
  }, [ready, rasterReady, hazard]);

  useEffect(() => {
    if (!ready || !map.current) return;
    api.locations(planId).then((fc) => (map.current?.getSource("locations") as GeoJSONSource | undefined)?.setData(fc));
  }, [ready, planId, locationsVersion]);

  useEffect(() => {
    if (!ready || !map.current) return;
    map.current.setPaintProperty("loc-circle", "circle-radius", ["case", ["==", ["get", "assumption_id"], selectedId ?? -1], 9, 6]);
  }, [ready, selectedId]);

  useEffect(() => {
    const m = map.current;
    if (!m) return;
    markers.current.forEach((mk) => mk.remove());
    markers.current = candidates.map((c, i) => {
      const el = document.createElement("div");
      el.className = `cand-marker ${c.precision === "street" ? "cand-street" : ""}`;
      el.textContent = String(i + 1);
      el.title = c.label;
      return new maplibregl.Marker({ element: el }).setLngLat([c.lon, c.lat]).addTo(m);
    });
    if (pending) {
      const el = document.createElement("div");
      el.className = "pending-marker";
      el.title = "Unsaved point";
      markers.current.push(new maplibregl.Marker({ element: el }).setLngLat([pending.lon, pending.lat]).addTo(m));
    }
  }, [candidates, pending]);

  useEffect(() => {
    if (focus && map.current) map.current.flyTo({ center: [focus.lon, focus.lat], zoom: Math.max(map.current.getZoom(), 16), duration: 600 });
  }, [focus]);

  useEffect(() => {
    if (map.current) map.current.getCanvas().style.cursor = placing ? "crosshair" : "";
  }, [placing]);

  useEffect(() => {
    const m = map.current;
    if (!ready || !m) return;
    const fc = evidence?.fc ?? EMPTY;
    (m.getSource("evidence") as GeoJSONSource).setData(fc);
    const shown = { ...fc, features: fc.features.filter((f) => f.properties?.role !== "hazard") };
    if (!evidence || !shown.features.length) return;
    const [minx, miny, maxx, maxy] = bbox(shown);
    // the map may have been hidden (other tab) until this render: measure it again before zooming
    const frame = requestAnimationFrame(() => {
      m.resize();
      m.fitBounds([[minx, miny], [maxx, maxy]] as LngLatBoundsLike, { padding: 120, maxZoom: 17, duration: 600 });
    });
    return () => cancelAnimationFrame(frame);
  }, [ready, evidence]);

  // roads cut by the hazard shown on the map (computed by the server with the same rule as the checks)
  useEffect(() => {
    const m = map.current;
    if (!ready || !m) return;
    m.setLayoutProperty("cut-line", "visibility", showCut ? "visible" : "none");
    if (!showCut) return;
    let live = true;
    setCut((c) => ({ flooded: c?.flooded ?? 0, bridges: c?.bridges ?? 0, loading: true }));
    const t = setTimeout(() => {
      api.roadStatus(hazard.kind, Math.round(hazard.stage * 100) / 100)
        .then((fc) => {
          if (!live) return;
          (m.getSource("road-status") as GeoJSONSource).setData(fc);
          setCut({ flooded: fc.crisisforge.flooded, bridges: fc.crisisforge.hazard_bridges, loading: false });
        })
        .catch((e) => live && setCut({ flooded: 0, bridges: 0, loading: false, error: e instanceof Error ? e.message : String(e) }));
    }, 500);
    return () => { live = false; clearTimeout(t); };
  }, [ready, showCut, hazard.kind, hazard.kind === "synthetic_hand" ? hazard.stage : 0]); // eslint-disable-line react-hooks/exhaustive-deps

  // the traced or confirmed route of the selected assumption
  useEffect(() => {
    const m = map.current;
    if (!ready || !m) return;
    const feats: GeoJSON.Feature[] = [];
    if (trace?.line) feats.push({ type: "Feature", properties: {}, geometry: trace.line });
    (trace?.waypoints ?? []).forEach(([lon, lat], i, all) => feats.push({
      type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] },
      properties: { pos: i === 0 ? "first" : i === all.length - 1 ? "last" : "mid" },
    }));
    (m.getSource("trace") as GeoJSONSource).setData({ type: "FeatureCollection", features: feats });
  }, [ready, trace]);

  // evacuation-flow animation: "before" shows the routes on the full network, "after" once flooded roads are removed
  useEffect(() => {
    const m = map.current;
    if (!ready || !m) return;
    const vis = (id: string, on: boolean) => m.setLayoutProperty(id, "visibility", on ? "visible" : "none");
    vis("flow-base", true);
    vis("flow-flood", phase !== "before");
    vis("flow-blocked", phase !== "before");
    m.setPaintProperty("flow-base", "line-opacity", phase === "after" ? 0.2 : 0.9);
    if (phase === "static") {
      m.setPaintProperty("flow-base", "line-dasharray", [1, 0]);
      m.setPaintProperty("flow-flood", "line-dasharray", [2, 1]);
      return;
    }
    let step = 0;
    const timer = setInterval(() => {
      step = (step + 1) % DASHES.length;
      m.setPaintProperty(phase === "before" ? "flow-base" : "flow-flood", "line-dasharray", DASHES[step]);
    }, 60);
    return () => clearInterval(timer);
  }, [ready, phase]);

  useEffect(() => {
    if (!playing) return;
    setPhase("before");
    const timer = setInterval(() => setPhase((p) => (p === "before" ? "after" : "before")), 3500);
    return () => clearInterval(timer);
  }, [playing]);

  useEffect(() => { setPlaying(false); setPhase("static"); }, [evidence]);

  useEffect(() => {
    if (hazardRequest) setHazard((h) => ({ ...h, kind: hazardRequest.kind, stage: hazardRequest.stage }));
  }, [hazardRequest]);

  const synthetic = hazard.kind === "synthetic_hand";
  return (
    <div className="map-wrap">
      <div ref={box} className="map" />
      {synthetic && <SyntheticBanner label={meta?.label} stage={hazard.stage} />}
      {placing && <div className="map-banner">{placingHint ?? "Click the map where this place is. Nothing is saved until you confirm."}</div>}
      {hasFlows && (
        <div className="flow-control">
          <button className="btn small primary" onClick={() => { if (playing) { setPlaying(false); setPhase("static"); } else setPlaying(true); }}>
            {playing ? "■ Stop" : "▶ Play evacuation"}
          </button>
          <span className="flow-phase">
            {phase === "before" && <><span className="legend-line" style={{ background: "#2563eb" }} /> Before the flood: quickest routes</>}
            {phase === "after" && <><span className="legend-line" style={{ background: "#16a34a" }} /> Flooded roads removed: reroutes · <span className="legend-line" style={{ background: "#dc2626" }} /> no route left</>}
            {phase === "static" && <>Blue: routes before the flood · green: reroutes · red: no route left</>}
          </span>
        </div>
      )}
      {error && <div className="map-banner map-error">Map layers unavailable: {error}</div>}
      <details className="legend" open>
        <summary className="legend-title">Legend and sources</summary>
        {synthetic ? (
          <div className="legend-row"><span className="legend-swatch" style={{ background: "#c026d3", opacity: 0.6 }} />Synthetic flooded area <Badge p="SYNTHETIC" /></div>
        ) : (
          <>
            <div className="legend-row"><span className="legend-swatch" style={{ background: "#1d4ed8", opacity: 0.5 }} />Floodway <Badge p="AUTHORITATIVE_MIRROR" /></div>
            <div className="legend-row"><span className="legend-swatch" style={{ background: "#3b82f6", opacity: 0.35 }} />1% annual chance</div>
            {hazard.kind === "fema_0_2pct" && <div className="legend-row"><span className="legend-swatch" style={{ background: "#93c5fd", opacity: 0.5 }} />0.2% annual chance</div>}
          </>
        )}
        {synthetic && hazard.compareFema && <div className="legend-row"><span className="legend-line" style={{ background: "#1d4ed8" }} />FEMA 1% outline <Badge p="AUTHORITATIVE_MIRROR" /></div>}
        <div className="legend-row"><span className="legend-dot" style={{ background: "#15803d" }} />Location, assumption verified <Badge p="HUMAN-VERIFIED" /></div>
        <div className="legend-row"><span className="legend-dot" style={{ background: "#b45309" }} />Location, assumption unverified <Badge p="AI-EXTRACTED" /></div>
        <div className="legend-row"><span className="cand-marker legend-cand">1</span>Candidate <Badge p="SUGGESTION" /></div>
        <div className="legend-row"><span className="legend-line" style={{ background: "#0284c7" }} />Creeks, roads, buildings <Badge p="COMMUNITY" /></div>
        <div className="legend-row"><span className="legend-line" style={{ background: "#1f1b16" }} />City limit <Badge p="AUTHORITATIVE" /></div>
        <div className="legend-row"><span className="legend-line dashed" />Analysis area (city + 2 km)</div>
        <label className="legend-row legend-toggle">
          <input type="checkbox" checked={showCut} onChange={(e) => setShowCut(e.target.checked)} />
          <span className="legend-line" style={{ background: "#dc2626" }} />Roads cut by this hazard
          {showCut && cut && (cut.loading ? <span className="muted"> · computing…</span>
            : cut.error ? <span className="error"> · {cut.error}</span>
            : <span className="muted"> · {cut.flooded} segments cut, {cut.bridges} bridge segments kept</span>)}
        </label>
        {showCut && <div className="legend-row"><span className="legend-line" style={{ background: "repeating-linear-gradient(90deg, #7c3aed 0 3px, transparent 3px 6px)" }} />Bridge over the hazard (needs local knowledge) <Badge p="DERIVED" /></div>}
        {trace?.line && <div className="legend-row"><span className="legend-line" style={{ background: "#0f766e" }} />{trace.live ? "Route being traced" : "Confirmed route"} <Badge p={trace.live ? "SUGGESTION" : "HUMAN-VERIFIED"} /></div>}
        {evidence && evidence.fc.features.length > 0 && (
          <div className="legend-row"><span className="legend-swatch" style={{ background: "#f97316" }} />Evidence of the selected finding <Badge p="DERIVED" /></div>
        )}
      </details>
      <HazardPanel hazard={hazard} onHazard={setHazard} meta={meta} metaError={metaError} fema={fema}
        reviewer={reviewer} drawMs={synthetic ? drawMs : null} />
    </div>
  );
}

function bbox(fc: GeoJSON.FeatureCollection): [number, number, number, number] {
  let minx = Infinity, miny = Infinity, maxx = -Infinity, maxy = -Infinity;
  const visit = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === "number") {
      const [x, y] = c as number[];
      minx = Math.min(minx, x); miny = Math.min(miny, y); maxx = Math.max(maxx, x); maxy = Math.max(maxy, y);
    } else if (Array.isArray(c)) c.forEach(visit);
  };
  fc.features.forEach((f: GeoJSON.Feature) => f.geometry && "coordinates" in f.geometry && visit(f.geometry.coordinates));
  return [minx, miny, maxx, maxy];
}
