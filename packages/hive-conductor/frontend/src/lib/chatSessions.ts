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

/** Server turn status returned by `GET /v1/chat/turns/{turn_id}` (#2809 AC2).
 * `pending` names a Run that has not terminalized — a turn in flight, or one
 * left open for recovery (#3144). */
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
 * Under `lib/` for the typed-client ratchet.
 *
 * The terminal `done` frame carries a typed `status` naming what the
 * canonical Run recorded (#3144): `completed`, `failed` (with the failure's
 * category in `error`), `cancelled`, or `pending` for a Run still open. A
 * `done` frame's arrival alone is transport, never success. */
export type ChatStreamFrame = {
  type?: string;
  status?: ChatStreamTerminalStatus;
  content?: string;
  error?: string;
  message?: string;
  tool?: string;
  args?: Record<string, unknown>;
  summary?: string;
  run_id?: string;
  turn_id?: string;
  project_id?: string;
  deduplicated?: boolean;
  context?: VerifiedStreamContext;
};

/** Typed terminal status of a chat stream's `done` frame (#3144). */
export type ChatStreamTerminalStatus = "completed" | "failed" | "cancelled" | "pending";

/** What one stream's frames settled into, once the transport ends. Exactly
 * one kind is success; an EOF without a terminal status is `interrupted` —
 * unknown, never success (#3144). */
export type ChatStreamOutcome = {
  kind: "completed" | "failed" | "cancelled" | "pending" | "interrupted";
  /** Everything the turn produced so far — preserved with its truthful
   * status, never repainted as a finished answer. */
  content: string;
  error: string | null;
  runId: string | null;
  turnId: string | null;
};

/** The frames of one stream, folded as they arrive. Pure: every call returns
 * the next accumulator, so the reduction is testable without a transport. */
export type ChatStreamAccumulator = {
  content: string;
  runId: string | null;
  turnId: string | null;
  /** Set only by a `done` frame whose typed status the server actually
   * stated; stays null for an EOF with none. */
  terminal: ChatStreamTerminalStatus | null;
  error: string | null;
};

export function initialChatStreamAccumulator(): ChatStreamAccumulator {
  return { content: "", runId: null, turnId: null, terminal: null, error: null };
}

/** Fold one SSE frame into the stream's accumulator (#3144).
 *
 * `delta` frames append partial output — preserved whatever the turn's fate.
 * A `done` frame records the Run and turn it correlates to, and settles the
 * terminal status only when the server actually stated one: a frame with no
 * stated status (or an unstated one) leaves the outcome unknown rather than
 * inventing success. A `failed` frame carries no answer content — the server
 * ships none — and keeps whatever partial output arrived before it. */
export function applyChatStreamFrame(
  acc: ChatStreamAccumulator,
  evt: ChatStreamFrame,
): ChatStreamAccumulator {
  if (evt.type === "delta") {
    return evt.content ? { ...acc, content: acc.content + evt.content } : acc;
  }
  if (evt.type !== "done") {
    return acc;
  }
  const runId = evt.run_id ?? acc.runId;
  const turnId = evt.turn_id ?? acc.turnId;
  const status = evt.status;
  if (status === "completed") {
    return {
      content: evt.content || acc.content,
      runId,
      turnId,
      terminal: "completed",
      error: null,
    };
  }
  if (status === "failed") {
    return { content: acc.content, runId, turnId, terminal: "failed", error: evt.error ?? null };
  }
  if (status === "cancelled" || status === "pending") {
    return { content: acc.content, runId, turnId, terminal: status, error: null };
  }
  // Transport ended; the server stated no truthful status. Unknown — and
  // unknown is not success.
  return { content: acc.content, runId, turnId, terminal: null, error: null };
}

/** Settle a finished stream's accumulator into its truthful outcome (#3144).
 * A transport EOF alone is never success: without a stated terminal status
 * the outcome is `interrupted`, carrying whatever partial output arrived so
 * the client can preserve it and check the Run's status before retrying. */
export function settleChatStream(acc: ChatStreamAccumulator): ChatStreamOutcome {
  return {
    kind: acc.terminal ?? "interrupted",
    content: acc.content,
    error: acc.error,
    runId: acc.runId,
    turnId: acc.turnId,
  };
}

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
