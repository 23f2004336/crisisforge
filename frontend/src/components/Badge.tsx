/** Provenance badges (see the blueprint's provenance system). Every map layer and value carries one. */
export type Provenance =
  | "AUTHORITATIVE" | "AUTHORITATIVE_MIRROR" | "COMMUNITY" | "PLAN-STATED" | "AI-EXTRACTED" | "HUMAN-VERIFIED"
  | "DERIVED" | "SYNTHETIC" | "USER-ASSUMED" | "SUGGESTION";

const TEXT: Record<Provenance, string> = {
  AUTHORITATIVE: "Authoritative",
  AUTHORITATIVE_MIRROR: "Authoritative · mirror",
  COMMUNITY: "Community (OSM)",
  "PLAN-STATED": "Plan-stated",
  "AI-EXTRACTED": "AI-extracted",
  "HUMAN-VERIFIED": "Human-verified",
  DERIVED: "Derived",
  SYNTHETIC: "Synthetic",
  "USER-ASSUMED": "User-assumed",
  SUGGESTION: "Suggestion",
};

const TITLE: Record<Provenance, string> = {
  AUTHORITATIVE: "Published by a responsible agency",
  AUTHORITATIVE_MIRROR: "Agency data, fetched from a third-party mirror (the agency server refused this network)",
  COMMUNITY: "Community-mapped OpenStreetMap data: useful, completeness not guaranteed",
  "PLAN-STATED": "Stated in the plan, with a page reference",
  "AI-EXTRACTED": "Extracted by AI and not yet confirmed by a person",
  "HUMAN-VERIFIED": "Confirmed by a person",
  DERIVED: "Computed by CrisisForge from the layers above",
  SYNTHETIC: "A demonstration scenario: not a forecast",
  "USER-ASSUMED": "A parameter the user set",
  SUGGESTION: "A suggestion only: never applied automatically",
};

export function Badge({ p }: { p: Provenance }) {
  return <span className={`badge badge-${p.toLowerCase().replace(/_/g, "-")}`} title={TITLE[p]}>{TEXT[p]}</span>;
}
