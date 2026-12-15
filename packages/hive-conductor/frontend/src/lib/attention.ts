/** Workspace Attention wire shapes (#1049). Under `lib/` for typed-client ratchet. */

import { ApiError, apiGet } from "./api";
import type { DisplayTier, TierSummary } from "./actionTier";

export type AttentionItem = {
  source_kind: string;
  source_id: string;
  workspace_id: string;
  attention_class: string;
  /** Issue interruption vocabulary: blocking | popup | queued | waiting. */
  interruption?: string;
  rank: number;
  reason: string;
  evidence: Record<string, unknown>;
  answer_href: string | null;
  /** Canonical start of the wait, verbatim from the source; null when it has none. */
  waiting_since?: string | null;
  /** Source field `waiting_since` came from (paused_at, finished_at, created_at, …). */
  waiting_since_field?: string | null;
  /** Canonical due time (HITL deadline or source expiry); null when none persisted. */
  deadline?: string | null;
  /** Source field `deadline` came from: `hitl_deadline` or `expires_at`. */
  deadline_field?: string | null;
  /** Server-computed display tier (D4); null when the item is not an action. */
  display_tier?: DisplayTier | null;
};

/** An expiry reads "expires in"/"expired"; an answer deadline "due in"/"missed". */
export function deadlineKindOf(item: AttentionItem): "due" | "expires" {
  return item.deadline_field === "expires_at" ? "expires" : "due";
}

export type AttentionWaitingQuality = {
  count: number;
  valuable_source_ids: string[];
};

export type AttentionSummary = {
  counts_by_class: Record<string, number>;
  counts_by_interruption?: Record<string, number>;
  highest_class: string | null;
  rising: string[];
  waiting_quality?: AttentionWaitingQuality;
  truncated: boolean;
  /** True when the canonical graph spine cannot supply HITL pauses. */
  hitl_unavailable?: boolean;
  /** How many scanned items were hidden by defer/dismiss preferences. */
  dismissed_count?: number;
};

export type StackedRunDecisionAction =
  | "approve_all"
  | "approve_prefix"
  | "approve_node"
  | "deny";

export type StackedRunNode = {
  run_id: string;
  parent_run_id: string | null;
  workspace_id: string;
  project_id: string;
  depth: number;
  order: number;
  run_status: string;
  revision: string;
  decision_status: "pending" | "approved" | "denied";
  decision_id: string | null;
  decided_at: string | null;
  decided_by: string | null;
  reason: string | null;
  cascade_from_run_id: string | null;
  corrective_result: string | null;
  can_approve: boolean;
  can_deny: boolean;
  blocked_by_run_id: string | null;
};

export type StackedRunHistoryEntry = {
  event_id: string;
  event_type: string;
  run_id: string;
  revision: string;
  decision_id: string;
  detail: string;
  at: string;
};

export type StackedRunCorrection = {
  run_id: string;
  revision: string;
  corrective_result: string;
};

export type StackedRunEvidence = {
  stack_id: string;
  root_run_id: string;
  overall_status: "pending" | "partially_approved" | "approved" | "denied";
  pending_count: number;
  approved_count: number;
  denied_count: number;
  can_approve_all: boolean;
  decide_href: string;
  nodes: StackedRunNode[];
  decision_history: StackedRunHistoryEntry[];
  corrections: StackedRunCorrection[];
};

export type StackedRunDecisionResponse = {
  ok: boolean;
  action: StackedRunDecisionAction;
  stack_id: string;
  root_run_id: string;
  overall_status: string;
  already_decided: boolean;
  affected_run_ids: string[];
  cascade_denied_run_ids: string[];
  events: Array<{
    event_id: string;
    sequence: number | null;
    type: string;
    run_id: string;
    causation_id: string;
    correlation_id: string;
  }>;
  corrections: StackedRunCorrection[];
  stack: StackedRunEvidence;
};

export type AttentionPayload = {
  workspace_id: string;
  items: AttentionItem[];
  summary: AttentionSummary;
  tier_summary?: TierSummary;
};

