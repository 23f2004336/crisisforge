import { useState } from "react";
import type { Amendment, AmendChange, DiffRow, DiffStatus, HazardKind, PlanVersion, Run, RunDiff, RunSummary } from "../types";
import { scenarioText } from "./FindingsRail";
import { SwipeMap } from "./SwipeMap";

export const STATUS_TEXT: Record<DiffStatus, string> = {
  resolved: "resolved", new: "new problem", worse: "worse", better: "better", changed: "changed",
  unchanged: "unchanged", dropped: "no longer checked", added: "new, no problem",
};

export function runLabel(r: RunSummary): string {
  const v = r.plan_version ? `v${r.plan_version}` : "review state";
  return `${v} · ${scenarioText(r)} · ${r.n_findings} findings · ${r.created_at.slice(5, 16).replace("T", " ")}`;
}

export function changeText(c: AmendChange): string {
  const target = c.assumption_id !== undefined ? `#${c.assumption_id}` : "";
  switch (c.action) {
    case "relocate": return `Move ${target} to ${c.location?.label ?? "a new place"}`;
    case "restate": return `Reword ${target}: “${c.statement ?? ""}”${c.numbers?.length ? ` (${c.numbers.map((n) => `${n.value} ${n.unit}`).join(", ")})` : ""}`;
    case "add": return `Add a ${c.kind ?? ""} assumption: “${c.statement ?? ""}”`;
    case "remove": return `Remove ${target}`;
  }
}

const isAi = (name: string | null) => !!name && name.toLowerCase().startsWith("claude");

interface RailProps {
  versions: PlanVersion[];
  amendments: Amendment[];
  runs: RunSummary[];
  reviewer: string;
  busy: string | null;
  error: string | null;
  compare: { a: string; b: string };
  onCompare: (a: string, b: string) => void;
  onSnapshot: () => void;
  onDecide: (a: Amendment, accept: boolean, note: string) => void;
  onRunVersion: (version: number, kind: HazardKind, stage?: number) => void;
}

