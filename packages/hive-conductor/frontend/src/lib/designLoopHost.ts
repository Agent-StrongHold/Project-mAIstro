// M7-A10 (#986): shared client *projections* of the canonical loop evidence
// the Design Studio loop host renders. Every function here is pure and
// evidence-only: a phase, a rubric identity, a scoreboard row, a lineage hop,
// or a fence verb exists in the UI only when a canonical API disclosed the
// record it names — a Run detail through the shared inspection seam
// (/v1/dag-runs/{run_id}), the waiting-NodeRun door (/v1/hitl), or the pack
// registry listing (/v1/design/packs, #793). Nothing here fetches, timers,
// or stores: the page owns HTTP and state; this module owns the derivation.
//
// Canonical sources each projection reads (and what it refuses to invent):
// - Spine: Run.status + the NodeRun/Attempt evidence rows the inspection
//   seam already projects, plus the waiting fence a /v1/hitl read discloses.
//   Phase is Run + waiting NodeRun evidence (#986 surface table) — never a
//   client-side stage clock (#286/#465: no setTimeout stage animation).
// - Rubric panel: the rubric identity/revision and failed dimensions the
//   fence pause payload carries (`fence_point` metadata written by the loop's
//   evaluate node). Dimension rows and lock state need the rubric read /
//   fence-ledger surfaces, which this base does not mount — unavailable with
//   that cause, never replaced by pack catalog defaults.
// - Scoreboard: only eval evidence the APIs disclose (the fence's failed
//   dimensions, a completed re-evaluation Attempt on the parked NodeRun).
//   Per-dimension scores live in RunEvalScore records (#792); no HTTP surface
//   reads them at this base, so the table says exactly that.
// - Fence bar: verbs come from the fence's disclosed `decision_request`; a
//   verb is answerable only through the #794 waiting-NodeRun path
//   (POST /v1/hitl/{run_id}/{node_id}/answer) and only when its required
//   evidence is disclosed. Accept cites a completed re-evaluation Attempt the
//   run evidence lists — a UI-only click without that citation is impossible.
// - Lineage: artifact → Attempt → NodeRun → Run → Graph → Rubric revision →
//   Goal revision, each hop an id a canonical response disclosed.
// - Pack viewers: `product_spec` / `game_loop` / `book_pages` payloads read
//   from disclosed NodeRun results or the refine fence's proposed artifact.
//   An unknown kind fails closed (an explicit refusal, never a blank canvas).

/** The closed loop spine (ADR-092926-7a01 §loop). Exactly these. */
export const SPINE_PHASES = [
  "rubric",
  "explore",
  "execute",
  "evaluate",
  "refine",
  "accepted",
  "parked",
] as const;
export type SpinePhase = (typeof SPINE_PHASES)[number];

/** NodeRun status values the inspection seam projects for live work. */
const ACTIVE_NODE_RUN_STATUSES = new Set(["created", "queued", "running"]);

/** The Run statuses the inspection seam projects; terminal ones end the loop. */
export const LOOP_RUN_TERMINAL_STATUSES = new Set(["completed", "failed", "cancelled", "timed_out"]);

type JsonRecord = Record<string, unknown>;

function isJsonRecord(value: unknown): value is JsonRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function asStringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

// ---------------------------------------------------------------------------
// Canonical evidence shapes (exactly what the mounted APIs return)
// ---------------------------------------------------------------------------

/** One Attempt row of `/v1/dag-runs/{run_id}` execution evidence. */
export type LoopAttemptEvidence = {
  attempt_id: string;
  ordinal: number;
  status: string;
  result?: unknown;
  error?: string | null;
};

/** One NodeRun row of `/v1/dag-runs/{run_id}` execution evidence. */
export type LoopNodeRunEvidence = {
  node_run_id: string;
  node_id: string;
  ordinal: number;
  status: string;
  result?: unknown;
  error?: string | null;
  attempts?: LoopAttemptEvidence[];
};

/** The subset of the run detail the loop host derives from. */
export type LoopRunEvidence = {
  id: string;
  status?: string;
  dag_id?: string;
  error?: string | null;
  goal_context?: { goal_id: string; goal_revision: string } | null;
  node_runs?: LoopNodeRunEvidence[];
};

/** One waiting-NodeRun row of `/v1/hitl/pending` or `/v1/hitl/{run}/{node}`. */
export type FencePause = {
  run_id: string;
  node_id: string;
  project_id?: string;
  payload: JsonRecord;
  paused_at: string | null;
};

function isFencePause(value: unknown): value is FencePause {
  return (
    isJsonRecord(value) &&
    typeof value.run_id === "string" &&
    typeof value.node_id === "string" &&
    isJsonRecord(value.payload)
  );
}

/** The waiting fence of one Run, from a `/v1/hitl/pending` page. */
export function fenceForRun(pending: unknown, runId: string): FencePause | null {
  if (!Array.isArray(pending)) return null;
  const found = pending.find((item) => isFencePause(item) && item.run_id === runId);
  return found ?? null;
}

// ---------------------------------------------------------------------------
// Spine — phase is Run + waiting NodeRun evidence
// ---------------------------------------------------------------------------

