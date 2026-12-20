/** Layer 3 — Home starter spaces, Overview mode, Front-Page pin/dismiss state,
 * and Opt-in Template Packs & Connector Library (Q1 `home_only_seeded`, WS-D4,
 * WS-D5, WS-D7).
 *
 * Owner ruling Q1:
 *   `Home`, `Know`, `Do`, `Make` are seeded, editable, reorderable,
 *   user-deletable starter views inside **Home only**. Projects NEVER receive
 *   a forced starter module bundle (`getInitialSpacesForScope("project") === []`).
 *
 * Template Packs & Connectors are OFF by default until the user explicitly
 * installs or enables them from the Library.
 */

import {
  getDefaultViewForSpaceKind,
  isViewTemplateId,
} from "./viewTemplates.ts";
import type { SpaceKind, ViewTemplateId } from "./viewTemplates.ts";
import type { WorkshopModuleId } from "./workshopModules.ts";

export const HOME_SPACES_STORAGE_KEY = "hive_workshop_home_spaces";
export const OVERVIEW_MODE_STORAGE_KEY = "hive_workshop_overview_mode";
export const FRONT_PAGE_SLOTS_STORAGE_KEY = "hive_workshop_front_page_slots";
export const INSTALLED_PACKS_STORAGE_KEY = "hive_workshop_installed_packs";
export const ENABLED_CONNECTORS_STORAGE_KEY = "hive_workshop_enabled_connectors";
export const TIMELINE_DATES_STORAGE_KEY = "hive_workshop_timeline_dates";

export type HomeSpace = {
  id: string;
  name: string;
  kind: SpaceKind;
  viewTemplateId: ViewTemplateId;
  packId?: string;
};

export type OverviewMode = "tabs" | "canvas";

export type FrontPageSlotState = {
  /** Maps slotIndex (0..3) to pinned item id. */
  pinnedBySlot: Record<number, string>;
  /** Item ids dismissed via "Not this". */
  dismissedIds: string[];
};

export type TemplatePackSpaceSpec = {
  id: string;
  name: string;
  kind: SpaceKind;
  viewTemplateId: ViewTemplateId;
};

export type TemplatePackAutoActionHint = {
  ruleId: string;
  trigger: "backlog_status_changed" | "gate_resolved" | "run_paused";
  targetColumn?: string;
  action: "spawn_builders_dag" | "salvage_worktree" | "wake_workspace_agent";
  description: string;
};

export type TemplatePackDefinition = {
  id: string;
  name: string;
  category: string;
  description: string;
  spaces: readonly TemplatePackSpaceSpec[];
  /** Optional specialist agent roster materialized when installed. */
  agents?: readonly string[];
  /** Optional tested graph templates attached to this pack. */
  graphTemplates?: readonly string[];
  /** Optional composable Workshop modules arranged by this pack. */
  modules?: readonly WorkshopModuleId[];
  /** Core widgets used when zero optional domain modules are mounted. */
  coreWidgets?: readonly string[];
  /** Optional board automatic actions (explicit opt-in; never auto-enabled). */
  optionalAutoActions?: readonly TemplatePackAutoActionHint[];
  /** Colour-only Look hook (ADR-091626-ba4f §3; never overrides typography/density/actor colours). */
  recommendedLookId?: string;
};

export const STARTER_PERSONA_PACK_IDS = [
  "engineering",
  "ops-reliability",
  "minimal",
] as const;

export type StarterPersonaPackId = (typeof STARTER_PERSONA_PACK_IDS)[number];

export type ConnectorAddonDefinition = {
  id: string;
  name: string;
  description: string;
  scopeNote: string;
};

/** Default seeded starter spaces — Home scope ONLY (Q1 `home_only_seeded`). */
export const SEEDED_HOME_SPACES: readonly HomeSpace[] = [
  { id: "home", name: "Home", kind: "home", viewTemplateId: "front-page" },
  { id: "know", name: "Know", kind: "know", viewTemplateId: "knowledge-grid" },
  { id: "do", name: "Do", kind: "do", viewTemplateId: "stage-board" },
  { id: "make", name: "Make", kind: "make", viewTemplateId: "focused-editor" },
];

