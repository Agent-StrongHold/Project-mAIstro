// Agent goal proposals on the Goals page (D3).
//
// The Workspace Agent proposes; a person decides. This module reads one door
//   GET  /v1/workspaces/{id}/goal-proposals            — pending proposals
// and decides through two
//   POST /v1/workspaces/{id}/goal-proposals/{pid}/accept
//   POST /v1/workspaces/{id}/goal-proposals/{pid}/reject
// both carrying the workspaces.write elevation the permission policy names.
//
// Presentation law: it shows the canonical record and nothing inferred.
// A proposal is drawn as a dashed sub-item in the agent's actor colour, so it
// never reads as a Goal; its wait age is shown and keeps ticking. Accepting
// does not create a Goal here: it opens the brief interview in chat, and the
// Goal appears only once the person confirms it there.
import type { GoalProposal } from "./useGoalProposals";

function age(createdAt: string, now: number): string {
  const ms = now - new Date(createdAt).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "just now";
  const minutes = Math.floor(ms / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

export function ProposalSubItem({
  proposal,
  now,
  onDecide,
}: {
  proposal: GoalProposal;
  now: number;
  onDecide: (proposal: GoalProposal, decision: "accept" | "reject") => void;
}) {
  return (
    <div
      data-testid="goal-proposal"
      style={{
        marginTop: 4,
        marginLeft: 12,
        padding: "6px 8px",
        borderRadius: 6,
        border: "1px dashed var(--actor-agent)",
        background: "var(--actor-agent-soft)",
        fontSize: 12,
        display: "grid",
        gap: 4,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
        <strong style={{ color: "var(--actor-agent)" }}>{proposal.title}</strong>
        <span style={{ color: "var(--pencil)", whiteSpace: "nowrap" }}>
          agent proposal · waiting {age(proposal.created_at, now)}
        </span>
      </div>
      <div>Wants: {proposal.desired_state}</div>
      <div style={{ color: "var(--pencil)" }}>Why: {proposal.rationale}</div>
      <div style={{ display: "flex", gap: 6 }}>
        <button type="button" onClick={() => onDecide(proposal, "accept")}>
          Accept
        </button>
        <button type="button" onClick={() => onDecide(proposal, "reject")}>
          Reject
        </button>
      </div>
    </div>
  );
}

/** Proposals with no parent goal (or whose parent is not in view), plus the
 * decision notice and any load error. */
export function UnparentedProposals({
  proposals,
  shownParents,
  now,
  error,
  notice,
  onDecide,
}: {
  proposals: GoalProposal[];
  shownParents: Set<string>;
  now: number;
  error: string | null;
  notice: string | null;
  onDecide: (proposal: GoalProposal, decision: "accept" | "reject") => void;
}) {
  const loose = proposals.filter(
    (p) => !p.parent_goal_id || !shownParents.has(p.parent_goal_id),
  );
  if (loose.length === 0 && !error && !notice) return null;
  return (
    <div style={{ marginBottom: 12, display: "grid", gap: 4 }}>
      {notice && <div style={{ fontSize: 13 }}>{notice}</div>}
      {error && <div style={{ fontSize: 13, color: "#c4452a" }}>{error}</div>}
      {loose.length > 0 && (
        <div style={{ fontSize: 12, color: "var(--pencil)" }}>Proposed by the agent</div>
      )}
      {loose.map((p) => (
        <ProposalSubItem key={p.id} proposal={p} now={now} onDecide={onDecide} />
      ))}
    </div>
  );
}
