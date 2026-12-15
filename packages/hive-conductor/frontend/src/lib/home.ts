/** Workspace Home wire shapes (#1048). Kept under `lib/` so pages consume
 * shared types instead of minting hand-typed contracts in `pages/` (typed-client
 * ratchet). Mirrors the JSON returned by `routes/home.py` /
 * `services.home_layouts` / `services.home_projections`. */

export type HomeRegion = {
  id: string;
  kind: string;
  pinned: boolean;
  position: number;
  size: string;
  resource_type: string;
  resource_id: string | null;
  reason: string | null;
  /** `"agent"` only on a region the Workspace Agent composed (set by the
   * backend's adaptive compose, never by a client). Absent on rows written
   * before the mark existed — those read as not-an-Agent-pick. */
  origin?: "agent" | null;
  module: string | null;
  module_version: string | null;
  representation: string | null;
  config: Record<string, unknown>;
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

const KIND_LABELS: Record<string, string> = {
  goals: "Goals",
  backlog: "Backlog",
  runs: "Runs",
  chat: "Chat",
  design: "Design",
  attention: "Attention",
};

export function homeKindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind;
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

/** How an Agent-composed region is labelled. The Workspace Agent has no
 * user-facing name in this app yet, so the label says "Agent" rather than
 * inventing one. */
export const AGENT_PICK_LABEL = "Agent picked";

export function isAgentPick(region: HomeRegion): boolean {
  return region.origin === "agent";
}

/** The one adaptive candidate behind a region, as the dismissal store keys it
 * (`item_type:item_id`, see `services.home_projections`). Only an Agent pick
 * bound to a single canonical resource has one: an unbound region projects a
 * whole section, so there is no single item to say "not this" about, and
 * offering a dismiss there would be a guess. */
const DISMISSABLE_TYPES = new Set(["backlog_item", "run"]);

export function dismissTargetFor(
  region: HomeRegion,
): { itemType: string; itemId: string; key: string } | null {
  if (!isAgentPick(region)) return null;
  if (region.resource_type === "none" || !region.resource_id) return null;
  // Only item types the adaptive candidate collector emits can be dismissed;
  // a dismissal of any other type would filter nothing.
  if (!DISMISSABLE_TYPES.has(region.resource_type)) return null;
  return {
    itemType: region.resource_type,
    itemId: region.resource_id,
    key: `${region.resource_type}:${region.resource_id}`,
  };
}

export type HomeDismissResult = {
  ok: boolean;
  dismissed: number;
  key: string;
};

export function dismissPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/home/adaptive/dismiss`;
}