/** Optional starter presets users can add into Home on demand. */
export const ADDABLE_STARTER_SPACES: readonly HomeSpace[] = [
  { id: "write", name: "Write", kind: "write", viewTemplateId: "focused-editor" },
  { id: "build", name: "Build", kind: "build", viewTemplateId: "stage-board" },
  { id: "plan", name: "Plan", kind: "do", viewTemplateId: "timeline-river" },
  { id: "decisions", name: "Decisions", kind: "do", viewTemplateId: "decision-stack" },
];

/** Opt-in domain Template Packs — all disabled until explicitly installed. */
export const TEMPLATE_PACKS: readonly TemplatePackDefinition[] = [
  {
    id: "engineering",
    name: "Engineering",
    category: "Software",
    description:
      "Builders specialists, verify-and-revise & wide-scout graphs, Kanban auto-actions, Fleet Board, Lane Panel, Gate Queue, and Diff Review.",
    spaces: [
      { id: "pack-eng-home", name: "Engineering Home", kind: "home", viewTemplateId: "front-page" },
      { id: "pack-eng-build", name: "Do · Build Queue", kind: "build", viewTemplateId: "stage-board" },
      { id: "pack-eng-make", name: "Make · Spec & Code", kind: "make", viewTemplateId: "focused-editor" },
    ],
    agents: ["Archi", "Tessa", "Mason", "Verifier", "Adversarial", "Refuter"],
    graphTemplates: ["builders-verify-and-revise", "builders-wide-scout"],
    modules: ["kanban", "fleet-board", "lane-panel", "gate-queue", "diff-review"],
    optionalAutoActions: [
      {
        ruleId: "eng-in-progress-spawn",
        trigger: "backlog_status_changed",
        targetColumn: "in_progress",
        action: "spawn_builders_dag",
        description: "Moving a card to In Progress checks holds then admits BuildersDAG.",
      },
      {
        ruleId: "eng-pause-salvage",
        trigger: "run_paused",
        action: "salvage_worktree",
        description: "Pausing or archiving a card triggers worktree quarantine salvage.",
      },
    ],
    recommendedLookId: "studio-paper",
  },
  {
    id: "ops-reliability",
    name: "Ops / Reliability",
    category: "Reliability",
    description:
      "Fleet Board, Attention Inbox, Graph Canvas, Trunk Incident grouping, advisory quota pacing, and pre-approved read-only scout pattern.",
    spaces: [
      { id: "pack-ops-home", name: "Ops Home", kind: "home", viewTemplateId: "front-page" },
      { id: "pack-ops-do", name: "Do · Incident Queue", kind: "do", viewTemplateId: "decision-stack" },
    ],
    agents: ["Read-Only Scout", "Incident Triage"],
    graphTemplates: ["read-only-wide-scout"],
    modules: ["fleet-board", "attention-inbox", "graph-canvas"],
    recommendedLookId: "calm-slate",
  },
  {
    id: "minimal",
    name: "Minimal",
    category: "Focused",
    description:
      "Home-only calm surface with Agent Bar, Chat Dock, and Goal Strip — zero hard dependency on Kanban, Fleet Board, or Diff Review.",
    spaces: [
      { id: "pack-minimal-home", name: "Minimal Home", kind: "home", viewTemplateId: "front-page" },
    ],
    agents: ["Workspace Agent"],
    graphTemplates: [],
    modules: [],
    coreWidgets: ["agent-bar", "chat-dock", "goal-strip"],
    recommendedLookId: "calm-daylight",
  },
  {
    id: "socials",
    name: "Socials",
    category: "Publishing",
    description: "Editorial schedule timeline and post drafting space.",
    spaces: [
      { id: "pack-socials-calendar", name: "Editorial Calendar", kind: "do", viewTemplateId: "timeline-river" },
      { id: "pack-socials-drafts", name: "Post Drafts", kind: "write", viewTemplateId: "focused-editor" },
    ],
  },
  {
    id: "artist",
    name: "Artist",
    category: "Creative Studio",
    description: "Commission milestones and visual research shelf.",
    spaces: [
      { id: "pack-artist-commissions", name: "Commissions", kind: "do", viewTemplateId: "stage-board" },
      { id: "pack-artist-references", name: "References", kind: "know", viewTemplateId: "knowledge-grid" },
    ],
  },
  {
    id: "pm",
    name: "PM",
    category: "Product & Delivery",
    description: "Milestone river and stakeholder decision queue.",
    spaces: [
      { id: "pack-pm-roadmap", name: "Milestones", kind: "do", viewTemplateId: "timeline-river" },
      { id: "pack-pm-decisions", name: "Stakeholder Decisions", kind: "do", viewTemplateId: "decision-stack" },
    ],
  },
  {
    id: "shop",
    name: "Shop",
    category: "Operations",
    description: "Fulfillment board and supplier reference shelf.",
    spaces: [
      { id: "pack-shop-orders", name: "Fulfillment", kind: "do", viewTemplateId: "stage-board" },
      { id: "pack-shop-suppliers", name: "Suppliers", kind: "know", viewTemplateId: "knowledge-grid" },
    ],
  },
];

