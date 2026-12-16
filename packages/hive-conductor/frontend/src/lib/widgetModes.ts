/** Contextual widget presentation modes (#2555): compact, expanded, inspector.
 *
 * Pure state, projection-truth, and inspection helpers kept under `src/lib/`
 * so both the React hosts (`CompositionRenderer`, `WidgetModeHost`) and pure
 * unit tests share one contract with zero hand-typed declarations inside
 * `src/components/` or `src/pages/`.
 */

import type { ReactNode } from "react";
import type {
  CompositionScope,
  WidgetData,
  WidgetRepresentation,
} from "./composition";
import type { GoalView } from "./goalInspection";
import type { HomeProjectionItem, HomeProjectionSection, HomeRegion } from "./home";

export type WidgetOverlayMode = "expanded" | "inspector";

export type WidgetOverlayState = {
  instanceId: string;
  mode: WidgetOverlayMode;
} | null;

export type WidgetDataSnapshot = {
  binding: string;
  data?: WidgetData;
  failed?: string;
} | null;

export type WidgetInstanceDraft = {
  configDraft?: Record<string, unknown>;
  selectedItemKey?: string | null;
};

export type WidgetDraftMap = Record<string, WidgetInstanceDraft>;

export type WidgetTruthfulStatus =
  | "ok"
  | "empty"
  | "loading"
  | "offline"
  | "denied"
  | "unavailable"
  | "unsupported";

export type InspectionField = {
  label: string;
  value: string;
  mono?: boolean;
};

export type WidgetInspectionSummary = {
  status: WidgetTruthfulStatus;
  statusLabel: string;
  statusReason: string | null;
  moduleId: string;
  moduleVersion: string;
  storedRepresentation: WidgetRepresentation;
  pinned: boolean;
  reason: string | null;
  resourceType: string;
  resourceId: string | null;
  canonicalHref: string | null;
  detailFields: InspectionField[];
  goalView: GoalView | null;
  configEntries: InspectionField[];
  hasUnsavedDraft: boolean;
  selectedItem: HomeProjectionItem | null;
};

export type WidgetModeHostProps = {
  scope: CompositionScope;
  region: HomeRegion;
  title: string;
  mode: WidgetOverlayMode;
  section: HomeProjectionSection | null;
  snapshot: WidgetDataSnapshot;
  busy: boolean;
  configuring: boolean;
  draft: WidgetInstanceDraft | undefined;
  onClose: () => void;
  onSwitchMode: (mode: WidgetOverlayMode) => void;
  onOpen: (href: string) => void;
  onSelectItem: (itemKey: string | null) => void;
  onStartConfigure: () => void;
  onDraftChange: (values: Record<string, unknown>) => void;
  onConfigureSave: (config: Record<string, unknown>) => void;
  onConfigureCancel: () => void;
  onPersistRepresentation?: (representation: WidgetRepresentation) => void;
};

export type CompositionRendererProps = {
  scope: CompositionScope;
  regions: HomeRegion[];
  sections: HomeProjectionSection[];
  busyId: string | null;
  configuringId: string | null;
  onTogglePin: (region: HomeRegion) => void;
  onConfigure: (region: HomeRegion) => void;
  onConfigureSave: (region: HomeRegion, config: Record<string, unknown>) => void;
  onConfigureCancel: () => void;
  onMove: (region: HomeRegion, position: number) => void;
  onResize: (region: HomeRegion, size: string) => void;
  onRemove: (region: HomeRegion) => void;
  onDismiss?: (region: HomeRegion) => void;
  onOpen: (href: string) => void;
  onPersistRepresentation?: (region: HomeRegion, representation: WidgetRepresentation) => void;
  layoutMode?: "grid" | "worksurface";
  onResizeColumns?: (region: HomeRegion, colSpan: number) => void;
  onAddAdaptiveSlot?: (slotIndex: number) => void;
  onClearUnlockedAdaptive?: () => void;
  onDraftChange?: (dirty: boolean) => void;
  selectedInstanceId?: string | null;
  onSelectInstance?: (instanceId: string) => void;
  mobileActivePane?: "fixed" | "adaptive";
  agentDrawerOpen?: boolean;
  emptyFixedContent?: ReactNode;
};

