/** Shared composition runtime wire shapes (#2554). Mirrors the JSON returned
 * by `routes/composition.py` / `services.home_layouts` /
 * `services.composition_modules`. Kept under `lib/` so pages and the shared
 * renderer consume shared types instead of minting hand-typed contracts
 * (typed-client ratchet, same reason as `lib/home.ts`). */

import type { HomeLayout, HomeProjectionSection, HomeRegion } from "./home";

/** Which canonical host a composition belongs to. `home` is Workspace-wide;
 * `project` is one canonical Project of that Workspace (#38). */
export type CompositionScope = {
  host: "home" | "project";
  workspaceId: string;
  projectId?: string;
  /** A named worksurface view (#2806) on the host; widget data then
   * resolves against the caller's merged view instead of the main layout. */
  viewId?: string;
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
  "knowledge-folder": "Knowledge folder",
};

/** This build's module generation and the representations the renderer
 * hosts, mirroring `composition_modules.VERSION` / `REPRESENTATIONS`. Kept
 * alongside the labels mirror so rendering fails closed on the full stored
 * identity (module, version, representation), not the id alone. */
export const HOSTED_MODULE_VERSION = "1.0.0";
export const HOSTED_MODULE_REPRESENTATIONS: readonly string[] = ["compact"];
export const DEFAULT_REPRESENTATION = "compact";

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
  if (!HOSTED_MODULE_REPRESENTATIONS.includes(representation)) {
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
  { module_id: "knowledge-folder", label: "Knowledge" },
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
  "knowledge-folder": [
    { key: "limit", kind: "number", label: "Items shown", min: 1, max: 20, default: 6 },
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
    knowledge: "knowledge-folder",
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
    return `projects/${encodeURIComponent(scope.projectId ?? "")}/composition`;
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
  if (scope.viewId) {
    return `${compositionPath(scope)}/views/${encodeURIComponent(scope.viewId)}/widget-data/${encodeURIComponent(instanceId)}`;
  }
  return `${compositionPath(scope)}/widget-data/${encodeURIComponent(instanceId)}`;
}

/** A Project host's composition scope (#38). */
export function projectScope(workspaceId: string, projectId: string): CompositionScope {
  return { host: "project", workspaceId, projectId };
}

/** `GET /v1/workspaces/{id}/projects/{pid}/composition`
 * (`routes/project_widgets.py`): the durable layout plus the modules the
 * Project host offers (`project_composition.PROJECT_MODULES`, a subset of the
 * `composition_modules` catalog). */
export type ProjectCompositionRead = HomeLayout & {
  workspace_id: string;
  project_id: string;
  modules: CompositionModuleInfo[];
  preferences: Record<string, unknown>;
};

/** The 409 detail a composition write door returns on a stale revision: the
 * stored state, verbatim. The granular doors (`_refuse` in `routes/home.py`)
 * name the text `message`; the pin and full-save doors (`_refuse` in
 * `routes/project_widgets.py`) name it `error`. */
export type CompositionConflictDetail = {
  message: string;
  revision: number;
  regions: HomeRegion[];
};

export function compositionConflict(detail: unknown): CompositionConflictDetail | null {
  if (detail == null || typeof detail !== "object") return null;
  const d = detail as { message?: unknown; error?: unknown; revision?: unknown; regions?: unknown };
  if (typeof d.revision !== "number" || !Array.isArray(d.regions)) return null;
  const text = typeof d.message === "string" ? d.message : typeof d.error === "string" ? d.error : "";
  return {
    message: text || "the composition changed while you were editing",
    revision: d.revision,
    regions: d.regions as HomeRegion[],
  };
}

/** The Add list for a host: the modules the host's catalog offers, narrowed
 * to the ones this renderer can add unbound and host at this build's
 * version. The catalog is the authority on what exists; this build only
 * decides what it can render. Order follows `ADDABLE_MODULES`. */
export function addableFromCatalog(catalog: CompositionModuleInfo[]): { module_id: string; label: string }[] {
  const offered = new Map(catalog.map((m) => [m.module_id, m]));
  return ADDABLE_MODULES.filter((m) => {
    const info = offered.get(m.module_id);
    return info != null && info.version === HOSTED_MODULE_VERSION;
  });
}

/** The Project host has no section projection read (Home's
 * `/home/projections` is Workspace-wide). Unbound list instances therefore
 * say exactly that instead of an inferred "nothing here yet". */
export const PROJECT_UNBOUND_SECTIONS: HomeProjectionSection[] = [
  "goals",
  "backlog",
  "runs",
  "chat",
  "design",
  "attention",
].map((kind) => ({
  kind,
  status: "unavailable" as const,
  items: [],
  reason: "No project-scoped summary is available for this widget yet.",
}));