export function getTemplatePack(packId: string): TemplatePackDefinition | null {
  return TEMPLATE_PACKS.find((p) => p.id === packId) ?? null;
}

/** Opt-in external Connectors — all OFF by default until user enables them. */
export const CONNECTOR_ADDONS: readonly ConnectorAddonDefinition[] = [
  {
    id: "github",
    name: "GitHub",
    description: "Issues, pull requests, and workflow check status.",
    scopeNote: "Provider states display separately from canonical run statuses.",
  },
  {
    id: "jira",
    name: "Jira",
    description: "Work items and sprint tracking via governed credentials.",
    scopeNote: "Disabled until configured in Credentials.",
  },
  {
    id: "confluence",
    name: "Confluence",
    description: "Team documentation spaces indexed into Know.",
    scopeNote: "Read-only reference provenance until enabled.",
  },
  {
    id: "airtable",
    name: "Airtable",
    description: "Structured tables and bases for operational tracking.",
    scopeNote: "Opt-in connector; no background sync when off.",
  },
];

/** Q1 (`home_only_seeded`) contract: Projects NEVER get forced starter spaces. */
export function getInitialSpacesForScope(scope: "home" | "project"): HomeSpace[] {
  if (scope === "project") return [];
  return SEEDED_HOME_SPACES.map((s) => ({ ...s }));
}

function safeReadStorage(key: string): string | null {
  try {
    return typeof localStorage !== "undefined" ? localStorage.getItem(key) : null;
  } catch {
    return null;
  }
}

function safeWriteStorage(key: string, value: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(key, value);
  } catch {
    // ignore
  }
}

function safeRemoveStorage(key: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

export type HomeSpacesSnapshot = {
  spaces: readonly HomeSpace[];
  activeSpaceId: string | null;
  overviewMode: OverviewMode;
  frontPageSlots: FrontPageSlotState;
  installedPacks: readonly string[];
  enabledConnectors: readonly string[];
  timelineDates: Readonly<Record<string, string>>;
};

const listeners = new Set<() => void>();
let activeSpaceIdMem: string | null = null;
let cachedSnapshot: HomeSpacesSnapshot | null = null;

function notify(): void {
  cachedSnapshot = null;
  for (const fn of listeners) fn();
}

function parseStoredSpaces(): HomeSpace[] {
  const raw = safeReadStorage(HOME_SPACES_STORAGE_KEY);
  if (raw === null) {
    return getInitialSpacesForScope("home");
  }
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return getInitialSpacesForScope("home");
    const valid: HomeSpace[] = [];
    const seen = new Set<string>();
    for (const item of parsed) {
      if (!item || typeof item !== "object") continue;
      const rec = item as Partial<HomeSpace>;
      const id = typeof rec.id === "string" ? rec.id.trim() : "";
      const name = typeof rec.name === "string" ? rec.name.trim() : "";
      const kind = rec.kind ?? "custom";
      if (!id || !name || seen.has(id)) continue;
      seen.add(id);
      const viewTemplateId = isViewTemplateId(rec.viewTemplateId)
        ? rec.viewTemplateId
        : getDefaultViewForSpaceKind(kind);
      valid.push({
        id,
        name,
        kind,
        viewTemplateId,
        ...(rec.packId ? { packId: rec.packId } : {}),
      });
    }
    return valid;
  } catch {
    return getInitialSpacesForScope("home");
  }
}

