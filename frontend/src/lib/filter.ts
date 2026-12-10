import type { Assumption, Rect } from "../types";

export const PLACEABLE = new Set(["shelter", "critical_facility", "staging_area"]);

export type StatusFilter = "all" | "todo" | "verified" | "rejected" | "needs_location" | "ambiguous";

export interface Filters {
  status: StatusFilter;
  kind: string; // "" = any
  text: string;
}

export function needsLocation(a: Assumption): boolean {
  return PLACEABLE.has(a.effective_kind) && a.status !== "HUMAN_REJECTED" && !a.location;
}

export function matches(a: Assumption, f: Filters): boolean {
  const byStatus =
    f.status === "all" ||
    (f.status === "todo" && a.status === "AI_EXTRACTED") ||
    (f.status === "verified" && a.status === "HUMAN_VERIFIED") ||
    (f.status === "rejected" && a.status === "HUMAN_REJECTED") ||
    (f.status === "needs_location" && needsLocation(a)) ||
    (f.status === "ambiguous" && !!a.ambiguity);
  if (!byStatus) return false;
  if (f.kind && a.effective_kind !== f.kind) return false;
  const q = f.text.trim().toLowerCase();
  if (!q) return true;
  return [a.subject, a.effective_statement, a.quote, ...a.places].some((s) => s.toLowerCase().includes(q));
}

export function filterAssumptions(list: Assumption[], f: Filters): Assumption[] {
  return list.filter((a) => matches(a, f));
}

/** The id to select after moving by `step` within the visible list (wraps neither end). */
export function stepSelection(visible: Assumption[], currentId: number | null, step: 1 | -1): number | null {
  if (visible.length === 0) return null;
  const i = visible.findIndex((a) => a.assumption_id === currentId);
  if (i === -1) return visible[0].assumption_id;
  const j = Math.min(visible.length - 1, Math.max(0, i + step));
  return visible[j].assumption_id;
}

/** CSS position of a highlight rectangle over a page image of any size (the API gives page fractions). */
export function rectStyle(r: Rect, pad = 0.002): { left: string; top: string; width: string; height: string } {
  const f = r.fraction;
  const pct = (v: number) => `${(v * 100).toFixed(3)}%`;
  return {
    left: pct(Math.max(0, f.left - pad)),
    top: pct(Math.max(0, f.top - pad)),
    width: pct(Math.min(1, f.right + pad) - Math.max(0, f.left - pad)),
    height: pct(Math.min(1, f.bottom + pad) - Math.max(0, f.top - pad)),
  };
}

export const KIND_LABEL: Record<string, string> = {
  shelter: "Shelter", critical_facility: "Critical facility", staging_area: "Staging area",
  road_closure: "Road closure", evacuation_route: "Evacuation route", trigger: "Trigger", timing: "Timing",
  capacity: "Capacity", communication: "Communication", other: "Other",
};

export const STATUS_LABEL: Record<string, string> = {
  AI_EXTRACTED: "AI-extracted · unverified", HUMAN_VERIFIED: "Human-verified", HUMAN_REJECTED: "Rejected",
};

export const METHOD_LABEL: Record<string, string> = {
  osm_name: "OSM name", osm_address: "OSM address", geocoder: "Geocoder", osm_candidate: "OSM feature",
  geocoder_candidate: "Geocoder result", manual: "Placed by hand",
};
