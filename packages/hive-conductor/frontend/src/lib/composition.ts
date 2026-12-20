/** Shared composition runtime wire shapes (#2554). Mirrors the JSON returned
 * by `routes/composition.py` / `services.home_layouts` /
 * `services.composition_modules`. Kept under `lib/` so pages and the shared
 * renderer consume shared types instead of minting hand-typed contracts
 * (typed-client ratchet, same reason as `lib/home.ts`). */

import type { HomeLayout, HomeRegion } from "./home";

/** Which canonical host a composition belongs to. `home` is Workspace-wide;
 * `project` is one canonical Project of that Workspace (#38), optionally
 * addressed to one nested worksurface view (#2806). */
export type CompositionScope = {
  host: "home" | "project";
  workspaceId: string;
  projectId?: string;
  viewId?: string;
};

export type WorksurfaceViewMeta = {
  view_id: string;
  workspace_id: string;
  project_id: string;
  owner_scope: "personal" | "baseline";
  title: string;
  order: number;
  hidden: boolean;
  layout_revision: number;
  updated_at: string;
  created_at: string;
};

export type WorksurfaceBaselineStatus = {
  revision: number;
  updatedAt: string | null;
  adoptedRevision: number;
  hasNewerBaseline: boolean;
};

export type WorksurfaceViewsListing = {
  ok?: boolean;
  view_id?: string;
  workspace_id: string;
  project_id: string;
  owner_scope: "personal" | "baseline";
  revision: number;
  updatedAt: string;
  views: WorksurfaceViewMeta[];
  baseline: WorksurfaceBaselineStatus;
  modules?: CompositionModuleInfo[];
};

export type WorksurfaceViewDetail = {
  view: WorksurfaceViewMeta;
  revision: number;
  updatedAt: string;
  regions: HomeRegion[];
};

export type WorksurfaceBaselineDiff = {
  workspace_id: string;
  project_id: string;
  baselineRevision: number;
  personalRevision: number;
  addedViews: { view_id: string; title: string; order: number; region_count: number }[];
  removedViews: { view_id: string; title: string }[];
  changedViews: { view_id: string; title: string; changes: string[] }[];
  hasChanges: boolean;
  excludedFromBaseline: string[];
};

export type WorksurfaceConflictState = {
  label: string;
  expectedRevision: number;
  serverRevision: number;
  serverRegions: HomeRegion[];
  proposedSummary: string;
  reapply: (nextRevision: number) => Promise<void>;
};

export type WorksurfaceWorkingState = {
  scrollY: number;
  selectedInstanceId: string | null;
};

export type CompositionModuleInfo = {
  module_id: string;
  version: string;
  title: string;
  kind: string;
  resource_types: string[];
  representations: string[];
  config_schema: {
    type: string;
    properties: Record<string, unknown>;
    additionalProperties: boolean;
  };
};

export type WidgetDataStatus = "ok" | "denied" | "unavailable" | "unsupported";

export type WidgetData = {
  instance_id: string;
  workspace_id: string;
  project_id?: string;
  resource_type: string;
  resource_id: string;
  status: WidgetDataStatus;
  reason: string | null;
  data: unknown;
};

export type CompositionWriteResult = HomeLayout & { ok?: boolean };

export type AdaptiveReplaceableSlot = {
  id: string;
  module: string | null;
  adaptiveSlot: number | null;
  title: string;
};

export type AdaptivePlacementProvenance = {
  actorId?: string;
  requestId?: string | null;
  runId?: string | null;
  source?: string;
  module?: string;
};

export type AdaptiveUndoReceipt = {
  token: string;
  placedRegionId: string;
  adaptiveSlot: number;
  afterRevision: number;
};

export type AdaptivePlaceBody = {
  module: string;
  representation?: string;
  config?: Record<string, unknown>;
  resourceType?: string;
  resourceId?: string | null;
  reason?: string;
  replaceRegionId?: string;
  dirtyRegionIds?: string[];
  forceNewSlot?: boolean;
  requestId?: string;
  runId?: string;
  expectedRevision?: number;
  idempotencyKey?: string;
};

export type AdaptivePlaceResult = HomeLayout & {
  ok: boolean;
  outcome: "placed" | "replaced" | "focused_existing";
  placedRegion: HomeRegion | null;
  replacedRegion: HomeRegion | null;
  matchedRegionId: string | null;
  reason: string;
  provenance: AdaptivePlacementProvenance;
  undo: AdaptiveUndoReceipt | null;
};

export type AdaptiveUndoBody = {
  undoToken: string;
  dirtyRegionIds?: string[];
  expectedRevision?: number;
  idempotencyKey?: string;
};

export type AdaptiveUndoResult = HomeLayout & {
  ok: boolean;
  undoToken: string;
  removedRegionId: string;
  restoredRegion: HomeRegion | null;
};

export type AdaptiveSlotsFullDetail = {
  code: "adaptive_slots_full";
  message: string;
  choices: string[];
  replaceable: AdaptiveReplaceableSlot[];
  dirtyBlocked: string[];
  lockedCount: number;
  revision: number;
  regions: HomeRegion[];
};