export function attentionPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/attention`;
}

/** The Workspace Attention read (#1049) — the one Attention and Do share. */
export function fetchAttention(workspaceId: string): Promise<AttentionPayload> {
  return apiGet<AttentionPayload>(attentionPath(workspaceId));
}

/** The run an Attention item is about, when its source kind names one.
 * Messages and optimizer proposals carry no run, so they return null. */
export function attentionRunId(item: AttentionItem): string | null {
  if (item.source_kind === "failed_run" || item.source_kind === "stacked_run_decision") {
    return item.source_id || null;
  }
  if (item.source_kind === "hitl_node_run") {
    return item.source_id.split("/")[0] || item.source_id || null;
  }
  return null;
}

/** When the wait began, read only from the timestamp the projection itself
 * reports for this source kind (HITL pause, run finish, message creation).
 * Null when the source reports none: an age is never guessed. */
export function attentionWaitingSince(item: AttentionItem): string | null {
  const key =
    item.source_kind === "hitl_node_run"
      ? "paused_at"
      : item.source_kind === "failed_run"
        ? "finished_at"
        : item.source_kind === "agent_message"
          ? "created_at"
          : null;
  if (!key) return null;
  const value = item.evidence?.[key];
  return typeof value === "string" && value ? value : null;
}

/** Open the owning full surface for an Attention item (not the HITL API URL). */
export function inspectionHref(item: AttentionItem): string {
  const runId = attentionRunId(item);
  if (runId) {
    return `/dag-runs?run=${encodeURIComponent(runId)}`;
  }
  // MessageBoard / OptimizationInbox MERGEd into Attention — stay here.
  if (item.source_kind === "agent_message" || item.source_kind === "optimizer_proposal") {
    return "/attention";
  }
  return "/dag-runs";
}

/** Decide a pending optimizer proposal through its canonical owner (#1049). */
export async function decideOptimizerProposal(
  proposalId: string,
  decision: "accept" | "reject",
): Promise<unknown> {
  const path = `/v1/optimizer/proposals/${encodeURIComponent(proposalId)}/${decision}`;
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: "{}",
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(detail || `Couldn't ${decision} proposal`, response.status, path);
  }
  if (response.status === 204) return undefined;
  return response.json();
}

/** Parse a canonical HITL answer door (`/v1/hitl/{run}/{node}/answer`). */
export function parseHitlAnswerHref(
  href: string | null,
): { runId: string; nodeId: string; path: string } | null {
  if (!href || typeof href !== "string") return null;
  const bare = href.trim().split(/[?#]/, 1)[0] ?? "";
  const m = /^\/v1\/hitl\/([^/]+)\/([^/]+)\/answer$/.exec(bare);
  if (!m) return null;
  const runId = decodeURIComponent(m[1] ?? "");
  const nodeId = decodeURIComponent(m[2] ?? "");
  if (!runId || !nodeId) return null;
  return { runId, nodeId, path: bare };
}

/** Defer or dismiss one Attention source for this Workspace (#1049). */
export async function dismissAttentionItem(
  workspaceId: string,
  sourceKind: string,
  sourceId: string,
  action: "dismiss" | "defer" = "dismiss",
): Promise<unknown> {
  const response = await fetch(
    `/v1/workspaces/${workspaceId}/attention/dismiss`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ sourceKind, sourceId, action }),
    },
  );
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(
      detail || "Couldn't dismiss Attention item",
      response.status,
      `/v1/workspaces/${workspaceId}/attention/dismiss`,
    );
  }
  return response.json();
}

/** Pause reasons whose durable store requires a nonempty ``verdict`` field. */
const VERDICT_PAUSE_REASONS = new Set([
  "awaiting_human_approval",
  "awaiting_human_review",
  "awaiting_role_delegate",
]);

function approvalRequestIdOf(evidence: Record<string, unknown> | undefined): string {
  const payload = evidence?.payload;
  if (payload && typeof payload === "object" && payload !== null) {
    const id = (payload as Record<string, unknown>).approval_request_id;
    if (typeof id === "string") return id.trim();
  }
  return "";
}

function approvedVerdictOf(text: string): boolean | null {
  const lower = text.trim().toLowerCase();
  if (lower === "approve" || lower === "approved" || lower === "yes") return true;
  if (lower === "reject" || lower === "rejected" || lower === "no" || lower === "deny") {
    return false;
  }
  return null;
}

/**
 * Build the HITL answer body from Attention evidence (#1049).
 * Question pauses take `{ answer }`; ordinary approve/review/delegate take
 * `{ verdict }`. Capability-approval pauses (paused_reason +
 * ``approval_request_id``) take `{ approved, expected_approval_request_id }`
 * so Attention can settle DurableApproval (#2423 / #55).
 */
