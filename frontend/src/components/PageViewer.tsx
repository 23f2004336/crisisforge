import { useEffect, useState } from "react";
import { api } from "../api";
import { rectStyle } from "../lib/filter";
import type { Assumption, Plan } from "../types";

interface Props {
  plan: Plan;
  page: number;
  onPage: (page: number) => void;
  assumptions: Assumption[]; // all assumptions (filtered to this page here)
  selectedId: number | null;
  onSelect: (id: number) => void;
  redact: boolean;
}

/** The rendered PDF page with every quote on it outlined; the selected quote is highlighted. */
export function PageViewer({ plan, page, onPage, assumptions, selectedId, onSelect, redact }: Props) {
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    setLoaded(false);
  }, [page, redact]);
  const info = plan.pages.find((p) => p.page_no === page);
  const onThisPage = assumptions.filter((a) => a.page === page);
  // draw the selected one last so it sits on top
  const ordered = [...onThisPage].sort((a, b) => Number(a.assumption_id === selectedId) - Number(b.assumption_id === selectedId));

  return (
    <div className="page-viewer">
      <div className="page-toolbar">
        <button onClick={() => onPage(page - 1)} disabled={page <= 1} aria-label="Previous page">‹</button>
        <span>
          Page <strong>{page}</strong> of {plan.page_count}
          {info && info.kind !== "text" && (
            <span className={`page-kind page-kind-${info.kind}`}>
              {info.kind === "image" ? "map / figure: only its printed caption can be quoted" : "blank page"}
            </span>
          )}
        </span>
        <span className="muted">{onThisPage.length} assumption{onThisPage.length === 1 ? "" : "s"} cite this page</span>
        <button onClick={() => onPage(page + 1)} disabled={page >= plan.page_count} aria-label="Next page">›</button>
      </div>
      <div className="page-scroll">
        <div className="page-sheet" style={{ aspectRatio: info ? `${info.width} / ${info.height}` : "612 / 792" }}>
          <img
            src={api.pageImage(plan.plan_id, page, redact)}
            alt={`Page ${page} of the plan`}
            onLoad={() => setLoaded(true)}
            className={loaded ? "" : "loading"}
            draggable={false}
          />
          {loaded &&
            ordered.map((a) =>
              a.rects.map((r, i) => (
                <button
                  key={`${a.assumption_id}-${i}`}
                  className={`hl ${a.assumption_id === selectedId ? "hl-selected" : ""} hl-${a.status.toLowerCase()}`}
                  style={rectStyle(r)}
                  title={`${a.subject}: ${a.effective_statement}`}
                  onClick={() => onSelect(a.assumption_id)}
                />
              )),
            )}
        </div>
      </div>
    </div>
  );
}
