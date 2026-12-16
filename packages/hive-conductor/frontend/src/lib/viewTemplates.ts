/** Layer 3 — Declarative View template registry & presentation-law helpers
 * (WS-D2, WS-D3, WS-D4, WS-D6).
 *
 * Binding rules enforced here:
 *   1. Every View template declares allowlisted canonical bindings and governed
 *      routes/actions — never arbitrary code or inferred status labels.
 *   2. Every View template declares the 4 required trust fields:
 *      `actor`, `tier`, `wait_age`, `origin`.
 *   3. `stage-board` columns map strictly to canonical backlog statuses
 *      (`todo`, `in_progress`, `blocked`, `done`) and `stage-board` is NEVER
 *      the default view for `know`.
 *   4. `timeline-river` plots items ONLY at real due/completion dates and puts
 *      all undated work on an explicit "Undated siding" rail.
 *   5. `front-page` Pin-and-Agent-fills-gaps keeps user pins fixed in place and
 *      fills ONLY open slots with `"Agent picked"` proposals carrying an
 *      explicit reason.
 */

export type ViewTemplateId =
  | "front-page"
  | "today-list"
  | "stage-board"
  | "timeline-river"
  | "decision-stack"
  | "knowledge-grid"
  | "focused-editor";

export type SpaceKind = "home" | "know" | "do" | "make" | "write" | "build" | "custom";

export type CanonicalActor = "you" | "agent" | "gate" | "system";

export type ApprovalTier = "acts_alone" | "needs_approval" | "urgent";

export type CanonicalBacklogStatus = "todo" | "in_progress" | "blocked" | "done";

export const CANONICAL_BACKLOG_STATUSES = [
  "todo",
  "in_progress",
  "blocked",
  "done",
] as const satisfies readonly CanonicalBacklogStatus[];

export type StageBoardColumn = {
  status: CanonicalBacklogStatus;
  label: string;
  plainLabel: string;
};

export const CANONICAL_STAGE_COLUMNS: readonly StageBoardColumn[] = [
  { status: "todo", label: "Backlog", plainLabel: "Not started yet" },
  { status: "in_progress", label: "In Progress", plainLabel: "Working on it" },
  { status: "blocked", label: "Waiting", plainLabel: "Waiting on someone" },
  { status: "done", label: "Done", plainLabel: "Finished" },
];

export const ALLOWLISTED_BINDINGS = [
  "workspace",
  "home_regions",
  "home_projections",
  "backlog_item",
  "attention_item",
  "goal",
  "memory_entry",
  "note_doc",
  "hitl_pause",
  "capability_approval",
  "run_stream",
  "verification_verdict",
  "attempt_retro",
  "quota_pace",
] as const;

export type CanonicalBinding = (typeof ALLOWLISTED_BINDINGS)[number];

export const REQUIRED_TRUST_FIELDS = ["actor", "tier", "wait_age", "origin"] as const;
export type RequiredTrustField = (typeof REQUIRED_TRUST_FIELDS)[number];

export type ViewTemplateDefinition = {
  id: ViewTemplateId;
  name: string;
  plainName: string;
  shortDescription: string;
  bestFor: string;
  bindings: readonly CanonicalBinding[];
  governedActions: readonly string[];
  requiredTrustFields: readonly RequiredTrustField[];
  /** Space kinds for which this template is disallowed as default (or hidden). */
  disallowedForKinds?: readonly SpaceKind[];
  canonicalColumns?: readonly StageBoardColumn[];
};

