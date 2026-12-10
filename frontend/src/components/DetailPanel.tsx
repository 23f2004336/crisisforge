import { useEffect, useState } from "react";
import { api } from "../api";
import { KIND_LABEL, METHOD_LABEL, PLACEABLE, STATUS_LABEL } from "../lib/filter";
import type { Assumption, AuditEvent, Candidate } from "../types";
import { KINDS } from "../types";

interface Props {
  a: Assumption;
  reviewer: string;
  onChanged: (updated: Assumption) => void;
  candidates: Candidate[];
  onCandidates: (c: Candidate[]) => void;
  pending: { lon: number; lat: number } | null;
  onPending: (p: { lon: number; lat: number } | null) => void;
  placing: boolean;
  onPlacing: (on: boolean) => void;
  onShowOnMap: (lon: number, lat: number) => void;
  onShowPage: (page: number) => void;
  auditVersion: number;
  /** extra review tools for this kind of assumption (e.g. route tracing) */
  extra?: React.ReactNode;
}

type Mode = "idle" | "correct" | "reject";

export function DetailPanel(p: Props) {
  const { a, reviewer } = p;
  const [mode, setMode] = useState<Mode>("idle");
  const [note, setNote] = useState("");
  const [statement, setStatement] = useState(a.effective_statement);
  const [kind, setKind] = useState(a.effective_kind);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [locError, setLocError] = useState<string | null>(null);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [geocoderNote, setGeocoderNote] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [placeNote, setPlaceNote] = useState("");

  useEffect(() => {
    setMode("idle"); setNote(""); setStatement(a.effective_statement); setKind(a.effective_kind);
    setError(null); setLocError(null); setGeocoderNote(null); setSearch(""); setPlaceNote("");
  }, [a.assumption_id]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    api.audit(a.plan_id, a.assumption_id).then((r) => setEvents(r.events)).catch(() => setEvents([]));
  }, [a.plan_id, a.assumption_id, p.auditVersion]);

  useEffect(() => {
    setLocError(null);
  }, [p.pending]);

  const placeable = PLACEABLE.has(a.effective_kind) && a.status !== "HUMAN_REJECTED";
  useEffect(() => {
    if (!placeable) {
      p.onCandidates([]);
      return;
    }
    api.candidates(a.plan_id, a.assumption_id, false).then((r) => p.onCandidates(r.candidates)).catch(() => p.onCandidates([]));
  }, [a.assumption_id, placeable]); // eslint-disable-line react-hooks/exhaustive-deps

  /** Runs one review/location action; resolves true only if the server accepted it. */
  async function act(fn: () => Promise<Assumption>, where: "review" | "location" = "review"): Promise<boolean> {
    const show = where === "review" ? setError : setLocError;
    if (!reviewer.trim()) {
      show("Enter your name as reviewer (top right) first.");
      return false;
    }
    setBusy(true); setError(null); setLocError(null);
    try {
      const updated = await fn();
      setMode("idle"); setNote("");
      p.onChanged(updated);
      return true;
    } catch (err) {
      show(err instanceof Error ? err.message : String(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  const verify = () => act(() => api.review(a.plan_id, a.assumption_id, { decision: "verified", reviewer }));
  const verifyCorrected = () =>
    act(() => api.review(a.plan_id, a.assumption_id, {
      decision: "verified", reviewer, note: note || undefined,
      corrected_statement: statement.trim() !== a.statement ? statement.trim() : undefined,
      corrected_kind: kind !== a.kind ? kind : undefined,
    }));
  const reject = () => act(() => api.review(a.plan_id, a.assumption_id, { decision: "rejected", reviewer, note }));
  const reopen = () => act(() => api.reopen(a.plan_id, a.assumption_id, reviewer));
  const use = (c: Candidate) =>
    act(() => api.place(a.plan_id, a.assumption_id, {
      lon: c.lon, lat: c.lat, reviewer, source_ref: c.source_ref, label: c.label,
      method: c.method === "geocoder" ? "geocoder_candidate" : "osm_candidate",
    }), "location").then((ok) => ok && p.onPlacing(false));
  const confirmManual = () =>
    p.pending && act(() => api.place(a.plan_id, a.assumption_id, {
      ...p.pending!, method: "manual", reviewer, note: placeNote || undefined, label: a.subject,
    }), "location").then((ok) => { if (ok) { p.onPending(null); p.onPlacing(false); } });
  const removeLocation = () => act(() => api.unplace(a.plan_id, a.assumption_id, reviewer), "location");

  async function askGeocoder() {
    setGeocoderNote("Asking OpenStreetMap Nominatim (rate-limited; cached)…");
    try {
      const r = await api.candidates(a.plan_id, a.assumption_id, true);
      p.onCandidates(r.candidates);
      setGeocoderNote(r.geocoder_error ? `Geocoder failed: ${r.geocoder_error}` : null);
    } catch (err) {
      setGeocoderNote(err instanceof Error ? err.message : String(err));
    }
  }
  async function searchOsm() {
    if (search.trim().length < 2) return;
    const r = await api.searchFeatures(search);
    p.onCandidates(r.features.map((f) => ({ ...f, method: "osm_name" })));
  }

  return (
    <section className="detail">
      <header className="detail-head">
        <div>
          <span className={`kind kind-${a.effective_kind}`}>{KIND_LABEL[a.effective_kind] ?? a.effective_kind}</span>
          <span className={`status status-${a.status.toLowerCase()}`}>{STATUS_LABEL[a.status]}</span>
        </div>
        <h2>{a.subject}</h2>
      </header>

      <div className="block">
        <div className="label">{a.review?.corrected_statement ? "AI statement (as extracted)" : "What the plan assumes (AI-extracted)"}</div>
        <p className={a.review?.corrected_statement ? "struck" : ""}>{a.statement}</p>
        {a.review?.corrected_statement && (
          <>
            <div className="label">Corrected by {a.review.reviewer}</div>
            <p>{a.review.corrected_statement}</p>
          </>
        )}
      </div>

      <div className="block quote-block">
        <div className="label">
          Printed on <button className="link" onClick={() => p.onShowPage(a.page)}>page {a.page}</button>
          {a.quote_occurrences_on_page > 1 && <span className="warn"> · appears {a.quote_occurrences_on_page}× on this page</span>}
        </div>
        <blockquote>{a.quote}</blockquote>
        <div className="muted small">The quote shown is the page's own text, located word for word by the server.</div>
      </div>

      {(a.places.length > 0 || a.numbers.length > 0) && (
        <div className="block chips">
          {a.places.map((x) => <span key={x} className="chip">{x}</span>)}
          {a.numbers.map((n) => <span key={n.value} className="chip chip-num">{n.value}{n.unit ? ` ${n.unit}` : ""}</span>)}
        </div>
      )}

      {a.ambiguity && (
        <div className="block callout">
          <div className="label">Flagged as unclear by the extractor</div>
          {a.ambiguity}
        </div>
      )}

      <div className="block review">
        <div className="label">Your decision</div>
        {a.review ? (
          <div className="decided">
            <strong>{a.review.decision === "verified" ? "Verified" : "Rejected"}</strong> by {a.review.reviewer},{" "}
            {new Date(a.review.reviewed_at).toLocaleString()}
            {a.review.note && <div className="muted">“{a.review.note}”</div>}
            <button className="btn ghost" onClick={reopen} disabled={busy}>Reopen</button>
          </div>
        ) : mode === "idle" ? (
          <div className="btn-row">
            <button className="btn primary" onClick={verify} disabled={busy}>Verify as written</button>
            <button className="btn" onClick={() => setMode("correct")} disabled={busy}>Verify with correction</button>
            <button className="btn danger" onClick={() => setMode("reject")} disabled={busy}>Reject</button>
          </div>
        ) : mode === "correct" ? (
          <div className="form">
            <label>Corrected statement<textarea value={statement} onChange={(e) => setStatement(e.target.value)} rows={3} maxLength={400} /></label>
            <label>Kind
              <select value={kind} onChange={(e) => setKind(e.target.value)}>
                {KINDS.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
              </select>
            </label>
            <label>Note (optional)<input value={note} onChange={(e) => setNote(e.target.value)} maxLength={1000} /></label>
            <div className="btn-row">
              <button className="btn primary" onClick={verifyCorrected} disabled={busy}>Save correction and verify</button>
              <button className="btn ghost" onClick={() => setMode("idle")}>Cancel</button>
            </div>
          </div>
        ) : (
          <div className="form">
            <label>Why is this wrong? (required)<textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={1000} autoFocus /></label>
            <div className="btn-row">
              <button className="btn danger" onClick={reject} disabled={busy || !note.trim()}>Reject</button>
              <button className="btn ghost" onClick={() => setMode("idle")}>Cancel</button>
            </div>
          </div>
        )}
        {error && <div className="error">{error}</div>}
      </div>

      {p.extra}

      {placeable && (
        <div className="block location">
          <div className="label">Location</div>
          {a.location ? (
            <div className="placed">
              <div>
                <strong>{a.location.label ?? "Point"}</strong> · {METHOD_LABEL[a.location.method]}
                {a.location.source_ref && <span className="muted"> ({a.location.source_ref})</span>}
              </div>
              <div className="muted small">
                {a.location.lat.toFixed(5)}, {a.location.lon.toFixed(5)} · {a.location.inside_city ? "inside the city" : "outside the city limit"} · placed by {a.location.reviewer}
              </div>
              <div className="btn-row">
                <button className="btn ghost" onClick={() => p.onShowOnMap(a.location!.lon, a.location!.lat)}>Show on map</button>
                <button className="btn ghost" onClick={removeLocation} disabled={busy}>Remove</button>
              </div>
            </div>
          ) : (
            <div className="muted small">Not placed yet. Choose a suggestion or place it by hand. Suggestions are never applied automatically.</div>
          )}

          <ol className="cands">
            {p.candidates.map((c, i) => (
              <li key={`${c.lon},${c.lat},${i}`} className={c.precision === "street" ? "cand-weak" : ""}>
                <span className="cand-num">{i + 1}</span>
                <div className="cand-body">
                  <div className="cand-label">{c.label}</div>
                  <div className="muted small">
                    {METHOD_LABEL[c.method] ?? c.method} · match {Math.round(c.score * 100)}%
                    {c.precision === "street" && <span className="warn"> · street only: does not locate a building</span>}
                    {c.missing_words && c.missing_words.length > 0 && <span className="warn"> · lacks “{c.missing_words.join(", ")}”</span>}
                    {!c.inside_city && <span> · outside city limit</span>}
                  </div>
                </div>
                <button className="btn ghost small" onClick={() => p.onShowOnMap(c.lon, c.lat)}>View</button>
                <button className="btn small" onClick={() => use(c)} disabled={busy || c.precision === "street"}>Use</button>
              </li>
            ))}
            {p.candidates.length === 0 && <li className="muted small">No suggestions from OpenStreetMap.</li>}
          </ol>
          <div className="btn-row">
            <button className="btn ghost small" onClick={askGeocoder}>Ask geocoder</button>
            <input className="small-input" placeholder="Search OSM names…" value={search}
              onChange={(e) => setSearch(e.target.value)} onKeyDown={(e) => e.key === "Enter" && searchOsm()} />
            <button className={`btn small ${p.placing ? "primary" : ""}`} onClick={() => { p.onPlacing(!p.placing); p.onPending(null); }}>
              {p.placing ? "Cancel placing" : "Place by hand"}
            </button>
          </div>
          {geocoderNote && <div className="muted small">{geocoderNote}</div>}
          {locError && <div className="error">{locError}</div>}
          {p.placing && p.pending && (
            <div className="form">
              <div className="small">Unsaved point {p.pending.lat.toFixed(5)}, {p.pending.lon.toFixed(5)}</div>
              <label>How do you know it is here? (optional)<input value={placeNote} onChange={(e) => setPlaceNote(e.target.value)} maxLength={1000} /></label>
              <button className="btn primary" onClick={confirmManual} disabled={busy}>Save this location</button>
            </div>
          )}
        </div>
      )}

      <details className="block history">
        <summary>History ({events.length})</summary>
        <ul>
          {events.map((e) => (
            <li key={e.event_id}>
              <span className="muted small">{new Date(e.at).toLocaleString()}</span> {e.actor}: {e.action.replace(".", " ")}
            </li>
          ))}
          <li className="muted small">Extracted by {a.source} at {new Date(a.created_at).toLocaleString()}</li>
        </ul>
      </details>
    </section>
  );
}
