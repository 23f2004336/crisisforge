import { useEffect, useState } from "react";
import { api } from "../api";
import type { Amendment, Assumption, Candidate, Finding } from "../types";
import { changeText } from "./Compare";

const PLACEABLE = ["shelter", "critical_facility", "staging_area"];

interface Props {
  planId: string;
  f: Finding;
  items: Assumption[];
  reviewer: string;
  onProposed: () => void;
}

/** Under a finding: amendments that answer it, and a form for a person to propose one. A proposal changes nothing
 * until someone accepts it in "Fix & compare"; then the checks must be re-run on the new version to prove it helps. */
export function ProposeFix({ planId, f, items, reviewer, onProposed }: Props) {
  const [list, setList] = useState<Amendment[]>([]);
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState(f.source_assumptions[0]?.assumption_id ?? 0);
  const [action, setAction] = useState<"relocate" | "restate">("restate");
  const [statement, setStatement] = useState("");
  const [numbers, setNumbers] = useState("");
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Candidate[]>([]);
  const [place, setPlace] = useState<Candidate | null>(null);
  const [wording, setWording] = useState("");
  const [rationale, setRationale] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const kindOf = (id: number) => items.find((a) => a.assumption_id === id)?.effective_kind ?? "";
  const canMove = PLACEABLE.includes(kindOf(target));

  const load = () => api.amendments(planId, f.key).then((r) => setList(r.amendments)).catch(() => setList([]));
  useEffect(() => { load(); setOpen(false); setError(null); setTarget(f.source_assumptions[0]?.assumption_id ?? 0); }, [f.finding_id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const src = f.source_assumptions.find((s) => s.assumption_id === target);
    setStatement(src?.statement ?? "");
    setNumbers("");
    if (!PLACEABLE.includes(kindOf(target))) setAction("restate");
  }, [target]); // eslint-disable-line react-hooks/exhaustive-deps

  async function search() {
    if (query.trim().length < 2) return;
    setHits((await api.searchFeatures(query.trim())).features.slice(0, 8));
  }

  async function submit() {
    setBusy(true); setError(null);
    try {
      const nums = numbers.split(",").map((s) => s.trim()).filter(Boolean).map((s) => {
        const [value, ...unit] = s.split(/\s+/);
        return { value, unit: unit.join(" ") };
      });
      const change = action === "relocate"
        ? { action, assumption_id: target, location: { lon: place!.lon, lat: place!.lat, label: place!.label, source_ref: place!.source_ref } }
        : { action, assumption_id: target, statement, ...(nums.length ? { numbers: nums } : {}) };
      await api.propose(planId, { change, wording, rationale, proposed_by: reviewer, run_id: f.run_id, finding_key: f.key });
      setOpen(false); setWording(""); setRationale(""); setPlace(null);
      await load();
      onProposed();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const ready = reviewer.trim() && wording.trim() && rationale.trim() && (action === "relocate" ? !!place : !!statement.trim());
  return (
    <div className="fix">
      <h3>Fix it</h3>
      {list.map((a) => (
        <div key={a.amendment_id} className="small amend-line">
          <strong>{a.id}</strong> <span className={`chip chip-${a.status}`}>{a.status}</span> {changeText(a.change)}
          {a.result_version ? <span className="muted"> → v{a.result_version}</span> : null}
          <span className="muted"> · by {a.proposed_by}</span>
        </div>
      ))}
      {!open ? (
        <button onClick={() => setOpen(true)} disabled={!f.source_assumptions.length}>Propose an amendment…</button>
      ) : (
        <div className="fix-form">
          <label className="small">Assumption to change
            <select value={target} onChange={(e) => setTarget(Number(e.target.value))}>
              {f.source_assumptions.map((s) => <option key={s.assumption_id} value={s.assumption_id}>#{s.assumption_id} p.{s.page}: {s.statement.slice(0, 70)}</option>)}
            </select>
          </label>
          <div className="row small">
            <label><input type="radio" checked={action === "restate"} onChange={() => setAction("restate")} /> Reword</label>
            <label title={canMove ? "" : "Only shelters, facilities and staging areas have a location"}>
              <input type="radio" disabled={!canMove} checked={action === "relocate"} onChange={() => setAction("relocate")} /> Move to another place</label>
          </div>
          {action === "restate" ? (
            <>
              <textarea rows={2} value={statement} onChange={(e) => setStatement(e.target.value)} aria-label="New statement" />
              <input placeholder="Figures, e.g. 15 minutes (comma-separated; replaces the old ones)" value={numbers} onChange={(e) => setNumbers(e.target.value)} />
            </>
          ) : (
            <>
              <div className="row">
                <input placeholder="Search mapped places, e.g. school" value={query} onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && search()} />
                <button onClick={search}>Search</button>
              </div>
              <ul className="hits small">
                {hits.map((h) => (
                  <li key={`${h.source_ref}-${h.label}`} className={place?.source_ref === h.source_ref ? "selected" : ""} onClick={() => setPlace(h)}>
                    {h.label} <span className="muted">{h.source_ref}{h.inside_city ? "" : " · outside the city"}</span>
                  </li>
                ))}
              </ul>
              <div className="small muted">Finding a mapped place says nothing about whether it is safe: the re-run decides that.</div>
            </>
          )}
          <textarea rows={2} placeholder="Amended plan wording, as it would be printed" value={wording} onChange={(e) => setWording(e.target.value)} />
          <textarea rows={2} placeholder="Rationale" value={rationale} onChange={(e) => setRationale(e.target.value)} />
          {error && <div className="small error">{error}</div>}
          <div className="row">
            <button className="primary" disabled={!ready || busy} onClick={submit}>Propose</button>
            <button onClick={() => setOpen(false)}>Cancel</button>
          </div>
          <div className="small muted">A person accepts or rejects it under “3 · Fix &amp; compare”. Nothing changes until then.</div>
        </div>
      )}
    </div>
  );
}