function writeSpaces(spaces: readonly HomeSpace[]): void {
  safeWriteStorage(HOME_SPACES_STORAGE_KEY, JSON.stringify(spaces));
}

export function getHomeSpaces(): HomeSpace[] {
  return parseStoredSpaces();
}

export function getActiveHomeSpaceId(): string | null {
  const spaces = getHomeSpaces();
  if (spaces.length === 0) return null;
  if (activeSpaceIdMem && spaces.some((s) => s.id === activeSpaceIdMem)) {
    return activeSpaceIdMem;
  }
  activeSpaceIdMem = spaces[0].id;
  return activeSpaceIdMem;
}

export function setActiveHomeSpaceId(spaceId: string): void {
  const spaces = getHomeSpaces();
  if (spaces.some((s) => s.id === spaceId)) {
    activeSpaceIdMem = spaceId;
    notify();
  }
}

export function addHomeSpace(input: {
  id?: string;
  name: string;
  kind?: SpaceKind;
  viewTemplateId?: ViewTemplateId;
  packId?: string;
}): HomeSpace {
  const spaces = getHomeSpaces();
  const trimmedName = input.name.trim() || "Untitled Space";
  const kind: SpaceKind = input.kind ?? "custom";
  const baseSlug =
    (input.id ??
      trimmedName
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-|-$/g, "")) ||
    "space";
  let id = baseSlug;
  let suffix = 2;
  while (spaces.some((s) => s.id === id)) {
    id = `${baseSlug}-${suffix++}`;
  }
  const viewTemplateId =
    input.viewTemplateId && isViewTemplateId(input.viewTemplateId)
      ? input.viewTemplateId
      : getDefaultViewForSpaceKind(kind);

  const created: HomeSpace = {
    id,
    name: trimmedName,
    kind,
    viewTemplateId,
    ...(input.packId ? { packId: input.packId } : {}),
  };
  writeSpaces([...spaces, created]);
  activeSpaceIdMem = created.id;
  notify();
  return created;
}

export function renameHomeSpace(spaceId: string, nextName: string): HomeSpace[] {
  const trimmed = nextName.trim();
  const spaces = getHomeSpaces();
  if (!trimmed) return spaces;
  const next = spaces.map((s) => (s.id === spaceId ? { ...s, name: trimmed } : s));
  writeSpaces(next);
  notify();
  return next;
}

export function setHomeSpaceView(spaceId: string, viewTemplateId: ViewTemplateId): HomeSpace[] {
  const spaces = getHomeSpaces();
  if (!isViewTemplateId(viewTemplateId)) return spaces;
  const next = spaces.map((s) => {
    if (s.id !== spaceId) return s;
    // WS-D2: Know must never use stage-board
    if (s.kind === "know" && viewTemplateId === "stage-board") return s;
    return { ...s, viewTemplateId };
  });
  writeSpaces(next);
  notify();
  return next;
}

export function reorderHomeSpace(
  spaceId: string,
  directionOrIndex: "left" | "right" | number,
): HomeSpace[] {
  const spaces = getHomeSpaces();
  const idx = spaces.findIndex((s) => s.id === spaceId);
  if (idx === -1) return spaces;
  const targetIdx =
    directionOrIndex === "left"
      ? Math.max(0, idx - 1)
      : directionOrIndex === "right"
        ? Math.min(spaces.length - 1, idx + 1)
        : Math.max(0, Math.min(spaces.length - 1, directionOrIndex));
  if (targetIdx === idx) return spaces;
  const copy = [...spaces];
  const [moved] = copy.splice(idx, 1);
  copy.splice(targetIdx, 0, moved);
  writeSpaces(copy);
  notify();
  return copy;
}

export function deleteHomeSpace(spaceId: string): HomeSpace[] {
  const spaces = getHomeSpaces();
  const next = spaces.filter((s) => s.id !== spaceId);
  writeSpaces(next);
  if (activeSpaceIdMem === spaceId) {
    activeSpaceIdMem = next[0]?.id ?? null;
  }
  notify();
  return next;
}