/** The loop phase a node id belongs to, from the pack graph's semantic ids. */
function phaseFromNodeId(nodeId: string): Exclude<SpinePhase, "rubric" | "accepted" | "parked"> | null {
  if (nodeId.startsWith("explore.")) return "explore";
  if (nodeId.startsWith("execute.")) return "execute";
  if (nodeId.startsWith("evaluate.")) return "evaluate";
  if (nodeId.startsWith("refine.")) return "refine";
  return null;
}

export type SpineStepState = "pending" | "active" | "done" | "parked" | "no-evidence";

export type SpineStep = {
  phase: SpinePhase;
  state: SpineStepState;
  /** The NodeRun ids the state was read from; empty for derived steps. */
  nodeRunIds: string[];
  /** The evidence detail the step names (ids, revisions), when disclosed. */
  detail: string | null;
};

export type Spine = {
  steps: SpineStep[];
  /** The phase the evidence says the Run is in right now, or null. */
  current: SpinePhase | null;
  parked: boolean;
};

function nodeRunPayload(row: LoopNodeRunEvidence): JsonRecord | null {
  if (!isJsonRecord(row.result)) return null;
  const payload = row.result.payload;
  return isJsonRecord(payload) ? payload : null;
}

/** The accepted receipt a refine NodeRun emitted, when the evidence carries one. */
function acceptedReceipt(rows: LoopNodeRunEvidence[]): JsonRecord | null {
  for (const row of rows) {
    const payload = nodeRunPayload(row);
    const accepted = payload?.accepted;
    if (isJsonRecord(accepted)) return accepted;
  }
  return null;
}

/**
 * Derive the loop spine from the Run's own evidence plus its waiting fence.
 *
 * Every state below is read off disclosed records: node statuses for the
 * explore/execute/evaluate/refine steps, the fence payload for rubric and
 * parked, and the accepted receipt for accepted. A phase with no NodeRun
 * evidence yet is `pending`; a Run that finished without an accepted receipt
 * honestly reports `no-evidence` on the accepted step instead of claiming it.
 */
export function deriveSpine(evidence: LoopRunEvidence, fence: FencePause | null): Spine {
  const rows = [...(evidence.node_runs ?? [])].sort((a, b) => a.ordinal - b.ordinal);
  const byPhase = new Map<string, LoopNodeRunEvidence[]>();
  for (const row of rows) {
    const phase = phaseFromNodeId(row.node_id);
    if (phase === null) continue;
    byPhase.set(phase, [...(byPhase.get(phase) ?? []), row]);
  }

  const accepted = acceptedReceipt(rows);
  const parked = fence !== null;
  const runStatus = (evidence.status ?? "").toLowerCase();

  const steps: SpineStep[] = [];
  const pushStep = (phase: SpinePhase, state: SpineStepState, nodeRunIds: string[], detail: string | null) => {
    steps.push({ phase, state, nodeRunIds, detail });
  };

  // Rubric: identity exists in the UI only where fence evidence disclosed it;
  // an undisclosed identity is `no-evidence`, never a claim that the phase is
  // still ahead (a mid-loop Run has passed it without a fence payload yet).
  const rubricId = fence ? asString(fence.payload.rubric_id) : null;
  const rubricRevision = fence ? fence.payload.rubric_revision : null;
  pushStep(
    "rubric",
    rubricId ? "done" : "no-evidence",
    [],
    rubricId ? `rubric ${rubricId} · revision ${String(rubricRevision)}` : null,
  );

  const loopPhases = ["explore", "execute", "evaluate", "refine"] as const;
  const phaseStates = new Map<SpinePhase, SpineStepState>();
  for (const phase of loopPhases) {
    const phaseRows = byPhase.get(phase) ?? [];
    if (phaseRows.length === 0) {
      phaseStates.set(phase, "pending");
      pushStep(phase, "pending", [], null);
      continue;
    }
    const parkedRow = phaseRows.find((row) => row.status === "paused");
    const activeRow = phaseRows.find((row) => ACTIVE_NODE_RUN_STATUSES.has(row.status));
    if (parkedRow !== undefined) {
      phaseStates.set(phase, "parked");
      pushStep(phase, "parked", [parkedRow.node_run_id], `node run ${parkedRow.node_run_id} is waiting on the fence`);
      continue;
    }
    if (activeRow !== undefined) {
      phaseStates.set(phase, "active");
      pushStep(phase, "active", [activeRow.node_run_id], `node run ${activeRow.node_run_id}`);
      continue;
    }
    const done = phaseRows.filter((row) => row.status === "completed");
    const state: SpineStepState = done.length === phaseRows.length ? "done" : "no-evidence";
    phaseStates.set(phase, state);
    pushStep(
      phase,
      state,
      phaseRows.map((row) => row.node_run_id),
      `${done.length}/${phaseRows.length} node run${phaseRows.length === 1 ? "" : "s"} completed`,
    );
  }

  let acceptedState: SpineStepState;
  let acceptedDetail: string | null = null;
  if (accepted) {
    acceptedState = "done";
    acceptedDetail = `accepted at rubric revision ${String(accepted.rubric_revision ?? "?")}`;
  } else if (LOOP_RUN_TERMINAL_STATUSES.has(runStatus)) {
    acceptedState = "no-evidence";
  } else {
    acceptedState = "pending";
  }
  pushStep("accepted", acceptedState, [], acceptedDetail);

  pushStep(
    "parked",
    parked ? "parked" : "pending",
    [],
    parked && fence?.payload.fence_point ? `fence ${String(fence.payload.fence_point)}` : null,
  );

  // The current phase is the first one the evidence shows active or parked;
  // with none live, it is the first phase still pending; with the loop fully
  // worked, it is where the Run ended (accepted, or its terminal without an
  // acceptance receipt). A Run with no evidence at all yields current: null.
  let current: SpinePhase | null = null;
  for (const phase of loopPhases) {
    const state = phaseStates.get(phase);
    if (state === "active" || state === "parked") {
      current = phase;
      break;
    }
  }
  if (current === null) {
    for (const phase of loopPhases) {
      if (phaseStates.get(phase) === "pending") {
        current = phase;
        break;
      }
    }
  }
  if (current === null && parked) current = "parked";
  if (current === null && acceptedState !== "pending") current = "accepted";

  return { steps, current, parked };
}

