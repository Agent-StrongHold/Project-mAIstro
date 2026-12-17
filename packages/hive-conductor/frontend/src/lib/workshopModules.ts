/** Layer 3 — Composable Workshop Module Contracts & Declarative View DSL
 * (Slice 1D, ADR-121626-c306 / SPEC-121626-52fd, aligning with #2861 & #2881).
 *
 * Core invariants enforced here:
 *   1. Every Workshop module declares allowlisted canonical bindings only
 *      (`ALLOWLISTED_BINDINGS`) and ALL 4 required trust fields
 *      (`actor`, `tier`, `wait_age`, `origin`).
 *   2. Explicit soft-dependency invariant: every module renders gracefully
 *      standalone when zero sibling modules are mounted. Missing siblings
 *      never block execution or canonical HITL gate settlement.
 *   3. Declarative View layouts are versioned (`schemaVersion: 1`) and
 *      validated fail-closed across all four viewport breakpoints
 *      (`wide`, `laptop`, `tablet`, `phone`), enforcing single-column
 *      stacking on phones so no module overlaps or overflows.
 */

import {
  ALLOWLISTED_BINDINGS,
  REQUIRED_TRUST_FIELDS,
} from "./viewTemplates.ts";
import type {
  CanonicalBacklogStatus,
  CanonicalBinding,
  RequiredTrustField,
} from "./viewTemplates.ts";
import type { AssistPreferences } from "./assist.ts";
import type { AttentionItem } from "./attention.ts";
import type {
  ApplyRunHunksRequest,
  ApplyRunHunksResponse,
  HunkDecisionInput,
  RunEvidenceBundle,
  WorkshopAutoActionRule,
  WorkshopLibraryStatusResponse,
  WorkshopRetroRecord,
  WorkshopStreamState,
} from "./workshopStream.ts";

export const PHASE1_WORKSHOP_MODULE_IDS = [
  "fleet-board",
  "lane-panel",
  "diff-review",
  "gate-queue",
  "attention-inbox",
] as const;

export const PHASE2_WORKSHOP_MODULE_IDS = [
  "kanban",
  "command-thread",
  "graph-canvas",
  "library",
] as const;

export const ALL_WORKSHOP_MODULE_IDS = [
  ...PHASE1_WORKSHOP_MODULE_IDS,
  ...PHASE2_WORKSHOP_MODULE_IDS,
] as const;

export type Phase1WorkshopModuleId = (typeof PHASE1_WORKSHOP_MODULE_IDS)[number];
export type Phase2WorkshopModuleId = (typeof PHASE2_WORKSHOP_MODULE_IDS)[number];
export type WorkshopModuleId = (typeof ALL_WORKSHOP_MODULE_IDS)[number];

export type WorkshopModulePhase = 1 | 2;

export const WORKSHOP_MODULE_REGIONS = [
  "primary",
  "secondary",
  "sidebar",
  "rail",
  "drawer",
  "footer",
] as const;

export type WorkshopModuleRegion = (typeof WORKSHOP_MODULE_REGIONS)[number];

export const WORKSHOP_VIEWPORT_BREAKPOINTS = [
  "wide",
  "laptop",
  "tablet",
  "phone",
] as const;

export type WorkshopViewportBreakpoint = (typeof WORKSHOP_VIEWPORT_BREAKPOINTS)[number];

export type WorkshopHostSurface = "home" | "project" | "inspector" | "dialog" | "editor";

export const WORKSHOP_VIEW_LAYOUT_SCHEMA_VERSION = 1 as const;
export const MAX_VIEW_LAYOUT_SLOTS = 48;

export type WorkshopModuleContract = {
  id: WorkshopModuleId;
  phase: WorkshopModulePhase;
  name: string;
  plainName: string;
  description: string;
  requiredBindings: readonly CanonicalBinding[];
  optionalBindings: readonly CanonicalBinding[];
  softDependencies: readonly WorkshopModuleId[];
  requiredTrustFields: readonly RequiredTrustField[];
  defaultRegion: WorkshopModuleRegion;
  hostSurfaces: readonly WorkshopHostSurface[];
  /** Soft-dependency invariant: every Workshop module works standalone. */
  standaloneSafe: true;
};