/** The first-party modules this build's renderer hosts. The backend catalog
 * (`GET /v1/workspaces/{id}/composition/modules`) is the authority; this
 * mirror only decides how to *render* an instance. An instance naming a
 * module that is not here (a newer or older build) renders an honest
 * "module not available" state — never a stand-in widget. */
export const HOSTED_MODULE_LABELS: Record<string, string> = {
  "goal-list": "Goals",
  "goal-card": "Goal",
  "backlog-list": "Backlog",
  "backlog-card": "Backlog item",
  "run-list": "Runs",
  "run-card": "Run",
  "chat-sessions": "Chat",
  "design-surface": "Design",
  "attention-inbox": "Attention",
  note: "Note",
  "github-issues": "GitHub Issues",
  "github-change-inspector": "Change Inspector",
  "github-checks": "GitHub Checks",
};

/** This build's module generation and the representations the renderer
 * hosts, mirroring `composition_modules.VERSION` / `REPRESENTATIONS`. Kept
 * alongside the labels mirror so rendering fails closed on the full stored
 * identity (module, version, representation), not the id alone. */
export type WidgetRepresentation = "compact" | "expanded" | "inspector";
export const HOSTED_MODULE_VERSION = "1.0.0";
export const HOSTED_MODULE_REPRESENTATIONS: readonly WidgetRepresentation[] = [
  "compact",
  "expanded",
  "inspector",
];
export const DEFAULT_REPRESENTATION: WidgetRepresentation = "compact";

export function isHostedRepresentation(
  value: string | null | undefined,
): value is WidgetRepresentation {
  return (
    value === "compact" ||
    value === "expanded" ||
    value === "inspector"
  );
}

export function storedRepresentationFor(region: HomeRegion): WidgetRepresentation {
  return isHostedRepresentation(region.representation)
    ? region.representation
    : DEFAULT_REPRESENTATION;
}

export function representationLabel(mode: WidgetRepresentation): string {
  switch (mode) {
    case "compact":
      return "Compact";
    case "expanded":
      return "Expanded";
    case "inspector":
      return "Inspector";
    default: {
      const exhaustive: never = mode;
      return exhaustive;
    }
  }
}

export type HostedInstance = { hosted: true } | { hosted: false; reason: string };

/** The renderer's fail-closed identity check. A stored row without module
 * identity keeps the explicit legacy fallback (its kind's default module);
 * any row naming a module must match this build's hosted module id, version,
 * and representation — a row from another build renders the unavailable
 * state instead of silently rendering with the current implementation. */
export function checkHostedInstance(region: HomeRegion): HostedInstance {
  if (region.module == null) return { hosted: true };
  if (HOSTED_MODULE_LABELS[region.module] == null) {
    return { hosted: false, reason: `module ${region.module} is not available in this build` };
  }
  if (region.module_version !== HOSTED_MODULE_VERSION) {
    return {
      hosted: false,
      reason: `module ${region.module} was saved for version ${region.module_version ?? "none"}, not this build's ${HOSTED_MODULE_VERSION}`,
    };
  }
  const representation = region.representation ?? DEFAULT_REPRESENTATION;
  if (!isHostedRepresentation(representation)) {
    return {
      hosted: false,
      reason: `module ${region.module} does not support representation ${representation} in this build`,
    };
  }
  return { hosted: true };
}

/** Modules the Add control offers, in the order a user meets them. */
export const ADDABLE_MODULES: { module_id: string; label: string }[] = [
  { module_id: "goal-list", label: "Goals" },
  { module_id: "backlog-list", label: "Backlog" },
  { module_id: "run-list", label: "Runs" },
  { module_id: "chat-sessions", label: "Chat" },
  { module_id: "design-surface", label: "Design" },
  { module_id: "attention-inbox", label: "Attention" },
  { module_id: "note", label: "Note" },
  { module_id: "github-issues", label: "GitHub Issues" },
  { module_id: "github-change-inspector", label: "Change Inspector" },
  { module_id: "github-checks", label: "GitHub Checks" },
];

/** Config fields per module, derived from the module's closed schema. This is
 * display shaping only — the backend validates every value again. */
export type ConfigField =
  | { key: string; kind: "number"; label: string; min: number; max: number; default: number }
  | { key: string; kind: "flag"; label: string; default: boolean }
  | { key: string; kind: "text"; label: string; max_length: number; default: string };

