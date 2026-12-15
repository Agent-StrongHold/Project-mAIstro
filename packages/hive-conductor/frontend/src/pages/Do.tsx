// Do — one read-only surface over Goals, To-do and Decide (concept step 7).
//
// Three canonical reads, the same ones their own pages make, and nothing
// else:
//   GET /v1/workspaces/{id}/goals     — Goals (lib/goalInspection.ts)
//   GET /v1/backlog                   — To-do (lib/backlog.ts)
//   GET /v1/workspaces/{id}/attention — Decide (lib/attention.ts)
//
// The page projects; it never produces. There is no action here: approve and
// deny stay in Attention, edits stay in Backlog, run controls stay in DAG
// Runs, and every row links to the page that owns it.
//
// Selecting a goal highlights only what canonically names it: a to-do whose
// own `goal_id` is that goal, and a decision whose run is one the Goal view
// itself lists. Nothing is matched by title, time or guess, so an item with
// no recorded link is never highlighted.
//
// Scope: the Goal and Attention reads are per Workspace on the server. The
// backlog read is not, so To-do keeps only items whose own `workspace_id` is
// the active Workspace and says how many personal (unscoped) items it left out.
//
// Panes open and close like an accordion (at least one stays open). The
// dividers drag with a pointer, step with the arrow keys, and reset on
// double-click; their positions are remembered in this browser only as a
// convenience (lib/uiState.ts owns the key).
import { useCallback, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useWorkspaces } from "../context/WorkspaceContext";
import { usePolledRead } from "../hooks/usePolledRead";
import { useNow } from "../hooks/useTick";
import {
  attentionClassLabel,
  attentionRunId,
  attentionWaitingSince,
  fetchAttention,
  inspectionHref,
  stackedRunEvidenceOf,
} from "../lib/attention";
import type { AttentionItem } from "../lib/attention";
import { autonomyLabel, fetchBacklogList, scopeBacklogToWorkspace } from "../lib/backlog";
import type { AutonomyMode } from "../lib/backlog";
import { disposition, fetchWorkspaceGoals, goalRunIds } from "../lib/goalInspection";
import {
  DO_PANES,
  DO_PANE_LABELS,
  SPLIT_MAX,
  SPLIT_MIN,
  SPLIT_STEP,
  clampSplit,
  colsKey,
  defaultSplit,
  readSplits,
  waitAge,
  writeSplits,
} from "../lib/doSurface";
import type { DoPane, DoSplits } from "../lib/doSurface";
import { EmptyState, Hex, LoadingSpinner, PageHeader } from "../components/shared";

const POLL_MS = 15_000;

const pillStyle = {
  display: "inline-block",
  padding: "1px 8px",
  borderRadius: "var(--radius-pill)",
  fontSize: 12,
  lineHeight: "18px",
  whiteSpace: "nowrap",
} as const;

// The actor quartet (workspace-tokens.css) colours who the item's own
// autonomy mode says acts: you, the agent, or the agent behind a gate.
function autonomyColors(mode: AutonomyMode | string): { bg: string; fg: string } {
  if (mode === "human-only") return { bg: "var(--actor-human-soft)", fg: "var(--actor-human)" };
  if (mode === "autonomous") return { bg: "var(--actor-agent-soft)", fg: "var(--actor-agent)" };
  if (mode === "autonomous-with-promotion-approval" || mode === "human-review-required") {
    return { bg: "var(--actor-gate-soft)", fg: "var(--actor-gate)" };
  }
  return { bg: "transparent", fg: "var(--muted)" };
}

function rowStyle(highlighted: boolean, dimmed: boolean) {
  return {
    display: "grid",
    gap: 4,
    padding: "8px 10px",
    borderRadius: "var(--radius-sm)",
    border: `1px solid ${highlighted ? "var(--accent)" : "var(--hair)"}`,
    background: highlighted ? "var(--accent-soft)" : "transparent",
    opacity: dimmed ? 0.6 : 1,
  } as const;
}

/** Ids a decision is about: its own run, plus every run a dependent-run
 * stack names in its evidence. */
function decisionRunIds(item: AttentionItem): string[] {
  const ids: string[] = [];
  const own = attentionRunId(item);
  if (own) ids.push(own);
  const stack = stackedRunEvidenceOf(item);
  if (stack) for (const node of stack.nodes) ids.push(node.run_id);
  return ids;
}