export function resetHomeSpaces(): HomeSpace[] {
  safeRemoveStorage(HOME_SPACES_STORAGE_KEY);
  safeRemoveStorage(OVERVIEW_MODE_STORAGE_KEY);
  safeRemoveStorage(FRONT_PAGE_SLOTS_STORAGE_KEY);
  safeRemoveStorage(INSTALLED_PACKS_STORAGE_KEY);
  safeRemoveStorage(ENABLED_CONNECTORS_STORAGE_KEY);
  const seeded = getInitialSpacesForScope("home");
  activeSpaceIdMem = seeded[0]?.id ?? null;
  notify();
  return seeded;
}

/* ── Overview Mode (Tabs | Canvas) ─────────────────────────────────────── */

export function getOverviewMode(): OverviewMode {
  const raw = safeReadStorage(OVERVIEW_MODE_STORAGE_KEY);
  return raw === "canvas" ? "canvas" : "tabs";
}

export function setOverviewMode(mode: OverviewMode): OverviewMode {
  safeWriteStorage(OVERVIEW_MODE_STORAGE_KEY, mode);
  notify();
  return mode;
}

/* ── Front Page Pin & "Not this" state ─────────────────────────────────── */

export function getFrontPageSlotState(): FrontPageSlotState {
  const raw = safeReadStorage(FRONT_PAGE_SLOTS_STORAGE_KEY);
  if (!raw) return { pinnedBySlot: {}, dismissedIds: [] };
  try {
    const parsed = JSON.parse(raw) as Partial<FrontPageSlotState>;
    const pinnedBySlot: Record<number, string> = {};
    if (parsed.pinnedBySlot && typeof parsed.pinnedBySlot === "object") {
      for (const [k, v] of Object.entries(parsed.pinnedBySlot)) {
        const idx = Number(k);
        if (Number.isInteger(idx) && idx >= 0 && typeof v === "string" && v.trim()) {
          pinnedBySlot[idx] = v;
        }
      }
    }
    const dismissedIds = Array.isArray(parsed.dismissedIds)
      ? parsed.dismissedIds.filter((id): id is string => typeof id === "string")
      : [];
    return { pinnedBySlot, dismissedIds };
  } catch {
    return { pinnedBySlot: {}, dismissedIds: [] };
  }
}

function writeFrontPageSlotState(state: FrontPageSlotState): void {
  safeWriteStorage(FRONT_PAGE_SLOTS_STORAGE_KEY, JSON.stringify(state));
}

export function pinFrontPageItem(slotIndex: number, itemId: string): FrontPageSlotState {
  const current = getFrontPageSlotState();
  const nextPinned: Record<number, string> = {};
  for (const [k, v] of Object.entries(current.pinnedBySlot)) {
    if (v !== itemId) nextPinned[Number(k)] = v;
  }
  nextPinned[slotIndex] = itemId;
  const next: FrontPageSlotState = {
    pinnedBySlot: nextPinned,
    dismissedIds: current.dismissedIds.filter((id) => id !== itemId),
  };
  writeFrontPageSlotState(next);
  notify();
  return next;
}

export function unpinFrontPageItem(itemId: string): FrontPageSlotState {
  const current = getFrontPageSlotState();
  const nextPinned: Record<number, string> = {};
  for (const [k, v] of Object.entries(current.pinnedBySlot)) {
    if (v !== itemId) nextPinned[Number(k)] = v;
  }
  const next: FrontPageSlotState = { ...current, pinnedBySlot: nextPinned };
  writeFrontPageSlotState(next);
  notify();
  return next;
}

export function dismissFrontPageSuggestion(itemId: string): FrontPageSlotState {
  const current = getFrontPageSlotState();
  // Dismissing an Agent suggestion never moves or removes a pinned item.
  const isPinned = Object.values(current.pinnedBySlot).includes(itemId);
  if (isPinned) return current;
  const dismissedIds = current.dismissedIds.includes(itemId)
    ? current.dismissedIds
    : [...current.dismissedIds, itemId];
  const next: FrontPageSlotState = { ...current, dismissedIds };
  writeFrontPageSlotState(next);
  notify();
  return next;
}

