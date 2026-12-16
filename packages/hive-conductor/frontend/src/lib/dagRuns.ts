/** Canonical Run inspection/control client (#1036). Under `lib/` for typed-client. */

import type { components } from "../api/types.gen";
import { apiGet, apiPost } from "./api";
import type { ArtifactEvidence, NodeRunEvidence } from "./goalInspection";

export type EventType = "pm_node_started" | "pm_node_completed" | "pm_node_failed";

export type DagEvent = {
  event_type: EventType;
  role: string;
  capability: string;
  payload: Record<string, unknown>;
  timestamp: number;
  seq?: number;
};

export type StatusAuthority =
  | "canonical"
  | "projection_only"
  | "canonical_absent"
  | "cross_workspace_link"
  | "reader_unavailable";

export type StatusFilter =
  | "all"
  | "active"
  | "completed"
  | "failed"
  | "cancelled"
  | "noncanonical";

export type RunSummary = {
  id: string;
  user_id: string;
  dag_id?: string;
  status?: string | null;
  canonical_run_id?: string;
  workspace_id?: string | null;
  project_id?: string | null;
  started_at: number;
  finished_at: number | null;
  event_count: number;
  node_states: Record<string, string>;
  noncanonical?: boolean;
  status_authority?: StatusAuthority;
  read_only?: boolean;
};

export type RunDetail = RunSummary & {
  result?: unknown;
  error?: string | null;
  events: DagEvent[];
  node_runs?: NodeRunEvidence[];
  artifacts?: ArtifactEvidence[];
  goal_context?: { goal_id: string; goal_revision: string };
};

export type CancelAttemptReceipt = components["schemas"]["CancelAttemptReceipt"];
export type CancelRunReceipt = components["schemas"]["CancelRunResponse"];

export type ProvenancePresentation = {
  label: string;
  tone: "canonical" | "warning" | "muted";
  readOnly: boolean;
};

export type CancelReceiptPresentation = {
  message: string;
  isPending: boolean;
};

const NONTERMINAL = new Set(["created", "queued", "running", "waiting", "paused"]);

export function describeRunStatus(status: string | null | undefined): string {
  if (!status || !status.trim()) return "Status not recorded";
  return status.trim().toLowerCase();
}

export function runIsCancellable(
  status: string | null | undefined,
  options?: { noncanonical?: boolean; readOnly?: boolean },
): boolean {
  if (options?.noncanonical || options?.readOnly) return false;
  if (!status) return false;
  return NONTERMINAL.has(status.trim().toLowerCase());
}

export function describeStatusAuthority(
  authority: StatusAuthority | undefined,
  noncanonical?: boolean,
  hasCanonicalEvidence?: boolean,
): ProvenancePresentation {
  if (authority === undefined) {
    if (noncanonical) {
      return { label: "noncanonical (read-only)", tone: "muted", readOnly: true };
    }
    if (hasCanonicalEvidence) {
      return { label: "canonical", tone: "canonical", readOnly: false };
    }
    return { label: "unverified", tone: "muted", readOnly: false };
  }
  switch (authority) {
    case "canonical":
      return { label: "canonical", tone: "canonical", readOnly: false };
    case "projection_only":
      return { label: "projection-only (read-only)", tone: "muted", readOnly: true };
    case "canonical_absent":
      return { label: "canonical absent (read-only)", tone: "warning", readOnly: true };
    case "cross_workspace_link":
      return { label: "cross-workspace link (read-only)", tone: "warning", readOnly: true };
    case "reader_unavailable":
      return { label: "reader unavailable — stale", tone: "warning", readOnly: true };
    default: {
      const _exhaustive: never = authority;
      return _exhaustive;
    }
  }
}

export function describeCancelReceipt(receipt: CancelRunReceipt): CancelReceiptPresentation {
  switch (receipt.disposition) {
    case "stop_confirmed":
      return { message: "Cancellation confirmed.", isPending: false };
    case "stop_pending":
      return {
        message: `Cancellation fenced; physical stop pending. ${receipt.diagnosis}`,
        isPending: true,
      };
    case "completion_won":
      return {
        message: `Run already settled as ${receipt.status}. ${receipt.diagnosis}`,
        isPending: false,
      };
    case "uncertain":
      return {
        message: `Cancellation fenced; physical stop uncertain. ${receipt.diagnosis}`,
        isPending: true,
      };
    default:
      return {
        message: receipt.diagnosis || `Run status: ${receipt.status}`,
        isPending: !receipt.stop_confirmed,
      };
  }
}

export function formatDurationSeconds(
  startedAt: number | null | undefined,
  finishedAt: number | null | undefined,
): string {
  if (typeof startedAt !== "number" || !Number.isFinite(startedAt)) return "—";
  if (typeof finishedAt !== "number" || !Number.isFinite(finishedAt)) return "in progress";
  const elapsedMs = Math.max(0, Math.round((finishedAt - startedAt) * 1000));
  if (elapsedMs < 1000) return `${elapsedMs}ms`;
  if (elapsedMs < 60_000) return `${(elapsedMs / 1000).toFixed(1)}s`;
  const minutes = Math.floor(elapsedMs / 60_000);
  const seconds = Math.round((elapsedMs % 60_000) / 1000);
  return `${minutes}m ${seconds}s`;
}

export function matchesStatusFilter(run: RunSummary, filter: StatusFilter): boolean {
  const status = (run.status ?? "").trim().toLowerCase();
  switch (filter) {
    case "all":
      return true;
    case "active":
      return NONTERMINAL.has(status);
    case "completed":
      return status === "completed";
    case "failed":
      return status === "failed" || status === "timed_out";
    case "cancelled":
      return status === "cancelled";
    case "noncanonical":
      return Boolean(run.noncanonical || run.read_only);
    default: {
      const _exhaustive: never = filter;
      return _exhaustive;
    }
  }
}

/** List visible runs through `GET /v1/dag-runs`. */
export function listDagRuns(): Promise<RunSummary[]> {
  return apiGet<RunSummary[]>("/v1/dag-runs");
}

/** Fetch canonical detail through `GET /v1/dag-runs/{id}`. */
export function getDagRunDetail(runId: string): Promise<RunDetail> {
  return apiGet<RunDetail>(`/v1/dag-runs/${runId}`);
}

/** Cancel through `POST /v1/dag-runs/{id}/cancel` — delegates to canonical spine. */
export function cancelDagRun(runId: string): Promise<CancelRunReceipt> {
  return apiPost<CancelRunReceipt>(`/v1/dag-runs/${runId}/cancel`);
}
