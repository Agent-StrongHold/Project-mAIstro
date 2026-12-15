// Goals — the Workspace-centric inspection view (#65).
//
// One Goal is one history: every run executed toward it appears here, in
// order, exactly as the run seam reports it. This page reads two canonical
// doors and nothing else:
//   GET /v1/workspaces/{id}/goals — the Goal view for the caller's workspace
//                                 (evidence grouped per Goal)
//   /dag-runs?run=<id>          — the run detail/live surface (list, detail,
//                                 cancel control live there, not here)
// It decides nothing: a finished run below is evidence, and only the
// canonical Goal owner records the Goal's state. That separation is the
// product contract, so the banner states it in plain words rather than hiding
// it.
//
// The page is scoped to one Workspace — the active tab, or the ?ws= a run's
// Goal back-link names — because the inspection route lives under the
// declared /v1/workspaces prefix with Home and Attention (#1048/#1049).
//
// Read-only by design: nothing here transitions a run or a goal. The page
// polls with setInterval (never setTimeout — see the shipped-surface truth
// checker) and deep-links via ?goal= so a bookmark or reload restores the
// same view after a restart.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useWorkspaces } from "../context/WorkspaceContext";
import { disposition, fetchWorkspaceGoals } from "../lib/goalInspection";
import type { GoalView } from "../lib/goalInspection";
import { Card, EmptyState, LoadingSpinner, PageHeader } from "../components/shared";
import { GoalRunInspector } from "../components/goals/GoalInspector";
import { GoalLabel } from "../components/goals/GoalLabel";
import { goalHeading } from "../lib/goalTitle";
import { ProposalSubItem, UnparentedProposals } from "../components/goals/GoalProposals";
import { useGoalProposals } from "../components/goals/useGoalProposals";

