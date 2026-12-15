// Runs inspection & live-run viewer — styled in Greenhouse Workshop tokens.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Activity, Clock, ExternalLink, RefreshCw, XCircle } from "lucide-react";
import { apiGet } from "../lib/api";
import { cancelDagRun, runIsCancellable } from "../lib/dagRuns";
import type { DagEvent, RunDetail, RunSummary } from "../lib/dagRuns";

const NODES: { role: string; label: string; col: number; row: number }[] = [
  { role: "intake", label: "Intake", col: 1, row: 0 },
  { role: "program_manager", label: "Program Manager", col: 1, row: 1 },
  { role: "research", label: "Research", col: 0, row: 2 },
  { role: "risk_dependency", label: "Risk & Dependency", col: 1, row: 2 },
  { role: "delivery", label: "Delivery", col: 2, row: 2 },
  { role: "reporting", label: "Reporting", col: 1, row: 3 },
];

const EDGES: { from: string; to: string }[] = [
  { from: "intake", to: "program_manager" },
  { from: "program_manager", to: "research" },
  { from: "program_manager", to: "risk_dependency" },
  { from: "program_manager", to: "delivery" },
  { from: "research", to: "reporting" },
  { from: "risk_dependency", to: "reporting" },
  { from: "delivery", to: "reporting" },
];

const STATUS_FILTER_PILLS: { id: "all" | "running" | "waiting" | "completed" | "failed"; label: string }[] = [
  { id: "all", label: "All" },
  { id: "running", label: "Running" },
  { id: "waiting", label: "Waiting" },
  { id: "completed", label: "Completed" },
  { id: "failed", label: "Failed" },
];

const COL_WIDTH = 220;
const ROW_HEIGHT = 130;
const X_OFFSET = 60;
const Y_OFFSET = 40;
const NODE_W = 180;
const NODE_H = 70;

function nodeCenter(col: number, row: number): { x: number; y: number } {
  return {
    x: X_OFFSET + col * COL_WIDTH + NODE_W / 2,
    y: Y_OFFSET + row * ROW_HEIGHT + NODE_H / 2,
  };
}

function statusColor(state: string): { fill: string; stroke: string; label: string } {
  switch (state) {
    case "running":
      return { fill: "#fef3c7", stroke: "#f59e0b", label: "running" };
    case "llm":
      return { fill: "#dcfce7", stroke: "#16a34a", label: "completed (llm)" };
    case "no_data":
      return { fill: "#dbeafe", stroke: "#2563eb", label: "completed (no_data)" };
    case "failed":
      return { fill: "#fee2e2", stroke: "#dc2626", label: "failed" };
    default:
      return { fill: "#f3f4f6", stroke: "#9ca3af", label: "idle" };
  }
}

function statusToneClass(status: string | undefined): string {
  const s = (status ?? "").toLowerCase();
  if (s === "completed" || s === "succeeded") return "runs-pill-ok";
  if (s === "failed" || s === "timed_out" || s === "error") return "runs-pill-danger";
  if (s === "waiting" || s === "paused") return "runs-pill-warn";
  if (s === "running" || s === "queued" || s === "created") return "runs-pill-accent";
  return "runs-pill-muted";
}

function effectiveRunStatus(run: RunSummary): string {
  if (run.status) return run.status;
  const states = Object.values(run.node_states ?? {});
  if (states.includes("failed")) return "failed";
  if (states.includes("running")) return "running";
  if (run.finished_at != null) return "completed";
  return "waiting";
}

function matchesFilter(run: RunSummary, filter: string): boolean {
  if (filter === "all") return true;
  const s = effectiveRunStatus(run).toLowerCase();
  if (filter === "running") return s === "running" || s === "queued" || s === "created";
  if (filter === "waiting") return s === "waiting" || s === "paused";
  if (filter === "completed") return s === "completed" || s === "succeeded";
  if (filter === "failed") return s === "failed" || s === "timed_out" || s === "cancelled";
  return true;
}

