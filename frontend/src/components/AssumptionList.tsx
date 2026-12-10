import { useEffect, useRef } from "react";
import { KIND_LABEL, type Filters, type StatusFilter, needsLocation } from "../lib/filter";
import type { Assumption } from "../types";
import { KINDS } from "../types";

interface Props {
  visible: Assumption[];
  total: number;
  filters: Filters;
  onFilters: (f: Filters) => void;
  selectedId: number | null;
  onSelect: (id: number) => void;
}

const STATUS_TABS: { id: StatusFilter; label: string }[] = [
  { id: "todo", label: "To review" },
  { id: "needs_location", label: "Needs location" },
  { id: "ambiguous", label: "Ambiguous" },
  { id: "verified", label: "Verified" },
  { id: "rejected", label: "Rejected" },
  { id: "all", label: "All" },
];

export function AssumptionList({ visible, total, filters, onFilters, selectedId, onSelect }: Props) {
  const selectedRef = useRef<HTMLLIElement | null>(null);
  // block body: an effect must return nothing or a cleanup function (scrollIntoView may return a Promise)
  useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: "nearest" });
  }, [selectedId]);

  return (
    <aside className="list-pane">
      <div className="filters">
        <div className="tabs" role="tablist">
          {STATUS_TABS.map((t) => (
            <button
              key={t.id}
              role="tab"
              aria-selected={filters.status === t.id}
              className={filters.status === t.id ? "active" : ""}
              onClick={() => onFilters({ ...filters, status: t.id })}
            >
              {t.label}
            </button>
          ))}
        </div>
        <div className="filter-row">
          <input
            type="search"
            placeholder="Search subject, quote, place…"
            value={filters.text}
            onChange={(e) => onFilters({ ...filters, text: e.target.value })}
          />
          <select value={filters.kind} onChange={(e) => onFilters({ ...filters, kind: e.target.value })}>
            <option value="">All kinds</option>
            {KINDS.map((k) => (
              <option key={k} value={k}>{KIND_LABEL[k]}</option>
            ))}
          </select>
        </div>
        <div className="muted small">
          {visible.length} of {total} shown · <kbd>j</kbd>/<kbd>k</kbd> to move
        </div>
      </div>
      <ul className="items">
        {visible.map((a) => (
          <li
            key={a.assumption_id}
            ref={a.assumption_id === selectedId ? selectedRef : null}
            className={`item ${a.assumption_id === selectedId ? "selected" : ""}`}
            onClick={() => onSelect(a.assumption_id)}
          >
            <span className={`dot dot-${a.status.toLowerCase()}`} title={a.status} />
            <div className="item-body">
              <div className="item-title">{a.subject}</div>
              <div className="item-meta">
                <span className={`kind kind-${a.effective_kind}`}>{KIND_LABEL[a.effective_kind] ?? a.effective_kind}</span>
                <span>p.{a.page}</span>
                {a.ambiguity && <span className="flag flag-amb" title={a.ambiguity}>ambiguity</span>}
                {needsLocation(a) && <span className="flag flag-loc">no location</span>}
                {a.location && <span className="flag flag-placed">placed</span>}
              </div>
            </div>
          </li>
        ))}
        {visible.length === 0 && <li className="empty">Nothing matches these filters.</li>}
      </ul>
    </aside>
  );
}