// ---------------------------------------------------------------------------
// Rubric panel — identity and verdict evidence from the fence payload
// ---------------------------------------------------------------------------

export type RubricPanel =
  | {
      available: true;
      rubricId: string;
      rubricRevision: string;
      goalId: string | null;
      goalRevision: string | null;
      fencePoint: string | null;
      failedDimensions: string[];
      decisionRequest: string[];
    }
  | { available: false; cause: string };

/** The decision verbs the fence's disclosed `decision_request` names. */
export function parseDecisionRequest(payload: JsonRecord): string[] {
  const raw = asString(payload.decision_request);
  if (!raw) return [];
  return raw
    .split("|")
    .map((verb) => verb.trim())
    .filter((verb) => verb.length > 0);
}

export function deriveRubricPanel(fence: FencePause | null): RubricPanel {
  if (!fence) {
    return {
      available: false,
      cause:
        "No waiting fence on this Run yet, so no fence payload has disclosed the bound Rubric identity. The rubric read surface is not mounted at this base, so nothing else may stand in for it.",
    };
  }
  const rubricId = asString(fence.payload.rubric_id);
  if (!rubricId) {
    return {
      available: false,
      cause: "The waiting fence payload names no rubric_id; the rubric read surface is not mounted at this base.",
    };
  }
  return {
    available: true,
    rubricId,
    rubricRevision: String(fence.payload.rubric_revision ?? "?"),
    goalId: asString(fence.payload.goal_id),
    goalRevision: fence.payload.goal_revision !== undefined ? String(fence.payload.goal_revision) : null,
    fencePoint: asString(fence.payload.fence_point),
    failedDimensions: asStringList(fence.payload.failed_dimensions),
    decisionRequest: parseDecisionRequest(fence.payload),
  };
}

// ---------------------------------------------------------------------------
// Thesis / wave list — only what NodeRun evidence discloses
// ---------------------------------------------------------------------------

export type WavePanel =
  | { available: true; waves: { waveIndex: number; thesis: string; status: string }[] }
  | { available: false; cause: string };

/**
 * Project the explore wave list from NodeRun evidence. #984 records the
 * thesis identity on the NodeRun's durable provenance, which the inspection
 * seam does not project at this base — so unless a disclosed row carries the
 * thesis record, the panel names that gap instead of a client-only candidate
 * array (the exact thing the issue forbids).
 */
export function deriveWaves(evidence: LoopRunEvidence): WavePanel {
  const rows = evidence.node_runs ?? [];
  const waves: { waveIndex: number; thesis: string; status: string }[] = [];
  for (const row of rows) {
    const result = isJsonRecord(row.result) ? row.result : null;
    const waveIndex = result?.wave_index;
    const thesis = asString(result?.thesis);
    if (typeof waveIndex === "number" && thesis) {
      waves.push({ waveIndex, thesis, status: row.status });
    }
  }
  if (waves.length > 0) return { available: true, waves };
  return {
    available: false,
    cause:
      "Explore-wave theses live in NodeRun provenance (#984); the inspection seam does not project that record at this base, so no wave list can be shown from canonical evidence.",
  };
}

// ---------------------------------------------------------------------------
// Scoreboard — per-dimension rows only from disclosed eval evidence
// ---------------------------------------------------------------------------

export type ScoreboardPanel = {
  /** Dimensions the fence payload discloses as failed, with its revision. */
  fenceFailed: { dimensionId: string; rubricRevision: string }[];
  /** A completed re-evaluation Attempt the parked NodeRun discloses, if any. */
  reEval: { nodeRunId: string; attemptId: string } | null;
  perDimensionAvailable: false;
  perDimensionCause: string;
};