/** Left rail in "Fix & compare": plan versions, amendments awaiting a person's decision, runs to compare. */
export function CompareRail(p: RailProps) {
  const latest = p.versions.length ? p.versions[p.versions.length - 1].version_no : null;
  const [version, setVersion] = useState<number | "">("");
  const [kind, setKind] = useState<HazardKind>("fema_1pct");
  const [stage, setStage] = useState(3.5);
  const [notes, setNotes] = useState<Record<number, string>>({});
  const v = version === "" ? latest : version;
  const named = !!p.reviewer.trim();

  return (
    <aside className="list-pane compare-rail">
      <div className="run-box">
        <div className="run-title">Plan versions</div>
        {p.versions.length === 0 && <div className="small muted">None yet. Freeze the review state to start (version 1).</div>}
        <ol className="versions">
          {p.versions.map((x) => (
            <li key={x.version_no}>
              <strong>v{x.version_no}</strong> <span className="small">{x.note}</span>
              <div className="small muted">{x.assumptions} verified assumptions · {x.created_by} · {x.created_at.slice(0, 16).replace("T", " ")}</div>
            </li>
          ))}
        </ol>
        <button disabled={!named || !!p.busy} onClick={p.onSnapshot}
          title="Copies the current verified assumptions (with accepted amendments re-applied) into a new version, if anything changed">
          Freeze the review state as a version
        </button>
      </div>

      <div className="run-box">
        <div className="run-title">Amendments</div>
        {p.amendments.length === 0 && <div className="small muted">None yet. Propose one from a finding, or ask Claude (MCP tool propose_amendment).</div>}
        {[...p.amendments].reverse().map((a) => (
          <div key={a.amendment_id} className={`amend amend-${a.status}`}>
            <div className="amend-head">
              <strong>{a.id}</strong> <span className={`chip chip-${a.status}`}>{a.status}</span>
              <span className="small muted"> on v{a.base_version}{a.result_version ? ` → v${a.result_version}` : ""}{a.finding_key ? ` · answers ${a.finding_key}` : ""}</span>
            </div>
            <div className="small">{changeText(a.change)}</div>
            <blockquote className="small">{a.wording}</blockquote>
            <div className="small">
              <span className="muted">Rationale{isAi(a.proposed_by) ? " (AI-written, passed the citation check):" : ":"}</span> {a.rationale}
            </div>
            <div className="small muted">Proposed by {a.proposed_by}{a.decided_by ? ` · ${a.status} by ${a.decided_by}` : ""}{a.decision_note ? ` · “${a.decision_note}”` : ""}</div>
            {a.status === "proposed" && (
              <>
                {a.base_version !== latest && (
                  <div className="small muted">Written for v{a.base_version}; accepting applies it to v{latest}, if the assumption it changes is untouched since.</div>
                )}
                <div className="amend-actions">
                  <input placeholder="Note (optional)" value={notes[a.amendment_id] ?? ""} maxLength={300}
                    onChange={(e) => setNotes({ ...notes, [a.amendment_id]: e.target.value })} />
                  <button className="primary" disabled={!named || !!p.busy} onClick={() => p.onDecide(a, true, notes[a.amendment_id] ?? "")}>
                    Accept → v{(latest ?? 0) + 1}
                  </button>
                  <button disabled={!named || !!p.busy} onClick={() => p.onDecide(a, false, notes[a.amendment_id] ?? "")}>Reject</button>
                </div>
              </>
            )}
          </div>
        ))}
        {!named && <div className="small warn">Enter your name as reviewer (top right) to decide.</div>}
      </div>

      <div className="run-box">
        <div className="run-title">Check a version</div>
        <div className="row">
          <select value={v ?? ""} onChange={(e) => setVersion(Number(e.target.value))} aria-label="Plan version" disabled={!latest}>
            {p.versions.map((x) => <option key={x.version_no} value={x.version_no}>v{x.version_no}</option>)}
          </select>
          <select value={kind} onChange={(e) => setKind(e.target.value as HazardKind)} aria-label="Hazard scenario">
            <option value="fema_1pct">FEMA 1%</option>
            <option value="fema_0_2pct">FEMA 1% + 0.2%</option>
            <option value="synthetic_hand">Synthetic stage</option>
          </select>
          {kind === "synthetic_hand" && <input type="number" step={0.05} min={0} max={10} value={stage} onChange={(e) => setStage(Number(e.target.value))} aria-label="Stage (m)" />}
        </div>
        <button className="primary" disabled={!named || !v || !!p.busy}
          onClick={() => v && p.onRunVersion(v, kind, kind === "synthetic_hand" ? Math.round(stage * 20) / 20 : undefined)}>
          {p.busy === "run" ? "Running… (5–35 s)" : `Run checks on v${v ?? "?"}`}
        </button>
      </div>

      <div className="run-box">
        <div className="run-title">Compare two runs</div>
        <RunPicker label="Before" runs={p.runs} value={p.compare.a} onChange={(a) => p.onCompare(a, p.compare.b)} />
        <RunPicker label="After" runs={p.runs} value={p.compare.b} onChange={(b) => p.onCompare(p.compare.a, b)} />
      </div>
      {p.error && <div className="small error pad">{p.error}</div>}
    </aside>
  );
}

function RunPicker({ label, runs, value, onChange }: { label: string; runs: RunSummary[]; value: string; onChange: (id: string) => void }) {
  return (
    <label className="small picker">{label}
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">choose a run…</option>
        {runs.map((r) => <option key={r.run_id} value={r.run_id}>{runLabel(r)}</option>)}
      </select>
    </label>
  );
}

interface ViewProps {
  diff: RunDiff | null;
  runs: { a: Run | null; b: Run | null };
  selected: string | null;
  onSelect: (key: string) => void;
}

