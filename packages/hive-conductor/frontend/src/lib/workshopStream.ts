/** Shared CodeSaber-class Workshop Run Stream Client & Canonical Helpers
 * (Slice 1D, ADR-121626-c306 / SPEC-121626-52fd).
 *
 * Binds cleanly to Slice 1C backend routes:
 *   - `GET /v1/workspaces/{workspace_id}/stream` (SSE `subscribe_runs`)
 *   - `GET /v1/dag-runs/{run_id}/evidence` (lock-free `RunEvidenceBundle`)
 *   - `POST /v1/hitl/{run_id}/{node_id}/answer` (canonical HITL settlement)
 *   - `POST /v1/dag-runs/{run_id}/cancel` (canonical Run cancellation)
 *
 * Invariants:
 *   - Exhaustive TypeScript `switch` with `never` guard over all 9 allowlisted
 *     SSE `event_type`s.
 *   - Missing cost telemetry is ALWAYS preserved as `"UNKNOWN"` — never coerced
 *     to `0` or `$0.00`.
 *   - `WorkshopStreamRegistry` guarantees at most ONE `EventSource` per
 *     Workspace regardless of how many Workshop modules subscribe simultaneously.
 */

import { apiGet, apiPost, apiPut } from "./api.ts";
import { parseHitlAnswerHref, submitHitlAnswer } from "./attention.ts";
import type { ApprovalTier, CanonicalActor } from "./viewTemplates.ts";

export const UNKNOWN_COST = "UNKNOWN" as const;

export const ALLOWED_WORKSHOP_STREAM_EVENT_TYPES = [
  "snapshot",
  "attempt.started",
  "attempt.heartbeat",
  "attempt.op",
  "attempt.retro",
  "verification.verdict",
  "gate.queued",
  "gate.resolved",
  "run.stale",
  "ci.trunk_incident",
  "quota.pace",
  "worktree.salvaged",
] as const;

export type WorkshopStreamEventType = (typeof ALLOWED_WORKSHOP_STREAM_EVENT_TYPES)[number];

const ALLOWED_EVENT_TYPE_SET: ReadonlySet<string> = new Set(ALLOWED_WORKSHOP_STREAM_EVENT_TYPES);

/* ── Canonical Wire Shapes (Slice 1C) ────────────────────────────────────── */

export type RunSnapshotSummary = {
  run_id: string;
  canonical_run_id?: string;
  dag_id: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  node_states: Record<string, string>;
  cost_usd: number | typeof UNKNOWN_COST;
  phase?: string | null;
  repair_cycles_used?: number | null;
  repair_cycles_max?: number | null;
  model_pack?: string | null;
  model_pack_trust?: string | null;
};

export type SnapshotEventPayload = {
  runs: RunSnapshotSummary[];
  attention_summary: Record<string, unknown>;
  pending_gates_count: number;
  stale_runs_count: number;
};

export type AttemptStartedPayload = {
  node_id: string;
  node_name: string;
  ordinal: number | null;
  status: string;
  runtime_id: string | null;
  started_at: string | null;
  finished_at: string | null;
  fence?: number | string | null;
};

export type AttemptHeartbeatPayload = {
  issued_at: string | null;
  expires_at: string | null;
  age_s: number;
  healthy: boolean;
};

export type AttemptOpPayload = {
  event_type?: string;
  op?: string;
  step?: number;
  attempt_id?: string | null;
  tool?: string;
  ok?: boolean;
  error_code?: string | null;
  args_digest?: string;
  pack_id?: string;
  trust?: string;
  role?: string;
  capability?: string;
  node_id?: string;
  status?: string;
  seq?: number;
  timestamp?: string;
};

export type AttemptRetroPayload = {
  source: "agent" | "mined" | string;
  outcome: string;
  what_tried: string[];
  what_worked: string[];
  what_didnt: string[];
  what_next: string[];
  files_changed: string[];
  created_at: string;
  consensus?: string[];
};

export type VerificationVerdictValue =
  | "MERGE-READY"
  | "NEEDS-REPAIR"
  | "NEEDS-DEEP-REVIEW"
  | "BLOCKED";

export type VerificationFinding = {
  severity?: string;
  code?: string;
  message?: string;
  path?: string | null;
  ac_id?: string | null;
};

export type VerificationAcceptanceItem = {
  ac_id?: string;
  status?: string;
  evidence?: string;
  source_ref?: string;
};

export type SecondaryVerifyLane = {
  lane: string;
  verdict?: string;
  model?: string | null;
  summary?: string;
  findings_count?: number;
};

export type HunkDecisionValue = "accept" | "reject" | "edit";

export type HunkDecisionInput =
  | HunkDecisionValue
  | "accepted"
  | "rejected"
  | "edited";

function assertNeverHunkDecision(value: never): never {
  throw new Error(`Unhandled hunk decision: ${String(value)}`);
}

/** Normalize UI or canonical hunk decisions into `maistro.builders.hunk_apply.HunkDecision`. */
export function normalizeHunkDecision(decision: HunkDecisionInput): HunkDecisionValue {
  switch (decision) {
    case "accept":
    case "accepted":
      return "accept";
    case "reject":
    case "rejected":
      return "reject";
    case "edit":
    case "edited":
      return "edit";
    default:
      return assertNeverHunkDecision(decision);
  }
}

export type DiffReviewHunk = {
  id: string;
  path: string;
  header: string;
  diff: string;
  file_header?: string;
  index?: number;
  decision?: "pending" | HunkDecisionInput;
};

export type ApplyRunHunkSpec = {
  index: number;
  text: string;
};

export type ApplyRunHunksRequest = {
  file_header: string;
  hunks: ApplyRunHunkSpec[];
  decisions: Record<number, HunkDecisionInput>;
  confirmed: boolean;
  worktree_root?: string | null;
};

export type ApplyRunHunksResponse = {
  run_id: string;
  applied: boolean;
  applied_indices: number[];
  rejected_indices: number[];
  edited_indices: number[];
  decisions: Record<string, HunkDecisionValue>;
};

export type LocalCiCheckStatus = "pass" | "fail" | "blocked" | "timeout" | "skip";

export type LocalCiCheckRow = {
  name: string;
  status: LocalCiCheckStatus | string;
  duration_s?: number;
  returncode?: number | null;
  message?: string;
  reason?: string;
};

