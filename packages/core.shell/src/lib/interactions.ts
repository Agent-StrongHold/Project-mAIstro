/** Interaction management wire shapes and canonical doors (#2722 A9).

Under `lib/` for typed-client ratchet. Every helper names the canonical door
it rides — the interactions read/remind doors and the HITL reassign door —
so the SPA cannot drift onto a private authority. There is no local
interaction store: pending/answered state always comes from the backend
projection over the canonical HITL pause state.
*/

import { ApiError } from "./api";

export type InteractionRecipient = {
  reviewer_id: string;
  reviewer_binding_epoch?: number;
  reviewer_reassigned_from?: string;
  reviewer_assigned_by?: string;
  reviewer_assigned_at?: string;
};

export type InteractionRecord = {
  interaction_id: string;
  run_id: string;
  node_id: string;
  workspace_id: string;
  project_id: string;
  status: "pending" | "answered" | "cancelled" | "timed_out";
  paused_at: string | null;
  settled_at: string | null;
  deadline: string | null;
  payload: Record<string, unknown>;
  recipient: InteractionRecipient | null;
  delivery: Record<string, unknown> | null;
  /** not_stated until the canonical pause carries a delivery block. */
  delivery_status: string;
  answer: Record<string, unknown> | null;
  answer_href: string | null;
  remind_href: string | null;
  reassign_href: string | null;
  cancel_href: string | null;
  reminders: {
    generation: number | null;
    occurrences: number | null;
    first_at: string | null;
    last_at: string | null;
  } | null;
};

export type InteractionsPayload = {
  workspace_id: string;
  project_id: string | null;
  items: InteractionRecord[];
  counts_by_status: Record<string, number>;
  pending_count: number;
};

export function interactionsPath(workspaceId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/interactions`;
}

/** Read the interaction projection for one Workspace (optionally one Project). */
export async function listInteractions(
  workspaceId: string,
  projectId?: string,
): Promise<InteractionsPayload> {
  const path = interactionsPath(workspaceId);
  const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
  const response = await fetch(`${path}${query}`, {
    credentials: "same-origin",
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(detail || "Couldn't load interactions", response.status, path);
  }
  return (await response.json()) as InteractionsPayload;
}

/** Request one reminder through the idempotent interactions door. */
export async function remindInteraction(
  workspaceId: string,
  runId: string,
  nodeId: string,
): Promise<{ deduplicated: boolean; generation: number; occurrences: number }> {
  const path =
    `/v1/workspaces/${encodeURIComponent(workspaceId)}` +
    `/interactions/${encodeURIComponent(runId)}/${encodeURIComponent(nodeId)}/remind`;
  // Bare `fetch` + literal path: shipped-surface-truth discovers mutating
  // browser calls by scanning fetch sites, not apiPost helpers. The route
  // literal stays inside the call so the discovered identity names the
  // remind door instead of aliasing a sibling `path` binding.
  const response = await fetch(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/interactions/${encodeURIComponent(runId)}/${encodeURIComponent(nodeId)}/remind`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: "{}",
    },
  );
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(detail || "Couldn't request reminder", response.status, path);
  }
  return (await response.json()) as {
    deduplicated: boolean;
    generation: number;
    occurrences: number;
  };
}

/** Rebind one pending interaction through the canonical HITL reassign door.

  The store revokes the stale reviewer binding in the same durable write;
  there is no client-side "unassign" step to forget.
*/
export async function reassignInteraction(
  runId: string,
  nodeId: string,
  reviewerId: string,
  note?: string,
): Promise<{ run_id: string; node_id: string; reviewer_id: string; run_status: string }> {
  const path =
    `/v1/hitl/${encodeURIComponent(runId)}/${encodeURIComponent(nodeId)}/reassign`;
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({ reviewer_id: reviewerId, ...(note ? { note } : {}) }),
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // keep statusText
    }
    throw new ApiError(detail || "Couldn't reassign interaction", response.status, path);
  }
  return (await response.json()) as {
    run_id: string;
    node_id: string;
    reviewer_id: string;
    run_status: string;
  };
}

/** Split an Attention/HITL source id (`run/node`) into its canonical ids. */
export function splitInteractionId(sourceId: string): { runId: string; nodeId: string } | null {
  const parts = sourceId.split("/");
  const runId = parts[0] ?? "";
  const nodeId = parts[1] ?? "";
  if (!runId || !nodeId) return null;
  return { runId, nodeId };
}
