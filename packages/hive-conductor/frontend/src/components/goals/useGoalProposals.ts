// Data + decisions for agent goal proposals (D3); rendered by GoalProposals.tsx.
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiGet, apiPost } from "../../lib/api";
import { useAuthorizedAction } from "../Elevation";

export type GoalProposal = {
  id: string;
  workspace_id: string;
  title: string;
  desired_state: string;
  rationale: string;
  parent_goal_id: string | null;
  status: "pending" | "accepted" | "rejected";
  origin: { kind: string; principal_id: string | null; on_behalf_of: string | null };
  created_at: string;
};

export function useGoalProposals(workspaceId: string | null) {
  const [proposals, setProposals] = useState<GoalProposal[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const authorizedAction = useAuthorizedAction();

  const load = useCallback(async () => {
    if (!workspaceId) {
      setProposals([]);
      return;
    }
    try {
      const body = await apiGet<{ proposals: GoalProposal[] }>(
        `/v1/workspaces/${encodeURIComponent(workspaceId)}/goal-proposals`,
      );
      setProposals(body.proposals);
      setError(null);
    } catch (e) {
      setError((e as Error).message ?? "Couldn't load goal proposals.");
    }
  }, [workspaceId]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    const poll = setInterval(() => void load(), 10_000);
    // Wait ages tick even when nothing new arrives.
    const tick = setInterval(() => setNow(Date.now()), 30_000);
    return () => {
      clearTimeout(first);
      clearInterval(poll);
      clearInterval(tick);
    };
  }, [load]);

  const decide = useCallback(
    async (proposal: GoalProposal, decision: "accept" | "reject") => {
      if (!workspaceId) return;
      const path = `/v1/workspaces/${encodeURIComponent(workspaceId)}/goal-proposals/${encodeURIComponent(proposal.id)}/${decision}`;
      try {
        await authorizedAction("workspaces.write", () =>
          apiPost(path, decision === "reject" ? {} : undefined),
        );
        setNotice(
          decision === "accept"
            ? `Accepted "${proposal.title}". Finish the brief in chat to commit it as a Goal.`
            : `Rejected "${proposal.title}". The agent won't propose it again.`,
        );
        setError(null);
      } catch (e) {
        setError((e as Error).message ?? "Couldn't record the decision.");
      }
      await load();
    },
    [authorizedAction, load, workspaceId],
  );

  const byParent = useMemo(() => {
    const map = new Map<string, GoalProposal[]>();
    for (const p of proposals) {
      if (!p.parent_goal_id) continue;
      const list = map.get(p.parent_goal_id) ?? [];
      list.push(p);
      map.set(p.parent_goal_id, list);
    }
    return map;
  }, [proposals]);

  return { proposals, byParent, error, notice, now, decide };
}