export type VerificationVerdictPayload = {
  verdict: VerificationVerdictValue | string;
  tampered: boolean;
  findings: Array<VerificationFinding | string>;
  acceptance: Array<VerificationAcceptanceItem | string>;
  derived_acs: string[];
  ac_issues: string[];
  tree_digest_before: string;
  tree_digest_after: string;
  secondary_lanes: Array<SecondaryVerifyLane | Record<string, unknown>>;
  summary: string;
  hunks?: DiffReviewHunk[];
  local_ci_checks?: LocalCiCheckRow[];
};

export type GateQueuedPayload = {
  source_kind: string;
  source_id: string;
  attention_class: string;
  reason: string;
  answer_href: string | null;
  cancel_href?: string | null;
  actions: string[];
  evidence?: Record<string, unknown>;
  effect_class?: string | null;
  mandatory_approval?: boolean;
  autonomy_mode?: string | null;
};

export type GateResolvedPayload = {
  source_id: string;
  resolution: string;
  resolved_at: string;
};

export type StaleTelemetryState =
  | "stale"
  | "missing"
  | "lease_expired"
  | "exited_unreconciled";

export type RunStalePayload = {
  run_id: string;
  telemetry_state: StaleTelemetryState | string;
  heartbeat_age_s: number | null;
  threshold_s: number | null;
  attention_class: string;
  reason: string;
};

export type CiTrunkIncidentPayload = {
  signature: string;
  affected_run_ids: string[];
  affected_lanes?: string[];
  lane_count?: number;
  classification: string;
  is_dependency_advisory?: boolean;
  why: string;
  actions: string[];
};

export type QuotaPaceStatus =
  | "ok"
  | "hot"
  | "exhausted"
  | "expired"
  | "not_started"
  | "unlimited"
  | "zero_elapsed"
  | "unknown";

export type QuotaPacePayload = {
  provider: string;
  window: string;
  unit?: string;
  source?: string;
  status: QuotaPaceStatus | string;
  remaining: number | null;
  cap: number | null;
  used: number | null;
  hours_left: number | null;
  per_hour_budget: number | null;
  burn_ratio: number | null;
  variance_pct: number | null;
  pressure_multiplier: number | null;
  advisory_only?: boolean;
  eligible_for_dispatch?: boolean;
  shadow_price?: number | null;
  paygo_anchor?: number | null;
};

export type WorktreeSalvagedPayload = {
  branch: string;
  source: string;
  tree_digest: string;
  patch_applied?: boolean;
  conflicts?: string[];
  files_salvaged?: string[];
  warning?: string;
};

export type WorkshopStreamEnvelope<
  TType extends WorkshopStreamEventType,
  TPayload,
> = {
  event_type: TType;
  seq: number;
  workspace_id: string;
  timestamp: string;
  run_id: string | null;
  node_run_id: string | null;
  attempt_id: string | null;
  actor: string;
  tier: string;
  wait_age: number;
  origin: string;
  payload: TPayload;
};

export type WorkshopStreamEvent =
  | WorkshopStreamEnvelope<"snapshot", SnapshotEventPayload>
  | WorkshopStreamEnvelope<"attempt.started", AttemptStartedPayload>
  | WorkshopStreamEnvelope<"attempt.heartbeat", AttemptHeartbeatPayload>
  | WorkshopStreamEnvelope<"attempt.op", AttemptOpPayload>
  | WorkshopStreamEnvelope<"attempt.retro", AttemptRetroPayload>
  | WorkshopStreamEnvelope<"verification.verdict", VerificationVerdictPayload>
  | WorkshopStreamEnvelope<"gate.queued", GateQueuedPayload>
  | WorkshopStreamEnvelope<"gate.resolved", GateResolvedPayload>
  | WorkshopStreamEnvelope<"run.stale", RunStalePayload>
  | WorkshopStreamEnvelope<"ci.trunk_incident", CiTrunkIncidentPayload>
  | WorkshopStreamEnvelope<"quota.pace", QuotaPacePayload>
  | WorkshopStreamEnvelope<"worktree.salvaged", WorktreeSalvagedPayload>;

export type AttemptCostEvidenceRecord = {
  attempt_id: string;
  node_run_id: string;
  cost_usd: number | typeof UNKNOWN_COST;
  input_tokens: number | typeof UNKNOWN_COST;
  output_tokens: number | typeof UNKNOWN_COST;
  total_tokens: number | typeof UNKNOWN_COST;
  model: string | null;
};

export type RunEvidenceBundle = {
  run_id: string;
  workspace_id: string;
  project_id: string;
  status: string;
  graph_id: string;
  graph_content_hash: string;
  node_run_count: number;
  attempt_count: number;
  complete: boolean;
  missing: string[];
  total_cost_usd: number | typeof UNKNOWN_COST;
  cost_records: AttemptCostEvidenceRecord[];
  verification_reports: Record<string, unknown>[];
  attempt_retros: Record<string, unknown>[];
  eval_scores: Record<string, unknown>[];
  rubric_bindings: Record<string, unknown>[];
  node_runs: Record<string, unknown>[];
  summary_md: string;
};

/* ── Normalized Client Store Types ───────────────────────────────────────── */

export type TrustStamp = {
  actor: string;
  tier: string;
  wait_age: number;
  origin: string;
  timestamp: string;
};

export type WorkshopRunRecord = RunSnapshotSummary & TrustStamp;

export type WorkshopAttemptRecord = AttemptStartedPayload &
  TrustStamp & {
    run_id: string;
    node_run_id: string | null;
    attempt_id: string;
  };

export type WorkshopHeartbeatRecord = AttemptHeartbeatPayload &
  TrustStamp & {
    run_id: string | null;
    node_run_id: string | null;
    attempt_id: string;
  };

export type WorkshopOpRecord = AttemptOpPayload &
  TrustStamp & {
    id: string;
    run_id: string;
    node_run_id: string | null;
    attempt_id: string | null;
    stream_seq: number;
  };

export type WorkshopRetroRecord = AttemptRetroPayload &
  TrustStamp & {
    run_id: string;
    node_run_id: string | null;
    attempt_id: string | null;
  };

export type WorkshopVerdictRecord = VerificationVerdictPayload &
  TrustStamp & {
    run_id: string;
    node_run_id: string | null;
    attempt_id: string | null;
  };

export type WorkshopGateRecord = GateQueuedPayload &
  TrustStamp & {
    gateKey: string;
    run_id: string | null;
    status: "pending" | "resolved";
    resolution?: string;
    resolved_at?: string;
  };

export type WorkshopStaleRecord = RunStalePayload &
  TrustStamp & {
    attempt_id: string | null;
  };

