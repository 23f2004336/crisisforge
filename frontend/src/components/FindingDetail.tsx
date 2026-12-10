import { useEffect, useState } from "react";
import { api } from "../api";
import type { Finding, Measurement } from "../types";
import { Badge, type Provenance } from "./Badge";

const TIER: Record<string, Provenance> = {
  AUTHORITATIVE: "AUTHORITATIVE", AUTHORITATIVE_MIRROR: "AUTHORITATIVE_MIRROR", COMMUNITY: "COMMUNITY",
  PLAN_STATED: "PLAN-STATED", HUMAN_VERIFIED: "HUMAN-VERIFIED", DERIVED: "DERIVED", SYNTHETIC: "SYNTHETIC",
  USER_ASSUMED: "USER-ASSUMED",
};

function value(m: Measurement): string {
  if (m.value === null) return "none";
  if (typeof m.value === "number") return `${m.value.toLocaleString(undefined, { maximumFractionDigits: 2 })}${m.unit ? ` ${m.unit}` : ""}`;
  return `${String(m.value)}${m.unit ? ` ${m.unit}` : ""}`;
}

interface Props {
  f: Finding;
  onShowPage: (page: number) => void;
  onShowOnMap: (() => void) | null;
  fix?: React.ReactNode;
}

/** One finding with everything needed to check it by hand: source, evidence, method, inputs, confidence, limits. */
export function FindingDetail({ f, onShowPage, onShowOnMap, fix }: Props) {
  const changed = f.robustness.trials.filter((t) => t.verdict !== f.robustness.baseline_verdict);
  return (
    <section className="detail finding">
      <div className="detail-head">
        <span className={`sev sev-${f.severity}`}>{f.severity}</span>
        <span className="muted small">F-{String(f.number).padStart(2, "0")} · {f.check_id} {f.check_title}</span>
        <span className={`conf conf-${f.confidence.level.toLowerCase()}`}>{f.confidence.level} confidence</span>
      </div>
      <h2 className="finding-headline">{f.headline}</h2>
      <div className="small muted">Computed by deterministic code ({f.reproduce.engine}, {f.check_version}) from human-verified assumptions. Claude did not write it.</div>

      <h3>Source in the plan <Badge p="HUMAN-VERIFIED" /></h3>
      {f.source_assumptions.map((s) => (
        <div key={s.assumption_id} className="source">
          <button className="link" onClick={() => onShowPage(s.page)}>Page {s.page}</button>
          <span className="muted small"> · assumption #{s.assumption_id} · {s.amendment ? `amended by ${s.amendment}, accepted by` : "verified by"} {s.reviewer}</span>
          {s.amendment ? (
            <>
              <blockquote className="amended">{s.statement}</blockquote>
              <div className="small muted">Original text: “{s.quote}”</div>
            </>
          ) : <blockquote>{s.quote}</blockquote>}
        </div>
      ))}

      <h3>Evidence</h3>
      <table className="measures"><tbody>
        {f.evidence.measurements.map((m, i) => <tr key={i}><td>{m.name}</td><td>{value(m)}</td></tr>)}
      </tbody></table>
      {onShowOnMap && <button onClick={onShowOnMap}>Show evidence on the map</button>}

      {fix}

      <h3>Robustness</h3>
      <div className={f.robustness.status.startsWith("sensitive") ? "warn" : ""}>{f.robustness.status}</div>
      {f.robustness.trials.length > 0 && (
        <details open={changed.length > 0}>
          <summary className="small">{f.robustness.trials.length} perturbations, {changed.length} changed the verdict</summary>
          <table className="measures"><tbody>
            <tr><td><em>baseline</em></td><td>{f.robustness.baseline_verdict}</td></tr>
            {f.robustness.trials.map((t, i) => (
              <tr key={i} className={t.verdict !== f.robustness.baseline_verdict ? "flip" : ""}><td>{t.perturbation}</td><td>{t.verdict}</td></tr>
            ))}
          </tbody></table>
        </details>
      )}

      <h3>Confidence: {f.confidence.level}</h3>
      <ul className="small">{f.confidence.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>

      <h3>Method</h3>
      <p>{f.method.summary}</p>
      <code className="formula">{f.method.formula}</code>

      <h3>Inputs</h3>
      <ul className="inputs small">
        {f.inputs.map((i) => (
          <li key={i.layer + i.sha256}>
            <Badge p={TIER[i.provenance] ?? "DERIVED"} /> <strong>{i.layer}</strong> · {i.source}
            <span className="muted"> · sha256 {i.sha256.slice(0, 12)}…</span>
          </li>
        ))}
      </ul>

      <h3>Limitations</h3>
      <ul className="small">{f.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>

      <h3>Reproduce</h3>
      <code className="formula">{f.reproduce.command}</code>
      <div className="small muted">Run {f.run_id} · finding {f.finding_id}. {f.reproduce.note}</div>
      <Reproduce f={f} />
    </section>
  );
}

/** Re-derive the finding from scratch on the server (read-only) and offer the self-contained bundle. */
function Reproduce({ f }: { f: Finding }) {
  const [state, setState] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setState(null), [f.run_id, f.number]);
  const check = async () => {
    setBusy(true);
    try {
      const r = await api.reproduce(f.run_id, f.number);
      setState(r.status === "reproduced"
        ? "Reproduced: re-computed from the pinned data, this finding and the whole run are byte-identical."
        : `${r.status}: ${r.detail ?? (r.changed ? `changed: ${r.changed.join(", ")}` : "the result differs")}`);
    } catch (e) {
      setState(`Could not re-derive: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="reproduce-actions">
      <button onClick={check} disabled={busy}>{busy ? "Re-deriving (about 20 s)…" : "Re-derive now"}</button>
      <a href={api.bundleUrl(f.run_id, f.number)} download>Download reproducibility bundle (.zip)</a>
      {state && <div className={`small ${state.startsWith("Reproduced") ? "ok" : "warn"}`}>{state}</div>}
      <div className="small muted">The bundle holds the finding, the exact inputs, data sources with hashes, evidence and
        hazard GeoJSON (open in QGIS) and a script that re-derives it.</div>
    </div>
  );
}