const DEFAULT_MODULE_BY_KIND: Record<string, string> = {
  goals: "goal-list",
  backlog: "backlog-list",
  runs: "run-list",
  chat: "chat-sessions",
  design: "design-surface",
  attention: "attention-inbox",
  note: "note",
};

function resolvedModuleId(region: HomeRegion): string {
  return region.module || DEFAULT_MODULE_BY_KIND[region.kind] || region.kind;
}

function resolvedStoredRepresentation(region: HomeRegion): WidgetRepresentation {
  if (
    region.representation === "compact" ||
    region.representation === "expanded" ||
    region.representation === "inspector"
  ) {
    return region.representation;
  }
  return "compact";
}

export function itemKeyFor(item: HomeProjectionItem): string {
  return `${item.resource_type}:${item.resource_id}`;
}

export function isBoundRegion(region: HomeRegion): boolean {
  return region.resource_type !== "none" && region.resource_id != null;
}

export function bindingKeyFor(region: HomeRegion): string {
  return `${region.resource_type}:${region.resource_id ?? ""}`;
}

/** Narrow unknown canonical widget data to a GoalView before handing it to
 * GoalRunInspector. Never fabricates missing arrays or counters. */
export function isGoalViewData(data: unknown): data is GoalView {
  if (!data || typeof data !== "object") return false;
  const candidate = data as Record<string, unknown>;
  return (
    typeof candidate.goal_id === "string" &&
    candidate.goal_id.length > 0 &&
    Array.isArray(candidate.runs) &&
    typeof candidate.run_count === "number"
  );
}

/** Canonical Workshop surface route for a bound resource reference.
 * Returns null for unbound or unrecognized resource types. */
export function canonicalHrefForBinding(
  resourceType: string,
  resourceId: string | null,
): string | null {
  if (!resourceId || resourceType === "none") return null;
  const encoded = encodeURIComponent(resourceId);
  switch (resourceType) {
    case "goal":
      return `/goals?goal=${encoded}`;
    case "backlog_item":
      return `/backlog?item=${encoded}`;
    case "run":
      return `/dag-runs?run=${encoded}`;
    case "chat_session":
      return `/chat?session=${encoded}`;
    case "design_surface":
      return "/design-studio";
    case "attention_item":
      return "/attention";
    default:
      return null;
  }
}

/** Truthful human label for every widget state face. */
export function widgetStatusLabel(status: WidgetTruthfulStatus): string {
  switch (status) {
    case "ok":
      return "Live";
    case "empty":
      return "Empty";
    case "loading":
      return "Loading";
    case "offline":
      return "Offline";
    case "denied":
      return "Not visible";
    case "unavailable":
      return "Unavailable";
    case "unsupported":
      return "Unsupported";
    default: {
      const exhaustive: never = status;
      return exhaustive;
    }
  }
}

/** Filter section projection items according to the active presentation mode.
 * Compact respects the configured item limit (1..20, default 6); expanded and
 * inspector surface the full projection list without dropping items. */
export function visibleSectionItems(
  items: HomeProjectionItem[],
  config: Record<string, unknown> | undefined,
  mode: WidgetRepresentation,
): HomeProjectionItem[] {
  switch (mode) {
    case "compact": {
      const rawLimit = config?.limit;
      const limit =
        typeof rawLimit === "number" && Number.isFinite(rawLimit)
          ? Math.max(1, Math.min(20, Math.floor(rawLimit)))
          : 6;
      return items.slice(0, limit);
    }
    case "expanded":
    case "inspector":
      return items;
    default: {
      const exhaustive: never = mode;
      return exhaustive;
    }
  }
}

/** Determine the truthful status of a widget instance from its binding,
 * section projection, and fetched widget-data snapshot. Never reports `ok`
 * for loading, offline, denied, unavailable, unsupported, or empty states. */