function Divider({
  orientation,
  value,
  label,
  containerRef,
  onChange,
  onReset,
}: {
  orientation: "vertical" | "horizontal";
  value: number;
  label: string;
  containerRef: RefObject<HTMLDivElement | null>;
  onChange: (next: number) => void;
  onReset: () => void;
}) {
  const dragging = useRef(false);
  const vertical = orientation === "vertical";
  const fromPointer = (clientX: number, clientY: number) => {
    const box = containerRef.current?.getBoundingClientRect();
    if (!box) return;
    const span = vertical ? box.width : box.height;
    if (span <= 0) return;
    onChange(clampSplit(vertical ? (clientX - box.left) / span : (clientY - box.top) / span));
  };
  return (
    // WAI-ARIA window-splitter pattern: a focusable separator with a value is
    // a widget, not static structure; jsx-a11y's role table predates that.
    // eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- focusable splitter (APG window splitter)
    <div
      role="separator"
      aria-orientation={orientation}
      aria-label={label}
      aria-valuemin={Math.round(SPLIT_MIN * 100)}
      aria-valuemax={Math.round(SPLIT_MAX * 100)}
      aria-valuenow={Math.round(value * 100)}
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- the splitter must take focus for arrow-key resizing
      tabIndex={0}
      title="Drag, or use the arrow keys. Double-click to reset."
      data-testid={`do-divider-${label}`}
      onPointerDown={(e) => {
        dragging.current = true;
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (dragging.current) fromPointer(e.clientX, e.clientY);
      }}
      onPointerUp={(e) => {
        dragging.current = false;
        e.currentTarget.releasePointerCapture(e.pointerId);
      }}
      onPointerCancel={() => {
        dragging.current = false;
      }}
      onDoubleClick={onReset}
      onKeyDown={(e) => {
        const back = vertical ? "ArrowLeft" : "ArrowUp";
        const forward = vertical ? "ArrowRight" : "ArrowDown";
        if (e.key === back) onChange(clampSplit(value - SPLIT_STEP));
        else if (e.key === forward) onChange(clampSplit(value + SPLIT_STEP));
        else if (e.key === "Home") onChange(SPLIT_MIN);
        else if (e.key === "End") onChange(SPLIT_MAX);
        else if (e.key === "Enter") onReset();
        else return;
        e.preventDefault();
      }}
      style={{
        cursor: vertical ? "col-resize" : "row-resize",
        touchAction: "none",
        alignSelf: "stretch",
        justifySelf: "stretch",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        borderRadius: "var(--radius-pill)",
      }}
    >
      <span
        aria-hidden="true"
        style={{
          width: vertical ? 2 : 32,
          height: vertical ? 32 : 2,
          background: "var(--muted)",
          opacity: 0.5,
          borderRadius: "var(--radius-pill)",
        }}
      />
    </div>
  );
}

function Pane({
  pane,
  footer,
  children,
}: {
  pane: DoPane;
  footer?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section
      id={`do-pane-${pane}`}
      aria-labelledby={`do-pane-${pane}-title`}
      data-testid={`do-pane-${pane}`}
      className="card"
      style={{ minWidth: 0, minHeight: 0, display: "flex", flexDirection: "column", overflow: "hidden" }}
    >
      <h2 id={`do-pane-${pane}-title`} style={{ fontSize: 14, margin: "0 0 8px" }}>
        {DO_PANE_LABELS[pane]}
      </h2>
      <div style={{ flex: 1, minHeight: 0, overflow: "auto" }}>{children}</div>
      {footer ? (
        <div style={{ fontSize: 12, color: "var(--muted)", marginTop: 8 }}>{footer}</div>
      ) : null}
    </section>
  );
}

function ReadState({
  loading,
  error,
  hasData,
  onRetry,
}: {
  loading: boolean;
  error: string | null;
  hasData: boolean;
  onRetry: () => void;
}) {
  if (loading && !hasData) return <LoadingSpinner />;
  if (!error) return null;
  return (
    <p style={{ fontSize: 12, color: "var(--danger)", margin: "0 0 8px" }} role="alert">
      {hasData ? "The last refresh failed; showing the previous read. " : ""}
      {error}{" "}
      <button type="button" onClick={onRetry}>
        Retry
      </button>
    </p>
  );
}

