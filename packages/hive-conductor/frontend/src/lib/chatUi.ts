/** Chat page UI shapes (#1822). Under `lib/` for the typed-client ratchet. */

export type Role = "user" | "assistant";
export type StepStatus = "running" | "done" | "error";

export interface ToolStep {
  id: string;
  tool: string;
  args?: Record<string, unknown>;
  status: StepStatus;
  summary?: string;
}

export interface Message {
  id: string;
  role: Role;
  content: string;
  reasoning?: string; // assistant only — streamed thinking / reasoning tokens
  steps?: ToolStep[]; // assistant only — the live tool/status timeline
  status?: string; // assistant only — transient status line while streaming
  /** True when the stream was aborted mid-turn (#1822); not a completed answer. */
  interrupted?: boolean;
  /** The stream's typed terminal status (#3144) when the turn did not
   * complete: `failed` (the failure's category in `failure`), `cancelled`,
   * `pending` for a Run still open on the server, or `interrupted` for a
   * transport that ended with no stated status. The bubble keeps whatever
   * partial output arrived; none of these is an assistant answer. */
  terminal?: ChatTerminalStatus;
  failure?: string | null;
  timestamp: Date;
}

/** The non-success terminal statuses a chat turn may settle into (#3144). */
export type ChatTerminalStatus = "failed" | "cancelled" | "pending" | "interrupted";

/** What a non-completed turn's marker says (#3144): the Run's recorded fate
 * and what the person can do about it. Pure, so every surface that renders a
 * `Message` says the same thing for the same truth. */
export function chatTerminalNotice(
  kind: ChatTerminalStatus,
  failure: string | null | undefined,
): string {
  switch (kind) {
    case "failed":
      return failure
        ? `Turn failed (${failure}). Your message is kept — retry when ready.`
        : "Turn failed. Your message is kept — retry when ready.";
    case "cancelled":
      return "Turn was cancelled on the server — nothing was committed. Safe to retry.";
    case "pending":
      return "Turn is still running on the server. Check its status before retrying — a retry is refused while it is open.";
    default:
      return "Connection ended before a terminal answer arrived — completion is unknown. Reopen the session for persisted truth.";
  }
}

/** The brief so far, as the chat stream's `brief` event carries it
 * (SPEC-091726-7c2a): the interview's summary and next question while it is
 * open, or the draft once the person committed. */
export interface BriefField {
  key: string;
  label: string;
  value: string | null;
  source: "user" | "verbatim" | "record" | "assumed" | "open";
}

export interface BriefWrittenItem {
  kind: "goal" | "creative_brief";
  goal_id?: string;
  revision?: number | null;
  brief_id?: string;
  lineage_id?: string | null;
  version?: number | null;
}

/** The durable commit result (#1823): present on commit turns, truthfully
 * naming what was written (or why the commit could not be). ``refused`` is
 * the boundary's typed rejection (authorization, a draft the gate no longer
 * accepts) — nothing was written and the draft stays open. */
export interface BriefCommit {
  status: "committed" | "already_committed" | "unavailable" | "failed" | "refused";
  recovered?: boolean;
  goal_id?: string;
  goal_revision?: number;
  brief_id?: string;
  lineage_id?: string;
  brief_version?: number;
  reason?: string;
}

export interface BriefView {
  event: string;
  summary: {
    known: number;
    needed: number;
    ready: boolean;
    fields: BriefField[];
    notes: string[];
  } | null;
  question: {
    key: string;
    label: string;
    question: string;
    can_assume: boolean;
  } | null;
  draft?: { fields: Record<string, string>; assumed: string[]; notes: string[] };
  written?: BriefWrittenItem[];
  commit?: BriefCommit;
}

export interface Session {
  id: string;
  title: string;
  messages: Message[];
  createdAt: Date;
  brief?: BriefView | null;
}