export function deriveScoreboard(evidence: LoopRunEvidence, fence: FencePause | null): ScoreboardPanel {
  const rubricRevision = fence ? String(fence.payload.rubric_revision ?? "?") : "?";
  const fenceFailed = (fence ? asStringList(fence.payload.failed_dimensions) : []).map((dimensionId) => ({
    dimensionId,
    rubricRevision,
  }));
  let reEval: ScoreboardPanel["reEval"] = null;
  for (const row of evidence.node_runs ?? []) {
    for (const attempt of row.attempts ?? []) {
      const result = isJsonRecord(attempt.result) ? attempt.result : null;
      const metadata = isJsonRecord(result?.metadata) ? result.metadata : null;
      if (attempt.status === "completed" && metadata?.re_evaluated === true) {
        reEval = { nodeRunId: row.node_run_id, attemptId: attempt.attempt_id };
      }
    }
  }
  return {
    fenceFailed,
    reEval,
    perDimensionAvailable: false,
    perDimensionCause:
      "Per-dimension scores are RunEvalScore records on the Run (#792); no HTTP surface reads them at this base, so the scoreboard shows only the eval evidence the fence and Attempt records disclose.",
  };
}

// ---------------------------------------------------------------------------
// Fence bar — verbs through the #794 waiting-NodeRun path only
// ---------------------------------------------------------------------------

export type FenceVerb = "park" | "redirect_rubric" | "redirect_brief" | "redirect_goal" | "accept";

export type FenceVerbAvailability = {
  verb: FenceVerb;
  /** The verb is part of the fence's disclosed decision_request. */
  requested: boolean;
  /** The verb's canonical prerequisites are disclosed and it may be sent. */
  answerable: boolean;
  cause: string;
};

export type FenceBar = {
  fence: FencePause;
  verbs: FenceVerbAvailability[];
};

const VERB_ORDER: FenceVerb[] = ["park", "redirect_rubric", "redirect_brief", "redirect_goal", "accept"];

/**
 * The fence bar projection. Every verb is requested-or-not strictly from the
 * fence's disclosed `decision_request`, and answerable only when the
 * evidence carries what the #794 settlement needs:
 * - park settles through the store's decision ledger (`park_hitl`); that
 *   surface is not mounted at this base, so park stays disabled with its cause.
 * - a redirect must cite the revision its target minted through the canonical
 *   owner (Goal revision / Rubric revision / CreativeBrief version). No mint
 *   surface is mounted at this base, so a redirect the evidence cannot back
 *   stays disabled — citing an unminted revision would forge the decision.
 * - accept requires the refine fence's disclosed accept proposal AND a
 *   completed re-evaluation Attempt the run evidence lists; the answer then
 *   cites that exact Attempt through POST /v1/hitl/{run_id}/{node_id}/answer.
 */
export function deriveFenceBar(evidence: LoopRunEvidence, fence: FencePause): FenceBar {
  const requested = new Set(parseDecisionRequest(fence.payload));
  // A refine fence discloses its accept as a `proposal` rather than in
  // `decision_request` — the pause carries the proposed artifact and the
  // decision it waits on. Either disclosure makes the verb requested.
  if (fence.payload.proposal === "accept") requested.add("accept");
  const scoreboard = deriveScoreboard(evidence, fence);
  const failed = scoreboard.fenceFailed.length > 0;
  const proposal = fence.payload.proposal === "accept";

  const verbs: FenceVerbAvailability[] = VERB_ORDER.map((verb) => {
    const isRequested = requested.has(verb);
    if (!isRequested) {
      return { verb, requested: false, answerable: false, cause: "Not part of this fence's disclosed decision_request." };
    }
    if (verb === "park") {
      return {
        verb,
        requested: true,
        answerable: false,
        cause:
          "Park settles through the fence decision ledger (store park verb); that surface is not mounted at this base, so park stays disabled instead of pausing outside the #794 path.",
      };
    }
    if (verb.startsWith("redirect_")) {
      return {
        verb,
        requested: true,
        answerable: false,
        cause:
          "A redirect must cite the revision its target minted through the canonical owner; no mint surface is mounted at this base, so the verb stays disabled rather than cite a revision nobody minted.",
      };
    }
    // accept
    if (!proposal) {
      return {
        verb,
        requested: true,
        answerable: false,
        cause: "This fence has not disclosed an accept proposal; the accept verb needs the refine fence's proposed artifact.",
      };
    }
    if (!scoreboard.reEval) {
      return {
        verb,
        requested: true,
        answerable: false,
        cause:
          "Accept cites the completed re-evaluation Attempt of the parked NodeRun; the run evidence lists none, so accept stays disabled until that Attempt exists.",
      };
    }
    return {
      verb,
      requested: true,
      answerable: true,
      cause: failed
        ? "Accept overrides the failing gate; a recorded rationale is required."
        : "Accept closes the fence citing the re-evaluation Attempt.",
    };
  });

  return { fence, verbs };
}

