/** Canonical BacklogItem wire shapes (#99) and the one list read every
 * surface shares (Backlog board, the combined Do page). Under `lib/` for the
 * typed-client ratchet, like `attention.ts`. */

import { apiGet } from "./api";
import type { BacklogOrigin } from "../components/backlog/OriginPill";

export type AutonomyMode =
  | "autonomous"
  | "autonomous-with-promotion-approval"
  | "human-review-required"
  | "human-only";

export type ProvenanceEntry = {
  actor: string;
  action: string;
  at: string;
  detail: Record<string, unknown>;
};

export type BacklogItem = {
  id: string;
  title: string;
  description: string;
  status: "todo" | "in_progress" | "blocked" | "done";
  priority: number;
  rank: number;
  pinned: boolean;
  paused: boolean;
  paused_reason: string | null;
  archived: boolean;
  blocked_reason: string | null;
  parent_id: string | null;
  dependencies: string[];
  acceptance_evidence: string;
  source: string;
  risk: "low" | "medium" | "high";
  autonomy_mode: AutonomyMode;
  goal_id: string | null;
  goal_revision: number | null;
  owner_id: string;
  workspace_id: string | null;
  /** Server-stamped origin (human/agent/unknown); never client-supplied. */
  origin?: BacklogOrigin;
  version: number;
  provenance: ProvenanceEntry[];
  created_at: string;
  updated_at: string;
};

export type BacklogAuthority = {
  canonical_service: string;
  ui_authoritative: boolean;
  cutover_issue: number;
};

export type BacklogList = { items: BacklogItem[]; authority: BacklogAuthority };

/** The board read: every item the caller can see, archived included. */
export function fetchBacklogList(): Promise<BacklogList> {
  return apiGet<BacklogList>("/v1/backlog?include_archived=true");
}

export type ScopedBacklog = {
  /** Items whose canonical `workspace_id` is the active Workspace. */
  inWorkspace: BacklogItem[];
  /** Items that carry no workspace at all (personal items): they cannot be
   * placed in any Workspace, so a scoped view must say it left them out. */
  unscoped: BacklogItem[];
};

/** Split a backlog read by the item's own `workspace_id`. Nothing is
 * inferred: an item lands in the Workspace only when it names it. */
export function scopeBacklogToWorkspace(
  items: BacklogItem[],
  workspaceId: string | null,
): ScopedBacklog {
  const inWorkspace: BacklogItem[] = [];
  const unscoped: BacklogItem[] = [];
  for (const item of items) {
    if (!item.workspace_id) unscoped.push(item);
    else if (workspaceId && item.workspace_id === workspaceId) inWorkspace.push(item);
  }
  return { inWorkspace, unscoped };
}

const AUTONOMY_LABELS: Record<AutonomyMode, string> = {
  autonomous: "Agent acts",
  "autonomous-with-promotion-approval": "Agent acts, promotion approved",
  "human-review-required": "Needs review",
  "human-only": "Human only",
};

export function autonomyLabel(mode: AutonomyMode | string): string {
  return AUTONOMY_LABELS[mode as AutonomyMode] ?? mode;
}
