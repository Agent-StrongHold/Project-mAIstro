/** Durable Workspace chat session wire shapes (#1822, #2809). Under `lib/` for typed-client. */

/** What a session is for, set server-side at creation. The Workspace Agent
 * dock adopts only `workspace_agent` sessions — never one by title. */
export type ChatSessionKind = "chat" | "workspace_agent";

export type ChatSessionSummary = {
  id: string;
  user_id: string;
  workspace_id: string | null;
  title: string;
  kind?: ChatSessionKind;
  message_count: number;
  updated_at: string;
};

export type ChatApiMessage = {
  id: string;
  user_id: string;
  role: "user" | "assistant" | "system" | "tool";
  content: string;
  timestamp: string | null;
};

export type ChatSessionDetail = {
  id: string;
  user_id: string;
  workspace_id: string | null;
  title: string;
  kind?: ChatSessionKind;
  messages: ChatApiMessage[];
  created_at: string;
  updated_at: string;
};

/** Browser-supplied worksurface context hint attached to a turn (#2809).
 * Server verifies every identity against canonical Workspace/Project/View grants. */
export type WorksurfaceTurnContext = {
  workspace_id: string;
  project_id?: string;
  view_id?: string;
  layout_revision?: number;
  selection_ref?: string;
  selection_label?: string;
  selection_refs?: string[];
  selection_labels?: string[];
  visible_panels?: Array<{
    instance_id: string;
    module: string | null;
    slot_role: string | null;
    pinned: boolean;
  }>;
  request_id?: string;
  input_mode?: "text" | "dictation";
};

/** Server-verified originating context stamped on SSE frames (#2809). */
export type VerifiedStreamContext = {
  workspace_id?: string;
  project_id?: string;
  view_id?: string;
  layout_revision?: number;
  request_id?: string;
  turn_id?: string;
  run_id?: string;
};

/** Server turn status returned by `GET /v1/chat/turns/{turn_id}` (#2809 AC2). */
export type ChatTurnStatus = {
  turn_id: string;
  status: "pending" | "completed" | "cancelled" | "failed";
  run_id: string | null;
  session_id: string | null;
  workspace_id: string | null;
  project_id: string | null;
  view_id: string | null;
  request_id: string | null;
  content: string | null;
  updated_at: string;
};

export function sessionsListPath(workspaceId: string): string {
  return `/v1/chat/sessions?workspace_id=${encodeURIComponent(workspaceId)}`;
}

export function sessionPath(sessionId: string): string {
  return `/v1/chat/sessions/${encodeURIComponent(sessionId)}`;
}

export function chatTurnStatusPath(turnId: string): string {
  return `/v1/chat/turns/${encodeURIComponent(turnId)}`;
}

/** Models catalog — bare fetch lives in lib/ for the typed-client ratchet. */
export function fetchModelsCatalog(): Promise<Response> {
  return fetch("/v1/settings/models", { credentials: "same-origin" });
}

/** One SSE frame of the `/v1/chat/stream` protocol (see Chat.tsx for the
 * full frame set; the dock and sticky composer consume the subset below).
 * Under `lib/` for the typed-client ratchet. */
export type ChatStreamFrame = {
  type?: string;
  content?: string;
  message?: string;
  tool?: string;
  args?: Record<string, unknown>;
  summary?: string;
  run_id?: string;
  project_id?: string;
  deduplicated?: boolean;
  context?: VerifiedStreamContext;
};

/** Streaming chat completion — bare fetch lives in lib/ for the ratchet. */
export function openChatStream(
  body: {
    model: string;
    messages: Array<{ role: string; content: string }>;
    workspace_id: string;
    session_id: string;
    project_id?: string;
    view_id?: string;
    request_id?: string;
    /** Client logical-turn key (#1822 AC-4, #2809 AC2); optional on the wire. */
    turn_id?: string;
    pinned_text?: string;
    worksurface_context?: WorksurfaceTurnContext;
  },
  signal: AbortSignal,
): Promise<Response> {
  return fetch("/v1/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    signal,
    body: JSON.stringify(body),
  });
}