/**
 * Build the fence answer payload for one verb, or null when the verb must not
 * be sent. The payload keys are exactly the ones the loop nodes read from
 * their HITL answer on resume (`decision`, the cited revisions, the cited
 * re-evaluation Attempt, and the recorded reason) — the same shape the
 * canonical fence path consumes. Rationale is required, non-empty, whenever
 * the fence discloses failed dimensions: accepting over a failing gate
 * without recorded rationale is refused by the fence contract itself.
 */
export function fenceAnswerPayload(
  verb: FenceVerb,
  fence: FencePause,
  reEvalAttemptId: string | null,
  rationale: string,
): JsonRecord | null {
  if (verb !== "accept") return null;
  if (fence.payload.proposal !== "accept") return null;
  if (!reEvalAttemptId) return null;
  const failedDimensions = asStringList(fence.payload.failed_dimensions);
  const reason = rationale.trim();
  if (failedDimensions.length > 0 && !reason) return null;
  const payload: JsonRecord = {
    decision: "accept",
    rubric_id: asString(fence.payload.rubric_id) ?? "",
    rubric_revision: fence.payload.rubric_revision,
    re_eval_attempt_id: reEvalAttemptId,
    reason,
  };
  const rubricId = asString(fence.payload.rubric_id);
  const revision = fence.payload.rubric_revision;
  if (!rubricId || typeof revision !== "number") return null;
  return payload;
}

// ---------------------------------------------------------------------------
// Lineage — artifact → Attempt → NodeRun → Run → Graph → Rubric → Goal
// ---------------------------------------------------------------------------

export type LineageHop = {
  label: string;
  id: string;
  detail: string | null;
  /** The canonical surface the hop was read from. */
  source: string;
};

export function deriveLineage(evidence: LoopRunEvidence, fence: FencePause | null): LineageHop[] {
  const hops: LineageHop[] = [];
  const rows = [...(evidence.node_runs ?? [])].sort((a, b) => a.ordinal - b.ordinal);
  for (const row of rows) {
    for (const attempt of row.attempts ?? []) {
      hops.push({
        label: `Attempt ${attempt.ordinal}`,
        id: attempt.attempt_id,
        detail: `of node run ${row.node_run_id} (${row.node_id})`,
        source: "GET /v1/dag-runs/{run_id} execution evidence",
      });
    }
    hops.push({
      label: `NodeRun ${row.ordinal}`,
      id: row.node_run_id,
      detail: `${row.node_id} · ${row.status}`,
      source: "GET /v1/dag-runs/{run_id} execution evidence",
    });
  }
  hops.push({
    label: "Run",
    id: evidence.id,
    detail: evidence.status ? `status ${evidence.status}` : null,
    source: "GET /v1/dag-runs/{run_id}",
  });
  if (evidence.dag_id) {
    hops.push({
      label: "Graph",
      id: evidence.dag_id,
      detail: "source template of the Run's Graph snapshot",
      source: "GET /v1/dag-runs/{run_id}",
    });
  }
  if (fence && asString(fence.payload.rubric_id)) {
    hops.push({
      label: "Rubric revision",
      id: `${String(fence.payload.rubric_id)} @ r${String(fence.payload.rubric_revision ?? "?")}`,
      detail: fence.payload.fence_point ? `named by the ${String(fence.payload.fence_point)} fence payload` : null,
      source: "GET /v1/hitl/{run_id}/{node_id}",
    });
  }
  const goal = evidence.goal_context ?? null;
  if (goal) {
    hops.push({
      label: "Goal revision",
      id: `${goal.goal_id} @ r${goal.goal_revision}`,
      detail: "the Goal binding the Run was admitted under",
      source: "GET /v1/dag-runs/{run_id}",
    });
  }
  return hops;
}

// ---------------------------------------------------------------------------
// Pack viewers — ProductSpec / GameLoop / BookPages, fail closed
// ---------------------------------------------------------------------------

export type JudgedArtifact = JsonRecord & { artifact_kind: string };

export type PackArtifactView =
  | { kind: "product_spec"; job: string; metrics: string[]; surfaces: string[]; nonGoals: string[]; claims: { text: string; evidence: string | null }[] }
  | { kind: "game_loop"; verb: string; loop: string; session: string; fail: string; feel: string[] }
  | { kind: "book_pages"; spreads: { n: number; text: string; art: string; turn: boolean }[] }
  | { kind: "unknown"; artifactKind: string; cause: string }
  | { kind: "malformed"; cause: string };

/**
 * Project one disclosed artifact object into its pack viewer shape.
 *
 * The kind must be one of the judged payload kinds the shipped packs declare
 * (#985); anything else fails closed with the refusal named — an unknown kind
 * renders as an explicit refusal, never as a blank canvas. Required fields
 * are required: a payload missing one is `malformed`, also fail-closed.
 * `book_pages` spreads must arrive ordered 1..N without gaps or repeats, the
 * same order contract the payload schema enforces server-side.
 */
