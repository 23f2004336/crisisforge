import { useEffect, useState } from "react";
import { api } from "../api";
import type { Narrative } from "../types";

/** Narratives submitted for a run. Accepted ones passed the citation check (Gate 3); rejected drafts are kept so the
 * gate's decisions can be inspected. Claude writes them through the MCP tool submit_narrative. */
export function Narratives({ runId }: { runId: string }) {
  const [items, setItems] = useState<Narrative[]>([]);
  useEffect(() => { api.narratives(runId).then((r) => setItems(r.narratives)).catch(() => setItems([])); }, [runId]);
  const accepted = items.filter((n) => n.status === "accepted");
  const rejected = items.filter((n) => n.status === "rejected");
  if (!items.length) return null;
  return (
    <div className="narratives">
      {accepted.slice(0, 1).map((n) => (
        <div key={n.narrative_id} className="narrative">
          <div className="small narrative-label">
            {n.ai_written ? "AI narrative" : `Narrative by ${n.author}`}, summarising {n.cited.join(", ")} · every number and place
            matched a cited finding ({n.lint_version})
          </div>
          <p>{n.text}</p>
        </div>
      ))}
      {rejected.length > 0 && (
        <details className="small">
          <summary>Citation check rejected {rejected.length} draft{rejected.length > 1 ? "s" : ""}</summary>
          {rejected.map((n) => (
            <div key={n.narrative_id} className="rejected-draft">
              <div className="muted">{n.author} · {n.created_at.slice(0, 16).replace("T", " ")}</div>
              <ul>{n.problems.map((p, i) => <li key={i}><strong>{p.token || p.rule}</strong>: {p.reason}</li>)}</ul>
            </div>
          ))}
        </details>
      )}
    </div>
  );
}