/** Centre of "Fix & compare": the before/after swipe map of the selected row, and the finding-by-finding diff. */
export function DiffView({ diff, runs, selected, onSelect }: ViewProps) {
  const [showAll, setShowAll] = useState(false);
  if (!diff) return <section className="center diff muted pad">Choose a “before” and an “after” run on the left to compare them.</section>;
  const row = diff.rows.find((r) => r.key === selected) ?? null;
  const geom = (run: Run | null, side: DiffRow["before"]) =>
    side ? run?.findings.find((f) => f.number === side.number)?.evidence.geometry ?? null : null;
  const rows = showAll ? diff.rows : diff.rows.filter((r) => r.status !== "unchanged" || r.measurements_changed.length);
  return (
    <section className="center diff">
      {row && (
        <SwipeMap before={geom(runs.a, row.before)} after={geom(runs.b, row.after)}
          beforeLabel={row.before ? `${row.before.id} ${row.before.severity}` : "no finding"}
          afterLabel={row.after ? `${row.after.id} ${row.after.severity}` : "no finding"} />
      )}
      <div className="diff-body">
        <div className="diff-counts">
          {(Object.keys(STATUS_TEXT) as DiffStatus[]).filter((s) => diff.counts[s]).map((s) => (
            <span key={s} className={`chip chip-${s}`}>{diff.counts[s]} {STATUS_TEXT[s]}</span>
          ))}
          <label className="small"><input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} /> show unchanged</label>
        </div>
        {diff.amendments_between.length > 0 && (
          <div className="small">Amendments between the runs: {diff.amendments_between.map((a) => `A-${a.amendment_id} (accepted by ${a.decided_by}, → v${a.result_version})`).join("; ")}</div>
        )}
        <a className="small" href={`/runs/${diff.before.run_id}/report?compare=${diff.after.run_id}`} target="_blank" rel="noreferrer">
          Printable report with this before/after comparison ↗</a>
        {diff.warnings.map((w, i) => <div key={i} className="small warn">{w}</div>)}
        <table className="diff-table">
          <thead><tr><th>Status</th><th>Check</th><th>Before</th><th>After</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key} className={r.key === selected ? "selected" : ""} onClick={() => onSelect(r.key)}>
                <td><span className={`chip chip-${r.status}`}>{STATUS_TEXT[r.status]}</span>
                  {r.status === "unchanged" && r.measurements_changed.length > 0 && <div className="small muted">values changed</div>}</td>
                <td className="small">{r.check_id}</td>
                <td className="small">{r.before ? <><span className={`sev sev-${r.before.severity}`}>{r.before.severity}</span> {r.before.headline}</> : <span className="muted">none</span>}</td>
                <td className="small">{r.after ? <><span className={`sev sev-${r.after.severity}`}>{r.after.severity}</span> {r.after.headline}</> : <span className="muted">none</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <div className="muted small pad">Every finding is unchanged.</div>}
      </div>
    </section>
  );
}

/** Right panel: what changed for one finding key, and why it matters. */
export function DiffDetail({ diff, row }: { diff: RunDiff | null; row: DiffRow | null }) {
  if (!diff || !row) return <section className="detail muted">Select a row to see what changed.</section>;
  return (
    <section className="detail">
      <div className="detail-head"><span className={`chip chip-${row.status}`}>{STATUS_TEXT[row.status]}</span>
        <span className="muted small">{row.check_id} {row.check_title} · {row.key}</span></div>
      <h3>Before · run {diff.before.run_id}{diff.before.plan_version ? ` (v${diff.before.plan_version})` : ""}</h3>
      {row.before ? <p><span className={`sev sev-${row.before.severity}`}>{row.before.severity}</span> {row.before.id}: {row.before.headline}</p>
        : <p className="muted">No finding with this key.</p>}
      <h3>After · run {diff.after.run_id}{diff.after.plan_version ? ` (v${diff.after.plan_version})` : ""}</h3>
      {row.after ? <p><span className={`sev sev-${row.after.severity}`}>{row.after.severity}</span> {row.after.id}: {row.after.headline}</p>
        : <p className="muted">No finding with this key.</p>}
      {row.after?.amendments.length ? <div className="small">Uses amended assumptions: {row.after.amendments.join(", ")}</div> : null}
      {row.status === "dropped" && (
        <div className="small warn">Not reported after the change: its assumption was removed or the check skipped it. That is not evidence the problem was fixed.</div>
      )}
      {row.status === "resolved" && (
        <div className="small">The same check, run on the amended plan, no longer reports a problem. Confidence after: {row.after?.confidence}; robustness: {row.after?.robustness}.</div>
      )}
      {row.measurements_changed.length > 0 && (
        <>
          <h3>Measured values that changed</h3>
          <table className="measures"><thead><tr><th>Measure</th><th>Before</th><th>After</th></tr></thead><tbody>
            {row.measurements_changed.map((m) => <tr key={m.name}><td>{m.name}</td><td>{m.before ?? "—"}</td><td>{m.after ?? "—"}</td></tr>)}
          </tbody></table>
        </>
      )}
      <div className="small muted">The diff compares stored findings only ({diff.diff_version}); both runs are immutable and reproducible.</div>
    </section>
  );
}
