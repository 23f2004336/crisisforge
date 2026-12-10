import { describe, expect, it } from "vitest";
import type { Assumption } from "../types";
import { filterAssumptions, needsLocation, rectStyle, stepSelection } from "./filter";

const base: Assumption = {
  assumption_id: 1, plan_id: "p", page: 5, kind: "shelter", subject: "Pat Neff Middle School",
  statement: "Pat Neff Middle School is a primary shelter.", quote: "Pat Neff Middle School are the primary shelters",
  places: ["Pat Neff Middle School"], numbers: [], checks: [], ambiguity: null, status: "AI_EXTRACTED",
  quote_occurrences_on_page: 1, source: "mcp", created_at: "2026-12-10T00:00:00+00:00", rects: [],
  review: null, location: null, effective_kind: "shelter", effective_statement: "Pat Neff Middle School is a primary shelter.",
};
const mk = (over: Partial<Assumption>): Assumption => ({ ...base, ...over });
const loc = { lon: -98.6, lat: 29.5, method: "manual" as const, source_ref: null, label: null, inside_analysis_area: true,
  inside_city: true, note: null, reviewer: "A", placed_at: "" };

describe("filters", () => {
  const list = [
    mk({ assumption_id: 1 }),
    mk({ assumption_id: 2, status: "HUMAN_VERIFIED", location: loc }),
    mk({ assumption_id: 3, status: "HUMAN_REJECTED" }),
    mk({ assumption_id: 4, kind: "timing", effective_kind: "timing", subject: "Siren", ambiguity: "unclear",
      quote: "Sound Flood Watch siren", places: [], effective_statement: "A siren sounds." }),
    mk({ assumption_id: 5, kind: "other", effective_kind: "shelter" }), // corrected to a placeable kind
  ];
  const ids = (status: Parameters<typeof filterAssumptions>[1]["status"], kind = "", text = "") =>
    filterAssumptions(list, { status, kind, text }).map((a) => a.assumption_id);

  it("splits by review status", () => {
    expect(ids("todo")).toEqual([1, 4, 5]);
    expect(ids("verified")).toEqual([2]);
    expect(ids("rejected")).toEqual([3]);
    expect(ids("ambiguous")).toEqual([4]);
  });
  it("needs-location uses the corrected kind and ignores rejected or placed items", () => {
    expect(ids("needs_location")).toEqual([1, 5]);
    expect(needsLocation(list[2])).toBe(false);
  });
  it("filters by kind and free text across quote and places", () => {
    expect(ids("all", "timing")).toEqual([4]);
    expect(ids("all", "", "SIREN")).toEqual([4]);
    expect(ids("all", "", "primary shelters")).toEqual([1, 2, 3, 5]);
  });
});

describe("stepSelection", () => {
  const v = [mk({ assumption_id: 7 }), mk({ assumption_id: 8 }), mk({ assumption_id: 9 })];
  it("moves without wrapping and recovers from a hidden selection", () => {
    expect(stepSelection(v, 8, 1)).toBe(9);
    expect(stepSelection(v, 9, 1)).toBe(9);
    expect(stepSelection(v, 7, -1)).toBe(7);
    expect(stepSelection(v, 42, 1)).toBe(7);
    expect(stepSelection([], 1, 1)).toBeNull();
  });
});

describe("rectStyle", () => {
  it("turns page fractions into clamped percentages", () => {
    const s = rectStyle({ points: { x0: 0, top: 0, x1: 0, bottom: 0 }, fraction: { left: 0.25, top: 0.5, right: 0.5, bottom: 0.52 } }, 0);
    expect(s).toEqual({ left: "25.000%", top: "50.000%", width: "25.000%", height: "2.000%" });
    const edge = rectStyle({ points: { x0: 0, top: 0, x1: 0, bottom: 0 }, fraction: { left: 0, top: 0, right: 1, bottom: 1 } });
    expect(edge.left).toBe("0.000%");
    expect(edge.width).toBe("100.000%");
  });
});
