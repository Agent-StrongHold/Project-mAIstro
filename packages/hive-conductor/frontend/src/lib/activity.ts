/** Workspace activity log wire shapes (undo v0). Under `lib/` for the typed-client ratchet.
 *
 * The server projects canonical events and approval decisions; the UI never
 * infers an actor, a status or an undo outcome. `undo.available` is the only
 * thing that shows a button, and only the server sets it.
 */

import { ApiError } from "./api";

export type ActivityActorKind = "human" | "agent" | "gate" | "system";
export type UndoToken = "ok" | "partial" | "logged";

export type ActivityUndo = {
  available: boolean;
  token: UndoToken;
  label: string;
  action: { method: "POST"; href: string } | null;
};

export type ActivityEntry = {
  id: string;
  source: "event" | "approval";
  type: string;
  actor: { kind: ActivityActorKind; name: string };
  action: string;
  at: string;
  age_seconds: number;
  run_id: string | null;
  project_id: string | null;
  request_id?: string;
  executed?: boolean;
  undo: ActivityUndo;
};

export type ActivityPayload = {
  workspace_id: string;
  generated_at: string;
  entries: ActivityEntry[];
  events_available: boolean;
  approvals_available: boolean;
  compensators: string;
};

export function activityPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/activity`;
}

export const ACTOR_LABELS: Record<ActivityActorKind, string> = {
  human: "Person",
  agent: "Agent",
  gate: "Gate",
  system: "System",
};

/** Eight hours, matching `--age-stale-after` in workspace-tokens.css. */
export const AGE_STALE_AFTER_SECONDS = 8 * 60 * 60;

export function formatAge(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "age not recorded";
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

/** Parse the one revoke door the server may advertise; refuse anything else. */
export function revokeRequestIdOf(href: string): string | null {
  const match = /^\/v1\/hitl\/approvals\/([^/]+)\/revoke$/.exec(href);
  return match ? match[1] : null;
}

/** `requestId` must come from `revokeRequestIdOf` (no slash can survive it). */
export async function revokeApproval(requestId: string): Promise<unknown> {
  // Bare `fetch` + literal path: shipped-surface-truth discovers mutating
  // browser calls by scanning fetch sites, not apiPost helpers.
  const response = await fetch(`/v1/hitl/approvals/${requestId}/revoke`, {
    method: "POST",
    credentials: "same-origin",
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
      else if (body.detail && typeof body.detail === "object") {
        const error = (body.detail as { error?: unknown }).error;
        if (typeof error === "string") detail = error;
      }
    } catch {
      // keep statusText
    }
    throw new ApiError(detail || "Revoke failed", response.status, "/v1/hitl/approvals/.../revoke");
  }
  return response.json();
}
