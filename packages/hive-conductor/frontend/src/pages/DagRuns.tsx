// Canonical Run inspection and control surface (#1036).
//
// Subscribes to /v1/dag-runs/{id}/events (SSE) and renders the 6-node PM
// DAG as plain SVG (no react-flow / @xyflow dep — keeps the OSS-approval
// surface and bundle size small). The PM_GRAPH_CONFIG topology is fixed,
// so node positions are hard-laid into a tidy grid.
//
// State per node: idle (gray) → running (amber, pulsing) → completed
// (green if source=llm; blue if source=no_data) | failed (red).
//
// Click a node → expand panel showing the event payload (LLM summary,
// duration_ms, tool result preview). Day 9 ships this read-only view;
// Day 13 will overlay eval-judge scores on each node.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { apiGet } from "../lib/api";
import { cancelDagRun, runIsCancellable } from "../lib/dagRuns";
import type { DagEvent, RunDetail, RunSummary } from "../lib/dagRuns";

// Hard-laid topology — matches graph/pm_domain.PM_GRAPH_CONFIG.
const NODES: { role: string; label: string; col: number; row: number }[] = [
  { role: "intake",           label: "Intake",            col: 1, row: 0 },
  { role: "program_manager",  label: "Program Manager",   col: 1, row: 1 },
  { role: "research",         label: "Research",          col: 0, row: 2 },
  { role: "risk_dependency",  label: "Risk & Dependency", col: 1, row: 2 },
  { role: "delivery",         label: "Delivery",          col: 2, row: 2 },
  { role: "reporting",        label: "Reporting",         col: 1, row: 3 },
];

const EDGES: { from: string; to: string }[] = [
  { from: "intake",          to: "program_manager" },
  { from: "program_manager", to: "research" },
  { from: "program_manager", to: "risk_dependency" },
  { from: "program_manager", to: "delivery" },
  { from: "research",        to: "reporting" },
  { from: "risk_dependency", to: "reporting" },
  { from: "delivery",        to: "reporting" },
];

const STATUS_FILTERS: { value: StatusFilter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "active", label: "Active" },
  { value: "completed", label: "Completed" },
  { value: "failed", label: "Failed" },
  { value: "cancelled", label: "Cancelled" },
  { value: "noncanonical", label: "Noncanonical" },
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

function runStatusBadgeStyle(status: string): { background: string; color: string; border: string } {
  switch (status) {
    case "completed":
      return { background: "#dcfce7", color: "#166534", border: "1px solid #86efac" };
    case "failed":
    case "timed_out":
      return { background: "#fee2e2", color: "#991b1b", border: "1px solid #fca5a5" };
    case "cancelled":
      return { background: "#f3f4f6", color: "#374151", border: "1px solid #d1d5db" };
    case "running":
    case "queued":
    case "created":
      return { background: "#dbeafe", color: "#1e40af", border: "1px solid #93c5fd" };
    case "waiting":
    case "paused":
      return { background: "#fef3c7", color: "#92400e", border: "1px solid #fcd34d" };
    default:
      return { background: "#f3f4f6", color: "#4b5563", border: "1px solid #d1d5db" };
  }
}

function provenanceChipStyle(tone: ProvenancePresentation["tone"]): {
  background: string;
  color: string;
  border: string;
} {
  switch (tone) {
    case "canonical":
      return { background: "#ecfdf5", color: "#065f46", border: "1px solid #a7f3d0" };
    case "warning":
      return { background: "#fffbeb", color: "#92400e", border: "1px solid #fde68a" };
    case "muted":
      return { background: "#f9fafb", color: "#4b5563", border: "1px solid #e5e7eb" };
    default: {
      const _exhaustive: never = tone;
      return _exhaustive;
    }
  }
}