export function resolveInstanceTruthfulStatus(
  region: HomeRegion,
  section: HomeProjectionSection | null,
  snapshot: WidgetDataSnapshot,
): { status: WidgetTruthfulStatus; reason: string | null } {
  const moduleId = resolvedModuleId(region);
  if (isBoundRegion(region)) {
    const binding = bindingKeyFor(region);
    if (snapshot?.failed != null && snapshot.binding === binding) {
      return { status: "offline", reason: snapshot.failed };
    }
    if (!snapshot || snapshot.binding !== binding || !snapshot.data) {
      return { status: "loading", reason: null };
    }
    const data = snapshot.data;
    switch (data.status) {
      case "ok":
        return { status: "ok", reason: null };
      case "denied":
        return {
          status: "denied",
          reason: data.reason || "This resource is missing or not visible to you.",
        };
      case "unsupported":
        return {
          status: "unsupported",
          reason: data.reason || "This widget does not bind a resource.",
        };
      case "unavailable":
        return {
          status: "unavailable",
          reason: data.reason || "This widget's data is not available right now.",
        };
      default: {
        const exhaustive: never = data.status;
        return { status: "unavailable", reason: String(exhaustive) };
      }
    }
  }

  if (moduleId === "note") {
    const text = typeof region.config?.text === "string" ? region.config.text.trim() : "";
    return text ? { status: "ok", reason: null } : { status: "empty", reason: "Empty note" };
  }

  if (!section) {
    return { status: "empty", reason: null };
  }
  switch (section.status) {
    case "ok":
      return section.items.length > 0
        ? { status: "ok", reason: null }
        : { status: "empty", reason: null };
    case "empty":
      return { status: "empty", reason: section.reason ?? null };
    case "unavailable":
      return {
        status: "unavailable",
        reason: section.reason || "This projection is not available.",
      };
    default: {
      const exhaustive: never = section.status;
      return { status: "unavailable", reason: String(exhaustive) };
    }
  }
}

function pushIfPresent(
  fields: InspectionField[],
  label: string,
  value: unknown,
  mono = false,
): void {
  if (value === null || value === undefined || value === "") return;
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    fields.push({ label, value: String(value), mono });
  }
}

/** Extract truthful, read-only canonical detail fields from a bound widget's
 * payload. Only renders values present in the canonical answer. */
export function extractCanonicalDetailFields(
  resourceType: string,
  data: unknown,
): InspectionField[] {
  if (!data || typeof data !== "object") return [];
  const obj = data as Record<string, unknown>;
  const fields: InspectionField[] = [];

  if (resourceType === "goal") {
    pushIfPresent(fields, "Goal ID", obj.goal_id, true);
    pushIfPresent(fields, "Desired state", obj.desired_state);
    pushIfPresent(fields, "Goal state", obj.goal_state);
    pushIfPresent(fields, "Disposition", obj.execution_disposition, true);
    pushIfPresent(fields, "Revision", obj.goal_revision_seen, true);
    pushIfPresent(fields, "Recorded runs", obj.run_count, true);
    pushIfPresent(fields, "Blocker", obj.blocker);
    return fields;
  }

  if (resourceType === "backlog_item") {
    const item =
      obj.item && typeof obj.item === "object" ? (obj.item as Record<string, unknown>) : obj;
    pushIfPresent(fields, "Item ID", item.id, true);
    pushIfPresent(fields, "Title", item.title);
    pushIfPresent(fields, "Status", item.status, true);
    pushIfPresent(fields, "Priority", item.priority, true);
    pushIfPresent(fields, "Updated", item.updated_at, true);
    if (Array.isArray(obj.dependencies)) {
      fields.push({ label: "Dependencies", value: String(obj.dependencies.length), mono: true });
    }
    return fields;
  }

  if (resourceType === "run") {
    pushIfPresent(fields, "Run ID", obj.run_id ?? obj.id, true);
    pushIfPresent(fields, "DAG", obj.dag_id ?? obj.graph_name, true);
    pushIfPresent(fields, "Status", obj.status, true);
    pushIfPresent(fields, "Started", obj.started_at, true);
    pushIfPresent(fields, "Finished", obj.finished_at, true);
    pushIfPresent(fields, "Error", obj.error);
    return fields;
  }

  for (const [key, value] of Object.entries(obj).slice(0, 8)) {
    pushIfPresent(fields, key, value, true);
  }
  return fields;
}

function formatConfigEntries(config: Record<string, unknown> | undefined): InspectionField[] {
  if (!config) return [];
  const entries: InspectionField[] = [];
  for (const [key, value] of Object.entries(config)) {
    if (value === undefined) continue;
    entries.push({
      label: key,
      value: typeof value === "string" ? value : JSON.stringify(value),
      mono: typeof value !== "string",
    });
  }
  return entries;
}

