import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import { AssumptionList } from "./components/AssumptionList";
import { CompareRail, DiffDetail, DiffView } from "./components/Compare";
import { DetailPanel } from "./components/DetailPanel";
import { FindingDetail } from "./components/FindingDetail";
import { FindingsRail } from "./components/FindingsRail";
import { MapView } from "./components/MapView";
import { PageViewer } from "./components/PageViewer";
import { ProposeFix } from "./components/ProposeFix";
import { RouteTracer } from "./components/RouteTracer";
import { type Filters, filterAssumptions, matches, stepSelection } from "./lib/filter";
import type { Amendment, Assumption, Candidate, HazardKind, Plan, PlanVersion, Run, RunDiff, RunSummary, Summary } from "./types";

const REVIEWER_KEY = "crisisforge.reviewer";
const REDACT_KEY = "crisisforge.redact";

export default function App() {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [items, setItems] = useState<Assumption[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [filters, setFilters] = useState<Filters>({ status: "todo", kind: "", text: "" });
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [tab, setTab] = useState<"page" | "map">("page");
  const [reviewer, setReviewer] = useState(() => localStorage.getItem(REVIEWER_KEY) ?? "");
  const [redact, setRedact] = useState(() => localStorage.getItem(REDACT_KEY) !== "off");
  const [candidates, setCandidates] = useState<Candidate[]>([]);
  const [pending, setPending] = useState<{ lon: number; lat: number } | null>(null);
  const [placing, setPlacing] = useState(false);
  const [focus, setFocus] = useState<{ lon: number; lat: number; key: number } | null>(null);
  const [locationsVersion, setLocationsVersion] = useState(0);
  const [auditVersion, setAuditVersion] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [mode, setMode] = useState<"assumptions" | "findings" | "compare">("assumptions");
  const [versions, setVersions] = useState<PlanVersion[]>([]);
  const [amendments, setAmendments] = useState<Amendment[]>([]);
  const [compare, setCompare] = useState<{ a: string; b: string }>({ a: "", b: "" });
  const [diff, setDiff] = useState<RunDiff | null>(null);
  const [diffRuns, setDiffRuns] = useState<{ a: Run | null; b: Run | null }>({ a: null, b: null });
  const [diffKey, setDiffKey] = useState<string | null>(null);
  const [fixBusy, setFixBusy] = useState<string | null>(null);
  const [fixError, setFixError] = useState<string | null>(null);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [run, setRun] = useState<Run | null>(null);
  const [findingNo, setFindingNo] = useState<number | null>(null);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<{ fc: GeoJSON.FeatureCollection; key: number } | null>(null);
  const [tracing, setTracing] = useState(false);
  const [waypoints, setWaypoints] = useState<[number, number][]>([]);
  const [routeLine, setRouteLine] = useState<GeoJSON.Geometry | null>(null);
  const [hazardRequest, setHazardRequest] = useState<{ kind: HazardKind; stage: number; key: number } | null>(null);

  useEffect(() => {
    (async () => {
      try {
        const plans = await api.plans();
        if (plans.length === 0) return setLoadError("No plan has been ingested yet. Run scripts/ingest_plan.py.");
        const wanted = new URLSearchParams(location.search).get("plan") ?? plans[0].plan_id;
        const [p, list, s] = await Promise.all([api.plan(wanted), api.assumptions(wanted), api.summary(wanted)]);
        setPlan(p); setItems(list.assumptions); setSummary(s);
        const r = await api.runs(wanted);
        setRuns(r.runs);
      } catch (err) {
        setLoadError(err instanceof Error ? err.message : String(err));
      }
    })();
  }, []);

  useEffect(() => { loadFix().catch(() => undefined); }, [plan]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { localStorage.setItem(REDACT_KEY, redact ? "on" : "off"); }, [redact]);

  useEffect(() => {
    localStorage.setItem(REVIEWER_KEY, reviewer);
  }, [reviewer]);

  const visible = useMemo(() => filterAssumptions(items, filters), [items, filters]);
  const selected = items.find((a) => a.assumption_id === selectedId) ?? null;

  useEffect(() => {
    if (selectedId === null && visible.length) select(visible[0].assumption_id);
  }, [visible]); // eslint-disable-line react-hooks/exhaustive-deps

  // when a filter change hides the selected item, select the first visible one instead
  useEffect(() => {
    if (visible.length && !visible.some((a) => a.assumption_id === selectedId)) select(visible[0].assumption_id);
  }, [filters]); // eslint-disable-line react-hooks/exhaustive-deps

  const finding = run?.findings.find((f) => f.number === findingNo) ?? null;

  async function openRun(runId: string) {
    const r = await api.run(runId);
    setRun(r);
    if (r.scenario) setHazardRequest({ kind: r.scenario.kind, stage: r.scenario.stage_m ?? 1, key: Date.now() });
    selectFinding(r, r.findings[0]?.number ?? null);
  }

  function selectFinding(r: Run, n: number | null) {
    setFindingNo(n);
    const f = r.findings.find((x) => x.number === n);
    setEvidence(f?.evidence.geometry ? { fc: f.evidence.geometry, key: Date.now() } : null);
    if (f && !f.evidence.geometry) { setTab("page"); setPage(f.source_assumptions[0].page); }
    if (f?.evidence.geometry) setTab("map");
  }

  async function runChecks(kind: HazardKind, stage?: number) {
    if (!plan) return;
    setRunning(true); setRunError(null);
    try {
      const r = await api.runChecks(plan.plan_id, { kind, created_by: reviewer, ...(stage !== undefined ? { stage_m: stage } : {}) });
      setRuns((await api.runs(plan.plan_id)).runs);
      await openRun(r.run_id);
    } catch (err) {
      setRunError(err instanceof Error ? err.message : String(err));
    } finally {
      setRunning(false);
    }
  }

  async function loadFix() {
    if (!plan) return;
    const [v, a] = await Promise.all([api.versions(plan.plan_id), api.amendments(plan.plan_id)]);
    setVersions(v.versions); setAmendments(a.amendments);
  }

  async function fixAction(label: string, fn: () => Promise<unknown>) {
    setFixBusy(label); setFixError(null);
    try {
      await fn();
      await loadFix();
    } catch (err) {
      setFixError(err instanceof Error ? err.message : String(err));
    } finally {
      setFixBusy(null);
    }
  }

  async function openCompare(a: string, b: string) {
    setCompare({ a, b });
    if (!a || !b) { setDiff(null); return; }
    try {
      const [d, ra, rb] = await Promise.all([api.diff(a, b), api.run(a), api.run(b)]);
      setDiff(d); setDiffRuns({ a: ra, b: rb });
      const first = d.rows.find((r) => r.status !== "unchanged") ?? d.rows[0];
      setDiffKey(first?.key ?? null);
    } catch (err) {
      setFixError(err instanceof Error ? err.message : String(err));
    }
  }

  async function runVersion(version: number, kind: HazardKind, stage?: number) {
    if (!plan) return;
    await fixAction("run", async () => {
      const r = await api.runChecks(plan.plan_id, { kind, created_by: reviewer, version, ...(stage !== undefined ? { stage_m: stage } : {}) });
      const all = (await api.runs(plan.plan_id)).runs;
      setRuns(all);
      // compare with the latest earlier version checked under the same scenario, if there is one
      const earlier = all.filter((x) => x.scenario_id === r.scenario_id && x.plan_version !== null && x.plan_version < version)
        .sort((x, y) => (y.plan_version ?? 0) - (x.plan_version ?? 0))[0];
      await openCompare(earlier?.run_id ?? compare.a, r.run_id);
    });
  }

  function switchMode(m: "assumptions" | "findings" | "compare") {
    setMode(m);
    if (m === "compare") { setEvidence(null); loadFix(); return; }
    if (m === "assumptions") setEvidence(null);
    else if (!run && runs.length) openRun(runs[0].run_id);
    else if (run) selectFinding(run, findingNo);
  }

  function select(id: number) {
    const a = items.find((x) => x.assumption_id === id);
    setSelectedId(id);
    setPending(null);
    setPlacing(false);
    if (id !== selectedId) { setTracing(false); setWaypoints([]); setRouteLine(null); }
    if (a) {
      setPage(a.page);
      if (tab === "map" && a.location) setFocus({ lon: a.location.lon, lat: a.location.lat, key: Date.now() });
    }
  }

  const onChanged = useCallback((updated: Assumption) => {
    if (!plan) return;
    const before = visible.findIndex((a) => a.assumption_id === updated.assumption_id);
    setItems((list) => list.map((a) => (a.assumption_id === updated.assumption_id ? updated : a)));
    api.summary(plan.plan_id).then(setSummary);
    setLocationsVersion((v) => v + 1);
    setAuditVersion((v) => v + 1);
    // after a decision, move on to the next item that still needs attention under the current filter
    if (!matches(updated, filters)) {
      const rest = visible.filter((a) => a.assumption_id !== updated.assumption_id);
      const next = rest[Math.min(Math.max(before, 0), rest.length - 1)];
      if (next) {
        setSelectedId(next.assumption_id);
        setPage(next.page);
      }
    }
  }, [plan, visible, filters]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
      if ((e.key === "j" || e.key === "k") && mode === "findings") {
        if (!run?.findings.length) return;
        const i = run.findings.findIndex((f) => f.number === findingNo);
        const next = run.findings[Math.min(Math.max(i + (e.key === "j" ? 1 : -1), 0), run.findings.length - 1)];
        return selectFinding(run, next.number);
      }
      if (e.key === "j" || e.key === "k") {
        const id = stepSelection(visible, selectedId, e.key === "j" ? 1 : -1);
        if (id !== null) select(id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (loadError) return <div className="fatal">Could not load the workbench: {loadError}</div>;
  if (!plan || !summary) return <div className="fatal muted">Loading…</div>;

  const pct = summary.total ? Math.round((summary.reviewed / summary.total) * 100) : 0;
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">CF</span>
          <div>
            <div className="brand-name">CrisisForge · Verification workbench</div>
            <div className="plan-title">{plan.title} <span className="muted">· {plan.page_count} pages · {plan.plan_id}</span></div>
          </div>
        </div>
        <div className="progress" title="Assumptions with a human decision">
          <div className="progress-text">
            <strong>{summary.reviewed}</strong>/{summary.total} reviewed · <strong>{summary.by_status.HUMAN_VERIFIED ?? 0}</strong> verified ·{" "}
            <strong>{summary.by_status.HUMAN_REJECTED ?? 0}</strong> rejected · <strong>{summary.placed}</strong>/{summary.placeable} places located ·{" "}
            <strong>{summary.ready_for_checks}</strong> ready for checks
          </div>
          <div className="bar"><div style={{ width: `${pct}%` }} /></div>
        </div>
        <label className="redact-toggle" title="Black out phone numbers, emails and personal names on plan pages (for screenshots and demos). Pattern-based: check what you show.">
          <input type="checkbox" checked={redact} onChange={(e) => setRedact(e.target.checked)} /> Redact personal details
        </label>
        <label className={`reviewer ${reviewer.trim() ? "" : "reviewer-missing"}`}>
          Reviewer
          <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="Your name" maxLength={80} />
        </label>
      </header>
      <div className="disclaimer">
        Screening aid for plan review. Not a flood forecast and not a certified emergency-management system. Nothing here is
        trusted until a person verifies it.
      </div>
      <nav className="mode-switch" role="tablist">
        <button role="tab" aria-selected={mode === "assumptions"} className={mode === "assumptions" ? "active" : ""}
          onClick={() => switchMode("assumptions")}>1 · Verify assumptions</button>
        <button role="tab" aria-selected={mode === "findings"} className={mode === "findings" ? "active" : ""}
          onClick={() => switchMode("findings")}>2 · Findings{run ? ` (${run.n_findings})` : ""}</button>
        <button role="tab" aria-selected={mode === "compare"} className={mode === "compare" ? "active" : ""}
          onClick={() => switchMode("compare")}>3 · Fix &amp; compare{amendments.some((a) => a.status === "proposed") ? ` (${amendments.filter((a) => a.status === "proposed").length} to decide)` : ""}</button>
      </nav>
      {mode === "compare" ? (
        <main className="workspace">
          <CompareRail versions={versions} amendments={amendments} runs={runs} reviewer={reviewer} busy={fixBusy} error={fixError}
            compare={compare} onCompare={openCompare}
            onSnapshot={() => plan && fixAction("snapshot", () => api.snapshot(plan.plan_id, reviewer))}
            onDecide={(a, accept, note) => plan && fixAction("decide", () => api.decide(plan.plan_id, a.amendment_id, { accept, reviewer, ...(note.trim() ? { note } : {}) }))}
            onRunVersion={runVersion} />
          <DiffView diff={diff} runs={diffRuns} selected={diffKey} onSelect={setDiffKey} />
          <DiffDetail diff={diff} row={diff?.rows.find((r) => r.key === diffKey) ?? null} />
        </main>
      ) : (
      <main className="workspace">
        {mode === "assumptions" ? (
          <AssumptionList visible={visible} total={items.length} filters={filters} onFilters={setFilters}
            selectedId={selectedId} onSelect={select} />
        ) : (
          <FindingsRail runs={runs} run={run} running={running} runError={runError} reviewer={reviewer}
            selectedNo={findingNo} onSelect={(n) => run && selectFinding(run, n)} onOpenRun={openRun} onRun={runChecks} />
        )}
        <section className="center">
          <div className="center-tabs" role="tablist">
            <button role="tab" aria-selected={tab === "page"} className={tab === "page" ? "active" : ""} onClick={() => setTab("page")}>Plan page</button>
            <button role="tab" aria-selected={tab === "map"} className={tab === "map" ? "active" : ""} onClick={() => setTab("map")}>Map</button>
          </div>
          <div className={`center-body ${tab === "page" ? "" : "hidden"}`}>
            <PageViewer plan={plan} page={page} onPage={setPage} assumptions={items} selectedId={selectedId} onSelect={select} redact={redact} />
          </div>
          <div className={`center-body ${tab === "map" ? "" : "hidden"}`}>
            <MapView planId={plan.plan_id} locationsVersion={locationsVersion} selectedId={selectedId} candidates={candidates}
              pending={pending} placing={placing || (tracing && mode === "assumptions")} focus={focus}
              onMapClick={(lon, lat) => (tracing ? setWaypoints((w) => [...w, [lon, lat]]) : setPending({ lon, lat }))}
              placingHint={tracing ? "Click along the plan's route in driving order. Nothing is saved until you confirm." : undefined}
              trace={mode === "assumptions" && (tracing || routeLine) ? { waypoints: tracing ? waypoints : [], line: routeLine, live: tracing } : null}
              reviewer={reviewer} evidence={mode === "findings" ? evidence : null} hazardRequest={hazardRequest} />
          </div>
        </section>
        {mode === "findings" ? (
          finding ? (
            <FindingDetail f={finding} onShowPage={(n) => { setTab("page"); setPage(n); }}
              onShowOnMap={finding.evidence.geometry ? () => { setTab("map"); setEvidence({ fc: finding.evidence.geometry!, key: Date.now() }); } : null}
              fix={<ProposeFix planId={plan.plan_id} f={finding} items={items} reviewer={reviewer} onProposed={loadFix} />} />
          ) : (
            <section className="detail muted">{run ? "Select a finding." : "Run the checks to see findings."}</section>
          )
        ) : selected ? (
          <DetailPanel a={selected} reviewer={reviewer} onChanged={onChanged} candidates={candidates} onCandidates={setCandidates}
            pending={pending} onPending={setPending} placing={placing}
            onPlacing={(on) => { setPlacing(on); if (on) setTab("map"); }}
            onShowOnMap={(lon, lat) => { setTab("map"); setFocus({ lon, lat, key: Date.now() }); }}
            onShowPage={(n) => { setTab("page"); setPage(n); }} auditVersion={auditVersion}
            extra={selected.effective_kind === "evacuation_route" ? (
              <RouteTracer a={selected} reviewer={reviewer} tracing={tracing} waypoints={waypoints}
                onTracing={(on) => { setTracing(on); setPlacing(false); if (on) setTab("map"); }}
                onWaypoints={setWaypoints} onLine={setRouteLine} onChanged={() => setAuditVersion((v) => v + 1)}
                onShowPage={(n) => { setTab("page"); setPage(n); }} />
            ) : undefined} />
        ) : (
          <section className="detail muted">Select an assumption.</section>
        )}
      </main>
      )}
    </div>
  );
}