function GoalDetail({
  view,
  desiredStateOf,
  onOpenGoal,
  onOpenRun,
  onOpenApprovals,
}: {
  view: GoalView;
  /** Desired state of another goal on this page (parent/subgoal links). */
  desiredStateOf: (id: string) => string | null;
  onOpenGoal: (id: string) => void;
  onOpenRun: (id: string) => void;
  onOpenApprovals: (runId: string | null) => void;
}) {
  const disp = disposition(view.execution_disposition);
  const heading = goalHeading(view.desired_state);
  return (
    <div style={{ display: "grid", gap: 12 }}>
      <Card>
        <div style={{ display: "flex", alignItems: "baseline", gap: 12, flexWrap: "wrap" }}>
          {/* Heading is the recorded desired state's first line; the full
              text is under "Wants" below. No desired state → the id is the
              heading, never a status standing in for a title. */}
          {heading ? (
            <h3 style={{ margin: 0, minWidth: 0 }} title={heading.full}>
              {heading.text}
            </h3>
          ) : (
            <h3 style={{ margin: 0, fontFamily: "var(--mono)" }}>{view.goal_id}</h3>
          )}
          {heading && (
            <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>
              {view.goal_id}
            </span>
          )}
          <span
            style={{
              padding: "2px 10px",
              borderRadius: 10,
              background: disp.color,
              color: "#fff",
              fontSize: 12,
            }}
          >
            {disp.label}
          </span>
          <span style={{ fontSize: 12, color: "var(--pencil)" }}>
            revision {view.goal_revision_seen ?? "—"}
            {view.goal_revisions.length > 1
              ? ` · evidence under revisions ${view.goal_revisions.join(", ")}`
              : ""}
          </span>
        </div>
        {/* The verdict banner: a finished run never promotes itself to a
            finished Goal. Goal state is shown only when its canonical owner
            recorded it. */}
        <p style={{ fontSize: 13, color: "var(--pencil)", marginBottom: 4 }}>
          Goal outcome: {view.goal_state ?? "not recorded"}. The runs below are
          execution evidence — they don't decide whether the goal itself is met.
        </p>
        <dl
          style={{
            display: "grid",
            gridTemplateColumns: "max-content 1fr",
            gap: "4px 16px",
            fontSize: 13,
            margin: 0,
          }}
        >
          <dt style={{ color: "var(--pencil)" }}>Wants</dt>
          <dd style={{ margin: 0, whiteSpace: "pre-wrap" }}>{view.desired_state ?? "not recorded"}</dd>
          <dt style={{ color: "var(--pencil)" }}>Done when</dt>
          <dd style={{ margin: 0 }}>
            {view.success_conditions.length > 0
              ? view.success_conditions.join("; ")
              : (view.success_condition ?? "not recorded")}
          </dd>
          <dt style={{ color: "var(--pencil)" }}>Stops when</dt>
          <dd style={{ margin: 0 }}>
            {view.stop_conditions.length > 0
              ? view.stop_conditions.join("; ")
              : (view.stop_condition ?? "not recorded")}
          </dd>
          <dt style={{ color: "var(--pencil)" }}>Accountable</dt>
          <dd style={{ margin: 0, fontFamily: "var(--mono)", fontSize: 12 }}>
            {view.accountable_agent_id ?? "unassigned"}
          </dd>
          <dt style={{ color: "var(--pencil)" }}>Scope</dt>
          <dd style={{ margin: 0, fontFamily: "var(--mono)", fontSize: 12 }}>
            {view.workspace_id ?? "—"} / {view.project_id ?? "—"}
          </dd>
        </dl>
        {view.blocker && (
          <p style={{ fontSize: 13, color: "#c4452a", marginTop: 8 }}>
            Blocker: run {view.blocker.run_id} finished as {view.blocker.status}
            {view.blocker.error ? ` — ${String(view.blocker.error)}` : ""}
          </p>
        )}
        {/* #65: waiting-human disposition joins Approvals (#2278) — same run
            id the Approvals page already deep-links back to /dag-runs. */}
        {view.execution_disposition === "waiting_human" && (
          <p style={{ fontSize: 13, marginTop: 8 }}>
            <button
              type="button"
              onClick={() =>
                onOpenApprovals(view.blocker?.run_id ?? view.runs[0]?.run_id ?? null)
              }
            >
              Open in Approvals
            </button>{" "}
            to answer the HITL pause for this Goal.
          </p>
        )}
        {(view.parent_goal_id || view.subgoals.length > 0) && (
          <p style={{ fontSize: 13, marginTop: 8 }}>
            {view.parent_goal_id && (
              <>
                Delegated from{" "}
                <a
                  href="#"
                  onClick={(e) => {
                    e.preventDefault();
                    onOpenGoal(view.parent_goal_id as string);
                  }}
                >
                  <GoalLabel
                    goalId={view.parent_goal_id}
                    desiredState={desiredStateOf(view.parent_goal_id)}
                  />
                </a>
                .{" "}
              </>
            )}
            {view.subgoals.length > 0 && (
              <>
                Subgoals:{" "}
                {view.subgoals.map((sub, i) => (
                  <span key={sub}>
                    {i > 0 && ", "}
                    <a
                      href="#"
                      onClick={(e) => {
                        e.preventDefault();
                        onOpenGoal(sub);
                      }}
                    >
                      <GoalLabel goalId={sub} desiredState={desiredStateOf(sub)} />
                    </a>
                  </span>
                ))}
                .
              </>
            )}
          </p>
        )}
      </Card>

      <Card>
        <h4 style={{ marginTop: 0 }}>Approach</h4>
        {view.selected_graphs.length > 0 ? (
          <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
            {view.selected_graphs.map((g) => {
              // A Graph snapshot may have several Runs. Open the newest
              // matching run so this is a real Graph -> Run inspection path,
              // never a link that pretends a snapshot id is a legacy DAG id.
              const run = view.runs.find((candidate) => candidate.graph_id === g.graph_id);
              return (
                <li key={g.graph_id}>
                  {run ? (
                    <button
                      type="button"
                      onClick={() => onOpenRun(run.run_id)}
                      title="Open this graph's canonical run evidence"
                      style={{
                        border: 0,
                        padding: 0,
                        background: "transparent",
                        color: "var(--accent)",
                        cursor: "pointer",
                        fontFamily: "var(--mono)",
                        fontSize: 12,
                      }}
                    >
                      {g.graph_id}
                    </button>
                  ) : (
                    <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>{g.graph_id}</span>
                  )}
                  {g.name ? ` — ${g.name}` : ""}
                </li>
              );
            })}
          </ul>
        ) : (
          <p style={{ fontSize: 13, color: "var(--pencil)", margin: 0 }}>
            No recorded approach for this goal yet.
          </p>
        )}
        {view.unmatched_pipelines.length > 0 && (
          <p style={{ fontSize: 12, color: "var(--pencil)" }}>
            Earlier work ran through pipelines whose records predate run
            identity: {view.unmatched_pipelines.join(", ")}
          </p>
        )}
      </Card>

      <GoalRunInspector view={view} onOpenRun={onOpenRun} />
    </div>
  );
}

