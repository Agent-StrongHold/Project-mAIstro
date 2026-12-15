/** Workspace Home wire shapes (#1048, #2807). Kept under `lib/` so pages and
 * components consume shared generated types instead of minting hand-typed
 * contracts in `pages/` or `components/` (typed-client ratchet). */

import type { components } from "../api/types.gen";
import { apiDelete, apiGet, apiPost, apiPut } from "./api";
import { addRegionPath } from "./composition";

export type HomeRegion = {
  id: string;
  kind: string;
  pinned: boolean;
  position: number;
  size: string;
  resource_type: string;
  resource_id: string | null;
  reason: string | null;
  module: string | null;
  module_version: string | null;
  representation: string | null;
  config: Record<string, unknown>;
  slot_role?: "fixed" | "adaptive" | null;
  adaptive_slot?: number | null;
  col_span?: number | null;
  min_cols?: number | null;
  temporary?: boolean;
};

export type HomeLayout = {
  revision: number;
  updatedAt: string;
  regions: HomeRegion[];
};

export type HomeProjectionItem = {
  resource_type: string;
  resource_id: string;
  title: string;
  href: string;
  updated_at: string | null;
};

export type HomeProjectionSection = {
  kind: string;
  status: "ok" | "empty" | "unavailable";
  items: HomeProjectionItem[];
  reason?: string | null;
};

export type HomeProjections = {
  workspace_id: string;
  generated_at: string;
  sections: HomeProjectionSection[];
  dismissed: Record<string, number>;
};

export type HomePinResult = {
  ok: boolean;
  revision: number;
  region: HomeRegion | null;
};

// Generated OpenAPI types for Home Eisenhower priorities (#2807).
export type HomeEisenhowerPayload = components["schemas"]["HomeEisenhowerPayload"];
export type EisenhowerItem = components["schemas"]["EisenhowerItem"];
export type AuthorizedProjectRef = components["schemas"]["AuthorizedProjectRef"];
export type AuthorizedProjectSummary = components["schemas"]["AuthorizedProjectSummary"];
export type AxisAssessment = components["schemas"]["AxisAssessment"];
export type EvidenceRef = components["schemas"]["EvidenceRef"];
export type OverrideProvenance = components["schemas"]["OverrideProvenance"];
export type SourceFreshness = components["schemas"]["SourceFreshness"];
export type GoalOutcomeGroup = components["schemas"]["GoalOutcomeGroup"];
export type AgentSuggestionItem = components["schemas"]["AgentSuggestionItem"];
export type EisenhowerUiPreferences = components["schemas"]["EisenhowerUiPreferences"];
export type EisenhowerQuadrant = EisenhowerItem["quadrant"];
export type EisenhowerAxisLevel = AxisAssessment["level"];
export type EisenhowerOverrideScope = OverrideProvenance["scope"];
export type EisenhowerViewMode = EisenhowerUiPreferences["view_mode"];

export type HomeEisenhowerMatrixProps = {
  workspaceId: string;
  layoutRevision: number | null;
  onLayoutChanged: (next: HomeLayout & { ok?: boolean }) => void;
  onRevoked: () => void;
  onNavigate: (href: string) => void;
};

export type HomeReturnState = {
  projectId: string | null;
  viewMode: EisenhowerViewMode;
  lastItemId: string | null;
  scrollY: number;
};

const KIND_LABELS: Record<string, string> = {
  goals: "Goals",
  backlog: "Backlog",
  runs: "Runs",
  chat: "Chat",
  design: "Design",
  attention: "Attention",
};

export const EISENHOWER_QUADRANTS: readonly EisenhowerQuadrant[] = [
  "decide_now",
  "schedule",
  "delegate",
  "defer",
];

export function homeKindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind;
}

export function quadrantLabel(quadrant: EisenhowerQuadrant): string {
  switch (quadrant) {
    case "decide_now":
      return "Decide now";
    case "schedule":
      return "Schedule";
    case "delegate":
      return "Consider delegating";
    case "defer":
      return "Defer / batch";
    default: {
      const exhaustive: never = quadrant;
      return exhaustive;
    }
  }
}

export function quadrantAxesTag(quadrant: EisenhowerQuadrant): string {
  switch (quadrant) {
    case "decide_now":
      return "Q1 · Important + Urgent";
    case "schedule":
      return "Q2 · Important + Later";
    case "delegate":
      return "Q3 · Less important + Urgent";
    case "defer":
      return "Q4 · Less important + Later";
    default: {
      const exhaustive: never = quadrant;
      return exhaustive;
    }
  }
}

export function axisLevelLabel(level: EisenhowerAxisLevel): string {
  switch (level) {
    case "high":
      return "High";
    case "low":
      return "Low";
    case "unknown":
      return "Unknown";
    default: {
      const exhaustive: never = level;
      return exhaustive;
    }
  }
}

export function formatDeadlineWithTz(iso: string | null | undefined): string {
  if (!iso) return "No verified deadline";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(dt);
  } catch {
    return dt.toISOString();
  }
}

export function formatSyncClock(iso: string | null | undefined): string {
  if (!iso) return "never";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  try {
    return new Intl.DateTimeFormat(undefined, {
      hour: "2-digit",
      minute: "2-digit",
      timeZoneName: "short",
    }).format(dt);
  } catch {
    return dt.toISOString();
  }
}

