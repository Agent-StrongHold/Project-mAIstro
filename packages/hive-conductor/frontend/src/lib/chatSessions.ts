/** Durable Workspace chat session wire shapes (#1822). Under `lib/` for typed-client. */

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

export function sessionsListPath(workspaceId: string): string {
  return `/v1/chat/sessions?workspace_id=${encodeURIComponent(workspaceId)}`;
}

export function sessionPath(sessionId: string): string {
  return `/v1/chat/sessions/${encodeURIComponent(sessionId)}`;
}

/** Models catalog — bare fetch lives in lib/ for the typed-client ratchet. */
export function fetchModelsCatalog(): Promise<Response> {
  return fetch("/v1/settings/models", { credentials: "same-origin" });
}

/** One SSE frame of the `/v1/chat/stream` protocol (see Chat.tsx for the
 * full frame set; the dock consumes the subset below). Under `lib/` for the
 * typed-client ratchet. */
export type ChatStreamFrame = {
  type?: string;
  content?: string;
  message?: string;
  tool?: string;
  args?: Record<string, unknown>;
  summary?: string;
};

/** Streaming chat completion — bare fetch lives in lib/ for the ratchet. */
export function openChatStream(
  body: {
    model: string;
    messages: Array<{ role: string; content: string }>;
    workspace_id: string;
    session_id: string;
    /** Client logical-turn key (#1822 AC-4); optional on the wire. */
    turn_id?: string;
    pinned_text?: string;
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