export default function Do() {
  const { activeWorkspaceId, ready: workspacesReady } = useWorkspaces();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedGoalId = searchParams.get("goal");
  const now = useNow(30_000);
  const wsId = workspacesReady ? activeWorkspaceId : null;

  const goalsFetcher = useMemo(() => (wsId ? () => fetchWorkspaceGoals(wsId) : null), [wsId]);
  const attentionFetcher = useMemo(() => (wsId ? () => fetchAttention(wsId) : null), [wsId]);
  const backlogFetcher = useMemo(() => (wsId ? fetchBacklogList : null), [wsId]);
  const goals = usePolledRead(goalsFetcher, POLL_MS);
  const attention = usePolledRead(attentionFetcher, POLL_MS);
  const backlog = usePolledRead(backlogFetcher, POLL_MS);

  const [open, setOpen] = useState<Record<DoPane, boolean>>({ goals: true, todo: true, decide: true });
  const [splits, setSplits] = useState<DoSplits>(() => readSplits());
  const gridRef = useRef<HTMLDivElement | null>(null);
  const topRowRef = useRef<HTMLDivElement | null>(null);

  const splitOf = (key: string) => splits[key] ?? defaultSplit(key);
  const setSplit = useCallback((key: string, value: number | null) => {
    setSplits((current) => {
      const next = { ...current };
      if (value === null) delete next[key];
      else next[key] = clampSplit(value);
      writeSplits(next);
      return next;
    });
  }, []);

  const openPanes = DO_PANES.filter((p) => open[p]);
  const togglePane = (pane: DoPane) => {
    setOpen((current) => {
      const next = { ...current, [pane]: !current[pane] };
      // An accordion of one to three: the last open pane stays open.
      return DO_PANES.some((p) => next[p]) ? next : current;
    });
  };

  const selectGoal = (id: string | null) => {
    const next = new URLSearchParams(searchParams);
    if (id) next.set("goal", id);
    else next.delete("goal");
    setSearchParams(next, { replace: true });
  };

  const goalList = useMemo(() => goals.data ?? [], [goals.data]);
  const selectedGoal = useMemo(
    () => goalList.find((g) => g.goal_id === selectedGoalId) ?? null,
    [goalList, selectedGoalId],
  );
  const selectedRuns = useMemo(
    () => (selectedGoal ? goalRunIds(selectedGoal) : new Set<string>()),
    [selectedGoal],
  );

  const scoped = useMemo(
    () => scopeBacklogToWorkspace(backlog.data?.items ?? [], wsId),
    [backlog.data, wsId],
  );
  const todos = useMemo(
    () => scoped.inWorkspace.filter((item) => !item.archived && item.status !== "done"),
    [scoped],
  );
  const hiddenDone = scoped.inWorkspace.filter((item) => !item.archived && item.status === "done").length;
  const decisions = useMemo(() => attention.data?.items ?? [], [attention.data]);

  const todoLinked = (goalId: string | null) => Boolean(selectedGoalId) && goalId === selectedGoalId;
  const decisionLinked = (item: AttentionItem) =>
    selectedGoal !== null && decisionRunIds(item).some((id) => selectedRuns.has(id));
  const linkedTodoCount = selectedGoalId ? todos.filter((t) => todoLinked(t.goal_id)).length : 0;
  const linkedDecisionCount = selectedGoal ? decisions.filter(decisionLinked).length : 0;

  const goalsPane = (
    <Pane
      pane="goals"
      footer={
        <Link to={selectedGoalId ? `/goals?goal=${encodeURIComponent(selectedGoalId)}` : "/goals"}>
          Open in Goals
        </Link>
      }
    >
      <ReadState loading={goals.loading} error={goals.error} hasData={goals.data !== null} onRetry={goals.reload} />
      {goals.data !== null && goalList.length === 0 ? (
        <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>No goals recorded in this Workspace.</p>
      ) : null}
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
        {goalList.map((g) => {
          const disp = disposition(g.execution_disposition);
          const active = g.goal_id === selectedGoalId;
          return (
            <li key={g.goal_id}>
              <button
                type="button"
                aria-pressed={active}
                data-testid={`do-goal-${g.goal_id}`}
                onClick={() => selectGoal(active ? null : g.goal_id)}
                style={{
                  ...rowStyle(active, false),
                  width: "100%",
                  textAlign: "left",
                  cursor: "pointer",
                  color: "inherit",
                  font: "inherit",
                }}
              >
                <span style={{ fontFamily: "var(--mono)", fontSize: 12, overflow: "hidden", textOverflow: "ellipsis" }}>
                  {g.goal_id}
                </span>
                <span style={{ fontSize: 12, color: "var(--muted)" }}>
                  <span style={{ color: disp.color }}>{disp.label}</span> · {g.run_count} run
                  {g.run_count === 1 ? "" : "s"}
                  {g.desired_state ? ` · ${g.desired_state}` : ""}
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </Pane>
  );

  const todoPane = (
    <Pane
      pane="todo"
      footer={
        <>
          Only items filed in this Workspace are shown
          {scoped.unscoped.length > 0
            ? `; ${scoped.unscoped.length} personal item${scoped.unscoped.length === 1 ? "" : "s"} with no workspace ${scoped.unscoped.length === 1 ? "is" : "are"} left out`
            : ""}
          {hiddenDone > 0 ? `; ${hiddenDone} done` : ""}. <Link to="/backlog">Open Backlog</Link>
        </>
      }
    >
      <ReadState loading={backlog.loading} error={backlog.error} hasData={backlog.data !== null} onRetry={backlog.reload} />
      {backlog.data !== null && todos.length === 0 ? (
        <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>No open to-dos in this Workspace.</p>
      ) : null}
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
        {todos.map((item) => {
          const linked = todoLinked(item.goal_id);
          const colors = autonomyColors(item.autonomy_mode);
          return (
            <li
              key={item.id}
              style={rowStyle(linked, Boolean(selectedGoalId) && !linked)}
              data-testid={`do-todo-${item.id}`}
              data-linked={linked ? "true" : undefined}
            >
              <span style={{ fontSize: 13, overflow: "hidden", textOverflow: "ellipsis" }}>{item.title}</span>
              <span style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
                <span style={{ ...pillStyle, border: "1px solid var(--hair)", color: "var(--muted)" }}>
                  owner <span style={{ fontFamily: "var(--mono)" }}>{item.owner_id}</span>
                </span>
                <span style={{ ...pillStyle, background: colors.bg, color: colors.fg }}>
                  {autonomyLabel(item.autonomy_mode)}
                </span>
                <span style={{ fontSize: 12, color: "var(--muted)" }}>{item.status.replace("_", " ")}</span>
              </span>
            </li>
          );
        })}
      </ul>
    </Pane>
  );

  const decidePane = (
    <Pane
      pane="decide"
      footer={
        <>
          Approve and deny in <Link to="/attention">Attention</Link>.
        </>
      }
    >
      <ReadState
        loading={attention.loading}
        error={attention.error}
        hasData={attention.data !== null}
        onRetry={attention.reload}
      />
      {attention.data !== null && decisions.length === 0 ? (
        <p style={{ fontSize: 13, color: "var(--muted)", margin: 0 }}>Nothing needs a decision right now.</p>
      ) : null}
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
        {decisions.map((item) => {
          const linked = decisionLinked(item);
          const since = attentionWaitingSince(item);
          const age = since ? waitAge(since, now) : null;
          return (
            <li
              key={`${item.source_kind}:${item.source_id}`}
              style={rowStyle(linked, selectedGoal !== null && !linked)}
              data-testid={`do-decision-${item.source_kind}-${item.source_id}`}
              data-linked={linked ? "true" : undefined}
            >
              <span style={{ fontSize: 13 }}>{item.reason}</span>
              <span style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center", fontSize: 12 }}>
                <Hex variant="muted">{attentionClassLabel(item.attention_class)}</Hex>
                {age ? (
                  <span
                    style={{ fontFamily: "var(--mono)", color: age.stale ? "var(--age-stale)" : "var(--age-fresh)" }}
                    title={since ?? undefined}
                  >
                    waiting {age.text}
                  </span>
                ) : (
                  <span style={{ color: "var(--age-fresh)" }}>age not reported</span>
                )}
                <Link to={inspectionHref(item)}>Inspect</Link>
              </span>
            </li>
          );
        })}
      </ul>
    </Pane>
  );

  const paneNode: Record<DoPane, ReactNode> = { goals: goalsPane, todo: todoPane, decide: decidePane };

  let layout: ReactNode;
  if (openPanes.length === 3) {
    const cols = colsKey("goals", "todo");
    const c = splitOf(cols);
    const r = splitOf("rows");
    layout = (
      <div
        ref={gridRef}
        style={{ display: "grid", gridTemplateRows: `${r}fr 12px ${1 - r}fr`, height: "100%", minHeight: 0 }}
      >
        <div
          ref={topRowRef}
          style={{ display: "grid", gridTemplateColumns: `${c}fr 12px ${1 - c}fr`, minHeight: 0 }}
        >
          {goalsPane}
          <Divider
            orientation="vertical"
            label="Goals and To-do"
            value={c}
            containerRef={topRowRef}
            onChange={(v) => setSplit(cols, v)}
            onReset={() => setSplit(cols, null)}
          />
          {todoPane}
        </div>
        <Divider
          orientation="horizontal"
          label="Top row and Decide"
          value={r}
          containerRef={gridRef}
          onChange={(v) => setSplit("rows", v)}
          onReset={() => setSplit("rows", null)}
        />
        {decidePane}
      </div>
    );
  } else if (openPanes.length === 2) {
    const [left, right] = openPanes;
    const key = colsKey(left, right);
    const c = splitOf(key);
    layout = (
      <div
        ref={gridRef}
        style={{ display: "grid", gridTemplateColumns: `${c}fr 12px ${1 - c}fr`, height: "100%", minHeight: 0 }}
      >
        {paneNode[left]}
        <Divider
          orientation="vertical"
          label={`${DO_PANE_LABELS[left]} and ${DO_PANE_LABELS[right]}`}
          value={c}
          containerRef={gridRef}
          onChange={(v) => setSplit(key, v)}
          onReset={() => setSplit(key, null)}
        />
        {paneNode[right]}
      </div>
    );
  } else {
    layout = <div style={{ display: "grid", height: "100%", minHeight: 0 }}>{paneNode[openPanes[0]]}</div>;
  }

  return (
    <div style={{ padding: 16, display: "flex", flexDirection: "column", gap: 12 }} data-testid="workspace-do">
      <PageHeader
        title="Do"
        subtitle="Goals, to-dos and decisions for this Workspace side by side. Read-only: each row opens the page that owns it."
      />
      {!workspacesReady ? (
        <LoadingSpinner />
      ) : !activeWorkspaceId ? (
        <EmptyState title="No Workspace selected" action="Open a Workspace tab to load Do" />
      ) : (
        <>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }} role="toolbar" aria-label="Do panes">
            {DO_PANES.map((pane) => {
              const isOpen = open[pane];
              const onlyOpen = isOpen && openPanes.length === 1;
              const count =
                pane === "goals"
                  ? goals.data?.length
                  : pane === "todo"
                    ? backlog.data
                      ? todos.length
                      : undefined
                    : attention.data?.items.length;
              return (
                <button
                  key={pane}
                  type="button"
                  aria-expanded={isOpen}
                  aria-controls={`do-pane-${pane}`}
                  disabled={onlyOpen}
                  title={onlyOpen ? "At least one pane stays open" : undefined}
                  onClick={() => togglePane(pane)}
                  data-testid={`do-toggle-${pane}`}
                >
                  {isOpen ? "▾" : "▸"} {DO_PANE_LABELS[pane]}
                  {count !== undefined ? ` (${count})` : ""}
                </button>
              );
            })}
            {selectedGoalId ? (
              <span style={{ fontSize: 12, color: "var(--muted)" }} data-testid="do-highlight-note">
                Goal <span style={{ fontFamily: "var(--mono)" }}>{selectedGoalId}</span>:{" "}
                {linkedTodoCount} linked to-do{linkedTodoCount === 1 ? "" : "s"},{" "}
                {linkedDecisionCount} decision{linkedDecisionCount === 1 ? "" : "s"} on its runs. Only
                recorded goal and run links count.{" "}
                <button type="button" onClick={() => selectGoal(null)}>
                  Clear
                </button>
              </span>
            ) : null}
          </div>
          <div style={{ height: "calc(100vh - 220px)", minHeight: 420 }}>{layout}</div>
        </>
      )}
    </div>
  );
}
