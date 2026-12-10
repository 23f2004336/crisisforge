import { useState } from "react";
import type { HazardKind, Run, RunSummary } from "../types";
import { Narratives } from "./Narratives";

interface Props {
  runs: RunSummary[];
  run: Run | null;
  running: boolean;
  runError: string | null;
  reviewer: string;
  selectedNo: number | null;
  onSelect: (n: number) => void;
  onOpenRun: (runId: string) => void;
  onRun: (kind: HazardKind, stage?: number) => void;
}

const KIND_LABEL: Record<HazardKind, string> = {
  fema_1pct: "A · FEMA 1% annual chance",
  fema_0_2pct: "A · FEMA 1% + 0.2% annual chance",
  synthetic_hand: "B · Synthetic water stage",
};

export function scenarioText(r: RunSummary): string {
  if (!r.scenario) return "unknown scenario";
  return r.scenario.kind === "synthetic_hand"
    ? `B · Synthetic ${r.scenario.stage_m?.toFixed(2)} m`
    : KIND_LABEL[r.scenario.kind];
}

/** Left rail in findings mode: run the engine for a scenario, pick a stored run, and list its findings. */
export function FindingsRail({ runs, run, running, runError, reviewer, selectedNo, onSelect, onOpenRun, onRun }: Props) {
  const [kind, setKind] = useState<HazardKind>("fema_1pct");
  const [stage, setStage] = useState(3.5);
  const stageOk = stage >= 0 && stage <= 10 && Math.abs(stage * 20 - Math.round(stage * 20)) < 1e-6;
  const counts = run?.severity_counts ?? {};

  return (
    <aside className="list-pane">
      <div className="run-box">
        <div className="run-title">Run the checks</div>
        <select value={kind} onChange={(e) => setKind(e.target.value as HazardKind)} aria-label="Hazard scenario">
          {(Object.keys(KIND_LABEL) as HazardKind[]).map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
        </select>
        {kind === "synthetic_hand" && (
          <label className="small">Stage (m, steps of 0.05){" "}
            <input type="number" min={0} max={10} step={0.05} value={stage} onChange={(e) => setStage(Number(e.target.value))} />
          </label>
        )}
        <button className="primary" disabled={running || !reviewer.trim() || (kind === "synthetic_hand" && !stageOk)}
          onClick={() => onRun(kind, kind === "synthetic_hand" ? Math.round(stage * 20) / 20 : undefined)}>
          {running ? "Running… (5–15 s)" : "Run checks"}
        </button>
        {!reviewer.trim() && <div className="small warn">Enter your name as reviewer (top right) to run.</div>}
        {runError && <div className="small error">{runError}</div>}
        <div className="small muted">Only assumptions a person verified are checked. The same inputs always give the same run.</div>
      </div>
      {runs.length > 0 && (
        <select className="run-picker" value={run?.run_id ?? ""} onChange={(e) => onOpenRun(e.target.value)} aria-label="Stored runs">
          {runs.map((r) => (
            <option key={r.run_id} value={r.run_id}>
              {r.plan_version ? `v${r.plan_version} · ` : ""}{scenarioText(r)} · {r.n_findings} findings · {r.created_at.slice(0, 16).replace("T", " ")} · {r.created_by}
            </option>
          ))}
        </select>
      )}
      {run && (
        <>
          <div className="run-meta small">
            Run <code>{run.run_id}</code> · {run.plan_version ? `plan v${run.plan_version}` : "review state"} · {run.verified_assumptions} verified assumptions ·{" "}
            {(["critical", "high", "medium", "info"] as const).map((s) => counts[s] ? <span key={s} className={`sev sev-${s}`}>{counts[s]} {s}</span> : null)}
          </div>
          <a className="report-link small" href={`/runs/${run.run_id}/report`} target="_blank" rel="noreferrer">
            Printable report (opens in a new tab; personal details redacted) ↗</a>
          <Narratives runId={run.run_id} />
          <ul className="items" role="listbox" aria-label="Findings">
            {run.findings.map((f) => (
              <li key={f.finding_id} role="option" aria-selected={f.number === selectedNo}
                className={`item ${f.number === selectedNo ? "selected" : ""}`} onClick={() => onSelect(f.number)}>
                <div className="item-body">
                  <div className="item-meta">
                    <span className={`sev sev-${f.severity}`}>{f.severity}</span>
                    <span>F-{String(f.number).padStart(2, "0")} · {f.check_id} · {f.confidence.level.toLowerCase()} confidence</span>
                  </div>
                  <div className="finding-line">{f.headline}</div>
                </div>
              </li>
            ))}
          </ul>
          {run.findings.length === 0 && (
            <div className="muted small pad">
              No findings. {run.verified_assumptions === 0 ? "No assumption has been verified yet: review some first." : ""}
            </div>
          )}
          <details className="pad small">
            <summary>Not checked ({run.skipped.length + Object.keys(run.not_yet_implemented).length})</summary>
            <ul>
              {run.skipped.map((s, i) => <li key={i}>{s.check_id} #{s.assumption_id} {s.subject}: {s.reason}</li>)}
              {Object.entries(run.not_yet_implemented).map(([k, v]) => <li key={k}>{k}: {v}</li>)}
            </ul>
          </details>
        </>
      )}
    </aside>
  );
}
