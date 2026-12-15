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
  /** tool_result only: gate-passed sources (web_search / browse_url). */
  citations?: ChatCitation[];
  /** context only: what the server received and recorded for this turn. */
  context?: ChatContextEcho;
  /** context only: false while context is provenance, not model input. */
  in_prompt?: boolean;
  run_id?: string;
  project_id?: string;
};

/** A source a tool result cited. `url` is always http(s) after parsing. */
export type ChatCitation = { title: string; url: string; snippet: string };

/** A reference to the user's selection — an identity, never its content. */
export type ChatSelectionRef = { kind: string; id: string; label?: string | null };

/** Typed client context sent on every dock turn. Mirrors the backend's
 * strict `ChatClientContext` (models/schemas.py): unknown keys are a 422, so
 * this type is the whole contract. The Project travels as the request's
 * top-level `project_id`, which the chat route authorizes. */
export type ChatClientContext = {
  view: string;
  route: string;
  visible_panels: string[];
  selection?: ChatSelectionRef | null;
};

/** The `context` frame's echo: the received context plus the Project scope
 * the server actually recorded (absent when none was authorized). */
export type ChatContextEcho = ChatClientContext & { project_id?: string };

function str(v: unknown): string | undefined {
  return typeof v === "string" ? v : undefined;
}

function parseCitation(raw: unknown): ChatCitation | null {
  if (!raw || typeof raw !== "object") return null;
  const r = raw as Record<string, unknown>;
  const url = str(r.url);
  if (!url) return null;
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    return null;
  }
  // Defence in depth: the server already restricts to http(s); a link that
  // opens anything else is never rendered.
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  return { title: str(r.title) || parsed.hostname, url: parsed.href, snippet: str(r.snippet) ?? "" };
}

function parseContextEcho(raw: unknown): ChatContextEcho | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const r = raw as Record<string, unknown>;
  const view = str(r.view);
  const route = str(r.route);
  if (!view || !route) return undefined;
  const panels = Array.isArray(r.visible_panels)
    ? r.visible_panels.filter((p): p is string => typeof p === "string")
    : [];
  let selection: ChatSelectionRef | null = null;
  if (r.selection && typeof r.selection === "object") {
    const s = r.selection as Record<string, unknown>;
    const kind = str(s.kind);
    const id = str(s.id);
    if (kind && id) selection = { kind, id, label: str(s.label) ?? null };
  }
  const projectId = str(r.project_id);
  return {
    view,
    route,
    visible_panels: panels,
    selection,
    ...(projectId ? { project_id: projectId } : {}),
  };
}

/** Parse one SSE `data:` payload into a typed frame, or null if it is not a
 * JSON object. Every field is type-checked rather than trusted from a cast;
 * fields of the wrong type are dropped, and malformed citations are skipped
 * individually (bounded to 8, matching the server's cap). */
export function parseChatStreamFrame(payload: string): ChatStreamFrame | null {
  let raw: unknown;
  try {
    raw = JSON.parse(payload);
  } catch {
    return null;
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  const r = raw as Record<string, unknown>;
  const frame: ChatStreamFrame = {
    type: str(r.type),
    content: str(r.content),
    message: str(r.message),
    tool: str(r.tool),
    summary: str(r.summary),
    run_id: str(r.run_id),
    project_id: str(r.project_id),
  };
  if (r.args && typeof r.args === "object" && !Array.isArray(r.args)) {
    frame.args = r.args as Record<string, unknown>;
  }
  if (Array.isArray(r.citations)) {
    const citations = r.citations
      .map(parseCitation)
      .filter((c): c is ChatCitation => c !== null)
      .slice(0, 8);
    if (citations.length > 0) frame.citations = citations;
  }
  const context = parseContextEcho(r.context);
  if (context) frame.context = context;
  if (typeof r.in_prompt === "boolean") frame.in_prompt = r.in_prompt;
  return frame;
}

/** Streaming chat completion — bare fetch lives in lib/ for the ratchet. */
export function openChatStream(
  body: {
    model: string;
    messages: Array<{ role: string; content: string }>;
    workspace_id: string;
    session_id: string;
    /** Client logical-turn key (#1822 AC-4); optional on the wire. */
    turn_id?: string;
    /** The Project in view (`/w/:ws/p/:pid`); the route authorizes it. */
    project_id?: string;
    /** Typed view context (agent bar); recorded, echoed, not in the prompt. */
    client_context?: ChatClientContext;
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
