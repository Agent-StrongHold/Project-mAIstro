// Readable Goal headings (NEXT-STEPS step 4).
//
// A Goal has no title field — the core model forbids extras, and this UI
// does not mint one. What it does have is the desired state its owner
// recorded on the latest revision, which the Goal inspection projection
// already serves. The heading is that text's first non-empty line, cut at a
// fixed length with an ellipsis; the full text stays available on hover and
// in the detail view, and the hex id is always shown beside it as secondary
// text. When no desired state is recorded there is no heading: the id is
// shown alone rather than a status or a guess standing in for a title.
//
// Home's Goals section (backend/services/home_projections.py `_goal_items`)
// sends the full desired state as the item title, or the id when none is
// recorded; the renderer passes it through this same helper.

import { useEffect, useState } from "react";
import { apiGet } from "./api";
import type { GoalView } from "./goalInspection";

export const GOAL_HEADING_MAX = 80;

export type GoalHeading = {
  /** First line of the desired state, truncated with an ellipsis. */
  text: string;
  /** The full recorded desired state, for hover and detail. */
  full: string;
  truncated: boolean;
};

export function goalHeading(
  desiredState: string | null | undefined,
  max: number = GOAL_HEADING_MAX,
): GoalHeading | null {
  if (typeof desiredState !== "string") return null;
  const full = desiredState.trim();
  if (!full) return null;
  const lines = full.split(/\r?\n/).map((line) => line.trim());
  const first = lines.find((line) => line.length > 0) ?? "";
  const multiLine = lines.filter((line) => line.length > 0).length > 1;
  if (first.length > max) {
    return { text: `${first.slice(0, max - 1).trimEnd()}…`, full, truncated: true };
  }
  return { text: multiLine ? `${first}…` : first, full, truncated: multiLine };
}

/** The recorded desired state for one Goal in one Workspace, read from the
 * same Goal inspection door the Goals page uses. Answers `null` while
 * loading, when the goal is not visible, or when nothing is recorded — the
 * caller then shows the id alone. Keyed to (workspace, goal) so a stale
 * answer for a previous goal is never shown. */
export function useGoalDesiredState(
  workspaceId: string | null | undefined,
  goalId: string | null | undefined,
): string | null {
  const key = workspaceId && goalId ? `${workspaceId}:${goalId}` : null;
  const [snapshot, setSnapshot] = useState<{ key: string; desired: string | null } | null>(null);
  useEffect(() => {
    if (!workspaceId || !goalId) return;
    let alive = true;
    const k = `${workspaceId}:${goalId}`;
    apiGet<GoalView>(
      `/v1/workspaces/${encodeURIComponent(workspaceId)}/goals/${encodeURIComponent(goalId)}`,
    )
      .then((view) => {
        if (alive) setSnapshot({ key: k, desired: view.desired_state ?? null });
      })
      .catch(() => {
        if (alive) setSnapshot({ key: k, desired: null });
      });
    return () => {
      alive = false;
    };
  }, [workspaceId, goalId]);
  return snapshot && snapshot.key === key ? snapshot.desired : null;
}
