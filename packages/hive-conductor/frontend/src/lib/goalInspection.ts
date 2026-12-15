// Goal inspection entities come from the backend's OpenAPI response schema.
import type { components } from "../api/types.gen";
import { apiGet } from "./api";

export type RunEvidence = components["schemas"]["GoalRunEvidence"];
export type GoalView = components["schemas"]["GoalInspectionView"];

/** The Goal view for one Workspace (#65) — the one read Goals and Do share. */
export function fetchWorkspaceGoals(workspaceId: string): Promise<GoalView[]> {
  return apiGet<GoalView[]>(`/v1/workspaces/${encodeURIComponent(workspaceId)}/goals?limit=100`);
}

const DISPOSITION_LABELS: Record<string, { label: string; color: string }> = {
  waiting_human: { label: "Waiting for you", color: "#e8a03a" },
  blocked: { label: "Blocked", color: "#c4452a" },
  active: { label: "In progress", color: "var(--accent)" },
  waiting: { label: "Waiting", color: "#e8a03a" },
  evidence_settled: { label: "Work settled", color: "#5b8fb3" },
  no_execution_evidence: { label: "No recorded runs", color: "var(--pencil)" },
};

/** Label for the server-computed execution disposition (never derived here). */
export function disposition(value: string): { label: string; color: string } {
  return DISPOSITION_LABELS[value] ?? { label: value, color: "var(--pencil)" };
}

/** Every run id the canonical Goal view itself names for this Goal. */
export function goalRunIds(view: GoalView): Set<string> {
  const ids = new Set(view.runs.map((r) => r.run_id));
  if (view.blocker?.run_id) ids.add(view.blocker.run_id);
  return ids;
}

// The older Run-detail endpoint still has an unstructured response contract.

export type AttemptEvidence = {
  attempt_id: string;
  ordinal: number;
  status: string;
  runtime_id: string;
  executor_id: string;
  error: string | null;
  cancellation_cause: string | null;
};

export type NodeRunEvidence = {
  node_run_id: string;
  node_id: string;
  ordinal: number;
  status: string;
  error: string | null;
  attempts: AttemptEvidence[];
};

export type ArtifactEvidence = {
  artifact_id: string;
  request_id: string;
  status: string;
  attempt_count: number;
  node_run_ids: string[];
};
