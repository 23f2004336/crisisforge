import { useState } from "react";
import { api } from "../api";
import { DEPTH_BANDS, rowAt } from "../lib/hand";
import type { FemaSummary, HandMeta, HazardKind, SavedScenario } from "../types";
import { Badge } from "./Badge";

export interface Hazard {
  kind: HazardKind;
  stage: number;
  compareFema: boolean;
}

interface Props {
  hazard: Hazard;
  onHazard: (h: Hazard) => void;
  meta: HandMeta | null;
  metaError: string | null;
  fema: FemaSummary | null;
  reviewer: string;
  drawMs: number | null;
}

/** Choose the hazard scenario; the synthetic one has a water-stage slider. */
export function HazardPanel({ hazard, onHazard, meta, metaError, fema, reviewer, drawMs }: Props) {
  const [saved, setSaved] = useState<SavedScenario | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const set = (patch: Partial<Hazard>) => { setSaved(null); setSaveError(null); onHazard({ ...hazard, ...patch }); };
  const row = meta ? rowAt(meta.area_curve, hazard.stage) : undefined;
  const best = meta?.fit_to_fema_1pct.best;
  const max = meta?.params.stage_max_m ?? 10;

  async function save() {
    setSaveError(null);
    if (!reviewer.trim()) return setSaveError("Enter your name as reviewer (top right) first.");
    try {
      setSaved(await api.saveScenario({
        kind: hazard.kind, created_by: reviewer,
        ...(hazard.kind === "synthetic_hand" ? { stage_m: Math.round(hazard.stage * 10) / 10 } : {}),
      }));
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="hazard-panel">
      <div className="hazard-title">Hazard scenario</div>
      <label className="hazard-option">
        <input type="radio" checked={hazard.kind === "fema_1pct"} onChange={() => set({ kind: "fema_1pct" })} />
        <span>A · FEMA 1% annual chance</span> <Badge p="AUTHORITATIVE_MIRROR" />
      </label>
      <label className="hazard-option">
        <input type="radio" checked={hazard.kind === "fema_0_2pct"} onChange={() => set({ kind: "fema_0_2pct" })} />
        <span>A · FEMA 0.2% annual chance</span> <Badge p="AUTHORITATIVE_MIRROR" />
      </label>
      <label className="hazard-option">
        <input type="radio" checked={hazard.kind === "synthetic_hand"} disabled={!meta}
          onChange={() => set({ kind: "synthetic_hand" })} />
        <span>B · Synthetic water stage</span> <Badge p="SYNTHETIC" />
      </label>
      {metaError && <div className="muted small">Synthetic model unavailable: {metaError}</div>}

      {hazard.kind !== "synthetic_hand" && fema && (
        <div className="hazard-stats small">
          {fema.scenarios[hazard.kind].city_acres.toFixed(0)} acres inside the city
          ({(fema.scenarios[hazard.kind].city_share * 100).toFixed(1)}%)
          {hazard.kind === "fema_1pct" && (
            <span className="muted"> · the city publishes {fema.published_city_floodplain_acres} acres of regulated floodplain</span>
          )}
          <div className="muted">Regulatory zones: a yearly chance of flooding, not a forecast of one storm, no depths.</div>
        </div>
      )}

      {hazard.kind === "synthetic_hand" && meta && (
        <div className="stage">
          <label className="stage-row">
            <span>Water stage above nearest drainage</span>
            <strong>{hazard.stage.toFixed(1)} m</strong>
          </label>
          <input type="range" min={0} max={max} step={0.1} value={hazard.stage} aria-label="Synthetic water stage in metres"
            onChange={(e) => set({ stage: Number(e.target.value) })} />
          {row && (
            <div className="small">
              Reaches <strong>{row.city_acres.toFixed(0)} acres</strong> of the city ({(row.city_share * 100).toFixed(1)}%)
            </div>
          )}
          {best && (
            <div className="small muted">
              Closest match to FEMA 1%: stage {best.stage_m.toFixed(1)} m, CSI {best.csi.toFixed(3)} (1 = identical)
              <button className="link" onClick={() => set({ stage: best.stage_m })}>use</button>
            </div>
          )}
          <label className="small hazard-option">
            <input type="checkbox" checked={hazard.compareFema} onChange={(e) => set({ compareFema: e.target.checked })} />
            Outline FEMA 1% zone for comparison
          </label>
          <div className="depth-legend small">
            Depth (stage minus HAND):
            {DEPTH_BANDS.map((b) => (
              <span key={b.label}><i style={{ background: `rgba(${b.rgba.slice(0, 3).join(",")},${b.rgba[3] / 255})` }} />{b.label}</span>
            ))}
          </div>
          {drawMs !== null && <div className="small muted">Map updated in {Math.round(drawMs)} ms</div>}
        </div>
      )}

      <div className="btn-row">
        <button className="btn small" onClick={save}>Save this scenario</button>
        {saved && <span className="small">Saved as <code>{saved.scenario_id}</code></span>}
      </div>
      {saveError && <div className="error small">{saveError}</div>}
    </div>
  );
}
