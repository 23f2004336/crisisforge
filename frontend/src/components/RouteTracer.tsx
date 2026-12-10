import { useEffect, useState } from "react";
import { api } from "../api";
import type { Assumption, ConfirmedRoute, RouteMatch } from "../types";

interface Props {
  a: Assumption;
  reviewer: string;
  tracing: boolean;
  waypoints: [number, number][];
  onTracing: (on: boolean) => void;
  onWaypoints: (w: [number, number][]) => void;
  /** the line to draw: the preview while tracing, otherwise the confirmed route */
  onLine: (line: GeoJSON.Geometry | null) => void;
  onChanged: () => void;
  onShowPage: (n: number) => void;
}

const minutes = (s: number) => `${(s / 60).toFixed(1)} min`;
const km = (m: number) => `${(m / 1000).toFixed(2)} km`;

/**
 * Tracing a route the plan shows only as a drawing. The reviewer clicks points along it in driving order; the server
 * joins them along the road network and lists the streets for comparison with the plan's map. Only a confirmed route
 * is used by the checks (C2, C5).
 */
export function RouteTracer(p: Props) {
  const { a, reviewer, tracing, waypoints } = p;
  const [saved, setSaved] = useState<ConfirmedRoute | null>(null);
  const [preview, setPreview] = useState<RouteMatch | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setSaved(null); setPreview(null); setError(null);
    api.route(a.plan_id, a.assumption_id).then((r) => setSaved(r.route)).catch(() => setSaved(null));
  }, [a.plan_id, a.assumption_id]);

  useEffect(() => {
    if (!tracing) { setPreview(null); setError(null); return; }
    if (waypoints.length < 2) { setPreview(null); setError(null); return; }
    let live = true;
    const t = setTimeout(() => {
      api.matchRoute(a.plan_id, a.assumption_id, waypoints)
        .then((r) => { if (live) { setPreview(r); setError(null); } })
        .catch((e) => { if (live) { setPreview(null); setError(e instanceof Error ? e.message : String(e)); } });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [tracing, waypoints, a.plan_id, a.assumption_id]);

  useEffect(() => {
    p.onLine(tracing ? preview?.geometry ?? null : saved?.geometry ?? null);
  }, [tracing, preview, saved]); // eslint-disable-line react-hooks/exhaustive-deps

  async function confirm() {
    if (!reviewer.trim()) return setError("Enter your name as reviewer first (top right).");
    setBusy(true);
    try {
      const r = await api.confirmRoute(a.plan_id, a.assumption_id, { waypoints, reviewer });
      setSaved(r.route);
      p.onTracing(false);
      p.onWaypoints([]);
      p.onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!reviewer.trim()) return setError("Enter your name as reviewer first (top right).");
    setBusy(true);
    try {
      await api.removeRoute(a.plan_id, a.assumption_id, reviewer);
      setSaved(null);
      p.onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function start() {
    p.onWaypoints(saved && saved.current_network ? saved.waypoints : []);
    p.onTracing(true);
  }

  return (
    <div className="block route-tracer">
      <h3>Route on the road network</h3>
      {saved && !tracing && (
        <div className="route-saved">
          <div><strong>Confirmed route</strong> · {km(saved.length_m)} · {minutes(saved.time_s)} free-flow · by {saved.reviewer}</div>
          {!saved.current_network && <div className="warn">Traced on an older road network: trace it again before it can be checked.</div>}
          <ol className="streets">{saved.streets.map((s, i) => <li key={i}>{s}</li>)}</ol>
          <div className="row">
            <button className="btn small" onClick={start} disabled={busy}>Edit tracing</button>
            <button className="btn small ghost" onClick={remove} disabled={busy}>Remove route</button>
          </div>
        </div>
      )}
      {!saved && !tracing && (
        <>
          <p className="muted small">
            The plan shows this route as a drawing, so the checks cannot use it until a person traces it. Open the plan page
            with the map{a.page ? <> (<button className="link" onClick={() => p.onShowPage(a.page)}>p.{a.page}</button>)</> : null}, then
            click points along the route in driving order.
          </p>
          <button className="btn small primary" onClick={start} disabled={a.status === "HUMAN_REJECTED"}>Trace route</button>
        </>
      )}
      {tracing && (
        <div className="route-live">
          <p className="small">Click the map along the route in driving order: start, each turn, end. Points snap to the nearest
            intersection; the roads between them are filled in by the quickest path, so add a point wherever the plan's route
            leaves the quickest way.</p>
          <div className="small"><strong>{waypoints.length}</strong> point{waypoints.length === 1 ? "" : "s"}
            {preview && <> · {km(preview.length_m)} · {minutes(preview.time_s)} free-flow</>}</div>
          {preview && (
            <>
              <div className="small muted">Streets in order (compare with the plan's map):</div>
              <ol className="streets">{preview.streets.map((s, i) => <li key={i}>{s}</li>)}</ol>
            </>
          )}
          <div className="row">
            <button className="btn small" onClick={() => p.onWaypoints(waypoints.slice(0, -1))} disabled={!waypoints.length}>Undo point</button>
            <button className="btn small ghost" onClick={() => p.onWaypoints([])} disabled={!waypoints.length}>Clear</button>
            <button className="btn small ghost" onClick={() => { p.onTracing(false); p.onWaypoints([]); }}>Cancel</button>
            <button className="btn small primary" onClick={confirm} disabled={busy || !preview}>
              I checked the streets: confirm route
            </button>
          </div>
        </div>
      )}
      {error && <div className="error small">{error}</div>}
    </div>
  );
}
