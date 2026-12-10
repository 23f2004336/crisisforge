export type Status = "AI_EXTRACTED" | "HUMAN_VERIFIED" | "HUMAN_REJECTED";

export interface Rect {
  points: { x0: number; top: number; x1: number; bottom: number };
  fraction: { left: number; top: number; right: number; bottom: number };
}

export interface Review {
  decision: "verified" | "rejected";
  corrected_statement: string | null;
  corrected_kind: string | null;
  note: string | null;
  reviewer: string;
  reviewed_at: string;
}

export interface PlacedLocation {
  lon: number;
  lat: number;
  method: "osm_candidate" | "geocoder_candidate" | "manual";
  source_ref: string | null;
  label: string | null;
  inside_analysis_area: boolean;
  inside_city: boolean;
  note: string | null;
  reviewer: string;
  placed_at: string;
}

export interface Assumption {
  assumption_id: number;
  plan_id: string;
  page: number;
  kind: string;
  subject: string;
  statement: string;
  quote: string;
  places: string[];
  numbers: { value: string; unit: string | null }[];
  checks: string[];
  ambiguity: string | null;
  status: Status;
  quote_occurrences_on_page: number;
  source: string;
  created_at: string;
  rects: Rect[];
  review: Review | null;
  location: PlacedLocation | null;
  effective_kind: string;
  effective_statement: string;
}

export interface Candidate {
  method: string;
  label: string;
  lon: number;
  lat: number;
  source_ref: string | null;
  score: number;
  missing_words?: string[];
  precision?: string;
  detail: string;
  inside_analysis_area?: boolean;
  inside_city: boolean;
}

export interface PageInfo {
  page_no: number;
  width: number;
  height: number;
  kind: "text" | "image" | "blank";
  n_words: number;
}

export interface Plan {
  plan_id: string;
  title: string;
  page_count: number;
  extractor: string;
  pages: PageInfo[];
}

export interface Summary {
  by_status: Partial<Record<Status, number>>;
  total: number;
  reviewed: number;
  placeable: number;
  placed: number;
  ready_for_checks: number;
}

export interface AuditEvent {
  event_id: number;
  assumption_id: number | null;
  action: string;
  actor: string;
  detail: Record<string, unknown>;
  at: string;
}

export const KINDS = [
  "shelter", "critical_facility", "staging_area", "road_closure", "evacuation_route",
  "trigger", "timing", "capacity", "communication", "other",
] as const;

export type HazardKind = "fema_1pct" | "fema_0_2pct" | "synthetic_hand";

export interface FitRow { stage_m: number; csi: number; hit_rate: number; false_alarm_ratio: number }

export interface HandMeta {
  provenance: "SYNTHETIC";
  label: string;
  algorithm: string;
  method: string;
  params: { stage_max_m: number; stage_step_m: number; stream_threshold_km2: number; mapped_channels: boolean };
  outputs: { hand_tif_sha256: string; display_png_sha256: string };
  display: { width: number; height: number; coordinates: [number, number][] };
  quality: { undetermined_share_city: number; undetermined_share_analysis_area: number };
  fit_to_fema_1pct: { best: FitRow; caveat: string; sensitivity: (FitRow & { stream_threshold_km2: number })[] };
  area_curve: { stage_m: number; city_acres: number; city_share: number; analysis_area_acres: number; analysis_area_share: number }[];
}

export interface FemaSummary {
  label: string;
  published_city_floodplain_acres: number;
  scenarios: Record<"fema_1pct" | "fema_0_2pct", { city_acres: number; city_share: number; analysis_area_acres: number }>;
}

export interface SavedScenario {
  scenario_id: string;
  kind: HazardKind;
  provenance: string;
  label: string;
  created_by: string;
  created_at: string;
  config: { stage_m?: number } & Record<string, unknown>;
}

export type Severity = "critical" | "high" | "medium" | "info";

export interface Measurement { name: string; value: number | string | boolean | null; unit: string }

export interface InputRecord { layer: string; provenance: string; source: string; licence: string; sha256: string; retrieved_at: string }