export type WorkshopTrunkIncidentRecord = CiTrunkIncidentPayload & TrustStamp;

export type WorkshopQuotaPaceRecord = QuotaPacePayload & TrustStamp;

export type WorkshopWorktreeRecord = WorktreeSalvagedPayload &
  TrustStamp & {
    run_id: string | null;
    node_run_id: string | null;
    attempt_id: string | null;
  };

export type WorkshopStreamState = {
  workspaceId: string | null;
  runsById: Record<string, WorkshopRunRecord>;
  attemptsByRunId: Record<string, WorkshopAttemptRecord[]>;
  heartbeatsByAttemptId: Record<string, WorkshopHeartbeatRecord>;
  opsByRunId: Record<string, WorkshopOpRecord[]>;
  retrosByRunId: Record<string, WorkshopRetroRecord[]>;
  verdictsByRunId: Record<string, WorkshopVerdictRecord[]>;
  gatesById: Record<string, WorkshopGateRecord>;
  staleByRunId: Record<string, WorkshopStaleRecord>;
  trunkIncidentsBySignature: Record<string, WorkshopTrunkIncidentRecord>;
  quotaPaceByProvider: Record<string, WorkshopQuotaPaceRecord>;
  worktreeEventsByRunId: Record<string, WorkshopWorktreeRecord[]>;
  attentionSummary: Record<string, unknown>;
  pendingGatesCount: number;
  staleRunsCount: number;
  lastSeq: number;
  connected: boolean;
  error: string | null;
};

/* ── Normalization & Presentation Helpers ────────────────────────────────── */

/** Preserve missing/absent cost honestly as `"UNKNOWN"` — never coerce to 0. */
export function normalizeCostUsd(value: unknown): number | typeof UNKNOWN_COST {
  if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
    return value;
  }
  return UNKNOWN_COST;
}

export function formatCostUsd(value: number | typeof UNKNOWN_COST | null | undefined): string {
  if (
    value === UNKNOWN_COST ||
    value === null ||
    value === undefined ||
    typeof value !== "number" ||
    !Number.isFinite(value)
  ) {
    return UNKNOWN_COST;
  }
  if (value > 0 && value < 0.01) {
    return `$${value.toFixed(4)}`;
  }
  return `$${value.toFixed(2)}`;
}

export function normalizeStreamActor(actor: string | null | undefined): CanonicalActor {
  const normalized = (actor ?? "").trim().toLowerCase();
  if (normalized === "you" || normalized === "human" || normalized === "user") return "you";
  if (normalized === "agent") return "agent";
  if (normalized === "gate" || normalized === "policy gate" || normalized === "verifier") {
    return "gate";
  }
  return "system";
}

export function normalizeStreamTier(tier: string | null | undefined): ApprovalTier {
  const normalized = (tier ?? "").trim().toLowerCase();
  if (normalized === "urgent" || normalized === "blocking" || normalized === "severity") {
    return "urgent";
  }
  if (
    normalized === "needs_approval" ||
    normalized === "popup" ||
    normalized === "queued" ||
    normalized === "time_sensitive"
  ) {
    return "needs_approval";
  }
  if (
    normalized === "acts_alone" ||
    normalized === "info" ||
    normalized === "waiting" ||
    normalized === "proactive" ||
    normalized === "follow_up"
  ) {
    return "acts_alone";
  }
  return "needs_approval";
}