function fmtDuration(ms: unknown): string {
  if (typeof ms !== "number") return "";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function fmtEpochTime(seconds: number | null | undefined): string {
  if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "—";
  return new Date(seconds * 1000).toLocaleTimeString();
}

export default function DagRuns() {
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [searchParams] = useSearchParams();
  const [selectedRunId, setSelectedRunId] = useState<string | null>(() => searchParams.get("run"));
  const selectedRunIdRef = useRef(selectedRunId);
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [lastGoodReadAt, setLastGoodReadAt] = useState<number | null>(null);
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [cancelBusy, setCancelBusy] = useState(false);
  const navigate = useNavigate();

  // Keep the cancel-in-flight guard in sync without writing a ref during render
  // (react-hooks/refs — #2326 CI).
  useEffect(() => {
    selectedRunIdRef.current = selectedRunId;
  }, [selectedRunId]);

  // List recent runs.
  const loadRuns = useCallback(async () => {
    try {
      const data = await listDagRuns();
      setRuns(data);
      setError(null);
      if (data.length > 0 && !selectedRunId) {
        setSelectedRunId(data[0].id);
      }
    } catch (e) {
      setError((e as Error).message ?? "failed to load runs");
    } finally {
      setRunsLoading(false);
    }
  }, [selectedRunId]);

  useEffect(() => {
    void loadRuns();
    const i = setInterval(() => void loadRuns(), 10_000);
    return () => clearInterval(i);
  }, [loadRuns]);

  // The legacy stream does not carry canonical lifecycle/Attempt changes.
  // Re-read the shared inspection seam on a bounded cadence and reconnect;
  // never derive canonical status from those legacy delivery frames.
  useEffect(() => {
    setDetail(null);
    setDetailError(null);
    if (!selectedRunId) return;
    let active = true;
    let inFlight = false;
    let es: EventSource | null = null;
    const handler = (ev: MessageEvent) => {
      if (!active) return;
      try {
        const parsed = JSON.parse(ev.data) as DagEvent;
        setDetail((cur) => cur ? {
          ...cur,
          events: [...cur.events, parsed],
          event_count: cur.event_count + 1,
          node_states: deriveStates([...cur.events, parsed]),
        } : cur);
      } catch {
        /* malformed event, skip */
      }
    };
    const refresh = async () => {
      // Serialize reads: a slow earlier response must not overwrite newer
      // evidence, and repeated stream notifications must not flood the API.
      if (!active || inFlight) return;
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
          // Retain the last snapshot, but do not present it as a fresh read.
          setDetailError(`Run evidence may be stale. ${(e as Error).message}`);
        }
      } finally {
        inFlight = false;
      }
    };
    void refresh();
    const interval = setInterval(() => void refresh(), 10_000);
    return () => {
      active = false;
      clearInterval(interval);
      es?.close();
    };
  }, [selectedRunId]);

  const filteredRuns = useMemo(
    () => runs.filter((run) => matchesStatusFilter(run, statusFilter)),
    [runs, statusFilter],
  );

  const nodeStates = useMemo(() => detail?.node_states ?? {}, [detail]);

  const selectedNodeEvents = useMemo(
    () => (detail && selectedNode
      ? detail.events.filter((e) => `${e.role}.${e.capability}` === selectedNode || e.role === selectedNode)
      : []),
    [detail, selectedNode],
  );

  const handleCopyId = useCallback((id: string) => {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(id).then(() => {
        setCopiedId(id);
      }).catch(() => {
        /* clipboard blocked in insecure context */
      });
    }
  }, []);

  const detailStatus = detail ? describeRunStatus(detail.status) : null;
  const detailProvenance = detail
    ? describeStatusAuthority(
      detail.status_authority,
      detail.noncanonical,
      Boolean(detail.node_runs !== undefined || detail.canonical_run_id),
    )
    : null;
  const canCancelDetail = detail
    ? runIsCancellable(detail.status, {
      noncanonical: detail.noncanonical,
      readOnly: detail.read_only,
    })
    : false;
  const noncanonicalActiveRow = Boolean(
    detail && !canCancelDetail && runIsCancellable(detail.status) && (detail.noncanonical || detail.read_only),
  );

  const width = X_OFFSET * 2 + COL_WIDTH * 3 - 20;
  const height = Y_OFFSET * 2 + ROW_HEIGHT * 4 - 40;

  return (
    <div style={{ padding: 16 }}>
      <h2 style={{ marginTop: 0 }}>Runs</h2>
      <p style={{ color: "#6b7280", marginTop: -6 }}>
        Inspect the canonical execution evidence for a run. The activity sketch below preserves legacy PM event
        playback; the execution evidence panel lists the actual NodeRuns, Attempts, and recorded artifacts for
        every canonical run the inspection seam can read.
      </p>

      {(detailError || error) && (
        <div role="alert" style={{ background: "#fee2e2", border: "1px solid #fca5a5", padding: 10, margin: "8px 0", borderRadius: 6 }}>
          {detailError || error}
        </div>
      )}

      <div style={{ display: "flex", gap: 16, marginTop: 12 }}>
        <aside style={{ width: 220, flexShrink: 0 }}>
          <h3 style={{ marginTop: 0, fontSize: 14 }}>Recent runs</h3>
          {runs.length === 0 && <div style={{ color: "#9ca3af" }}>No recent runs in this view.</div>}
          <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
            {runs.map((r) => (
              <li key={r.id}>
                <button
                  onClick={() => { setSelectedRunId(r.id); setSelectedNode(null); }}
                  style={{
                    width: "100%",
                    textAlign: "left",
                    padding: 8,
                    border: selectedRunId === r.id ? "2px solid #2563eb" : "1px solid #e5e7eb",
                    borderRadius: 4,
                    marginBottom: 4,
                    background: "white",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ fontFamily: "monospace", fontSize: 12 }}>{r.id.slice(0, 8)}…</div>
                  <div style={{ fontSize: 12, color: "#6b7280" }}>
                    {new Date(r.started_at * 1000).toLocaleTimeString()} · {r.event_count} events
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </aside>

        <section style={{ flex: 1 }}>
          {detail && (
            <div
              style={{
                display: "flex",
                alignItems: "baseline",
                gap: 12,
                marginBottom: 8,
                flexWrap: "wrap",
              }}
            >
              <span style={{ fontFamily: "monospace", fontSize: 13 }}>{detail.id}</span>
              <span aria-label="Run status">{detail.status ?? "Status not recorded"}</span>
              {detail.canonical_run_id && detail.canonical_run_id !== detail.id && (
                <span>Canonical Run: {detail.canonical_run_id}</span>
              )}
              {/* #1036: cancel control uses the same inspection door's cancel
                  route — never a product-private lifecycle writer. */}
              {runIsCancellable(detail.status) && (
                <button
                  type="button"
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
                        // Selection may have moved while cancel/GET was in flight
                        // (#2326 review): only install evidence for the still-selected Run.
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
                  {cancelBusy ? "Cancelling…" : "Cancel run"}
                </button>
              )}
              {/* Round trip (#65): this run arrived from the Goal view's
                  history; the recorded Goal context links straight back, and
                  the run's own Workspace rides along as ?ws= so the Goal page
                  opens where that goal's history lives. The strings are the
                  seam's own — no id translation. */}
              {detail.goal_context && (
                <button
                  onClick={() => {
                    const params = new URLSearchParams({
                      goal: detail.goal_context!.goal_id,
                    });
                    if (detail.workspace_id) params.set("ws", detail.workspace_id);
                    navigate(`/goals?${params.toString()}`);
                  }}
                  style={{
                    cursor: "pointer",
                    border: "1px solid #e5e7eb",
                    borderRadius: 6,
                    background: "white",
                    padding: "3px 10px",
                    fontSize: 12,
                  }}
                  title="Open the Goal this run executes toward"
                >
                  Goal: {detail.goal_context.goal_id} · revision {detail.goal_context.goal_revision}
                </button>
              )}
            </div>
          )}
          {detail?.node_runs && (
            <section
              aria-label="Canonical execution evidence"
              style={{ border: "1px solid #e5e7eb", borderRadius: 8, padding: 12, marginBottom: 12 }}
            >
              <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>Execution evidence</h3>
              {detail.node_runs.length === 0 ? (
                <p style={{ color: "#6b7280", margin: 0, fontSize: 13 }}>No NodeRuns recorded yet.</p>
              ) : (
                <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "grid", gap: 8 }}>
                  {detail.node_runs.map((nodeRun) => (
                    <li key={nodeRun.node_run_id} style={{ fontSize: 12 }}>
                      <strong>{nodeRun.node_id}</strong> · {nodeRun.status} · node run {nodeRun.node_run_id}
                      {nodeRun.error ? ` — ${nodeRun.error}` : ""}
                      <ul style={{ margin: "4px 0 0", paddingLeft: 18 }}>
                        {nodeRun.attempts.map((attempt) => (
                          <li key={attempt.attempt_id}>
                            Attempt {attempt.ordinal}: {attempt.status} · {attempt.runtime_id} · {attempt.attempt_id}
                            {attempt.cancellation_cause ? ` (${attempt.cancellation_cause})` : ""}
                            {attempt.error ? ` — ${attempt.error}` : ""}
                          </li>
                        ))}
                      </ul>
                    </li>
                  ))}
                </ul>
              )}
              {detail.artifacts && detail.artifacts.length > 0 && (
                <>
                  <h4 style={{ margin: "12px 0 6px", fontSize: 13 }}>Recorded artifacts</h4>
                  <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12 }}>
                    {detail.artifacts.map((artifact) => (
                      <li key={artifact.artifact_id}>
                        {artifact.request_id}: {artifact.status} · {artifact.artifact_id} · {artifact.attempt_count} attempts
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </section>
          )}
          {detail && detail.events.length > 0 && <svg
            role="img"
            aria-label="Legacy activity sketch"
            width={width}
            height={height}
            style={{ background: "#fafafa", border: "1px solid #e5e7eb", borderRadius: 8 }}
          >
            <defs>
              <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">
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
              // Find any matching node_state key (e.g. "intake.create_initiative").
              const stateKey = Object.keys(nodeStates).find((k) => k.startsWith(`${n.role}.`)) ?? n.role;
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
                  onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); setSelectedNode(isSelected ? null : n.role); } }}
                >
                  <rect
                    x={x}
                    y={y}
                    width={NODE_W}
                    height={NODE_H}
                    rx={8}
                    fill={fill}
                    stroke={isSelected ? "#0f172a" : stroke}
                    strokeWidth={isSelected ? 3 : 2}
                  />
                  <text
                    x={x + 12}
                    y={y + 22}
                    fontSize={14}
                    fontWeight={600}
                    fill="#0f172a"
                  >
                    {n.label}
                  </text>
                  <text
                    x={x + 12}
                    y={y + 42}
                    fontSize={11}
                    fill="#374151"
                  >
                    {label}
                  </text>
                  <text
                    x={x + 12}
                    y={y + 60}
                    fontSize={10}
                    fill="#6b7280"
                  >
                    {stateKey.includes(".") ? stateKey.split(".")[1] : "—"}
                  </text>
                </g>
              );
            })}
          </svg>}

          {selectedNode && detail && (
            <div
              style={{
                marginTop: 12,
                padding: 12,
                border: "1px solid #e5e7eb",
                borderRadius: 8,
                background: "white",
              }}
            >
              <h3 style={{ marginTop: 0 }}>
                Node: {selectedNode} ({selectedNodeEvents.length} events)
              </h3>
              {selectedNodeEvents.length === 0 && (
                <div style={{ color: "#9ca3af" }}>No events for this node yet.</div>
              )}
              {selectedNodeEvents.map((ev, i) => (
                <div
                  key={i}
                  style={{
                    padding: 8,
                    margin: "6px 0",
                    background: "#f9fafb",
                    borderLeft: `3px solid ${statusColor(ev.payload?.source as string ?? ev.event_type === "pm_node_failed" ? "failed" : "running").stroke}`,
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", fontSize: 12, color: "#374151" }}>
                    <strong>{ev.event_type}</strong>
                    <span>{new Date(ev.timestamp * 1000).toLocaleTimeString()} · {fmtDuration(ev.payload?.duration_ms)}</span>
                  </div>
                  <div style={{ fontSize: 12, marginTop: 4 }}>
                    <span style={{ color: "#6b7280" }}>capability:</span> {ev.capability}
                  </div>
                  {typeof ev.payload?.summary === "string" && (
                    <div style={{ fontSize: 13, marginTop: 4, whiteSpace: "pre-wrap" }}>
                      {ev.payload.summary as string}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

// Local replica of services/dag_run_store.DagRun.to_summary's node_states
// derivation. Lets us update the live view without re-fetching the detail.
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