export function packArtifactView(artifact: unknown): PackArtifactView {
  if (!isJsonRecord(artifact)) {
    return { kind: "malformed", cause: "The disclosed artifact is not an object; refusing to render a canvas for it." };
  }
  const kind = asString(artifact.artifact_kind);
  if (!kind) {
    return { kind: "malformed", cause: "The disclosed artifact names no artifact_kind; refusing to guess a viewer." };
  }
  if (kind === "product_spec") {
    const job = asString(artifact.job);
    const metrics = asStringList(artifact.metrics);
    const surfaces = asStringList(artifact.surfaces);
    const nonGoals = asStringList(artifact.non_goals);
    if (!job || metrics.length === 0 || surfaces.length === 0 || nonGoals.length === 0) {
      return { kind: "malformed", cause: "product_spec payload is missing required fields (job, metrics, surfaces, non_goals); fail closed." };
    }
    const claims = Array.isArray(artifact.claims)
      ? artifact.claims
          .filter(isJsonRecord)
          .map((claim) => ({
            text: asString(claim.text) ?? "",
            evidence: asString(claim.evidence),
          }))
          .filter((claim) => claim.text)
      : [];
    return { kind: "product_spec", job, metrics, surfaces, nonGoals, claims };
  }
  if (kind === "game_loop") {
    const verb = asString(artifact.verb);
    const loop = asString(artifact.loop);
    const session = asString(artifact.session);
    const fail = asString(artifact.fail);
    const feel = asStringList(artifact.feel);
    if (!verb || !loop || !session || !fail || feel.length === 0) {
      return { kind: "malformed", cause: "game_loop payload is missing required fields (verb, loop, session, fail, feel); fail closed." };
    }
    return { kind: "game_loop", verb, loop, session, fail, feel };
  }
  if (kind === "book_pages") {
    const rawSpreads = Array.isArray(artifact.spreads) ? artifact.spreads : [];
    const spreads = rawSpreads.filter(isJsonRecord).map((spread) => ({
      n: typeof spread.n === "number" ? spread.n : 0,
      text: asString(spread.text) ?? "",
      art: asString(spread.art) ?? "",
      turn: spread.turn === true,
    }));
    const expected = spreads.map((_, index) => index + 1);
    const ordered = spreads.every((spread) => spread.n > 0 && spread.text && spread.art) &&
      spreads.map((spread) => spread.n).every((n, index) => n === expected[index]);
    if (spreads.length === 0 || !ordered) {
      return { kind: "malformed", cause: "book_pages payload must carry ordered spreads numbered 1..N without gaps or repeats; fail closed." };
    }
    return { kind: "book_pages", spreads };
  }
  return {
    kind: "unknown",
    artifactKind: kind,
    cause: `No viewer for artifact kind ${kind}: unknown kinds fail closed instead of rendering a blank canvas.`,
  };
}

/**
 * The judged artifact the disclosed evidence carries, if any. Preference
 * order: the refine fence's proposed artifact (durable pause payload), then
 * the newest NodeRun result payload that names an artifact kind. Both come
 * from canonical responses; nothing is assembled from browser state.
 */
export function extractJudgedArtifact(evidence: LoopRunEvidence, fence: FencePause | null): JudgedArtifact | null {
  if (fence && isJsonRecord(fence.payload.artifact) && asString(fence.payload.artifact.artifact_kind)) {
    return fence.payload.artifact as JudgedArtifact;
  }
  const rows = [...(evidence.node_runs ?? [])].sort((a, b) => b.ordinal - a.ordinal);
  for (const row of rows) {
    const payload = nodeRunPayload(row);
    const artifact = payload?.artifact;
    if (isJsonRecord(artifact) && asString(artifact.artifact_kind)) {
      return artifact as JudgedArtifact;
    }
  }
  return null;
}

// ---------------------------------------------------------------------------
// Time travel (#1615) — pure projection of the canonical time-travel answers
// ---------------------------------------------------------------------------
//
// The timeline is keyed by the Run's durable event sequence exactly as
// `GET /v1/dag-runs/{run_id}/time-travel` discloses it; the inspect view is
// `GET /v1/dag-runs/{run_id}/time-travel/{n}` (the #1612 load). This module
// only parses and derives — it fetches nothing, mutates nothing, and keeps
// no snapshot: every position is re-read from the canonical API, and the
// browser never becomes a store of loop state.

/** One recorded event position of the Run's durable state timeline. */
export type TimeTravelEpoch = {
  sequence: number;
  state_hash: string;
  // The Graph revision the epoch was recorded against (the backend always
  // discloses it): a timeline whose epochs stopped carrying it must not
  // quietly render, or the sequence keys could silently diverge from the
  // Graph the inspection would load.
  graph_snapshot_hash: string;
  recorded_at: string | null;
  commit_sequence: number | null;
  checkpoint_sequence: number | null;
};

/** A fence decision as a first-class timeline row, from the durable answer. */
export type TimeTravelFenceDecision = {
  node_id: string;
  decision: string;
  answered_at: string | null;
  rubric_id: string | null;
  rubric_revision: number | null;
  reason: string | null;
};

/** The #1612 fork provenance fact a child Run carries. */
export type TimeTravelForkFact = {
  parent_run_id: string;
  source_event_sequence: number;
  reason: string;
  source_state_hash: string | null;
  goal_id: string | null;
  rubric_id: string | null;
};

