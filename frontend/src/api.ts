import type {
  Amendment, AmendChange, Assumption, AuditEvent, Narrative, PlanVersion, RunDiff, Candidate, ConfirmedRoute, FemaSummary, HandMeta, HazardKind, Plan, RoadStatus, RouteMatch, Run,
  RunSummary, SavedScenario, Summary,
} from "./types";

export class ApiError extends Error {}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: init?.body ? { "Content-Type": "application/json", ...init.headers } : init?.headers,
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* not JSON */
    }
    throw new ApiError(detail);
  }
  return res.json() as Promise<T>;
}

const json = (body: unknown) => JSON.stringify(body);
const a = (pid: string, id: number) => `/plans/${encodeURIComponent(pid)}/assumptions/${id}`;

export const api = {
  plans: () => req<{ plan_id: string; title: string }[]>("/plans"),
  plan: (pid: string) => req<Plan>(`/plans/${encodeURIComponent(pid)}`),
  assumptions: (pid: string) =>
    req<{ count: number; assumptions: Assumption[] }>(`/plans/${encodeURIComponent(pid)}/assumptions`),
  summary: (pid: string) => req<Summary>(`/plans/${encodeURIComponent(pid)}/review/summary`),
  audit: (pid: string, id: number) =>
    req<{ events: AuditEvent[] }>(`/plans/${encodeURIComponent(pid)}/audit?assumption_id=${id}`),
  review: (pid: string, id: number, body: {
    decision: "verified" | "rejected"; reviewer: string; note?: string;
    corrected_statement?: string; corrected_kind?: string;
  }) => req<Assumption>(`${a(pid, id)}/review`, { method: "POST", body: json(body) }),
  reopen: (pid: string, id: number, reviewer: string, note?: string) =>
    req<Assumption>(`${a(pid, id)}/reopen`, { method: "POST", body: json({ reviewer, note }) }),
  candidates: (pid: string, id: number, geocoder: boolean) =>
    req<{ candidates: Candidate[]; geocoder_error?: string }>(`${a(pid, id)}/location-candidates?geocoder=${geocoder}`),
  place: (pid: string, id: number, body: {
    lon: number; lat: number; method: string; reviewer: string;
    source_ref?: string | null; label?: string | null; note?: string;
  }) => req<Assumption>(`${a(pid, id)}/location`, { method: "PUT", body: json(body) }),
  unplace: (pid: string, id: number, reviewer: string) =>
    req<Assumption>(`${a(pid, id)}/location?reviewer=${encodeURIComponent(reviewer)}`, { method: "DELETE" }),
  searchFeatures: (q: string) =>
    req<{ features: Candidate[] }>(`/map/features?q=${encodeURIComponent(q)}`),
  layer: (name: string) => req<GeoJSON.FeatureCollection & { crisisforge?: Record<string, string> }>(`/map/layers/${name}`),
  locations: (pid: string) => req<GeoJSON.FeatureCollection>(`/plans/${encodeURIComponent(pid)}/locations`),
  handMeta: () => req<HandMeta>("/scenarios/hand"),
  handPng: "/scenarios/hand/display.png",
  handAt: (lon: number, lat: number) =>
    req<{ hand_m: number | null; meaning: string; label: string }>(`/scenarios/hand/at?lon=${lon}&lat=${lat}`),
  femaSummary: () => req<FemaSummary>("/scenarios/fema/summary"),
  scenarios: () => req<{ scenarios: SavedScenario[] }>("/scenarios"),
  saveScenario: (body: { kind: HazardKind; created_by: string; stage_m?: number }) =>
    req<SavedScenario>("/scenarios", { method: "POST", body: json(body) }),
  runChecks: (pid: string, body: { kind: HazardKind; created_by: string; stage_m?: number; version?: number }) =>
    req<RunSummary>(`/plans/${encodeURIComponent(pid)}/runs`, { method: "POST", body: json(body) }),
  runs: (pid: string) => req<{ count: number; runs: RunSummary[] }>(`/plans/${encodeURIComponent(pid)}/runs`),
  run: (runId: string) => req<Run>(`/runs/${encodeURIComponent(runId)}`),
  bundleUrl: (runId: string, n: number) => `/runs/${encodeURIComponent(runId)}/findings/${n}/bundle`,
  reproduce: (runId: string, n: number) =>
    req<{ status: string; finding_identical?: boolean; whole_run_identical?: boolean; detail?: string; changed?: string[] }>(
      `/runs/${encodeURIComponent(runId)}/findings/${n}/reproduce`),
  matchRoute: (pid: string, id: number, waypoints: [number, number][]) =>
    req<RouteMatch>(`${a(pid, id)}/route/match`, { method: "POST", body: json({ waypoints }) }),
  confirmRoute: (pid: string, id: number, body: { waypoints: [number, number][]; reviewer: string; note?: string }) =>
    req<{ route: ConfirmedRoute }>(`${a(pid, id)}/route`, { method: "PUT", body: json(body) }),
  route: (pid: string, id: number) => req<{ route: ConfirmedRoute | null }>(`${a(pid, id)}/route`),
  removeRoute: (pid: string, id: number, reviewer: string) =>
    req<{ route: null }>(`${a(pid, id)}/route?reviewer=${encodeURIComponent(reviewer)}`, { method: "DELETE" }),
  roadStatus: (kind: HazardKind, stage?: number) =>
    req<RoadStatus>(`/map/road-status?kind=${kind}${kind === "synthetic_hand" && stage !== undefined ? `&stage_m=${stage}` : ""}`),
  versions: (pid: string) => req<{ count: number; versions: PlanVersion[] }>(`/plans/${encodeURIComponent(pid)}/versions`),
  snapshot: (pid: string, created_by: string) =>
    req<PlanVersion>(`/plans/${encodeURIComponent(pid)}/versions/snapshot`, { method: "POST", body: json({ created_by }) }),
  amendments: (pid: string, findingKey?: string) =>
    req<{ count: number; amendments: Amendment[] }>(`/plans/${encodeURIComponent(pid)}/amendments${findingKey ? `?finding_key=${encodeURIComponent(findingKey)}` : ""}`),
  propose: (pid: string, body: { change: AmendChange; wording: string; rationale: string; proposed_by: string; run_id?: string; finding_key?: string }) =>
    req<Amendment>(`/plans/${encodeURIComponent(pid)}/amendments`, { method: "POST", body: json(body) }),
  decide: (pid: string, id: number, body: { accept: boolean; reviewer: string; note?: string }) =>
    req<Amendment>(`/plans/${encodeURIComponent(pid)}/amendments/${id}/decision`, { method: "POST", body: json(body) }),
  diff: (a: string, b: string) => req<RunDiff>(`/runs/${encodeURIComponent(a)}/diff/${encodeURIComponent(b)}`),
  narratives: (runId: string) => req<{ count: number; narratives: Narrative[] }>(`/runs/${encodeURIComponent(runId)}/narratives`),
  pageImage: (pid: string, page: number, redact = true) =>
    `/plans/${encodeURIComponent(pid)}/pages/${page}/image?scale=2${redact ? "&redact=true" : ""}`,
};