const CONFIG_FIELDS: Record<string, ConfigField[]> = {
  "goal-list": [
    { key: "limit", kind: "number", label: "Items shown", min: 1, max: 20, default: 6 },
    { key: "only_active", kind: "flag", label: "Only active goals", default: false },
  ],
  "goal-card": [{ key: "show_runs", kind: "flag", label: "Show runs", default: true }],
  "backlog-list": [
    { key: "limit", kind: "number", label: "Items shown", min: 1, max: 20, default: 6 },
    { key: "only_blocked", kind: "flag", label: "Only blocked items", default: false },
  ],
  "backlog-card": [
    { key: "show_dependencies", kind: "flag", label: "Show dependencies", default: false },
  ],
  "run-list": [
    { key: "limit", kind: "number", label: "Items shown", min: 1, max: 20, default: 6 },
    { key: "only_failed", kind: "flag", label: "Only failed runs", default: false },
  ],
  "run-card": [],
  "chat-sessions": [
    { key: "limit", kind: "number", label: "Sessions shown", min: 1, max: 20, default: 6 },
  ],
  "design-surface": [{ key: "show_preview", kind: "flag", label: "Show preview", default: false }],
  "attention-inbox": [
    { key: "limit", kind: "number", label: "Items shown", min: 1, max: 20, default: 6 },
  ],
  note: [{ key: "text", kind: "text", label: "Note text", max_length: 2000, default: "" }],
  "github-issues": [
    { key: "limit", kind: "number", label: "Issues per page", min: 1, max: 50, default: 10 },
  ],
  "github-change-inspector": [
    { key: "show_heuristic_links", kind: "flag", label: "Show heuristic mentions", default: true },
  ],
  "github-checks": [
    { key: "only_failing", kind: "flag", label: "Only failing checks", default: false },
  ],
};

export function configFieldsFor(moduleId: string): ConfigField[] {
  return CONFIG_FIELDS[moduleId] ?? [];
}

/** The region's resolved module id: the stored one, else the kind's default
 * (a legacy row written before modules existed). */
export function moduleForRegion(region: HomeRegion): string {
  if (region.module) return region.module;
  const byKind: Record<string, string> = {
    goals: "goal-list",
    backlog: "backlog-list",
    runs: "run-list",
    chat: "chat-sessions",
    design: "design-surface",
    attention: "attention-inbox",
    note: "note",
    github: "github-issues",
  };
  return byKind[region.kind] ?? region.kind;
}

export function regionTitle(region: HomeRegion): string {
  const moduleId = moduleForRegion(region);
  if (HOSTED_MODULE_LABELS[moduleId]) return HOSTED_MODULE_LABELS[moduleId];
  return moduleId;
}

export function modulesCatalogPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/composition/modules`;
}

function scopeSuffix(scope: CompositionScope): string {
  if (scope.host === "project") {
    const base = `projects/${encodeURIComponent(scope.projectId ?? "")}/composition`;
    if (scope.viewId) {
      return `${base}/views/${encodeURIComponent(scope.viewId)}`;
    }
    return base;
  }
  return "home";
}

export function compositionPath(scope: CompositionScope): string {
  return `/v1/workspaces/${encodeURIComponent(scope.workspaceId)}/${scopeSuffix(scope)}`;
}

export function addRegionPath(scope: CompositionScope): string {
  return `${compositionPath(scope)}/regions`;
}

export function regionControlPath(scope: CompositionScope, instanceId: string, control: string): string {
  return `${compositionPath(scope)}/regions/${encodeURIComponent(instanceId)}/${control}`;
}

export function removeRegionPath(scope: CompositionScope, instanceId: string): string {
  return `${compositionPath(scope)}/regions/${encodeURIComponent(instanceId)}`;
}

export function widgetDataPath(scope: CompositionScope, instanceId: string): string {
  return `${compositionPath(scope)}/widget-data/${encodeURIComponent(instanceId)}`;
}

export function projectPreferencesPath(workspaceId: string, projectId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/composition/preferences`;
}

export function projectViewsPath(workspaceId: string, projectId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/composition/views`;
}

export function projectViewPath(workspaceId: string, projectId: string, viewId: string): string {
  return `${projectViewsPath(workspaceId, projectId)}/${encodeURIComponent(viewId)}`;
}

export function projectViewActionPath(
  workspaceId: string,
  projectId: string,
  viewId: string,
  action: "rename" | "duplicate" | "reorder" | "close" | "layout",
): string {
  return `${projectViewPath(workspaceId, projectId, viewId)}/${action}`;
}

export function projectViewAdaptivePath(
  workspaceId: string,
  projectId: string,
  viewId: string,
  action: "compose" | "clear" | "place" | "undo",
): string {
  return `${projectViewPath(workspaceId, projectId, viewId)}/adaptive/${action}`;
}

export function projectBaselinePath(
  workspaceId: string,
  projectId: string,
  action: "diff" | "publish" | "adopt",
): string {
  return `${projectViewsPath(workspaceId, projectId)}/baseline/${action}`;
}

export function mintIdempotencyKey(prefix: string): string {
  const rand =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID().replace(/-/g, "").slice(0, 16)
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${rand}`;
}

/** Desktop 9-column fixed main-area span (#2806): mirrors the reference
 * 3/6 upper split and 9-column lower editor while honoring stored `col_span`
 * and `min_cols`. */
export function fixedPanelColSpan(region: HomeRegion, fixedIndex: number): number {
  const minCols = Math.max(1, Math.min(9, region.min_cols ?? 2));
  if (typeof region.col_span === "number" && region.col_span >= 1 && region.col_span <= 9) {
    return Math.max(minCols, region.col_span);
  }
  if (region.size === "2") return 9;
  if (fixedIndex === 0) return Math.max(minCols, 3);
  if (fixedIndex === 1) return Math.max(minCols, 6);
  if (fixedIndex === 2) return 9;
  return Math.max(minCols, 4);
}