export function formatSecondsAge(ageS: number | null | undefined): string {
  if (ageS === null || ageS === undefined || !Number.isFinite(ageS) || ageS < 0) {
    return "Wait time unknown";
  }
  const rounded = Math.floor(ageS);
  if (rounded < 60) return `${rounded}s`;
  const mins = Math.floor(rounded / 60);
  if (mins < 60) return `${mins}m ${rounded % 60}s`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ${mins % 60}m`;
  const days = Math.floor(hours / 24);
  return `${days}d ${hours % 24}h`;
}

export function createInitialWorkshopStreamState(
  workspaceId: string | null = null,
): WorkshopStreamState {
  return {
    workspaceId,
    runsById: {},
    attemptsByRunId: {},
    heartbeatsByAttemptId: {},
    opsByRunId: {},
    retrosByRunId: {},
    verdictsByRunId: {},
    gatesById: {},
    staleByRunId: {},
    trunkIncidentsBySignature: {},
    quotaPaceByProvider: {},
    worktreeEventsByRunId: {},
    attentionSummary: {},
    pendingGatesCount: 0,
    staleRunsCount: 0,
    lastSeq: 0,
    connected: false,
    error: null,
  };
}

export const EMPTY_WORKSHOP_STREAM_STATE: WorkshopStreamState = Object.freeze(
  createInitialWorkshopStreamState(null),
);

function assertNever(value: never): never {
  throw new Error(`Unhandled WorkshopStreamEvent: ${JSON.stringify(value)}`);
}

const MAX_OPS_PER_RUN = 200;

export function parseWorkshopStreamEvent(raw: unknown): WorkshopStreamEvent | null {
  if (!raw || typeof raw !== "object") return null;
  const rec = raw as Record<string, unknown>;
  const eventType = rec.event_type;
  if (typeof eventType !== "string" || !ALLOWED_EVENT_TYPE_SET.has(eventType)) {
    return null;
  }
  if (typeof rec.seq !== "number" || !Number.isFinite(rec.seq)) return null;
  if (typeof rec.workspace_id !== "string" || !rec.workspace_id) return null;
  if (typeof rec.timestamp !== "string" || !rec.timestamp) return null;
  if (!rec.payload || typeof rec.payload !== "object") return null;

  return {
    event_type: eventType as WorkshopStreamEventType,
    seq: rec.seq,
    workspace_id: rec.workspace_id,
    timestamp: rec.timestamp,
    run_id: typeof rec.run_id === "string" ? rec.run_id : null,
    node_run_id: typeof rec.node_run_id === "string" ? rec.node_run_id : null,
    attempt_id: typeof rec.attempt_id === "string" ? rec.attempt_id : null,
    actor: typeof rec.actor === "string" ? rec.actor : "System",
    tier: typeof rec.tier === "string" ? rec.tier : "info",
    wait_age:
      typeof rec.wait_age === "number" && Number.isFinite(rec.wait_age)
        ? Math.max(0, Math.floor(rec.wait_age))
        : 0,
    origin: typeof rec.origin === "string" ? rec.origin : "workshop.stream",
    payload: rec.payload as Record<string, unknown>,
  } as WorkshopStreamEvent;
}

/** Pure immutable reducer applying any allowlisted SSE `WorkshopStreamEvent`.
 *  Uses an exhaustive discriminated-union `switch` with a `never` guard. */
const TERMINAL_RUN_STATUSES: ReadonlySet<string> = new Set([
  "completed",
  "failed",
  "cancelled",
  "timed_out",
]);

/** The stale map without `runId`, or null when it held no record for that run. */
function withoutStaleRecord(
  stale: Record<string, WorkshopStaleRecord>,
  runId: string,
): Record<string, WorkshopStaleRecord> | null {
  if (!(runId in stale)) return null;
  const rest = { ...stale };
  delete rest[runId];
  return rest;
}

/**
 * Reconcile retained stale records against a snapshot of current server state:
 * a run that finished (or is gone) is no longer stale, and a snapshot that
 * reports no stale runs clears them all.
 */
function reconcileStaleRecords(
  stale: Record<string, WorkshopStaleRecord>,
  runs: Record<string, WorkshopRunRecord>,
  serverStaleCount: number | undefined,
): Record<string, WorkshopStaleRecord> {
  if (serverStaleCount === 0) return {};
  const kept: Record<string, WorkshopStaleRecord> = {};
  for (const [runId, record] of Object.entries(stale)) {
    const run = runs[runId];
    if (!run || TERMINAL_RUN_STATUSES.has(String(run.status).toLowerCase())) continue;
    kept[runId] = record;
  }
  return kept;
}

export function applyWorkshopStreamEvent(
  state: WorkshopStreamState,
  event: WorkshopStreamEvent,
): WorkshopStreamState {
  const nextSeq = Math.max(state.lastSeq, event.seq);
  const trust: TrustStamp = {
    actor: event.actor,
    tier: event.tier,
    wait_age: event.wait_age,
    origin: event.origin,
    timestamp: event.timestamp,
  };

  switch (event.event_type) {
    case "snapshot": {
      const nextRuns: Record<string, WorkshopRunRecord> = {};
      for (const run of event.payload.runs ?? []) {
        if (!run || typeof run.run_id !== "string" || !run.run_id) continue;
        const prev = state.runsById[run.run_id];
        nextRuns[run.run_id] = {
          ...(prev ?? {}),
          ...run,
          node_states: { ...(run.node_states ?? {}) },
          cost_usd: normalizeCostUsd(run.cost_usd),
          ...trust,
        };
      }
      const nextStale = reconcileStaleRecords(
        state.staleByRunId,
        nextRuns,
        event.payload.stale_runs_count,
      );
      return {
        ...state,
        workspaceId: event.workspace_id,
        runsById: nextRuns,
        staleByRunId: nextStale,
        attentionSummary: { ...(event.payload.attention_summary ?? {}) },
        pendingGatesCount:
          typeof event.payload.pending_gates_count === "number"
            ? event.payload.pending_gates_count
            : state.pendingGatesCount,
        staleRunsCount:
          typeof event.payload.stale_runs_count === "number"
            ? event.payload.stale_runs_count
            : Object.keys(nextStale).length,
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "attempt.started": {
      const runId = event.run_id ?? "";
      if (!runId) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const attemptId =
        event.attempt_id ?? `${runId}:${event.payload.node_id}:${event.payload.ordinal ?? 0}`;
      const existing = state.attemptsByRunId[runId] ?? [];
      const record: WorkshopAttemptRecord = {
        ...event.payload,
        ...trust,
        run_id: runId,
        node_run_id: event.node_run_id,
        attempt_id: attemptId,
      };
      const idx = existing.findIndex((a) => a.attempt_id === attemptId);
      const updated =
        idx >= 0
          ? existing.map((a, i) => (i === idx ? record : a))
          : [...existing, record];
      return {
        ...state,
        workspaceId: event.workspace_id,
        attemptsByRunId: {
          ...state.attemptsByRunId,
          [runId]: updated,
        },
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "attempt.heartbeat": {
      const attemptId = event.attempt_id ?? (event.run_id ? `${event.run_id}:active` : "");
      if (!attemptId) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const record: WorkshopHeartbeatRecord = {
        ...event.payload,
        ...trust,
        run_id: event.run_id,
        node_run_id: event.node_run_id,
        attempt_id: attemptId,
      };
      // A live heartbeat is the worker recovering: the run is no longer stale.
      const recovered = event.run_id ? withoutStaleRecord(state.staleByRunId, event.run_id) : null;
      return {
        ...state,
        workspaceId: event.workspace_id,
        heartbeatsByAttemptId: {
          ...state.heartbeatsByAttemptId,
          [attemptId]: record,
        },
        ...(recovered
          ? { staleByRunId: recovered, staleRunsCount: Object.keys(recovered).length }
          : {}),
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "attempt.op": {
      const runId = event.run_id ?? "";
      if (!runId) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const existing = state.opsByRunId[runId] ?? [];
      const opId = `${runId}:${event.seq}:${event.payload.seq ?? existing.length}:${event.payload.op ?? event.payload.event_type ?? "op"}`;
      if (existing.some((op) => op.id === opId)) {
        return { ...state, lastSeq: nextSeq, connected: true, error: null };
      }
      const record: WorkshopOpRecord = {
        ...event.payload,
        ...trust,
        id: opId,
        run_id: runId,
        node_run_id: event.node_run_id,
        attempt_id: event.attempt_id,
        stream_seq: event.seq,
      };
      const nextOps = [...existing, record].slice(-MAX_OPS_PER_RUN);
      return {
        ...state,
        workspaceId: event.workspace_id,
        opsByRunId: {
          ...state.opsByRunId,
          [runId]: nextOps,
        },
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "attempt.retro": {
      const runId = event.run_id ?? "";
      if (!runId) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const existing = state.retrosByRunId[runId] ?? [];
      const record: WorkshopRetroRecord = {
        ...event.payload,
        what_tried: [...(event.payload.what_tried ?? [])],
        what_worked: [...(event.payload.what_worked ?? [])],
        what_didnt: [...(event.payload.what_didnt ?? [])],
        what_next: [...(event.payload.what_next ?? [])],
        files_changed: [...(event.payload.files_changed ?? [])],
        ...trust,
        run_id: runId,
        node_run_id: event.node_run_id,
        attempt_id: event.attempt_id,
      };
      const matchIdx = existing.findIndex(
        (r) => r.attempt_id === record.attempt_id && r.source === record.source,
      );
      const updated =
        matchIdx >= 0
          ? existing.map((r, i) => (i === matchIdx ? record : r))
          : [record, ...existing];
      return {
        ...state,
        workspaceId: event.workspace_id,
        retrosByRunId: {
          ...state.retrosByRunId,
          [runId]: updated,
        },
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "verification.verdict": {
      const runId = event.run_id ?? "";
      if (!runId) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const existing = state.verdictsByRunId[runId] ?? [];
      const record: WorkshopVerdictRecord = {
        ...event.payload,
        findings: [...(event.payload.findings ?? [])],
        acceptance: [...(event.payload.acceptance ?? [])],
        derived_acs: [...(event.payload.derived_acs ?? [])],
        ac_issues: [...(event.payload.ac_issues ?? [])],
        secondary_lanes: [...(event.payload.secondary_lanes ?? [])],
        ...trust,
        run_id: runId,
        node_run_id: event.node_run_id,
        attempt_id: event.attempt_id,
      };
      const matchIdx = existing.findIndex(
        (v) => v.attempt_id === record.attempt_id && v.verdict === record.verdict,
      );
      const updated =
        matchIdx >= 0
          ? existing.map((v, i) => (i === matchIdx ? record : v))
          : [record, ...existing];
      return {
        ...state,
        workspaceId: event.workspace_id,
        verdictsByRunId: {
          ...state.verdictsByRunId,
          [runId]: updated,
        },
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "gate.queued": {
      const gateKey = `${event.payload.source_kind}:${event.payload.source_id}`;
      const nextGates: Record<string, WorkshopGateRecord> = {
        ...state.gatesById,
        [gateKey]: {
          ...event.payload,
          actions: [...(event.payload.actions ?? [])],
          ...trust,
          gateKey,
          run_id: event.run_id,
          status: "pending",
        },
      };
      const pendingCount = Object.values(nextGates).filter((g) => g.status === "pending").length;
      return {
        ...state,
        workspaceId: event.workspace_id,
        gatesById: nextGates,
        pendingGatesCount: pendingCount,
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "gate.resolved": {
      const nextGates: Record<string, WorkshopGateRecord> = { ...state.gatesById };
      let matched = false;
      for (const [key, gate] of Object.entries(nextGates)) {
        if (gate.source_id === event.payload.source_id) {
          matched = true;
          nextGates[key] = {
            ...gate,
            status: "resolved",
            resolution: event.payload.resolution,
            resolved_at: event.payload.resolved_at,
            actor: event.actor,
            timestamp: event.timestamp,
          };
        }
      }
      if (!matched) {
        const resolvedKey = `resolved:${event.payload.source_id}`;
        nextGates[resolvedKey] = {
          gateKey: resolvedKey,
          source_kind: "hitl_node_run",
          source_id: event.payload.source_id,
          attention_class: "queued",
          reason: `Resolved (${event.payload.resolution})`,
          answer_href: null,
          actions: [],
          run_id: event.run_id,
          status: "resolved",
          resolution: event.payload.resolution,
          resolved_at: event.payload.resolved_at,
          ...trust,
        };
      }
      const pendingCount = Object.values(nextGates).filter((g) => g.status === "pending").length;
      return {
        ...state,
        workspaceId: event.workspace_id,
        gatesById: nextGates,
        pendingGatesCount: pendingCount,
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "run.stale": {
      const runId = event.payload.run_id || event.run_id || "";
      if (!runId) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const nextStale: Record<string, WorkshopStaleRecord> = {
        ...state.staleByRunId,
        [runId]: {
          ...event.payload,
          ...trust,
          run_id: runId,
          attempt_id: event.attempt_id,
        },
      };
      return {
        ...state,
        workspaceId: event.workspace_id,
        staleByRunId: nextStale,
        staleRunsCount: Object.keys(nextStale).length,
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "ci.trunk_incident": {
      const signature = event.payload.signature?.trim() ?? "";
      if (!signature) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const nextIncidents: Record<string, WorkshopTrunkIncidentRecord> = {
        ...state.trunkIncidentsBySignature,
        [signature]: {
          ...event.payload,
          signature,
          affected_run_ids: [...(event.payload.affected_run_ids ?? [])],
          affected_lanes: [...(event.payload.affected_lanes ?? event.payload.affected_run_ids ?? [])],
          actions: [...(event.payload.actions ?? ["pause_affected", "resume_when_green"])],
          ...trust,
        },
      };
      return {
        ...state,
        workspaceId: event.workspace_id,
        trunkIncidentsBySignature: nextIncidents,
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "quota.pace": {
      const provider = event.payload.provider?.trim() ?? "";
      if (!provider) return { ...state, lastSeq: nextSeq, connected: true, error: null };
      const normalizedStatus = event.payload.status || "unknown";
      const nextPace: Record<string, WorkshopQuotaPaceRecord> = {
        ...state.quotaPaceByProvider,
        [provider]: {
          ...event.payload,
          provider,
          status: normalizedStatus,
          advisory_only: event.payload.advisory_only ?? true,
          ...trust,
        },
      };
      return {
        ...state,
        workspaceId: event.workspace_id,
        quotaPaceByProvider: nextPace,
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    case "worktree.salvaged": {
      const runKey = event.run_id || event.payload.branch || "workspace";
      const existing = state.worktreeEventsByRunId[runKey] ?? [];
      const record: WorkshopWorktreeRecord = {
        ...event.payload,
        conflicts: [...(event.payload.conflicts ?? [])],
        files_salvaged: [...(event.payload.files_salvaged ?? [])],
        ...trust,
        run_id: event.run_id,
        node_run_id: event.node_run_id,
        attempt_id: event.attempt_id,
      };
      const nextWorktrees: Record<string, WorkshopWorktreeRecord[]> = {
        ...state.worktreeEventsByRunId,
        [runKey]: [record, ...existing],
      };
      return {
        ...state,
        workspaceId: event.workspace_id,
        worktreeEventsByRunId: nextWorktrees,
        lastSeq: nextSeq,
        connected: true,
        error: null,
      };
    }

    default:
      return assertNever(event);
  }
}

/* ── EventSource Subscription + Shared Per-Workspace Registry ────────────── */

export type EventSourceMessageEventLike = {
  data: string;
};

export type EventSourceLike = {
  addEventListener: (type: string, listener: (event: EventSourceMessageEventLike) => void) => void;
  removeEventListener: (type: string, listener: (event: EventSourceMessageEventLike) => void) => void;
  close: () => void;
  onopen: ((event: unknown) => void) | null;
  onerror: ((event: unknown) => void) | null;
};

export type EventSourceFactory = (
  url: string,
  init?: { withCredentials?: boolean },
) => EventSourceLike;

export type SubscribeWorkshopRunsHandlers = {
  onEvent: (event: WorkshopStreamEvent) => void;
  onOpen?: () => void;
  onError?: (message: string) => void;
};

export type SubscribeWorkshopRunsOptions = {
  once?: boolean;
  pollIntervalMs?: number;
  reconnect?: boolean;
  initialReconnectDelayMs?: number;
  maxReconnectDelayMs?: number;
  eventSourceFactory?: EventSourceFactory;
  scheduleTimer?: (fn: () => void, ms: number) => unknown;
  cancelTimer?: (handle: unknown) => void;
};

export function workshopStreamUrl(
  workspaceId: string,
  options?: { once?: boolean; pollIntervalMs?: number },
): string {
  const base = `/v1/workspaces/${encodeURIComponent(workspaceId)}/stream`;
  const params = new URLSearchParams();
  if (options?.once) params.set("once", "true");
  if (typeof options?.pollIntervalMs === "number" && Number.isFinite(options.pollIntervalMs)) {
    params.set("poll_interval_ms", String(Math.max(100, Math.min(15000, Math.floor(options.pollIntervalMs)))));
  }
  const qs = params.toString();
  return qs ? `${base}?${qs}` : base;
}

function defaultEventSourceFactory(
  url: string,
  init?: { withCredentials?: boolean },
): EventSourceLike {
  if (typeof EventSource === "undefined") {
    throw new Error("EventSource is not available in this environment");
  }
  return new EventSource(url, init) as unknown as EventSourceLike;
}

/** Open a managed SSE subscription to `GET /v1/workspaces/{workspace_id}/stream`.
 *  Returns a clean teardown function that closes the EventSource and cancels reconnects. */
export function subscribeWorkshopRuns(
  workspaceId: string,
  handlers: SubscribeWorkshopRunsHandlers,
  options: SubscribeWorkshopRunsOptions = {},
): () => void {
  const createSource = options.eventSourceFactory ?? defaultEventSourceFactory;
  const shouldReconnect = options.reconnect ?? !options.once;
  const initialDelayMs = Math.max(100, options.initialReconnectDelayMs ?? 1000);
  const maxDelayMs = Math.max(initialDelayMs, options.maxReconnectDelayMs ?? 15000);
  const scheduleTimer =
    options.scheduleTimer ?? ((fn: () => void, ms: number) => setTimeout(fn, ms));
  const cancelTimer =
    options.cancelTimer ?? ((handle: unknown) => clearTimeout(handle as ReturnType<typeof setTimeout>));

  let closed = false;
  let reconnectDelayMs = initialDelayMs;
  let reconnectHandle: unknown = null;
  let activeSource: EventSourceLike | null = null;
  let registeredListeners: Array<[string, (ev: EventSourceMessageEventLike) => void]> = [];

  const teardownSource = () => {
    if (!activeSource) return;
    for (const [type, fn] of registeredListeners) {
      activeSource.removeEventListener(type, fn);
    }
    registeredListeners = [];
    activeSource.onopen = null;
    activeSource.onerror = null;
    activeSource.close();
    activeSource = null;
  };

  const connect = () => {
    if (closed) return;
    teardownSource();
    const url = workshopStreamUrl(workspaceId, {
      once: options.once,
      pollIntervalMs: options.pollIntervalMs,
    });
    let source: EventSourceLike;
    try {
      source = createSource(url, { withCredentials: true });
    } catch (err) {
      handlers.onError?.(err instanceof Error ? err.message : "Stream unavailable");
      return;
    }
    activeSource = source;

    source.onopen = () => {
      if (closed) return;
      reconnectDelayMs = initialDelayMs;
      handlers.onOpen?.();
    };

    for (const eventType of ALLOWED_WORKSHOP_STREAM_EVENT_TYPES) {
      const listener = (msg: EventSourceMessageEventLike) => {
        if (closed) return;
        try {
          const parsedJson: unknown = JSON.parse(msg.data);
          const validated = parseWorkshopStreamEvent(parsedJson);
          if (validated) {
            reconnectDelayMs = initialDelayMs;
            handlers.onEvent(validated);
          }
        } catch {
          // Malformed SSE frame: ignore rather than crashing stream consumers.
        }
      };
      source.addEventListener(eventType, listener);
      registeredListeners.push([eventType, listener]);
    }

    source.onerror = () => {
      if (closed) return;
      teardownSource();
      handlers.onError?.("Workshop run stream disconnected.");
      if (shouldReconnect) {
        const waitMs = reconnectDelayMs;
        reconnectDelayMs = Math.min(maxDelayMs, reconnectDelayMs * 2);
        reconnectHandle = scheduleTimer(() => {
          reconnectHandle = null;
          connect();
        }, waitMs);
      }
    };
  };

  connect();

  return () => {
    closed = true;
    if (reconnectHandle !== null) {
      cancelTimer(reconnectHandle);
      reconnectHandle = null;
    }
    teardownSource();
  };
}

/* ── Shared Per-Workspace Stream Multiplexer (1 EventSource per Workspace) ─ */

type WorkspaceChannel = {
  workspaceId: string;
  state: WorkshopStreamState;
  listeners: Set<() => void>;
  unsubscribe: () => void;
};

export class WorkshopStreamRegistry {
  private readonly channels = new Map<string, WorkspaceChannel>();
  private readonly defaultOptions: SubscribeWorkshopRunsOptions;

  constructor(defaultOptions: SubscribeWorkshopRunsOptions = {}) {
    this.defaultOptions = defaultOptions;
  }

  getSnapshot(workspaceId: string | null): WorkshopStreamState {
    if (!workspaceId) return EMPTY_WORKSHOP_STREAM_STATE;
    const channel = this.channels.get(workspaceId);
    return channel ? channel.state : EMPTY_WORKSHOP_STREAM_STATE;
  }

  subscriberCount(workspaceId: string): number {
    return this.channels.get(workspaceId)?.listeners.size ?? 0;
  }

  activeChannelCount(): number {
    return this.channels.size;
  }

  subscribe(
    workspaceId: string | null,
    listener: () => void,
    options?: SubscribeWorkshopRunsOptions,
  ): () => void {
    if (!workspaceId) {
      return () => {};
    }

    let channel = this.channels.get(workspaceId);
    if (!channel) {
      const initialState = createInitialWorkshopStreamState(workspaceId);
      const listeners = new Set<() => void>();
      const notify = () => {
        for (const fn of listeners) fn();
      };
      const entry: WorkspaceChannel = {
        workspaceId,
        state: initialState,
        listeners,
        unsubscribe: () => {},
      };
      this.channels.set(workspaceId, entry);
      entry.unsubscribe = subscribeWorkshopRuns(
        workspaceId,
        {
          onOpen: () => {
            entry.state = { ...entry.state, connected: true, error: null };
            notify();
          },
          onEvent: (event) => {
            entry.state = applyWorkshopStreamEvent(entry.state, event);
            notify();
          },
          onError: (message) => {
            entry.state = { ...entry.state, connected: false, error: message };
            notify();
          },
        },
        { ...this.defaultOptions, ...options },
      );
      channel = entry;
    }

    channel.listeners.add(listener);
    let released = false;

    return () => {
      if (released) return;
      released = true;
      const current = this.channels.get(workspaceId);
      if (!current) return;
      current.listeners.delete(listener);
      if (current.listeners.size === 0) {
        current.unsubscribe();
        this.channels.delete(workspaceId);
      }
    };
  }

  resetForTest(): void {
    for (const channel of this.channels.values()) {
      channel.unsubscribe();
    }
    this.channels.clear();
  }
}

export const defaultWorkshopStreamRegistry = new WorkshopStreamRegistry();

/* ── Evidence Bundle Export & Canonical Gate Settlement Helpers ──────────── */

export async function fetchRunEvidence(
  runId: string,
  fetcher: <T>(path: string) => Promise<T> = apiGet,
): Promise<RunEvidenceBundle> {
  const path = `/v1/dag-runs/${encodeURIComponent(runId)}/evidence`;
  const raw = await fetcher<RunEvidenceBundle>(path);
  return {
    ...raw,
    total_cost_usd: normalizeCostUsd(raw.total_cost_usd),
    cost_records: (raw.cost_records ?? []).map((rec) => ({
      ...rec,
      cost_usd: normalizeCostUsd(rec.cost_usd),
    })),
    missing: [...(raw.missing ?? [])],
    verification_reports: [...(raw.verification_reports ?? [])],
    attempt_retros: [...(raw.attempt_retros ?? [])],
    eval_scores: [...(raw.eval_scores ?? [])],
    rubric_bindings: [...(raw.rubric_bindings ?? [])],
    node_runs: [...(raw.node_runs ?? [])],
    summary_md: typeof raw.summary_md === "string" ? raw.summary_md : "",
  };
}

export type DownloadArtifact = {
  filename: string;
  mimeType: string;
  content: string;
};

function triggerBrowserBlobDownload(artifact: DownloadArtifact): void {
  if (typeof document === "undefined" || typeof URL === "undefined" || typeof Blob === "undefined") {
    return;
  }
  const blob = new Blob([artifact.content], { type: artifact.mimeType });
  const href = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.download = artifact.filename;
  anchor.rel = "noopener";
  document.body?.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(href);
}

/** Export a fetched `RunEvidenceBundle` as JSON + `summary_md` Markdown blobs. */
export function downloadRunEvidence(
  bundle: RunEvidenceBundle,
  options?: {
    format?: "both" | "json" | "markdown";
    triggerDownload?: (artifact: DownloadArtifact) => void;
  },
): { artifacts: DownloadArtifact[] } {
  const safeId = bundle.run_id.replace(/[^a-zA-Z0-9._-]+/g, "_") || "run";
  const format = options?.format ?? "both";
  const trigger = options?.triggerDownload ?? triggerBrowserBlobDownload;
  const artifacts: DownloadArtifact[] = [];

  if (format === "both" || format === "json") {
    artifacts.push({
      filename: `run-evidence-${safeId}.json`,
      mimeType: "application/json;charset=utf-8",
      content: `${JSON.stringify(bundle, null, 2)}\n`,
    });
  }
  if (format === "both" || format === "markdown") {
    artifacts.push({
      filename: `run-evidence-${safeId}.md`,
      mimeType: "text/markdown;charset=utf-8",
      content: bundle.summary_md || `# Run Evidence Bundle: ${bundle.run_id}\n`,
    });
  }

  for (const artifact of artifacts) {
    trigger(artifact);
  }
  return { artifacts };
}