export const BUILTIN_VIEW_TEMPLATES: readonly ViewTemplateDefinition[] = [
  {
    id: "front-page",
    name: "Front Page",
    plainName: "Home Board",
    shortDescription:
      "Pinned slots stay fixed; the Agent fills only open slots with a stated reason and Pin / Not this.",
    bestFor: "Home landing",
    bindings: ["home_regions", "home_projections", "attention_item", "backlog_item", "goal"],
    governedActions: ["pin_region", "dismiss_suggestion", "add_region", "open_surface"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
  },
  {
    id: "today-list",
    name: "Today List",
    plainName: "Today's List",
    shortDescription:
      "One calm ordered list of waiting decisions and active work with wait age, tier, and actor.",
    bestFor: "Calm Home alternative or Do",
    bindings: ["attention_item", "backlog_item", "hitl_pause", "capability_approval"],
    governedActions: ["create_backlog_item", "transition_backlog_status", "answer_hitl", "defer_attention"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
  },
  {
    id: "stage-board",
    name: "Stage Board",
    plainName: "Work Columns",
    shortDescription:
      "Canonical status columns only (Backlog, In Progress, Waiting, Done) — never invented columns.",
    bestFor: "Do and Build spaces",
    bindings: ["backlog_item", "goal", "attention_item"],
    governedActions: ["create_backlog_item", "transition_backlog_status"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
    disallowedForKinds: ["know"],
    canonicalColumns: CANONICAL_STAGE_COLUMNS,
  },
  {
    id: "timeline-river",
    name: "Timeline River",
    plainName: "Dates Timeline",
    shortDescription:
      "Plots work only at real due or completion dates; undated work sits on an explicit Undated siding.",
    bestFor: "Goals, planning, and review",
    bindings: ["goal", "backlog_item", "hitl_pause"],
    governedActions: ["assign_due_date", "open_surface"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
  },
  {
    id: "decision-stack",
    name: "Decision Stack",
    plainName: "Decisions",
    shortDescription:
      "Focused card stack on phone and split list on desktop with Policy Gate tier, wait age, and governed Approve / Defer.",
    bestFor: "Approvals and waiting decisions",
    bindings: ["attention_item", "hitl_pause", "capability_approval"],
    governedActions: ["answer_hitl", "resolve_capability_approval", "defer_attention"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
  },
  {
    id: "knowledge-grid",
    name: "Knowledge Grid",
    plainName: "Notes & Research",
    shortDescription:
      "Structured research and memory cards with provenance, namespace filters, and actor attribution.",
    bestFor: "Know space",
    bindings: ["memory_entry", "home_projections"],
    governedActions: ["create_memory_entry", "open_surface"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
  },
  {
    id: "focused-editor",
    name: "Focused Editor",
    plainName: "Writing Page",
    shortDescription:
      "Quiet paper editor for drafting documents with reversible Agent revision proposals.",
    bestFor: "Make and Write spaces",
    bindings: ["note_doc", "home_regions"],
    governedActions: ["save_note_region", "accept_revision", "dismiss_suggestion"],
    requiredTrustFields: REQUIRED_TRUST_FIELDS,
  },
];

const ALLOWLIST_SET: ReadonlySet<string> = new Set(ALLOWLISTED_BINDINGS);
const CANONICAL_STATUS_SET: ReadonlySet<string> = new Set(CANONICAL_BACKLOG_STATUSES);

export function validateBoardColumns(
  columns: readonly { status: string; label: string }[],
): { ok: true } | { ok: false; invalidStatuses: string[] } {
  const invalidStatuses: string[] = [];
  for (const col of columns) {
    if (!CANONICAL_STATUS_SET.has(col.status)) {
      invalidStatuses.push(col.status);
    }
  }
  return invalidStatuses.length === 0 ? { ok: true } : { ok: false, invalidStatuses };
}

export function validateViewTemplate(
  template: ViewTemplateDefinition,
): { ok: true } | { ok: false; errors: string[] } {
  const errors: string[] = [];
  for (const field of REQUIRED_TRUST_FIELDS) {
    if (!template.requiredTrustFields.includes(field)) {
      errors.push(`View template "${template.id}" must display required trust field "${field}".`);
    }
  }
  for (const binding of template.bindings) {
    if (!ALLOWLIST_SET.has(binding)) {
      errors.push(`View template "${template.id}" requests non-allowlisted binding "${binding}".`);
    }
  }
  if (template.canonicalColumns) {
    const colCheck = validateBoardColumns(template.canonicalColumns);
    if (!colCheck.ok) {
      errors.push(
        `View template "${template.id}" uses non-canonical board statuses: ${colCheck.invalidStatuses.join(", ")}.`,
      );
    }
  }
  return errors.length === 0 ? { ok: true } : { ok: false, errors };
}

export function getViewTemplate(id: string): ViewTemplateDefinition | null {
  return BUILTIN_VIEW_TEMPLATES.find((t) => t.id === id) ?? null;
}

export function isViewTemplateId(value: unknown): value is ViewTemplateId {
  return typeof value === "string" && BUILTIN_VIEW_TEMPLATES.some((t) => t.id === value);
}

/** WS-D2 per-space default view mapping. */
export function getDefaultViewForSpaceKind(kind: SpaceKind): ViewTemplateId {
  switch (kind) {
    case "home":
      return "front-page";
    case "know":
      return "knowledge-grid";
    case "do":
    case "build":
      return "stage-board";
    case "make":
    case "write":
      return "focused-editor";
    case "custom":
      return "today-list";
  }
}

export function getSelectableTemplatesForSpaceKind(
  kind: SpaceKind,
): readonly ViewTemplateDefinition[] {
  return BUILTIN_VIEW_TEMPLATES.filter((t) => !t.disallowedForKinds?.includes(kind));
}

/** Presentation law: format wait age honestly from a real ISO timestamp. */
export function formatWaitAge(
  sinceIso: string | null | undefined,
  nowMs: number = Date.now(),
): { label: string; stale: boolean; unknown: boolean; elapsedMs: number } {
  if (!sinceIso) {
    return { label: "Wait time unknown", stale: false, unknown: true, elapsedMs: 0 };
  }
  const parsed = Date.parse(sinceIso);
  if (Number.isNaN(parsed)) {
    return { label: "Wait time unknown", stale: false, unknown: true, elapsedMs: 0 };
  }
  const elapsedMs = Math.max(0, nowMs - parsed);
  const mins = Math.floor(elapsedMs / 60_000);
  const hours = Math.floor(mins / 60);
  const days = Math.floor(hours / 24);
  const stale = elapsedMs >= 8 * 60 * 60 * 1000; // >= 8h matches --age-stale-after: 28800s

  if (mins < 1) return { label: "Waiting <1m", stale: false, unknown: false, elapsedMs };
  if (mins < 60) return { label: `Waiting ${mins}m`, stale, unknown: false, elapsedMs };
  if (hours < 24) {
    const remM = mins % 60;
    return {
      label: remM > 0 ? `Waiting ${hours}h ${remM}m` : `Waiting ${hours}h`,
      stale,
      unknown: false,
      elapsedMs,
    };
  }
  const remH = hours % 24;
  return {
    label: remH > 0 ? `Waiting ${days}d ${remH}h` : `Waiting ${days}d`,
    stale,
    unknown: false,
    elapsedMs,
  };
}

/** Derive Policy Gate approval tier strictly from canonical fields — never
 * claiming the agent chose its own tier. */
export function derivePolicyGateTier(params: {
  autonomyMode?: string | null;
  risk?: string | null;
  attentionClass?: string | null;
  deadlineAt?: string | null;
  nowMs?: number;
}): { tier: ApprovalTier; label: string; plainLabel: string; authorityNote: string } {
  const nowMs = params.nowMs ?? Date.now();
  const hasRealUrgentDeadline =
    typeof params.deadlineAt === "string" &&
    !Number.isNaN(Date.parse(params.deadlineAt)) &&
    Date.parse(params.deadlineAt) - nowMs <= 48 * 60 * 60 * 1000;

  if (params.attentionClass === "severity" || hasRealUrgentDeadline) {
    return {
      tier: "urgent",
      label: "Urgent",
      plainLabel: "Needs you soon",
      authorityNote: "Tier set by Policy Gate from real deadline or severity",
    };
  }
  if (
    params.autonomyMode === "autonomous" &&
    params.risk !== "high" &&
    params.attentionClass !== "blocking"
  ) {
    return {
      tier: "acts_alone",
      label: "Acts alone",
      plainLabel: "Agent handles safely",
      authorityNote: "Tier set by Policy Gate (logged; undoable where reversible)",
    };
  }
  return {
    tier: "needs_approval",
    label: "Needs approval",
    plainLabel: "Waits for your OK",
    authorityNote: "Tier set by Policy Gate — the Agent cannot override this tier",
  };
}

export type TimelineDateCandidate = {
  id: string;
  dueAt?: string | null;
  completedAt?: string | null;
};

export type DatedTimelineItem<T extends TimelineDateCandidate> = T & {
  axisDateIso: string;
  axisDateMs: number;
  axisDateKind: "due" | "completed";
};

/** WS-D6 real-dates-only rule: plot ONLY items carrying a real due or
 * completion ISO date on the time axis; place everything else on the explicit
 * Undated siding rail. Never fabricates a date. */
export function partitionTimelineItems<T extends TimelineDateCandidate>(
  items: readonly T[],
): {
  dated: DatedTimelineItem<T>[];
  undatedSiding: T[];
} {
  const dated: DatedTimelineItem<T>[] = [];
  const undatedSiding: T[] = [];

  for (const item of items) {
    const dueMs = item.dueAt ? Date.parse(item.dueAt) : Number.NaN;
    const completedMs = item.completedAt ? Date.parse(item.completedAt) : Number.NaN;

    if (!Number.isNaN(dueMs) && item.dueAt) {
      dated.push({ ...item, axisDateIso: item.dueAt, axisDateMs: dueMs, axisDateKind: "due" });
    } else if (!Number.isNaN(completedMs) && item.completedAt) {
      dated.push({
        ...item,
        axisDateIso: item.completedAt,
        axisDateMs: completedMs,
        axisDateKind: "completed",
      });
    } else {
      undatedSiding.push(item);
    }
  }

  dated.sort((a, b) => a.axisDateMs - b.axisDateMs || a.id.localeCompare(b.id));
  return { dated, undatedSiding };
}

export type FrontPageSlotResult<T extends { id: string }> =
  | { slotIndex: number; kind: "pinned"; item: T }
  | { slotIndex: number; kind: "agent-picked"; item: T; reason: string }
  | { slotIndex: number; kind: "open" };

/** WS-D4 Pin-and-Agent-fills-gaps algorithm:
 *  - User pins stay strictly locked at their `slotIndex`.
 *  - Agent candidates fill ONLY open slots, skipping pinned ids, dismissed ids,
 *    and any candidate lacking an explicit non-empty reason.
 */
export function resolveFrontPageSlots<T extends { id: string }>(params: {
  slotCount: number;
  pinned: readonly { slotIndex: number; item: T }[];
  agentCandidates: readonly { item: T; reason: string }[];
  dismissedIds: ReadonlySet<string>;
}): FrontPageSlotResult<T>[] {
  const slots: Array<FrontPageSlotResult<T> | null> = Array.from(
    { length: Math.max(1, params.slotCount) },
    () => null,
  );
  const usedIds = new Set<string>();

  for (const pin of params.pinned) {
    if (pin.slotIndex >= 0 && pin.slotIndex < slots.length && slots[pin.slotIndex] === null) {
      slots[pin.slotIndex] = { slotIndex: pin.slotIndex, kind: "pinned", item: pin.item };
      usedIds.add(pin.item.id);
    }
  }

  const eligible = params.agentCandidates.filter(
    (c) =>
      !usedIds.has(c.item.id) &&
      !params.dismissedIds.has(c.item.id) &&
      typeof c.reason === "string" &&
      c.reason.trim().length > 0,
  );

  let cursor = 0;
  return slots.map((existing, slotIndex) => {
    if (existing !== null) return existing;
    while (cursor < eligible.length) {
      const pick = eligible[cursor++];
      if (!usedIds.has(pick.item.id)) {
        usedIds.add(pick.item.id);
        return {
          slotIndex,
          kind: "agent-picked" as const,
          item: pick.item,
          reason: pick.reason.trim(),
        };
      }
    }
    return { slotIndex, kind: "open" as const };
  });
}