/** Build the complete truthful inspection summary for Inspector and Expanded
 * modes. Preserves selected section item and surfaces unsaved config drafts. */
export function buildInspectionSummary(
  region: HomeRegion,
  section: HomeProjectionSection | null,
  snapshot: WidgetDataSnapshot,
  draft?: WidgetInstanceDraft,
): WidgetInspectionSummary {
  const { status, reason: statusReason } = resolveInstanceTruthfulStatus(region, section, snapshot);
  const bound = isBoundRegion(region);
  const binding = bindingKeyFor(region);
  const canonicalData =
    bound && snapshot && snapshot.binding === binding && snapshot.data?.status === "ok"
      ? snapshot.data.data
      : null;

  const items = section?.items ?? [];
  const selectedItem =
    !bound && draft?.selectedItemKey
      ? items.find((item) => itemKeyFor(item) === draft.selectedItemKey) ?? null
      : null;

  const resourceType = bound
    ? region.resource_type
    : selectedItem
      ? selectedItem.resource_type
      : "none";
  const resourceId = bound
    ? region.resource_id
    : selectedItem
      ? selectedItem.resource_id
      : null;

  const canonicalHref = bound
    ? canonicalHrefForBinding(region.resource_type, region.resource_id)
    : selectedItem?.href ?? null;

  const detailFields = bound
    ? extractCanonicalDetailFields(region.resource_type, canonicalData)
    : selectedItem
      ? [
          { label: "Title", value: selectedItem.title },
          { label: "Resource type", value: selectedItem.resource_type, mono: true },
          { label: "Resource ID", value: selectedItem.resource_id, mono: true },
          ...(selectedItem.updated_at
            ? [{ label: "Updated", value: selectedItem.updated_at, mono: true }]
            : []),
        ]
      : [];

  const goalView =
    bound && region.resource_type === "goal" && isGoalViewData(canonicalData)
      ? canonicalData
      : null;

  return {
    status,
    statusLabel: widgetStatusLabel(status),
    statusReason,
    moduleId: resolvedModuleId(region),
    moduleVersion: region.module_version ?? "legacy",
    storedRepresentation: resolvedStoredRepresentation(region),
    pinned: region.pinned,
    reason: region.reason,
    resourceType,
    resourceId,
    canonicalHref,
    detailFields,
    goalView,
    configEntries: formatConfigEntries(region.config),
    hasUnsavedDraft: draft?.configDraft !== undefined,
    selectedItem,
  };
}

/** Update per-instance draft/selection state immutably so focus, selection,
 * and config drafts persist across compact <-> expanded <-> inspector transitions. */
export function updateDraftMap(
  prev: WidgetDraftMap,
  instanceId: string,
  patch: Partial<WidgetInstanceDraft>,
): WidgetDraftMap {
  return {
    ...prev,
    [instanceId]: {
      ...prev[instanceId],
      ...patch,
    },
  };
}

/** Clear only the config draft after save or cancel, keeping any selected item. */
export function clearConfigDraft(prev: WidgetDraftMap, instanceId: string): WidgetDraftMap {
  const existing = prev[instanceId];
  if (!existing) return prev;
  const nextEntry: WidgetInstanceDraft = { selectedItemKey: existing.selectedItemKey ?? null };
  return {
    ...prev,
    [instanceId]: nextEntry,
  };
}

/** Toggle or switch the contextual overlay mode for a widget instance. */
export function toggleOverlayMode(
  current: WidgetOverlayState,
  instanceId: string,
  mode: WidgetOverlayMode,
): WidgetOverlayState {
  if (current && current.instanceId === instanceId && current.mode === mode) {
    return null;
  }
  return { instanceId, mode };
}

/** Escape closes any active expanded dialog or inspector drawer. */
export function nextOverlayOnEscape(current: WidgetOverlayState): WidgetOverlayState {
  void current;
  return null;
}

/** Check whether a keyboard event is Escape. */
export function isEscapeKey(key: string): boolean {
  return key === "Escape" || key === "Esc";
}