export function restoreDismissedSuggestions(): FrontPageSlotState {
  const current = getFrontPageSlotState();
  const next: FrontPageSlotState = { ...current, dismissedIds: [] };
  writeFrontPageSlotState(next);
  notify();
  return next;
}

/* ── Opt-in Template Packs & Connectors (OFF by default) ───────────────── */

export function getInstalledPackIds(): string[] {
  const raw = safeReadStorage(INSTALLED_PACKS_STORAGE_KEY);
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed)
      ? parsed.filter((id): id is string => typeof id === "string")
      : [];
  } catch {
    return [];
  }
}

export function installTemplatePack(packId: string): void {
  const pack = TEMPLATE_PACKS.find((p) => p.id === packId);
  if (!pack) return;
  const installed = getInstalledPackIds();
  if (!installed.includes(packId)) {
    safeWriteStorage(INSTALLED_PACKS_STORAGE_KEY, JSON.stringify([...installed, packId]));
  }
  const spaces = getHomeSpaces();
  const nextSpaces = [...spaces];
  for (const spec of pack.spaces) {
    if (!nextSpaces.some((s) => s.id === spec.id)) {
      nextSpaces.push({ ...spec, packId: pack.id });
    }
  }
  writeSpaces(nextSpaces);
  notify();
}

export function uninstallTemplatePack(packId: string): void {
  const installed = getInstalledPackIds().filter((id) => id !== packId);
  safeWriteStorage(INSTALLED_PACKS_STORAGE_KEY, JSON.stringify(installed));
  const spaces = getHomeSpaces().filter((s) => s.packId !== packId);
  writeSpaces(spaces);
  if (activeSpaceIdMem && !spaces.some((s) => s.id === activeSpaceIdMem)) {
    activeSpaceIdMem = spaces[0]?.id ?? null;
  }
  notify();
}

export function getEnabledConnectorIds(): string[] {
  const raw = safeReadStorage(ENABLED_CONNECTORS_STORAGE_KEY);
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed)
      ? parsed.filter((id): id is string => typeof id === "string")
      : [];
  } catch {
    return [];
  }
}

export function toggleConnector(connectorId: string): string[] {
  const current = getEnabledConnectorIds();
  const next = current.includes(connectorId)
    ? current.filter((id) => id !== connectorId)
    : [...current, connectorId];
  safeWriteStorage(ENABLED_CONNECTORS_STORAGE_KEY, JSON.stringify(next));
  notify();
  return next;
}

/* ── Explicit user-assigned due dates for Timeline River ───────────────── */

export function getTimelineDates(): Record<string, string> {
  const raw = safeReadStorage(TIMELINE_DATES_STORAGE_KEY);
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (typeof v === "string" && !Number.isNaN(Date.parse(v))) {
        out[k] = v;
      }
    }
    return out;
  } catch {
    return {};
  }
}

export function assignTimelineDate(itemId: string, isoDate: string | null): Record<string, string> {
  const current = getTimelineDates();
  if (!isoDate) {
    delete current[itemId];
  } else if (!Number.isNaN(Date.parse(isoDate))) {
    current[itemId] = isoDate;
  }
  safeWriteStorage(TIMELINE_DATES_STORAGE_KEY, JSON.stringify(current));
  notify();
  return current;
}

export function resetHomeSpacesCacheForTest(): void {
  activeSpaceIdMem = null;
  cachedSnapshot = null;
}

export function subscribeHomeSpaces(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getHomeSpacesSnapshot(): HomeSpacesSnapshot {
  if (!cachedSnapshot) {
    cachedSnapshot = {
      spaces: getHomeSpaces(),
      activeSpaceId: getActiveHomeSpaceId(),
      overviewMode: getOverviewMode(),
      frontPageSlots: getFrontPageSlotState(),
      installedPacks: getInstalledPackIds(),
      enabledConnectors: getEnabledConnectorIds(),
      timelineDates: getTimelineDates(),
    };
  }
  return cachedSnapshot;
}