export function moduleForResourceType(resourceType: string): string {
  switch (resourceType) {
    case "goal":
      return "goal-card";
    case "backlog_item":
      return "backlog-card";
    case "run":
      return "run-card";
    case "attention_item":
      return "attention-inbox";
    default:
      return "attention-inbox";
  }
}

/** Count changed, added, or removed items between two Eisenhower snapshots. */
export function countEisenhowerUpdates(
  current: HomeEisenhowerPayload | null,
  incoming: HomeEisenhowerPayload,
): number {
  if (!current) return 0;
  const prevMap = new Map((current.items ?? []).map((i) => [i.item_id, `${i.source_revision}|${i.quadrant}|${i.priority_class}`]));
  const nextMap = new Map((incoming.items ?? []).map((i) => [i.item_id, `${i.source_revision}|${i.quadrant}|${i.priority_class}`]));
  let diff = 0;
  for (const [id, sig] of nextMap) {
    if (prevMap.get(id) !== sig) diff += 1;
  }
  for (const id of prevMap.keys()) {
    if (!nextMap.has(id)) diff += 1;
  }
  return diff;
}

export function layoutPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/layout`;
}

export function projectionsPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/projections`;
}

export function pinPath(workspaceId: string, regionId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/regions/${encodeURIComponent(regionId)}/pin`;
}

export function prioritiesPath(workspaceId: string, projectId?: string | null): string {
  const base = `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/priorities`;
  if (projectId) return `${base}?project_id=${encodeURIComponent(projectId)}`;
  return base;
}

export function fetchHomePriorities(
  workspaceId: string,
  projectId?: string | null,
): Promise<HomeEisenhowerPayload> {
  return apiGet<HomeEisenhowerPayload>(prioritiesPath(workspaceId, projectId));
}

export function submitPriorityOverride(
  workspaceId: string,
  body: {
    itemId: string;
    quadrant: EisenhowerQuadrant;
    scope: EisenhowerOverrideScope;
    reason: string;
    expectedRevision?: string | null;
  },
): Promise<{ ok: boolean; item_id: string; quadrant: EisenhowerQuadrant; scope: EisenhowerOverrideScope }> {
  return apiPost(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/priorities/override`,
    body,
  );
}

export function resetPriorityOverride(
  workspaceId: string,
  itemId: string,
  scope: "item" | "preference" | "all" = "all",
): Promise<{ ok: boolean; cleared: boolean; item_id: string }> {
  const q = `itemId=${encodeURIComponent(itemId)}&scope=${encodeURIComponent(scope)}`;
  return apiDelete(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/priorities/override?${q}`,
  );
}

export function snoozePriorityItem(
  workspaceId: string,
  body: {
    itemId: string;
    reason?: string;
    durationMinutes?: number;
    expectedRevision?: string | null;
  },
): Promise<{ ok: boolean; item_id: string }> {
  return apiPost(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/priorities/snooze`,
    body,
  );
}

export function savePriorityPreferences(
  workspaceId: string,
  body: {
    widgetHidden?: boolean;
    viewMode?: EisenhowerViewMode;
  },
): Promise<{ ok: boolean; preferences: EisenhowerUiPreferences }> {
  return apiPut(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/priorities/preferences`,
    body,
  );
}

export function dismissAdaptiveSuggestion(
  workspaceId: string,
  itemType: string,
  itemId: string,
): Promise<{ ok: boolean; dismissed: number; key: string }> {
  return apiPost(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/adaptive/dismiss`,
    { itemType, itemId },
  );
}

/** Pin a canonical resource to Home by reference (never copies or forks). */
export function pinResourceToHome(
  workspaceId: string,
  resourceType: string,
  resourceId: string,
  reason: string,
  expectedRevision: number | null,
): Promise<HomeLayout & { ok: boolean }> {
  const path = addRegionPath({ host: "home", workspaceId });
  return apiPost<HomeLayout & { ok: boolean }>(path, {
    module: moduleForResourceType(resourceType),
    resourceType,
    resourceId,
    pinned: true,
    reason,
    ...(expectedRevision !== null ? { expectedRevision } : {}),
  });
}

function returnStateKey(workspaceId: string): string {
  return `maistro.home.eisenhower.return.${workspaceId}`;
}

export function saveHomeReturnState(workspaceId: string, state: HomeReturnState): void {
  try {
    sessionStorage.setItem(returnStateKey(workspaceId), JSON.stringify(state));
  } catch {
    // sessionStorage unavailable
  }
}

export function loadHomeReturnState(workspaceId: string): HomeReturnState | null {
  try {
    const raw = sessionStorage.getItem(returnStateKey(workspaceId));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<HomeReturnState>;
    return {
      projectId: typeof parsed.projectId === "string" ? parsed.projectId : null,
      viewMode: parsed.viewMode === "list" ? "list" : "matrix",
      lastItemId: typeof parsed.lastItemId === "string" ? parsed.lastItemId : null,
      scrollY: typeof parsed.scrollY === "number" ? parsed.scrollY : 0,
    };
  } catch {
    return null;
  }
}

export function adaptiveDismissPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/adaptive/dismiss`;
}