function fmtDuration(ms: unknown): string {
  if (typeof ms !== "number") return "";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export default function DagRuns() {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [statusFilter, setStatusFilter] = useState<"all" | "running" | "waiting" | "completed" | "failed">("all");
  const [searchParams] = useSearchParams();
  const [selectedRunId, setSelectedRunId] = useState<string | null>(() => searchParams.get("run"));
  const selectedRunIdRef = useRef(selectedRunId);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [cancelBusy, setCancelBusy] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    selectedRunIdRef.current = selectedRunId;
  }, [selectedRunId]);

  const loadRuns = useCallback(async () => {
    try {
      const data = await apiGet<RunSummary[]>("/v1/dag-runs");
      setRuns(data);
      setError(null);
      if (data.length > 0 && !selectedRunIdRef.current) {
        setSelectedRunId(data[0].id);
      }
    } catch (e) {
      setError((e as Error).message ?? "failed to load runs");
    }
  }, []);

  useEffect(() => {
    const first = setTimeout(() => void loadRuns(), 0);
    const interval = setInterval(() => void loadRuns(), 10_000);
    return () => {
      clearTimeout(first);
      clearInterval(interval);
    };
  }, [loadRuns]);

  useEffect(() => {
    let active = true;
    let inFlight = false;
    let es: EventSource | null = null;
    const handler = (ev: MessageEvent) => {
      if (!active) return;
      try {
        const parsed = JSON.parse(ev.data) as DagEvent;
        setDetail((cur) =>
          cur
            ? {
                ...cur,
                events: [...cur.events, parsed],
                event_count: cur.event_count + 1,
                node_states: deriveStates([...cur.events, parsed]),
              }
            : cur,
        );
      } catch {
        /* malformed event, skip */
      }
    };
    const refresh = async () => {
      if (!active || inFlight || !selectedRunId) return;
      inFlight = true;
      try {
        const d = await apiGet<RunDetail>(`/v1/dag-runs/${selectedRunId}`);
        if (!active) return;
        setDetail(d);
        setDetailError(null);
        if (!es) {
          es = new EventSource(`/v1/dag-runs/${selectedRunId}/events`);
          es.addEventListener("pm_node_started", handler as EventListener);
          es.addEventListener("pm_node_completed", handler as EventListener);
          es.addEventListener("pm_node_failed", handler as EventListener);
          es.addEventListener("pm_resync", refresh);
          es.addEventListener("open", refresh);
        }
      } catch (e) {
        if (active) {
          setDetailError(`Run evidence may be stale. ${(e as Error).message}`);
        }
      } finally {
        inFlight = false;
      }
    };
    const resetTimer = setTimeout(() => {
      if (!active) return;
      setDetail(null);
      setDetailError(null);
      if (selectedRunId) void refresh();
    }, 0);
    const interval = setInterval(() => void refresh(), 10_000);
    return () => {
      active = false;
      clearTimeout(resetTimer);
      clearInterval(interval);
      es?.close();
    };
  }, [selectedRunId]);

  const filteredRuns = useMemo(
    () => runs.filter((r) => matchesFilter(r, statusFilter)),
    [runs, statusFilter],
  );

  const nodeStates = useMemo(() => detail?.node_states ?? {}, [detail]);

  const selectedNodeEvents = useMemo(
    () =>
      detail && selectedNode
        ? detail.events.filter(
            (e) => `${e.role}.${e.capability}` === selectedNode || e.role === selectedNode,
          )
        : [],
    [detail, selectedNode],
  );

  const width = X_OFFSET * 2 + COL_WIDTH * 3 - 20;
  const height = Y_OFFSET * 2 + ROW_HEIGHT * 4 - 40;

  return (
    <div className="runs-page" data-testid="runs-page">
      <header className="runs-header">
        <div>
          <h1 className="runs-title">Runs</h1>
          <p className="runs-subtitle">
            Inspect canonical execution evidence — Run, NodeRun, Attempt, and recorded artifacts.
          </p>
        </div>
        <div className="runs-header-actions">
          <div className="runs-filter-pills" role="tablist" aria-label="Filter runs by status">
            {STATUS_FILTER_PILLS.map((pill) => (
              <button
                key={pill.id}
                type="button"
                role="tab"
                aria-selected={statusFilter === pill.id}
                className={`runs-filter-pill${statusFilter === pill.id ? " active" : ""}`}
                onClick={() => setStatusFilter(pill.id)}
              >
                {pill.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="project-subtle-btn"
            onClick={() => void loadRuns()}
            aria-label="Refresh runs"
          >
            <RefreshCw size={14} strokeWidth={1.7} aria-hidden="true" />
            <span>Refresh</span>
          </button>
        </div>
      </header>

      {(detailError || error) && (
        <div role="alert" className="runs-alert">
          {detailError || error}
        </div>
      )}

      <div className="runs-layout">
        <section className="runs-list-card" aria-label="Recent runs">
          <div className="runs-card-header">
            <h2 className="runs-card-title">Recent runs</h2>
            <span className="runs-count-pill">{filteredRuns.length}</span>
          </div>

          {filteredRuns.length === 0 ? (
            <div className="runs-empty-list">
              <Activity size={20} strokeWidth={1.5} aria-hidden="true" />
              <p>No runs match this filter yet.</p>
            </div>
          ) : (
            <ul className="runs-list">
              {filteredRuns.map((r) => {
                const selected = selectedRunId === r.id;
                return (
                  <li key={r.id}>
                    <button
                      type="button"
                      className={`runs-list-item${selected ? " active" : ""}`}
                      onClick={() => {
                        setSelectedRunId(r.id);
                        setSelectedNode(null);
                      }}
                    >
                      <div className="runs-item-top">
                        <span className="runs-item-id">{r.id.slice(0, 10)}&#8230;</span>
                        <span className={`runs-status-pill ${statusToneClass(effectiveRunStatus(r))}`}>
                          {effectiveRunStatus(r)}
                        </span>
                      </div>
                      <div className="runs-item-meta">
                        <Clock size={12} strokeWidth={1.7} aria-hidden="true" />
                        <span>{new Date(r.started_at * 1000).toLocaleTimeString()}</span>
                        <span aria-hidden="true">·</span>
                        <span>{r.event_count} events</span>
                      </div>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="runs-evidence-card" aria-label="Canonical execution evidence">
          {!detail ? (
            <div className="runs-empty-evidence">
              <h2 className="runs-empty-title">Canonical execution evidence</h2>
              <p className="runs-empty-desc">
                Select a run from the list to inspect its NodeRuns, Attempts, recorded artifacts,
                and live activity trace.
              </p>
            </div>
          ) : (
            <>
              <div className="runs-evidence-header">
                <div className="runs-evidence-id-group">
                  <code className="runs-evidence-id">{detail.id}</code>
                  <span
                    aria-label="Run status"
                    className={`runs-status-pill ${statusToneClass(detail.status)}`}
                  >
                    {detail.status ?? "Status not recorded"}
                  </span>
                  {detail.canonical_run_id && detail.canonical_run_id !== detail.id && (
                    <span className="runs-canonical-note">
                      Canonical: <code>{detail.canonical_run_id}</code>
                    </span>
                  )}
                </div>

                <div className="runs-evidence-actions">
                  {detail.goal_context && (
                    <button
                      type="button"
                      className="project-subtle-btn"
                      onClick={() => {
                        const params = new URLSearchParams({
                          goal: detail.goal_context!.goal_id,
                        });
                        if (detail.workspace_id) params.set("ws", detail.workspace_id);
                        navigate(`/goals?${params.toString()}`);
                      }}
                      title="Open the Goal this run executes toward"
                    >
                      <span>
                        Goal: {detail.goal_context.goal_id} · rev {detail.goal_context.goal_revision}
                      </span>
                      <ExternalLink size={13} strokeWidth={1.7} aria-hidden="true" />
                    </button>
                  )}
                  {runIsCancellable(detail.status) && (
                    <button
                      type="button"
                      className="runs-cancel-btn"
                      data-testid="dag-run-cancel"
                      disabled={cancelBusy}
                      onClick={() => {
                        const runId = detail.id;
                        void (async () => {
                          setCancelBusy(true);
                          setDetailError(null);
                          try {
                            await cancelDagRun(runId);
                            const d = await apiGet<RunDetail>(`/v1/dag-runs/${runId}`);
                            if (selectedRunIdRef.current === runId) setDetail(d);
                          } catch (e) {
                            if (selectedRunIdRef.current === runId) {
                              setDetailError(
                                e instanceof Error ? e.message : "Couldn't cancel this run.",
                              );
                            }
                          } finally {
                            setCancelBusy(false);
                          }
                        })();
                      }}
                    >
                      <XCircle size={14} strokeWidth={1.7} aria-hidden="true" />
                      <span>{cancelBusy ? "Cancelling…" : "Cancel run"}</span>
                    </button>
                  )}
                </div>
              </div>

              {detail.node_runs && (
                <div className="runs-evidence-section">
                  <h3 className="runs-section-heading">Execution evidence</h3>
                  {detail.node_runs.length === 0 ? (
                    <p className="runs-muted-note">No NodeRuns recorded yet.</p>
                  ) : (
                    <ul className="runs-node-list">
                      {detail.node_runs.map((nodeRun) => (
                        <li key={nodeRun.node_run_id} className="runs-node-card">
                          <div className="runs-node-top">
                            <strong>{nodeRun.node_id}</strong>
                            <span className={`runs-status-pill ${statusToneClass(nodeRun.status)}`}>
                              {nodeRun.status}
                            </span>
                            <code className="runs-node-id">{nodeRun.node_run_id}</code>
                          </div>
                          {nodeRun.error && <p className="runs-node-error">{nodeRun.error}</p>}
                          {nodeRun.attempts.length > 0 && (
                            <ul className="runs-attempts-list">
                              {nodeRun.attempts.map((attempt) => (
                                <li key={attempt.attempt_id}>
                                  Attempt {attempt.ordinal}: <strong>{attempt.status}</strong> ·{" "}
                                  <code>{attempt.runtime_id}</code> ·{" "}
                                  <code>{attempt.attempt_id}</code>
                                  {attempt.cancellation_cause
                                    ? ` (${attempt.cancellation_cause})`
                                    : ""}
                                  {attempt.error ? ` — ${attempt.error}` : ""}
                                </li>
                              ))}
                            </ul>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}

                  {detail.artifacts && detail.artifacts.length > 0 && (
                    <div className="runs-artifacts-block">
                      <h4 className="runs-section-subheading">Recorded artifacts</h4>
                      <ul className="runs-artifacts-list">
                        {detail.artifacts.map((artifact) => (
                          <li key={artifact.artifact_id}>
                            <code>{artifact.request_id}</code>: {artifact.status} ·{" "}
                            <code>{artifact.artifact_id}</code> · {artifact.attempt_count} attempts
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {detail.events.length > 0 && (
                <div className="runs-svg-wrap">
                  <svg
                    role="img"
                    aria-label="Legacy activity sketch"
                    width={width}
                    height={height}
                    className="runs-svg"
                  >
                    <defs>
                      <marker
                        id="arrow"
                        viewBox="0 0 10 10"
                        refX="9"
                        refY="5"
                        markerWidth="6"
                        markerHeight="6"
                        orient="auto"
                      >
                        <path d="M 0 0 L 10 5 L 0 10 z" fill="#9ca3af" />
                      </marker>
                    </defs>
                    {EDGES.map((e, i) => {
                      const fromNode = NODES.find((n) => n.role === e.from)!;
                      const toNode = NODES.find((n) => n.role === e.to)!;
                      const a = nodeCenter(fromNode.col, fromNode.row);
                      const b = nodeCenter(toNode.col, toNode.row);
                      return (
                        <line
                          key={i}
                          x1={a.x}
                          y1={a.y + NODE_H / 2}
                          x2={b.x}
                          y2={b.y - NODE_H / 2 + 6}
                          stroke="#9ca3af"
                          strokeWidth={2}
                          markerEnd="url(#arrow)"
                        />
                      );
                    })}
                    {NODES.map((n) => {
                      const x = X_OFFSET + n.col * COL_WIDTH;
                      const y = Y_OFFSET + n.row * ROW_HEIGHT;
                      const stateKey =
                        Object.keys(nodeStates).find((k) => k.startsWith(`${n.role}.`)) ?? n.role;
                      const state = nodeStates[stateKey] ?? "idle";
                      const { fill, stroke, label } = statusColor(state);
                      const isSelected = selectedNode === n.role;
                      return (
                        <g
                          key={n.role}
                          role="button"
                          tabIndex={0}
                          aria-label={`${n.role} node`}
                          style={{ cursor: "pointer" }}
                          onClick={() => setSelectedNode(isSelected ? null : n.role)}
                          onKeyDown={(event) => {
                            if (event.key === "Enter" || event.key === " ") {
                              event.preventDefault();
                              setSelectedNode(isSelected ? null : n.role);
                            }
                          }}
                        >
                          <rect
                            x={x}
                            y={y}
                            width={NODE_W}
                            height={NODE_H}
                            rx={10}
                            fill={fill}
                            stroke={isSelected ? "#0f172a" : stroke}
                            strokeWidth={isSelected ? 3 : 2}
                          />
                          <text x={x + 12} y={y + 24} fontSize={14} fontWeight={600} fill="#0f172a">
                            {n.label}
                          </text>
                          <text x={x + 12} y={y + 44} fontSize={12} fill="#374151">
                            {label}
                          </text>
                          <text x={x + 12} y={y + 62} fontSize={12} fill="#6b7280">
                            {stateKey.includes(".") ? stateKey.split(".")[1] : "—"}
                          </text>
                        </g>
                      );
                    })}
                  </svg>
                </div>
              )}

              {selectedNode && (
                <div className="runs-node-events">
                  <h3 className="runs-section-heading">
                    Node: {selectedNode} ({selectedNodeEvents.length} events)
                  </h3>
                  {selectedNodeEvents.length === 0 && (
                    <div className="runs-muted-note">No events for this node yet.</div>
                  )}
                  {selectedNodeEvents.map((ev, i) => (
                    <div
                      key={i}
                      className="runs-event-row"
                      style={{
                        borderLeftColor: statusColor(
                          (ev.payload?.source as string) ??
                            (ev.event_type === "pm_node_failed" ? "failed" : "running"),
                        ).stroke,
                      }}
                    >
                      <div className="runs-event-top">
                        <strong>{ev.event_type}</strong>
                        <span>
                          {new Date(ev.timestamp * 1000).toLocaleTimeString()} ·{" "}
                          {fmtDuration(ev.payload?.duration_ms)}
                        </span>
                      </div>
                      <div className="runs-event-cap">capability: {ev.capability}</div>
                      {typeof ev.payload?.summary === "string" && (
                        <div className="runs-event-summary">{ev.payload.summary as string}</div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}

function deriveStates(events: DagEvent[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const ev of events) {
    const key = `${ev.role}.${ev.capability}`;
    if (ev.event_type === "pm_node_completed") {
      const source = (ev.payload as Record<string, unknown>)?.source;
      out[key] = typeof source === "string" ? source : "llm";
    } else if (ev.event_type === "pm_node_failed") {
      out[key] = "failed";
    } else if (!(key in out)) {
      out[key] = "running";
    }
  }
  return out;
}