export function hitlAnswerBody(
  pausedReason: unknown,
  text: string,
  evidence?: Record<string, unknown>,
): Record<string, unknown> {
  const trimmed = text.trim();
  const reason = typeof pausedReason === "string" ? pausedReason : "";
  const approvalRequestId = approvalRequestIdOf(evidence);
  if (reason === "awaiting_human_approval" && approvalRequestId) {
    const approved = approvedVerdictOf(trimmed);
    // Unmapped free text refuses to invent APPROVED — Attention's Approve /
    // Reject buttons always send the mapped words.
    return {
      approved: approved === true,
      expected_approval_request_id: approvalRequestId,
    };
  }
  if (VERDICT_PAUSE_REASONS.has(reason)) {
    const lower = trimmed.toLowerCase();
    const verdict =
      lower === "approve" || lower === "approved" || lower === "yes"
        ? "approved"
        : lower === "reject" || lower === "rejected" || lower === "no" || lower === "deny"
          ? "rejected"
          : trimmed;
    return { verdict };
  }
  return { answer: trimmed };
}

/** Parse stacked dependent-Run evidence from an Attention item (#2885). */
export function stackedRunEvidenceOf(item: AttentionItem): StackedRunEvidence | null {
  if (item.source_kind !== "stacked_run_decision") return null;
  const ev = item.evidence;
  if (!ev || typeof ev !== "object" || !Array.isArray(ev.nodes)) return null;
  return ev as unknown as StackedRunEvidence;
}

/** Whether every ancestor of ``targetRunId`` has no denial (eligible for prefix approval). */
export function canApprovePrefixTo(stack: StackedRunEvidence, targetRunId: string): boolean {
  const byId = new Map(stack.nodes.map((n) => [n.run_id, n]));
  const target = byId.get(targetRunId);
  if (!target || target.decision_status !== "pending") return false;
  let cursor: StackedRunNode | undefined = target;
  const seen = new Set<string>();
  while (cursor) {
    if (seen.has(cursor.run_id)) break;
    seen.add(cursor.run_id);
    if (cursor.decision_status === "denied") return false;
    cursor = cursor.parent_run_id ? byId.get(cursor.parent_run_id) : undefined;
  }
  return true;
}

/** Decide approve_all / approve_prefix / approve_node / deny on a stacked Run chain (#2885). */
export async function decideStackedRuns(
  workspaceId: string,
  rootRunId: string,
  payload: {
    action: StackedRunDecisionAction;
    targetRunId?: string;
    runIds?: string[];
    reason?: string;
  },
): Promise<StackedRunDecisionResponse> {
  const response = await fetch(
    `/v1/workspaces/${workspaceId}/attention/stacks/${rootRunId}/decide`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(payload),
    }
  );
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(
      detail || "Couldn't record stacked Run decision",
      response.status,
      `/v1/workspaces/${workspaceId}/attention/stacks/${rootRunId}/decide`,
    );
  }
  return (await response.json()) as StackedRunDecisionResponse;
}

/** Post an answer through the canonical HITL door (#1049 Attention CTA). */
export async function submitHitlAnswer(
  runId: string,
  nodeId: string,
  body: Record<string, unknown>,
): Promise<unknown> {
  // Bare `fetch` + literal path: shipped-surface-truth discovers mutating
  // browser calls by scanning fetch sites, not apiPost helpers.
  const response = await fetch(`/v1/hitl/${runId}/${nodeId}/answer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(detail || "HITL answer failed", response.status, "/v1/hitl/.../answer");
  }
  if (response.status === 204) return undefined;
  return response.json();
}

const CLASS_LABELS: Record<string, string> = {
  severity: "Severity",
  time_sensitive: "Time-sensitive",
  blocking: "Blocking",
  queued: "Queued",
  follow_up: "Follow-up",
  proactive: "Proactive",
};

const INTERRUPTION_LABELS: Record<string, string> = {
  blocking: "Blocking",
  popup: "Popup",
  queued: "Queued",
  waiting: "Waiting",
};

export function attentionClassLabel(name: string): string {
  return CLASS_LABELS[name] ?? name;
}

export function interruptionLabel(name: string): string {
  return INTERRUPTION_LABELS[name] ?? name;
}