export type TimeTravelTimeline = {
  run_id: string;
  sequences: TimeTravelEpoch[];
  latest_sequence: number;
  fence_decisions: TimeTravelFenceDecision[];
  fork: TimeTravelForkFact | null;
  cause: string | null;
};

/** One eval-on-Run score row recorded at or before the inspected epoch. */
export type TimeTravelScore = {
  eval_id: string;
  dimension_id: string;
  raw_score: number;
  passed: boolean;
  goal_id: string;
  goal_revision: number;
  rubric_id: string;
  rubric_revision: number;
  node_run_id: string;
  attempt_id: string;
  scored_at: string;
};

export type TimeTravelArtifactRef = {
  key: string;
  artifact_id: string | null;
  record: JsonRecord;
};

export type TimeTravelInspection = {
  run_id: string;
  sequence: number;
  state_hash: string;
  graph_snapshot_hash: string;
  recorded_at: string | null;
  event_count: number;
  goal_context: { goal_id: string; goal_revision: string } | null;
  eval_identity: { goal_id: string; goal_revision: number; rubric_id: string; rubric_revision: number } | null;
  scores: TimeTravelScore[];
  artifact_refs: TimeTravelArtifactRef[];
  fence_decisions: TimeTravelFenceDecision[];
  fork: TimeTravelForkFact | null;
};

function asNumberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function parseFenceDecision(value: unknown): TimeTravelFenceDecision | null {
  if (!isJsonRecord(value)) return null;
  const nodeId = asString(value.node_id);
  const decision = asString(value.decision);
  if (!nodeId || !decision) return null;
  return {
    node_id: nodeId,
    decision,
    answered_at: asString(value.answered_at),
    rubric_id: asString(value.rubric_id),
    rubric_revision: asNumberOrNull(value.rubric_revision),
    reason: asString(value.reason),
  };
}

function parseForkFact(value: unknown): TimeTravelForkFact | null {
  if (!isJsonRecord(value)) return null;
  const parent = asString(value.parent_run_id);
  const sequence = asNumberOrNull(value.source_event_sequence);
  const reason = asString(value.reason);
  if (!parent || sequence === null || !reason) return null;
  return {
    parent_run_id: parent,
    source_event_sequence: sequence,
    reason,
    source_state_hash: asString(value.source_state_hash),
    goal_id: asString(value.goal_id),
    rubric_id: asString(value.rubric_id),
  };
}

/**
 * Parse the timeline answer, fail closed: a malformed response is null (the
 * page names its cause), never a partially invented history.
 */
export function parseTimeTravelTimeline(value: unknown): TimeTravelTimeline | null {
  if (!isJsonRecord(value) || !asString(value.run_id) || !Array.isArray(value.sequences)) return null;
  const sequences: TimeTravelEpoch[] = [];
  for (const item of value.sequences) {
    if (!isJsonRecord(item)) return null;
    const sequence = asNumberOrNull(item.sequence);
    const stateHash = asString(item.state_hash);
    const graphSnapshotHash = asString(item.graph_snapshot_hash);
    if (sequence === null || sequence < 1 || !stateHash || !graphSnapshotHash) return null;
    sequences.push({
      sequence,
      state_hash: stateHash,
      graph_snapshot_hash: graphSnapshotHash,
      recorded_at: asString(item.recorded_at),
      commit_sequence: asNumberOrNull(item.commit_sequence),
      checkpoint_sequence: asNumberOrNull(item.checkpoint_sequence),
    });
  }
  const latest = asNumberOrNull(value.latest_sequence);
  if (latest === null) return null;
  const decisions: TimeTravelFenceDecision[] = [];
  for (const item of Array.isArray(value.fence_decisions) ? value.fence_decisions : []) {
    const parsed = parseFenceDecision(item);
    if (parsed) decisions.push(parsed);
  }
  return {
    run_id: String(value.run_id),
    sequences,
    latest_sequence: latest,
    fence_decisions: decisions,
    fork: parseForkFact(value.fork),
    cause: asString(value.cause),
  };
}