function parseCancelRunHref(href: string | null | undefined): string | null {
  if (!href || typeof href !== "string") return null;
  const bare = href.trim().split(/[?#]/, 1)[0] ?? "";
  const match = /^\/v1\/dag-runs\/([^/]+)\/cancel$/.exec(bare);
  if (!match) return null;
  const runId = decodeURIComponent(match[1] ?? "");
  return runId || null;
}

/** Settle a Workshop gate strictly through canonical HITL or Run-cancel doors.
 *  Never posts to arbitrary/unrecognized URLs. */
export async function settleWorkshopGate(
  answerHref: string | null,
  body: Record<string, unknown>,
  options?: {
    cancelHref?: string | null;
    action?: string;
    submitHitl?: typeof submitHitlAnswer;
    postCancel?: <T>(path: string, payload?: unknown) => Promise<T>;
  },
): Promise<unknown> {
  const parsedHitl = parseHitlAnswerHref(answerHref);
  if (parsedHitl) {
    const submitter = options?.submitHitl ?? submitHitlAnswer;
    return submitter(parsedHitl.runId, parsedHitl.nodeId, body);
  }

  const cancelRunId = parseCancelRunHref(options?.cancelHref);
  if (cancelRunId && options?.action === "cancel") {
    const poster = options?.postCancel ?? apiPost;
    return poster(`/v1/dag-runs/${encodeURIComponent(cancelRunId)}/cancel`, {});
  }

  throw new Error(
    "Cannot settle Workshop gate: no canonical HITL answer_href or cancel_href provided.",
  );
}

/* ── Workshop Event Bus & Library Governance Client Helpers (Slice 2G) ──── */

export type WorkshopAutoActionRule = {
  rule_id: string;
  trigger: "backlog_status_changed" | "gate_resolved" | "run_paused";
  enabled: boolean;
  source_column?: string | null;
  target_column?: string | null;
  action: "spawn_builders_dag" | "salvage_worktree" | "wake_workspace_agent";
  dag_template?: string;
  pack_id?: string | null;
  description?: string;
};

export type WorkshopEventReceiptRecord = {
  receipt_id: string;
  workspace_id: string;
  trigger: string;
  actor: string;
  item_id: string | null;
  run_id: string | null;
  matched_rule_ids: string[];
  action_taken: string;
  holds: Array<{ kind: string; reason: string; blocking_refs: string[] }>;
  wake_agent: boolean;
  salvage_artifact: Record<string, unknown> | null;
  gate_event: Record<string, unknown> | null;
  recorded_at: string;
};

export type WorkshopAutoActionsResponse = {
  workspace_id: string;
  auto_actions: WorkshopAutoActionRule[];
  recent_receipts: WorkshopEventReceiptRecord[];
};

export type WorkshopEventEmitRequest = {
  trigger: "backlog_status_changed" | "gate_resolved" | "run_paused";
  item_id?: string | null;
  source_column?: string | null;
  target_column?: string | null;
  run_id?: string | null;
  issue_number?: number | null;
  declared_dependencies?: number[];
  closed_issue_numbers?: number[];
  declared_surfaces?: string[];
  open_prs?: Record<string, unknown>[];
  autonomy_mode?: string;
  effect_class?: string | null;
  approval_record?: Record<string, unknown> | null;
  grant_digest?: string | null;
  branch?: string | null;
};

export type WorkshopEventEmitResponse = {
  action_taken: string;
  holds: Array<{ kind: string; reason: string; blocking_refs: string[] }>;
  run_id: string | null;
  wake_agent: boolean;
  gate_event: Record<string, unknown> | null;
  salvage_artifact: Record<string, unknown> | null;
  receipt: WorkshopEventReceiptRecord;
};

export type ModelPackTrustStatus = {
  pack_id: string;
  name: string;
  trust_tier: "verified" | "inferred";
  source: string;
  updated_at: string;
};

export type ShadowAgreementRecord = {
  point: string;
  total: number;
  agree: number;
  rate: number;
  agreement_pct: number;
  candidate_errors: number;
  ready_for_cutover: boolean;
};

export type PromotionActivationStatusLabel =
  | "not-declared"
  | "criteria-pending"
  | "activated-unproven"
  | "verified";

export type PromotionActivationRecord = {
  record_id: string;
  scope: string;
  subject: string;
  new_version: number;
  activation_criteria: string[];
  activation_status: PromotionActivationStatusLabel;
  raw_activation_status: string;
  receipts_count: number;
  promoted_at: string;
};

export type PackDiffProposalRecord = {
  pack_id: string;
  diff: string;
  derived_from: string[];
  requires_approval: boolean;
};

export type WorkshopLibraryStatusResponse = {
  workspace_id: string;
  model_packs: ModelPackTrustStatus[];
  pack_proposals?: PackDiffProposalRecord[];
  shadow_agreement: ShadowAgreementRecord[];
  promotions: PromotionActivationRecord[];
  computed_at: string;
};

export function buildApplyHunksRequest(
  hunks: readonly DiffReviewHunk[],
  decisionsById: Readonly<Record<string, HunkDecisionInput>>,
  editedDiffsById: Readonly<Record<string, string>>,
  confirmed: boolean,
): ApplyRunHunksRequest | null {
  if (hunks.length === 0) return null;
  const first = hunks[0];
  if (!first) return null;
  const cleanPath = first.path.replace(/^\/+/, "");
  const fileHeader =
    first.file_header && first.file_header.trim()
      ? first.file_header
      : `--- a/${cleanPath}\n+++ b/${cleanPath}\n`;

  const specs: ApplyRunHunkSpec[] = [];
  const decisions: Record<number, HunkDecisionValue> = {};

  for (let idx = 0; idx < hunks.length; idx++) {
    const hunk = hunks[idx];
    if (!hunk) continue;
    const hunkIndex = typeof hunk.index === "number" && Number.isInteger(hunk.index) && hunk.index >= 0 ? hunk.index : idx;
    const body = editedDiffsById[hunk.id] ?? hunk.diff;
    const text = body.endsWith("\n") ? body : `${body}\n`;
    specs.push({ index: hunkIndex, text });

    const rawDecision = decisionsById[hunk.id] ?? (hunk.decision && hunk.decision !== "pending" ? hunk.decision : undefined);
    if (rawDecision) {
      decisions[hunkIndex] = normalizeHunkDecision(rawDecision);
    }
  }

  return {
    file_header: fileHeader,
    hunks: specs,
    decisions,
    confirmed,
  };
}

export async function applyRunHunks(
  runId: string,
  payload: ApplyRunHunksRequest,
  poster: <T>(path: string, body?: unknown) => Promise<T> = apiPost,
): Promise<ApplyRunHunksResponse> {
  const normalizedDecisions: Record<number, HunkDecisionValue> = {};
  for (const [rawIdx, decision] of Object.entries(payload.decisions)) {
    const numericIdx = Number(rawIdx);
    if (Number.isInteger(numericIdx) && numericIdx >= 0) {
      normalizedDecisions[numericIdx] = normalizeHunkDecision(decision);
    }
  }
  return poster<ApplyRunHunksResponse>(
    `/v1/dag-runs/${encodeURIComponent(runId)}/hunks/apply`,
    {
      ...payload,
      decisions: normalizedDecisions,
    },
  );
}

export async function fetchWorkshopAutoActions(
  workspaceId: string,
  fetcher: <T>(path: string) => Promise<T> = apiGet,
): Promise<WorkshopAutoActionsResponse> {
  return fetcher<WorkshopAutoActionsResponse>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/workshop/auto-actions`,
  );
}

export async function updateWorkshopAutoActions(
  workspaceId: string,
  autoActions: readonly WorkshopAutoActionRule[],
  putter: <T>(path: string, body?: unknown) => Promise<T> = apiPut,
): Promise<{ workspace_id: string; auto_actions: WorkshopAutoActionRule[] }> {
  return putter<{ workspace_id: string; auto_actions: WorkshopAutoActionRule[] }>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/workshop/auto-actions`,
    { auto_actions: [...autoActions] },
  );
}

export async function triggerWorkshopEvent(
  workspaceId: string,
  body: WorkshopEventEmitRequest,
  poster: <T>(path: string, payload?: unknown) => Promise<T> = apiPost,
): Promise<WorkshopEventEmitResponse> {
  return poster<WorkshopEventEmitResponse>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/workshop/events`,
    body,
  );
}

export async function fetchWorkshopLibraryStatus(
  workspaceId: string,
  fetcher: <T>(path: string) => Promise<T> = apiGet,
): Promise<WorkshopLibraryStatusResponse> {
  return fetcher<WorkshopLibraryStatusResponse>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/workshop/library-status`,
  );
}