export interface Finding {
  finding_id: string;
  number: number;
  key: string;
  check_id: string;
  check_title: string;
  check_version: string;
  run_id: string;
  severity: Severity;
  verdict: string;
  headline: string;
  source_assumptions: { assumption_id: number; page: number; quote: string; statement: string; status: string; reviewer: string; amendment?: string | null }[];
  evidence: { measurements: Measurement[]; geometry: GeoJSON.FeatureCollection | null; pages: number[] };
  method: { summary: string; formula: string; parameters: Record<string, unknown> };
  inputs: InputRecord[];
  confidence: { level: "HIGH" | "MEDIUM" | "LOW"; reasons: string[] };
  robustness: { status: string; baseline_verdict: string; trials: { perturbation: string; verdict: string }[] };
  limitations: string[];
  reproduce: { command: string; run_id: string; engine: string; note: string };
}

export interface RunSummary {
  run_id: string;
  plan_id: string;
  scenario_id: string;
  engine_version: string;
  findings_sha256: string;
  n_findings: number;
  duration_s: number;
  created_by: string;
  created_at: string;
  verified_assumptions: number;
  skipped: { check_id: string; assumption_id: number | null; subject: string | null; reason: string }[];
  not_yet_implemented: Record<string, string>;
  severity_counts: Partial<Record<Severity, number>>;
  scenario: { scenario_id: string; kind: HazardKind; provenance: string; label: string; stage_m: number | null } | null;
  plan_version: number | null;
  reused?: boolean;
}

export interface Run extends RunSummary { findings: Finding[] }

/** A route traced onto the road network (preview or confirmed). Paths are always computed by the server. */
export interface RouteMatch {
  edges: string[];
  streets: string[];
  length_m: number;
  time_s: number;
  snap_m?: number[];
  network_sha256: string;
  geometry: GeoJSON.Geometry | null;
}

export interface ConfirmedRoute extends RouteMatch {
  assumption_id: number;
  waypoints: [number, number][];
  reviewer: string;
  confirmed_at: string;
  note: string | null;
  current_network: boolean;
}

export interface RoadStatus extends GeoJSON.FeatureCollection {
  crisisforge: { kind: HazardKind; stage_m: number | null; min_flooded_m: number; flooded: number; hazard_bridges: number; edges: number };
}

/** M7: a frozen set of verified assumptions (version 1 = review state; N+1 = N plus one accepted amendment). */
export interface PlanVersion {
  plan_id: string;
  version_no: number;
  parent_no: number | null;
  amendment_id: number | null;
  note: string;
  records_sha256: string;
  created_by: string;
  created_at: string;
  assumptions: number;
}

export interface AmendChange {
  action: "relocate" | "restate" | "add" | "remove";
  assumption_id?: number;
  statement?: string;
  subject?: string;
  kind?: string;
  page?: number;
  places?: string[];
  numbers?: { value: string; unit: string }[];
  location?: { lon?: number; lat?: number; label?: string; source_ref?: string | null };
}

export interface Amendment {
  amendment_id: number;
  id: string;
  plan_id: string;
  base_version: number;
  run_id: string | null;
  finding_key: string | null;
  change: AmendChange;
  wording: string;
  rationale: string;
  proposed_by: string;
  proposed_at: string;
  status: "proposed" | "accepted" | "rejected";
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string | null;
  result_version: number | null;
}

export type DiffStatus = "resolved" | "new" | "worse" | "better" | "changed" | "unchanged" | "dropped" | "added";

export interface DiffSide {
  number: number; id: string; severity: Severity; verdict: string; headline: string; confidence: string;
  robustness: string; amendments: string[];
}

export interface DiffRow {
  key: string;
  check_id: string;
  check_title: string;
  status: DiffStatus;
  before: DiffSide | null;
  after: DiffSide | null;
  measurements_changed: { name: string; before: string | null; after: string | null }[];
}

export interface RunDiff {
  diff_version: string;
  before: RunSummary;
  after: RunSummary;
  counts: Record<DiffStatus, number>;
  warnings: string[];
  amendments_between: { amendment_id: number; wording: string; decided_by: string; result_version: number }[];
  rows: DiffRow[];
}

export interface LintProblem { sentence: number; excerpt: string; token: string; rule: string; reason: string }

export interface Narrative {
  narrative_id: number;
  run_id: string;
  author: string;
  text: string;
  status: "accepted" | "rejected";
  cited: string[];
  problems: LintProblem[];
  lint_version: string;
  created_at: string;
  ai_written: boolean;
}