export const WORKSHOP_MODULE_CONTRACTS: readonly WorkshopModuleContract[] = [
  {
    id: "fleet-board",
    phase: 1,
    name: "Fleet Board",
    plainName: "Active Workers",
    description:
      "Live specialist runs, phase & repair-cycle pills, heartbeat freshness, ModelPack trust badges, and honest cost telemetry.",
    requiredBindings: ["workspace", "run_stream"],
    optionalBindings: ["quota_pace", "verification_verdict"],
    softDependencies: ["lane-panel", "diff-review"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "primary",
    hostSurfaces: ["home", "project"],
    standaloneSafe: true,
  },
  {
    id: "lane-panel",
    phase: 1,
    name: "Lane Panel",
    plainName: "Worker Detail",
    description:
      "Focused specialist Attempt log, lease heartbeat status, Attempt Retrospective timeline (Agent vs System Mined), steer hook, and lock-free evidence export.",
    requiredBindings: ["workspace", "run_stream", "attempt_retro"],
    optionalBindings: ["verification_verdict"],
    softDependencies: ["fleet-board", "diff-review"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "secondary",
    hostSurfaces: ["home", "project", "inspector"],
    standaloneSafe: true,
  },
  {
    id: "diff-review",
    phase: 1,
    name: "Diff Review",
    plainName: "Verification & Changes",
    description:
      "Independent Verification Card with verdict badge, re-derived @AC-n refs, tree_digest tamper check, secondary verify lanes, and per-hunk review seam.",
    requiredBindings: ["workspace", "verification_verdict"],
    optionalBindings: ["run_stream", "attempt_retro"],
    softDependencies: ["fleet-board", "lane-panel", "gate-queue"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "secondary",
    hostSurfaces: ["home", "project", "inspector", "editor"],
    standaloneSafe: true,
  },
  {
    id: "gate-queue",
    phase: 1,
    name: "Gate Queue",
    plainName: "Needs Your OK",
    description:
      "CodeSaber-style Needs-you queue for HITL pauses, Builders repair-budget exhaustion, and stacked dependent-Run decisions via canonical settlement doors.",
    requiredBindings: ["workspace", "attention_item", "hitl_pause"],
    optionalBindings: ["run_stream", "capability_approval"],
    softDependencies: ["fleet-board", "diff-review"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "sidebar",
    hostSurfaces: ["home", "project", "dialog"],
    standaloneSafe: true,
  },
  {
    id: "attention-inbox",
    phase: 1,
    name: "Attention Inbox",
    plainName: "Important Updates",
    description:
      "Cross-cutting standalone fallback projecting urgent gates, real deadlines, stale or unreconciled worker alerts, and active run summaries.",
    requiredBindings: ["workspace", "attention_item"],
    optionalBindings: ["run_stream", "hitl_pause", "capability_approval"],
    softDependencies: [],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "rail",
    hostSurfaces: ["home", "project"],
    standaloneSafe: true,
  },
  // Phase 2 registry metadata (implemented in Slice 2G).
  {
    id: "kanban",
    phase: 2,
    name: "Kanban Board",
    plainName: "Work Columns",
    description:
      "Canonical status columns with WIP limits, WorkCampaign narrowing, Discovery Proposals, Hold badges, and Event Bus auto-actions.",
    requiredBindings: ["workspace", "backlog_item"],
    optionalBindings: ["goal", "run_stream"],
    softDependencies: ["fleet-board", "gate-queue"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "primary",
    hostSurfaces: ["home", "project"],
    standaloneSafe: true,
  },
  {
    id: "command-thread",
    phase: 2,
    name: "Command Thread",
    plainName: "Agent Conversation",
    description:
      "Workspace Agent thread with routing, ModelPack, shadow-price, and context-weight transparency.",
    requiredBindings: ["workspace"],
    optionalBindings: ["run_stream", "attempt_retro", "quota_pace"],
    softDependencies: ["fleet-board", "lane-panel"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "sidebar",
    hostSurfaces: ["home", "project"],
    standaloneSafe: true,
  },
  {
    id: "graph-canvas",
    phase: 2,
    name: "Graph Canvas",
    plainName: "Workflow Map",
    description:
      "Optional zoomable overview of any BuildersDAG or ADR-062 GraphConfig updated live from the shared run stream.",
    requiredBindings: ["workspace", "run_stream"],
    optionalBindings: ["verification_verdict"],
    softDependencies: ["fleet-board", "lane-panel"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "primary",
    hostSurfaces: ["home", "project", "inspector"],
    standaloneSafe: true,
  },
  {
    id: "library",
    phase: 2,
    name: "Library",
    plainName: "Packs & Add-ons",
    description:
      "Opt-in persona starter Template Packs, connectors, ModelPack trust tiers, and activation-proof status.",
    requiredBindings: ["workspace"],
    optionalBindings: ["quota_pace"],
    softDependencies: [],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    defaultRegion: "drawer",
    hostSurfaces: ["home", "dialog"],
    standaloneSafe: true,
  },
];

const ALL_MODULE_ID_SET: ReadonlySet<string> = new Set(ALL_WORKSHOP_MODULE_IDS);
const PHASE1_MODULE_ID_SET: ReadonlySet<string> = new Set(PHASE1_WORKSHOP_MODULE_IDS);
const ALLOWLIST_BINDING_SET: ReadonlySet<string> = new Set(ALLOWLISTED_BINDINGS);
const REGION_SET: ReadonlySet<string> = new Set(WORKSHOP_MODULE_REGIONS);
const BREAKPOINT_SET: ReadonlySet<string> = new Set(WORKSHOP_VIEWPORT_BREAKPOINTS);

export function isWorkshopModuleId(value: unknown): value is WorkshopModuleId {
  return typeof value === "string" && ALL_MODULE_ID_SET.has(value);
}

export function isPhase1WorkshopModuleId(value: unknown): value is Phase1WorkshopModuleId {
  return typeof value === "string" && PHASE1_MODULE_ID_SET.has(value);
}

export function getWorkshopModuleContract(id: string): WorkshopModuleContract | null {
  return WORKSHOP_MODULE_CONTRACTS.find((m) => m.id === id) ?? null;
}

export function listWorkshopModules(phase?: WorkshopModulePhase): readonly WorkshopModuleContract[] {
  if (phase === undefined) return WORKSHOP_MODULE_CONTRACTS;
  return WORKSHOP_MODULE_CONTRACTS.filter((m) => m.phase === phase);
}

export function validateWorkshopModuleContract(
  contract: WorkshopModuleContract,
): { ok: true } | { ok: false; errors: string[] } {
  const errors: string[] = [];

  if (!isWorkshopModuleId(contract.id)) {
    errors.push(`Module id "${String(contract.id)}" is not allowlisted.`);
  }
  if (!contract.standaloneSafe) {
    errors.push(`Module "${contract.id}" must uphold standaloneSafe soft-dependency invariant.`);
  }
  for (const field of REQUIRED_TRUST_FIELDS) {
    if (!contract.requiredTrustFields.includes(field)) {
      errors.push(`Module "${contract.id}" must declare required trust field "${field}".`);
    }
  }
  for (const binding of [...contract.requiredBindings, ...contract.optionalBindings]) {
    if (!ALLOWLIST_BINDING_SET.has(binding)) {
      errors.push(`Module "${contract.id}" requests non-allowlisted binding "${binding}".`);
    }
  }
  if (!REGION_SET.has(contract.defaultRegion)) {
    errors.push(`Module "${contract.id}" uses invalid defaultRegion "${String(contract.defaultRegion)}".`);
  }
  for (const dep of contract.softDependencies) {
    if (!ALL_MODULE_ID_SET.has(dep)) {
      errors.push(`Module "${contract.id}" references unknown soft dependency "${String(dep)}".`);
    }
    if (dep === contract.id) {
      errors.push(`Module "${contract.id}" cannot declare itself as a soft dependency.`);
    }
  }

  return errors.length === 0 ? { ok: true } : { ok: false, errors };
}

export type SoftDependencyReport = {
  moduleId: WorkshopModuleId;
  presentSiblings: WorkshopModuleId[];
  absentSiblings: WorkshopModuleId[];
  mode: "linked" | "standalone";
  canRender: true;
};

/** Evaluate soft-dependency status for one module against mounted sibling modules.
 *  Always returns `canRender: true` because Workshop modules never hard-depend on siblings. */
export function evaluateSoftDependencies(
  moduleId: WorkshopModuleId,
  mountedModuleIds: readonly WorkshopModuleId[] = [],
): SoftDependencyReport {
  const contract = getWorkshopModuleContract(moduleId);
  const mountedSet = new Set(mountedModuleIds);
  const deps = contract?.softDependencies ?? [];
  const presentSiblings: WorkshopModuleId[] = [];
  const absentSiblings: WorkshopModuleId[] = [];

  for (const dep of deps) {
    if (mountedSet.has(dep)) {
      presentSiblings.push(dep);
    } else {
      absentSiblings.push(dep);
    }
  }

  return {
    moduleId,
    presentSiblings,
    absentSiblings,
    mode: presentSiblings.length > 0 ? "linked" : "standalone",
    canRender: true,
  };
}

/* ── Versioned Declarative View DSL Schema ──────────────────────────────── */

export type WorkshopLayoutSlot = {
  slotId: string;
  moduleId: WorkshopModuleId;
  region: WorkshopModuleRegion;
  colSpan?: number;
  pinned?: boolean;
  collapsible?: boolean;
  minWidthPx?: number;
};

export type WorkshopResponsiveRule = {
  breakpoint: WorkshopViewportBreakpoint;
  columns: number;
  stackRegions?: readonly WorkshopModuleRegion[];
  hiddenRegions?: readonly WorkshopModuleRegion[];
};

export type WorkshopViewLayoutSchema = {
  schemaVersion: typeof WORKSHOP_VIEW_LAYOUT_SCHEMA_VERSION;
  layoutId: string;
  title: string;
  slots: readonly WorkshopLayoutSlot[];
  responsive: readonly WorkshopResponsiveRule[];
};

export const DEFAULT_RESPONSIVE_RULES: readonly WorkshopResponsiveRule[] = [
  { breakpoint: "wide", columns: 12 },
  { breakpoint: "laptop", columns: 12, stackRegions: ["rail"] },
  { breakpoint: "tablet", columns: 6, stackRegions: ["sidebar", "rail"] },
  {
    breakpoint: "phone",
    columns: 1,
    stackRegions: ["primary", "secondary", "sidebar", "rail", "footer"],
  },
];

export function validateViewLayout(
  candidate: unknown,
): { ok: true; layout: WorkshopViewLayoutSchema } | { ok: false; errors: string[] } {
  const errors: string[] = [];
  if (!candidate || typeof candidate !== "object") {
    return { ok: false, errors: ["View layout must be a non-null object."] };
  }

  const raw = candidate as Partial<WorkshopViewLayoutSchema>;
  if (raw.schemaVersion !== WORKSHOP_VIEW_LAYOUT_SCHEMA_VERSION) {
    errors.push(
      `Unsupported schemaVersion "${String(raw.schemaVersion)}" (expected ${WORKSHOP_VIEW_LAYOUT_SCHEMA_VERSION}).`,
    );
  }
  if (typeof raw.layoutId !== "string" || !raw.layoutId.trim()) {
    errors.push("layoutId must be a non-empty string.");
  }
  if (typeof raw.title !== "string" || !raw.title.trim()) {
    errors.push("title must be a non-empty string.");
  }

  if (!Array.isArray(raw.slots) || raw.slots.length === 0) {
    errors.push("slots must be a non-empty array.");
  } else {
    if (raw.slots.length > MAX_VIEW_LAYOUT_SLOTS) {
      errors.push(`slots exceeds MAX_VIEW_LAYOUT_SLOTS (${MAX_VIEW_LAYOUT_SLOTS}).`);
    }
    const seenSlots = new Set<string>();
    for (let i = 0; i < raw.slots.length; i++) {
      const slot = raw.slots[i] as Partial<WorkshopLayoutSlot> | null;
      if (!slot || typeof slot !== "object") {
        errors.push(`slots[${i}] must be an object.`);
        continue;
      }
      if (typeof slot.slotId !== "string" || !slot.slotId.trim()) {
        errors.push(`slots[${i}].slotId must be a non-empty string.`);
      } else if (seenSlots.has(slot.slotId)) {
        errors.push(`Duplicate slotId "${slot.slotId}".`);
      } else {
        seenSlots.add(slot.slotId);
      }
      if (!isWorkshopModuleId(slot.moduleId)) {
        errors.push(`slots[${i}].moduleId "${String(slot.moduleId)}" is not an allowlisted module ID.`);
      }
      if (typeof slot.region !== "string" || !REGION_SET.has(slot.region)) {
        errors.push(`slots[${i}].region "${String(slot.region)}" is not a valid region.`);
      }
      if (slot.colSpan !== undefined) {
        if (!Number.isInteger(slot.colSpan) || slot.colSpan < 1 || slot.colSpan > 12) {
          errors.push(`slots[${i}].colSpan must be an integer between 1 and 12.`);
        }
      }
      if (slot.minWidthPx !== undefined) {
        if (typeof slot.minWidthPx !== "number" || !Number.isFinite(slot.minWidthPx) || slot.minWidthPx < 0) {
          errors.push(`slots[${i}].minWidthPx must be a non-negative finite number.`);
        }
      }
    }
  }

  if (!Array.isArray(raw.responsive) || raw.responsive.length === 0) {
    errors.push("responsive must declare viewport rules.");
  } else {
    const seenBps = new Set<string>();
    for (let i = 0; i < raw.responsive.length; i++) {
      const rule = raw.responsive[i] as Partial<WorkshopResponsiveRule> | null;
      if (!rule || typeof rule !== "object") {
        errors.push(`responsive[${i}] must be an object.`);
        continue;
      }
      if (typeof rule.breakpoint !== "string" || !BREAKPOINT_SET.has(rule.breakpoint)) {
        errors.push(`responsive[${i}].breakpoint "${String(rule.breakpoint)}" is invalid.`);
      } else if (seenBps.has(rule.breakpoint)) {
        errors.push(`Duplicate responsive breakpoint "${rule.breakpoint}".`);
      } else {
        seenBps.add(rule.breakpoint);
      }
      if (typeof rule.columns !== "number" || !Number.isInteger(rule.columns) || rule.columns < 1 || rule.columns > 12) {
        errors.push(`responsive[${i}].columns must be an integer between 1 and 12.`);
      } else if (rule.breakpoint === "phone" && rule.columns !== 1) {
        errors.push("Phone responsive rule must use 1 column to prevent overlap or horizontal overflow.");
      }
      for (const region of rule.stackRegions ?? []) {
        if (!REGION_SET.has(region)) {
          errors.push(`responsive[${i}].stackRegions contains invalid region "${String(region)}".`);
        }
      }
      for (const region of rule.hiddenRegions ?? []) {
        if (!REGION_SET.has(region)) {
          errors.push(`responsive[${i}].hiddenRegions contains invalid region "${String(region)}".`);
        }
      }
    }
    for (const requiredBp of WORKSHOP_VIEWPORT_BREAKPOINTS) {
      if (!seenBps.has(requiredBp)) {
        errors.push(`responsive rules must include breakpoint "${requiredBp}".`);
      }
    }
  }

  if (errors.length > 0) {
    return { ok: false, errors };
  }
  return { ok: true, layout: raw as WorkshopViewLayoutSchema };
}

/** Derive recurring cross-attempt consensus lines from Attempt retrospectives. */
export function deriveRetroConsensus(retros: readonly WorkshopRetroRecord[]): string[] {
  const explicit: string[] = [];
  const counts = new Map<string, number>();

  for (const retro of retros) {
    for (const line of retro.consensus ?? []) {
      const trimmed = line.trim();
      if (trimmed && !explicit.includes(trimmed)) {
        explicit.push(trimmed);
      }
    }
    const perRetroSeen = new Set<string>();
    for (const bucket of [retro.what_worked, retro.what_didnt, retro.what_next]) {
      for (const entry of bucket) {
        const normalized = entry.trim();
        if (!normalized || perRetroSeen.has(normalized)) continue;
        perRetroSeen.add(normalized);
        counts.set(normalized, (counts.get(normalized) ?? 0) + 1);
      }
    }
  }

  if (explicit.length > 0) return explicit;
  const repeated: string[] = [];
  for (const [line, count] of counts.entries()) {
    if (count >= 2) {
      repeated.push(`${line} (${count} attempts)`);
    }
  }
  return repeated;
}

/* ── Shared Phase 1 & Phase 2 Module Prop Types (kept in src/lib/ for typed-client ratchet) ── */

export type HunkDecisionKind = HunkDecisionInput;

export type HunkApplyFeedback = {
  kind: "ok" | "error";
  message: string;
};

export type TrunkIncidentActionKind = "pause_affected" | "resume_when_green";

export type FleetBoardModuleProps = {
  workspaceId: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  selectedRunId?: string | null;
  onSelectRun?: (runId: string) => void;
  onTrunkIncidentAction?: (
    signature: string,
    action: TrunkIncidentActionKind,
    affectedRunIds: readonly string[],
  ) => Promise<void> | void;
  mountedModules?: readonly WorkshopModuleId[];
};

export type LanePanelModuleProps = {
  workspaceId: string | null;
  runId?: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  onSteerAttempt?: (runId: string, attemptId: string | null, message: string) => Promise<void> | void;
  onExportEvidence?: (runId: string) => Promise<RunEvidenceBundle>;
  mountedModules?: readonly WorkshopModuleId[];
};

export type DiffReviewModuleProps = {
  workspaceId: string | null;
  runId?: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  onHunkDecision?: (
    runId: string,
    hunkId: string,
    decision: HunkDecisionKind,
    editedDiff?: string,
  ) => Promise<void> | void;
  onApplyHunks?: (
    runId: string,
    payload: ApplyRunHunksRequest,
  ) => Promise<ApplyRunHunksResponse> | ApplyRunHunksResponse;
  mountedModules?: readonly WorkshopModuleId[];
};

export type GateSettlementRequest = {
  sourceKind: string;
  sourceId: string;
  runId: string | null;
  action: string;
  answerHref: string | null;
  cancelHref?: string | null;
  body?: Record<string, unknown>;
  stackAction?: "approve_all" | "approve_prefix" | "approve_node" | "deny";
  targetRunId?: string;
};

export type GateQueueModuleProps = {
  workspaceId: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  attentionItems?: readonly AttentionItem[];
  onSettleGate?: (req: GateSettlementRequest) => Promise<void> | void;
  mountedModules?: readonly WorkshopModuleId[];
};

export type AttentionInboxModuleProps = {
  workspaceId: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  attentionItems?: readonly AttentionItem[];
  onSelectRun?: (runId: string) => void;
  onSettleGate?: (req: GateSettlementRequest) => Promise<void> | void;
  onTrunkIncidentAction?: (
    signature: string,
    action: TrunkIncidentActionKind,
    affectedRunIds: readonly string[],
  ) => Promise<void> | void;
  mountedModules?: readonly WorkshopModuleId[];
};

/* ── Phase 2 Module Prop & Helper Types (Slice 2G) ─────────────────────── */

export type KanbanHoldKind = "dependency_blocked" | "external_pr_overlap" | "surface_overlap";

export type KanbanHoldRecord = {
  kind: KanbanHoldKind;
  reason: string;
  blocking_refs?: readonly string[];
};

export type KanbanDiscoveryProposal = {
  id: string;
  title: string;
  reason: string;
  suggestedStatus?: CanonicalBacklogStatus;
  source?: string;
};

export type WorkCampaignFilter = {
  name?: string;
  milestone?: string;
  tags?: readonly string[];
  budgetCapUsd?: number | null;
  budgetSpentUsd?: number | null;
  protectedAreas?: readonly string[];
};

export type KanbanCardItem = {
  id: string;
  title: string;
  status: CanonicalBacklogStatus;
  priority?: number;
  source?: string;
  risk?: string;
  autonomy_mode?: string;
  pinned?: boolean;
  paused?: boolean;
  blocked_reason?: string | null;
  due_at?: string | null;
  completed_at?: string | null;
  updated_at?: string | null;
  created_at?: string | null;
  milestone?: string | null;
  tags?: readonly string[];
  holds?: readonly KanbanHoldRecord[];
};

export type SevenDayVelocitySummary = {
  completedLast7d: number;
  remainingCount: number;
  ratePerDay: number | null;
  etaDays: number | null;
  etaLabel: string;
};

/** Honest 7-day velocity & ETA from real completion timestamps only (never fabricated). */
export function computeSevenDayVelocity(
  items: readonly KanbanCardItem[],
  nowMs: number = Date.now(),
): SevenDayVelocitySummary {
  const windowStartMs = nowMs - 7 * 24 * 60 * 60 * 1000;
  let completedLast7d = 0;
  let remainingCount = 0;

  for (const item of items) {
    if (item.status === "done") {
      const stamp = item.completed_at ? Date.parse(item.completed_at) : Number.NaN;
      if (!Number.isNaN(stamp) && stamp >= windowStartMs && stamp <= nowMs) {
        completedLast7d += 1;
      }
    } else {
      remainingCount += 1;
    }
  }

  if (completedLast7d === 0) {
    return {
      completedLast7d: 0,
      remainingCount,
      ratePerDay: null,
      etaDays: null,
      etaLabel:
        remainingCount === 0
          ? "All visible items finished"
          : "ETA unknown (0 completions in last 7d)",
    };
  }

  const ratePerDay = completedLast7d / 7;
  const etaDays = remainingCount === 0 ? 0 : Math.ceil(remainingCount / ratePerDay);
  return {
    completedLast7d,
    remainingCount,
    ratePerDay,
    etaDays,
    etaLabel:
      remainingCount === 0
        ? "All visible items finished"
        : `~${etaDays}d at ${ratePerDay.toFixed(1)}/day (${completedLast7d} done in 7d)`,
  };
}

export type KanbanModuleProps = {
  workspaceId: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  items?: readonly KanbanCardItem[];
  wipLimits?: Partial<Record<CanonicalBacklogStatus, number>>;
  autoActions?: readonly WorkshopAutoActionRule[];
  discoveryProposals?: readonly KanbanDiscoveryProposal[];
  campaign?: WorkCampaignFilter | null;
  nowMs?: number;
  onTransitionItem?: (
    item: KanbanCardItem,
    nextStatus: CanonicalBacklogStatus,
  ) => Promise<void> | void;
  onPinProposal?: (proposal: KanbanDiscoveryProposal) => Promise<void> | void;
  onDismissProposal?: (proposalId: string) => Promise<void> | void;
  mountedModules?: readonly WorkshopModuleId[];
};

export type CommandThreadDecision = {
  id: string;
  timestamp: string;
  summary: string;
  actor?: string;
  selectedModelPack?: string | null;
  modelPackTrust?: "verified" | "inferred" | string;
  provider?: string | null;
  shadowPriceUsd?: number | null;
  pressureMultiplier?: number | null;
  graphTemplate?: string | null;
  executionPattern?: string | null;
  promptChars?: number;
  retroBudgetChars?: number;
  maxContextChars?: number;
};

export type CommandThreadModuleProps = {
  workspaceId: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  decisions?: readonly CommandThreadDecision[];
  promptChars?: number;
  retroBudgetChars?: number;
  maxContextChars?: number;
  onSendMessage?: (message: string) => Promise<void> | void;
  mountedModules?: readonly WorkshopModuleId[];
};

export type GraphCanvasNodeSpec = {
  nodeId: string;
  label: string;
  kind?: string;
  status?: string;
  lane?: string;
};

export type GraphCanvasEdgeSpec = {
  from: string;
  to: string;
  label?: string;
};

export type GraphCanvasModuleProps = {
  workspaceId: string | null;
  runId?: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  graphTitle?: string;
  nodes?: readonly GraphCanvasNodeSpec[];
  edges?: readonly GraphCanvasEdgeSpec[];
  onSelectNode?: (nodeId: string) => void;
  mountedModules?: readonly WorkshopModuleId[];
};

export type LibraryModuleProps = {
  workspaceId: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  libraryStatus?: WorkshopLibraryStatusResponse | null;
  installedPackIds?: readonly string[];
  onInstallPack?: (packId: string) => void;
  onUninstallPack?: (packId: string) => void;
  mountedModules?: readonly WorkshopModuleId[];
};

export type WorkshopModuleSlotProps = {
  moduleId: WorkshopModuleId;
  workspaceId: string | null;
  runId?: string | null;
  assist?: AssistPreferences;
  streamState?: WorkshopStreamState;
  attentionItems?: readonly AttentionItem[];
  mountedModules?: readonly WorkshopModuleId[];
  onSelectRun?: (runId: string) => void;
  onSteerAttempt?: (runId: string, attemptId: string | null, message: string) => Promise<void> | void;
  onExportEvidence?: (runId: string) => Promise<RunEvidenceBundle>;
  onHunkDecision?: (
    runId: string,
    hunkId: string,
    decision: HunkDecisionKind,
    editedDiff?: string,
  ) => Promise<void> | void;
  onApplyHunks?: (
    runId: string,
    payload: ApplyRunHunksRequest,
  ) => Promise<ApplyRunHunksResponse> | ApplyRunHunksResponse;
  onSettleGate?: (req: GateSettlementRequest) => Promise<void> | void;
  onTrunkIncidentAction?: (
    signature: string,
    action: TrunkIncidentActionKind,
    affectedRunIds: readonly string[],
  ) => Promise<void> | void;
  kanbanItems?: readonly KanbanCardItem[];
  wipLimits?: Partial<Record<CanonicalBacklogStatus, number>>;
  autoActions?: readonly WorkshopAutoActionRule[];
  discoveryProposals?: readonly KanbanDiscoveryProposal[];
  campaign?: WorkCampaignFilter | null;
  onTransitionItem?: (
    item: KanbanCardItem,
    nextStatus: CanonicalBacklogStatus,
  ) => Promise<void> | void;
  onPinProposal?: (proposal: KanbanDiscoveryProposal) => Promise<void> | void;
  onDismissProposal?: (proposalId: string) => Promise<void> | void;
  commandDecisions?: readonly CommandThreadDecision[];
  onSendMessage?: (message: string) => Promise<void> | void;
  graphTitle?: string;
  graphNodes?: readonly GraphCanvasNodeSpec[];
  graphEdges?: readonly GraphCanvasEdgeSpec[];
  onSelectNode?: (nodeId: string) => void;
  libraryStatus?: WorkshopLibraryStatusResponse | null;
  installedPackIds?: readonly string[];
  onInstallPack?: (packId: string) => void;
  onUninstallPack?: (packId: string) => void;
};