/** Parse the inspect-at-N answer, fail closed on a malformed projection. */
export function parseTimeTravelInspection(value: unknown): TimeTravelInspection | null {
  if (!isJsonRecord(value) || !asString(value.run_id)) return null;
  const sequence = asNumberOrNull(value.sequence);
  const stateHash = asString(value.state_hash);
  const graphSnapshotHash = asString(value.graph_snapshot_hash);
  const eventCount = asNumberOrNull(value.event_count);
  if (sequence === null || sequence < 1 || !stateHash || !graphSnapshotHash || eventCount === null) return null;
  const scores: TimeTravelScore[] = [];
  for (const item of Array.isArray(value.scores) ? value.scores : []) {
    if (!isJsonRecord(item)) return null;
    const evalId = asString(item.eval_id);
    const dimension = asString(item.dimension_id);
    const raw = asNumberOrNull(item.raw_score);
    const goalRevision = asNumberOrNull(item.goal_revision);
    const rubricRevision = asNumberOrNull(item.rubric_revision);
    if (!evalId || !dimension || raw === null || goalRevision === null || rubricRevision === null) return null;
    scores.push({
      eval_id: evalId,
      dimension_id: dimension,
      raw_score: raw,
      passed: item.passed === true,
      goal_id: asString(item.goal_id) ?? "",
      goal_revision: goalRevision,
      rubric_id: asString(item.rubric_id) ?? "",
      rubric_revision: rubricRevision,
      node_run_id: asString(item.node_run_id) ?? "",
      attempt_id: asString(item.attempt_id) ?? "",
      scored_at: asString(item.scored_at) ?? "",
    });
  }
  const refs: TimeTravelArtifactRef[] = [];
  for (const item of Array.isArray(value.artifact_refs) ? value.artifact_refs : []) {
    if (!isJsonRecord(item)) return null;
    const key = asString(item.key);
    if (!key || !isJsonRecord(item.record)) return null;
    refs.push({ key, artifact_id: asString(item.artifact_id), record: item.record });
  }
  const decisions: TimeTravelFenceDecision[] = [];
  for (const item of Array.isArray(value.fence_decisions) ? value.fence_decisions : []) {
    const parsed = parseFenceDecision(item);
    if (parsed) decisions.push(parsed);
  }
  const goalContext = isJsonRecord(value.goal_context) && asString(value.goal_context.goal_id)
    ? { goal_id: String(value.goal_context.goal_id), goal_revision: asString(value.goal_context.goal_revision) ?? "" }
    : null;
  const evalIdentity = isJsonRecord(value.eval_identity)
    && asString(value.eval_identity.goal_id) && asString(value.eval_identity.rubric_id)
    && asNumberOrNull(value.eval_identity.goal_revision) !== null
    && asNumberOrNull(value.eval_identity.rubric_revision) !== null
    ? {
        goal_id: String(value.eval_identity.goal_id),
        goal_revision: Number(value.eval_identity.goal_revision),
        rubric_id: String(value.eval_identity.rubric_id),
        rubric_revision: Number(value.eval_identity.rubric_revision),
      }
    : null;
  return {
    run_id: String(value.run_id),
    sequence,
    state_hash: stateHash,
    graph_snapshot_hash: graphSnapshotHash,
    recorded_at: asString(value.recorded_at),
    event_count: eventCount,
    goal_context: goalContext,
    eval_identity: evalIdentity,
    scores,
    artifact_refs: refs,
    fence_decisions: decisions,
    fork: parseForkFact(value.fork),
  };
}

/** One timeline row: an event position, or a fence decision placed against it. */
export type TimeTravelRow =
  | { kind: "epoch"; sequence: number; epoch: TimeTravelEpoch }
  | { kind: "fence"; sequence: number | null; decision: TimeTravelFenceDecision };

/**
 * Derive the lineage timeline rows keyed by event sequence. Fence decisions
 * are first-class rows, not chat bubbles: each is placed immediately after
 * the last epoch recorded at or before its answered_at — the state the
 * decision was answered against — purely from the disclosed timestamps. A
 * decision with no disclosed time lands after the final epoch, marked as
 * such by its null sequence; nothing is invented to place it.
 */
export function deriveTimeTravelRows(timeline: TimeTravelTimeline): TimeTravelRow[] {
  const epochs = [...timeline.sequences].sort((a, b) => a.sequence - b.sequence);
  const timed = timeline.fence_decisions
    .filter((decision) => decision.answered_at)
    .sort((a, b) =>
      (a.answered_at ?? "").localeCompare(b.answered_at ?? "") || a.node_id.localeCompare(b.node_id),
    );
  const untimed = timeline.fence_decisions.filter((decision) => !decision.answered_at);
  const rows: TimeTravelRow[] = [];
  for (let i = 0; i < epochs.length; i++) {
    const epoch = epochs[i];
    rows.push({ kind: "epoch", sequence: epoch.sequence, epoch });
    if (epoch.recorded_at) {
      let next = i + 1;
      while (next < epochs.length && !epochs[next].recorded_at) next++;
      const nextRecordedAt = epochs[next]?.recorded_at ?? null;
      // Anchor to this epoch iff it is the last one recorded at or before the
      // answer: answered_at >= this epoch's recorded_at and, when a later
      // epoch exists, still before that epoch's recorded_at.
      while (timed.length > 0) {
        const answeredAt = timed[0].answered_at ?? "";
        if (
          answeredAt >= epoch.recorded_at &&
          (nextRecordedAt === null || answeredAt < nextRecordedAt)
        ) {
          rows.push({ kind: "fence", sequence: epoch.sequence, decision: timed.shift()! });
        } else {
          break;
        }
      }
    }
  }
  for (const decision of [...timed, ...untimed]) {
    rows.push({ kind: "fence", sequence: null, decision });
  }
  return rows;
}

/**
 * The fork request payload, or null when the reason is blank. A fork without
 * a recorded reason is refused here before any call — the reason is the
 * durable answer to "why does this variant exist?", not optional chrome.
 */
export function forkReasonPayload(reason: string): { reason: string } | null {
  const trimmed = reason.trim();
  if (!trimmed) return null;
  return { reason: trimmed };
}