export default function Goals() {
  const [goals, setGoals] = useState<GoalView[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const { activeWorkspaceId } = useWorkspaces();
  const selectedId = searchParams.get("goal");
  // A run's Goal back-link names the Workspace its goal lives in (?ws=);
  // plain navigation inspects the active Workspace tab.
  const wsId = searchParams.get("ws") ?? activeWorkspaceId;
  const proposals = useGoalProposals(wsId);

  const load = useCallback(async () => {
    if (!wsId) {
      // No Workspace to inspect yet (first run, or every tab archived):
      // an honest empty page, not a fetch that cannot name its scope.
      setGoals([]);
      setError(null);
      setLoading(false);
      return;
    }
    try {
      const data = await fetchWorkspaceGoals(wsId);
      setGoals(data);
      setError(null);
    } catch (e) {
      setError((e as Error).message ?? "Couldn't load goals.");
    } finally {
      setLoading(false);
    }
  }, [wsId]);

  useEffect(() => {
    // The first fetch is deferred to a timer tick rather than called in the
    // effect body: a synchronous load here cascades a render on mount, and
    // the repo's lint budget counts exactly that.
    const first = setTimeout(() => void load(), 0);
    const i = setInterval(() => void load(), 10_000);
    return () => {
      clearTimeout(first);
      clearInterval(i);
    };
  }, [load]);

  const selected = useMemo(
    () => goals.find((g) => g.goal_id === selectedId) ?? null,
    [goals, selectedId],
  );

  const grouped = useMemo(() => {
    const byScope = new Map<string, GoalView[]>();
    for (const g of goals) {
      const key = `${g.workspace_id ?? "—"} / ${g.project_id ?? "—"}`;
      const list = byScope.get(key) ?? [];
      list.push(g);
      byScope.set(key, list);
    }
    return [...byScope.entries()];
  }, [goals]);

  const openGoal = (id: string | null) => {
    const next = new URLSearchParams(searchParams);
    if (id) next.set("goal", id);
    else next.delete("goal");
    setSearchParams(next, { replace: true });
  };

  return (
    <div style={{ padding: 16 }}>
      <PageHeader
        title="Goals"
        subtitle="What this workspace is trying to achieve, the agent accountable for each, and the runs done toward them."
      />
      {error && (
        <div
          style={{
            background: "#fee2e2",
            border: "1px solid #fca5a5",
            padding: 10,
            borderRadius: 6,
            marginBottom: 8,
          }}
        >
          {error}
        </div>
      )}
      <UnparentedProposals
        proposals={proposals.proposals}
        shownParents={new Set(goals.map((g) => g.goal_id))}
        now={proposals.now}
        error={proposals.error}
        notice={proposals.notice}
        onDecide={(p, d) => void proposals.decide(p, d)}
      />
      {loading ? (
        <LoadingSpinner />
      ) : goals.length === 0 ? (
        <EmptyState
          title="No goals yet"
          action="Goals appear here when recorded, even before work starts."
        />
      ) : (
        <div style={{ display: "flex", gap: 16, alignItems: "flex-start" }}>
          <aside style={{ width: 340, flexShrink: 0, display: "grid", gap: 12 }}>
            {grouped.map(([scope, list]) => (
              <Card key={scope}>
                <div
                  style={{
                    fontSize: 11,
                    color: "var(--pencil)",
                    fontFamily: "var(--mono)",
                    marginBottom: 6,
                  }}
                >
                  {scope}
                </div>
                <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 4 }}>
                  {list.map((g) => {
                    const disp = disposition(g.execution_disposition);
                    const active = g.goal_id === selectedId;
                    return (
                      <li key={g.goal_id}>
                        <button
                          onClick={() => openGoal(g.goal_id)}
                          style={{
                            width: "100%",
                            textAlign: "left",
                            padding: "6px 8px",
                            borderRadius: 6,
                            border: `1px solid ${active ? "var(--accent)" : "var(--line)"}`,
                            background: active ? "color-mix(in srgb, var(--accent) 12%, transparent)" : "transparent",
                            cursor: "pointer",
                            display: "flex",
                            justifyContent: "space-between",
                            gap: 8,
                            alignItems: "center",
                            color: "inherit",
                          }}
                        >
                          <GoalLabel
                            goalId={g.goal_id}
                            desiredState={g.desired_state}
                            stacked
                          />
                          <span style={{ fontSize: 11, color: disp.color, whiteSpace: "nowrap" }}>
                            {disp.label} · {g.run_count}
                          </span>
                        </button>
                        {(proposals.byParent.get(g.goal_id) ?? []).map((p) => (
                          <ProposalSubItem
                            key={p.id}
                            proposal={p}
                            now={proposals.now}
                            onDecide={(prop, d) => void proposals.decide(prop, d)}
                          />
                        ))}
                      </li>
                    );
                  })}
                </ul>
              </Card>
            ))}
          </aside>
          <div style={{ flex: 1, minWidth: 0 }}>
            {selected ? (
              <GoalDetail
                view={selected}
                desiredStateOf={(id) => goals.find((g) => g.goal_id === id)?.desired_state ?? null}
                onOpenGoal={(id) => openGoal(id)}
                onOpenRun={(runId) => navigate(`/dag-runs?run=${encodeURIComponent(runId)}`)}
                onOpenApprovals={(runId) =>
                  navigate(runId ? `/approvals?run=${encodeURIComponent(runId)}` : "/approvals")
                }
              />
            ) : (
              <EmptyState
                title="Select a goal"
                action="Pick one on the left to see its history."
              />
            )}
          </div>
        </div>
      )}
    </div>
  );
}
