import { useCallback, useEffect, useRef, useState } from "react";
import { MessageCircle, X } from "lucide-react";
import { AGENT_PROMPT_EVENT } from "../lib/addonLibrary";
import { ApiError, apiGet, apiPost, fallbackMessage } from "../lib/api";
import { randomId } from "../lib/ids";
import type { Message } from "../lib/chatUi";
import { chatTerminalNotice } from "../lib/chatUi";
import type {
  ChatSessionDetail,
  ChatSessionKind,
  ChatSessionSummary,
  ChatStreamFrame,
} from "../lib/chatSessions";
import {
  applyChatStreamFrame,
  fetchModelsCatalog,
  initialChatStreamAccumulator,
  openChatStream,
  sessionsListPath,
  settleChatStream,
} from "../lib/chatSessions";
import { regionTitle } from "../lib/composition";
import { fetchDecisionStaging, type DecisionStagingSnapshot } from "../lib/decisionRouting";
import { DecisionStagingBadge } from "./DecisionStagingBadge";
import { isFrameForActiveContext, shouldSubmitComposerKey } from "../lib/dictation";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useWorksurfaceContext } from "../lib/worksurfaceState";

/**
 * Persistent Workshop Agent shell surface (#2549, Slice B).
 *
 * One conversation-first agent dock mounted ONCE in AppShell, so it renders on
 * every page (Home, Chat, Goals, Attention, Approvals, Design Studio, DAG
 * Builder, DAG Runs, Missions, Backlog, Capabilities, Quotas, Inner Temple,
 * CLI, Credentials, Audit, Settings). It is the same durable chat seam as the
 * Chat page — `/v1/chat/sessions` rows plus the `/v1/chat/stream` SSE frames —
 * never a second store or a competing execution path. A turn executes on the
 * canonical Chat completion service for the active Workspace, so a request
 * made here reaches the same execution path (interview, admission, Run
 * persistence, commit) as the same turn made on the Chat page.
 *
 * Honesty about what this surface does NOT yet render (#2549 review): the
 * interview runs as plain conversation — every reply (question, draft notice,
 * and the commit confirmation, which names the written Goal/Brief ids) is
 * `done`-frame text, and the exchange is durable in the session transcript.
 * The dock does not yet render the Chat page's structured brief panel
 * (per-field interview state, draft form, `written` identities as UI), and no
 * test drives a workflow or approval through this panel end-to-end. Widget
 * composition (AC-4's other half) consumes the #1046 project-first contract,
 * which is not merged at the time of this slice.
 *
 * With no active Workspace (a fresh daily-user account's first run — the
 * daily role holds no `workspaces.write`, so it cannot provision one), the
 * launcher still opens the panel and the panel says so honestly, exactly
 * like the Chat page's "No Workspace selected" refusal — never a silent
 * dead toggle whose `aria-expanded` claims a surface that never renders.
 */

// The dock's transcript is identified by the server-side session `kind`, set
// once at creation — never by title, which any user-created session can share.
// The title is display only, so the Chat page list still names the transcript.
const DOCK_SESSION_KIND: ChatSessionKind = "workspace_agent";
const DOCK_SESSION_TITLE = "Workshop Agent";

function transcriptTurns(detail: ChatSessionDetail): Message[] {
  return detail.messages
    .filter((m) => m.role === "user" || m.role === "assistant")
    .map((m) => ({
      id: m.id,
      role: m.role as Message["role"],
      content: m.content,
      timestamp: m.timestamp ? new Date(m.timestamp) : new Date(),
    }));
}

// Keep the request payload bounded — mirrors Chat.tsx's HISTORY_LIMIT.
const HISTORY_LIMIT = 20;

function generateId() {
  // Via `randomId` (CSPRNG, works over plain HTTP) — these ids name turns the
  // backend may key idempotence on (#1822 AC-4), same as Chat.tsx.
  return randomId();
}

/** The conversation half. Remounted per active Workspace (`key=` below), so a
 * Workspace switch is an unmount — no effect-body reset, and any in-flight
 * stream aborts in cleanup. */
function WorkspaceAgentConversation({
  workspaceId,
  initialPrompt,
  onPromptConsumed,
}: {
  workspaceId: string;
  initialPrompt?: string | null;
  onPromptConsumed?: () => void;
}) {
  const { active: worksurface } = useWorksurfaceContext();
  const [model, setModel] = useState("");
  const [modelsLoaded, setModelsLoaded] = useState(false);
  const [staging, setStaging] = useState<DecisionStagingSnapshot | null>(null);
  const [session, setSession] = useState<ChatSessionSummary | null>(null);
  const [turns, setTurns] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [pinnedText, setPinnedText] = useState("");
  const invalidPin = pinnedText.length > 4096 || (pinnedText !== "" && !pinnedText.trim());
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const inputRef = useRef<HTMLTextAreaElement>(null);
  const listEndRef = useRef<HTMLDivElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const epochRef = useRef(0);
  const sendInFlightRef = useRef(false);
  const composingRef = useRef(false);
  const worksurfaceRef = useRef(worksurface);
  useEffect(() => {
    worksurfaceRef.current = worksurface;
  }, [worksurface]);

  // Model catalog: first entry, same resolution as the Chat page.
  useEffect(() => {
    let cancelled = false;
    fetchModelsCatalog()
      .then((res) => res.json())
      .then((data) => {
        if (cancelled) return;
        const arr = Array.isArray(data) ? data : data.models || data.data || [];
        const list = arr
          .map((m: { id?: string; name?: string } | string) =>
            typeof m === "string" ? m : m.id || m.name || "",
          )
          .filter(Boolean);
        if (list.length > 0) setModel(list[0]);
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setModelsLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    void fetchDecisionStaging(workspaceId)
      .then((snap) => {
        if (cancelled) return;
        setStaging(snap);
      })
      .catch(() => {
        if (!cancelled) setStaging(null);
      });
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  useEffect(() => {
    // Unmount (or Workspace switch via remount) kills any in-flight stream.
    return () => {
      abortRef.current?.abort();
      epochRef.current += 1;
    };
  }, []);

  // Hydrate the dock's dedicated session for THIS Workspace on mount.
  useEffect(() => {
    let cancelled = false;
    const generation = epochRef.current;
    void (async () => {
      try {
        const list = await apiGet<ChatSessionSummary[]>(
          sessionsListPath(workspaceId),
        );
        if (cancelled || epochRef.current !== generation) return;
        const existing = list.find((s) => s.kind === DOCK_SESSION_KIND);
        if (existing) {
          // Hydrate the transcript from durable truth.
          const detail = await apiGet<ChatSessionDetail>(
            `/v1/chat/sessions/${encodeURIComponent(existing.id)}`,
          );
          if (cancelled || epochRef.current !== generation) return;
          setTurns(transcriptTurns(detail));
          // Publish session and hydrated turns together (#review: the composer
          // must not enable against the initial empty `turns` array — a send
          // here would omit all conversation history, and the later
          // `setTurns` would clobber its optimistic user/assistant bubbles).
          setSession(existing);
        } else {
          const created = await apiPost<ChatSessionDetail>("/v1/chat/sessions", {
            title: DOCK_SESSION_TITLE,
            workspace_id: workspaceId,
            kind: DOCK_SESSION_KIND,
          });
          if (cancelled || epochRef.current !== generation) return;
          // The server may adopt this user's pre-`kind` dock transcript here
          // (one-time migration), so hydrate whatever history it returns.
          setTurns(transcriptTurns(created));
          setSession({
            id: created.id,
            user_id: created.user_id,
            workspace_id: created.workspace_id,
            title: created.title,
            kind: created.kind,
            message_count: created.messages.length,
            updated_at: created.updated_at,
          });
        }
        setLoadError(null);
      } catch (e) {
        if (cancelled || epochRef.current !== generation) return;
        setSession(null);
        setTurns([]);
        setLoadError(e instanceof ApiError ? e.message : "Couldn't open the Workshop Agent.");
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  useEffect(() => {
    listEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [turns, busy]);

  const send = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (
        !trimmed || invalidPin ||
        busy ||
        sendInFlightRef.current ||
        !session ||
        !model
      ) {
        return;
      }
      sendInFlightRef.current = true;
      const sessionId = session.id;
      const epoch = epochRef.current;
      abortRef.current?.abort();
      const abort = new AbortController();
      abortRef.current = abort;

      const userTurn: Message = {
        id: generateId(),
        role: "user",
        content: trimmed,
        timestamp: new Date(),
      };
      const assistantId = generateId();
      const assistantTurn: Message = {
        id: assistantId,
        role: "assistant",
        content: "",
        status: "Thinking…",
        steps: [],
        timestamp: new Date(),
      };

      // Only completed answers are history (#3144): a failed, cancelled,
      // still-open or interrupted turn's partial output is not something the
      // model said.
      const prior = turns
        .filter((m) => m.content && !m.terminal && !m.interrupted)
        .map((m) => ({ role: m.role, content: m.content }));
      const outbound = [...prior, { role: "user" as const, content: trimmed }].slice(
        -HISTORY_LIMIT,
      );

      setTurns((prev) => [...prev, userTurn, assistantTurn]);
      setInput("");
      setBusy(true);

      const patchAssistant = (fn: (m: Message) => Message) => {
        if (epochRef.current !== epoch) return;
        setTurns((prev) =>
          prev.map((m) => (m.id === assistantId ? fn(m) : m)),
        );
      };

      const activeWs = worksurfaceRef.current;
      const scopedWs = activeWs && activeWs.workspaceId === workspaceId ? activeWs : null;
      const originProject = scopedWs?.projectId ?? null;
      const originView = scopedWs?.viewId ?? null;
      const requestId = `dock-${generateId().slice(0, 12)}`;
      const selectedRegion = scopedWs
        ? scopedWs.regions.find((r) => scopedWs.selectedInstanceIds.includes(r.id))
        : undefined;

      try {
        const res = await openChatStream(
          {
            model,
            messages: outbound,
            ...(pinnedText ? { pinned_text: pinnedText } : {}),
            workspace_id: workspaceId,
            session_id: sessionId,
            project_id: originProject ?? undefined,
            view_id: originView ?? undefined,
            request_id: requestId,
            turn_id: generateId(),
            worksurface_context: scopedWs
              ? {
                  workspace_id: workspaceId,
                  project_id: scopedWs.projectId,
                  view_id: scopedWs.viewId,
                  layout_revision: scopedWs.layoutRevision,
                  selection_ref: selectedRegion?.id,
                  selection_label: selectedRegion ? regionTitle(selectedRegion) : undefined,
                  request_id: requestId,
                  input_mode: "text",
                }
              : undefined,
          },
          abort.signal,
        );
        if (!res.ok || !res.body) {
          if (res.status === 409 && pinnedText) throw new Error('This brief interview cannot use pinned context. Remove the pin to continue the interview.');
          throw new Error(fallbackMessage(res.status));
        }

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        // #3144: the stream's frames fold into a typed accumulator. Only a
        // `completed` terminal frame is an answer; a failed, cancelled or
        // still-open Run and a transport EOF each render their own truth.
        let streamAcc = initialChatStreamAccumulator();
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split("\n\n");
          buffer = frames.pop() ?? "";
          for (const frame of frames) {
            const trimmedFrame = frame.trim();
            if (!trimmedFrame.startsWith("data:")) continue;
            const payload = trimmedFrame.slice(5).trim();
            if (!payload) continue;
            let evt: ChatStreamFrame;
            try {
              evt = JSON.parse(payload) as ChatStreamFrame;
            } catch {
              continue;
            }
            const cur = worksurfaceRef.current;
            if (
              originProject &&
              !isFrameForActiveContext(
                evt.context,
                {
                  workspaceId,
                  projectId: cur?.projectId ?? null,
                  viewId: cur?.viewId ?? null,
                },
                {
                  workspaceId,
                  projectId: originProject,
                  viewId: originView,
                },
              )
            ) {
              // Late frame from an earlier Project/view — do not bind to new view (#2809 AC3).
              continue;
            }
            if (evt.type === "status") {
              patchAssistant((m) => ({ ...m, status: evt.message }));
            } else if (evt.type === "delta") {
              streamAcc = applyChatStreamFrame(streamAcc, evt);
              if (evt.content) {
                patchAssistant((m) => ({
                  ...m,
                  status: undefined,
                  content: m.content + evt.content,
                }));
              }
            } else if (evt.type === "tool_call") {
              patchAssistant((m) => ({
                ...m,
                status: undefined,
                steps: [
                  ...(m.steps ?? []),
                  { id: generateId(), tool: evt.tool ?? "tool", status: "running" as const },
                ],
              }));
            } else if (evt.type === "tool_result") {
              patchAssistant((m) => {
                const steps = (m.steps ?? []).slice();
                for (let k = steps.length - 1; k >= 0; k--) {
                  if (steps[k].tool === evt.tool && steps[k].status === "running") {
                    steps[k] = { ...steps[k], status: "done", summary: evt.summary };
                    break;
                  }
                }
                return { ...m, steps };
              });
            } else if (evt.type === "done") {
              streamAcc = applyChatStreamFrame(streamAcc, evt);
              // Tokens already appended via `delta`; a completed frame's
              // content is the fallback only. Any other typed status keeps
              // the partial output and marks the turn with what the Run
              // recorded — a `done` frame's arrival is transport, never
              // success (#3144).
              const settled = settleChatStream(streamAcc);
              if (settled.kind === "completed") setPinnedText("");
              patchAssistant((m) => ({
                ...m,
                status: undefined,
                content: settled.kind === "completed" ? settled.content : m.content,
                terminal: settled.kind === "completed" ? undefined : settled.kind,
                failure: settled.error,
              }));
            }
          }
        }
        if (streamAcc.terminal === null) {
          // Transport ended with no stated terminal status (#3144): the turn's
          // fate is unknown — never "(no response)" painted as a finished
          // answer. Partial output stays; check the Run before retrying.
          patchAssistant((m) => ({ ...m, status: undefined, terminal: "interrupted" }));
        }
      } catch (e: unknown) {
        if (abort.signal.aborted || (e instanceof DOMException && e.name === "AbortError")) {
          return;
        }
        const message = e instanceof Error ? e.message : "stream failed";
        patchAssistant((m) => ({
          ...m,
          status: undefined,
          steps: (m.steps ?? []).map((st) =>
            st.status === "running" ? { ...st, status: "error" as const } : st,
          ),
          content: `Error: ${message}`,
        }));
      } finally {
        sendInFlightRef.current = false;
        if (epochRef.current === epoch) setBusy(false);
      }
    },
    [busy, invalidPin, model, pinnedText, session, turns, workspaceId],
  );

  const canCompose = Boolean(session && model && !loadError);

  useEffect(() => {
    if (!initialPrompt) return;
    const timer = window.setTimeout(() => {
      if (canCompose && !busy) {
        onPromptConsumed?.();
        void send(initialPrompt);
      } else if (session && modelsLoaded && !model) {
        setInput(initialPrompt);
        onPromptConsumed?.();
      }
    }, 0);
    return () => window.clearTimeout(timer);
  }, [initialPrompt, canCompose, busy, session, modelsLoaded, model, send, onPromptConsumed]);

  return (
    <div
      className="agent-dock-conversation"
      role="complementary"
      aria-label="Workshop Agent"
      data-testid="workspace-agent-dock"
    >
      {!loadError && !session && (
        <div className="agent-dock-status" role="status" style={{ padding: "10px 12px" }}>
          Opening the Workshop Agent…
        </div>
      )}
      {loadError && (
        <div className="agent-dock-empty" role="alert" style={{ padding: "10px 12px" }}>
          {loadError}
        </div>
      )}
      {session && (
        <>
          {staging && <DecisionStagingBadge staging={staging} />}
          {worksurface && worksurface.workspaceId === workspaceId && (
            <div className="agent-dock-context-bar" data-testid="agent-dock-worksurface-context">
              <span>
                Context: {worksurface.projectName} &#8250; {worksurface.viewTitle} &#183; rev{" "}
                {worksurface.layoutRevision}
              </span>
              {worksurface.selectedInstanceIds.length > 0 && (
                <button
                  type="button"
                  className="worksurface-chip-clear"
                  onClick={worksurface.onClearSelection}
                >
                  Clear focus
                </button>
              )}
            </div>
          )}
          <div className="agent-dock-messages" role="log" aria-live="polite" aria-label="Workshop Agent messages">
            {turns.length === 0 && (
              <div className="agent-dock-empty" role="status">
                Ask your Workshop Agent anything — workspace ops, workflows, runs, approvals.
              </div>
            )}
            {turns.map((turn) => (
              <div key={turn.id} className={`agent-dock-turn agent-dock-turn--${turn.role}`}>
                {(turn.steps ?? []).length > 0 && (
                  <div className="agent-dock-steps">
                    {(turn.steps ?? []).map((step) => (
                      <div key={step.id} className={`agent-dock-step agent-dock-step--${step.status}`}>
                        <span aria-hidden="true">{step.status === "done" ? "✓" : step.status === "error" ? "✕" : "⟳"}</span>
                        <span>{step.tool}</span>
                        {step.summary && <span className="agent-dock-step-summary">{step.summary}</span>}
                      </div>
                    ))}
                  </div>
                )}
                {turn.status && (
                  <div className="agent-dock-status" role="status">{turn.status}</div>
                )}
                {turn.terminal && !turn.status && (
                  <div
                    className="agent-dock-status"
                    role="status"
                    data-testid={`agent-dock-terminal-${turn.terminal}`}
                  >
                    {chatTerminalNotice(turn.terminal, turn.failure)}
                  </div>
                )}
                {turn.content && (
                  <div className="agent-dock-bubble" style={{ whiteSpace: "pre-wrap" }}>
                    {turn.content}
                    <button type="button" disabled={busy} onClick={() => {
                      const selection = window.getSelection();
                      const excerpt = selection?.toString();
                      setPinnedText(excerpt && turn.content.includes(excerpt) ? excerpt : turn.content);
                    }}>Pin passage for next request</button>
                  </div>
                )}
              </div>
            ))}
            <div ref={listEndRef} />
          </div>
          <details>
            <summary>{pinnedText ? 'Pinned by you · next request' : 'Pin text to the next request'}</summary>
            <label htmlFor="agent-dock-pinned-passage">Required passage (up to 4,096 characters)
              <textarea
                id="agent-dock-pinned-passage"
                aria-label="Required passage (up to 4,096 characters)"
                value={pinnedText}
                disabled={busy}
                onChange={e => setPinnedText(e.target.value)}
              />
            </label>
            {invalidPin && <p role="alert">Enter a nonblank passage of at most 4,096 characters. Nothing will be truncated.</p>}
            <button type="button" disabled={busy || !pinnedText} onClick={() => setPinnedText('')}>Remove pin</button>
          </details>
          <form
            className="agent-dock-composer"
            onSubmit={(e) => {
              e.preventDefault();
              void send(input);
            }}
          >
            <textarea
              ref={inputRef}
              rows={1}
              value={input}
              disabled={!canCompose || busy}
              placeholder={canCompose ? "Message your Workshop Agent…" : "Workshop Agent unavailable"}
              aria-label="Message the Workshop Agent"
              onChange={(e) => setInput(e.target.value)}
              onCompositionStart={() => {
                composingRef.current = true;
              }}
              onCompositionEnd={() => {
                composingRef.current = false;
              }}
              onKeyDown={(e) => {
                if (shouldSubmitComposerKey(e, composingRef.current)) {
                  e.preventDefault();
                  void send(input);
                }
              }}
            />
            <button
              type="submit"
              className="agent-dock-send"
              disabled={!canCompose || busy || invalidPin || !input.trim()}
              aria-label="Send to Workshop Agent"
            >
              →
            </button>
          </form>
        </>
      )}
    </div>
  );
}

export function WorkspaceAgentDock() {
  const { activeWorkspaceId } = useWorkspaces();
  const [open, setOpen] = useState(false);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const launcherRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const onPrompt = (event: Event) => {
      const detail = (event as CustomEvent<{ prompt?: string }>).detail;
      const text = typeof detail?.prompt === "string" ? detail.prompt.trim() : "";
      if (text) setPendingPrompt(text);
      setOpen(true);
      setTimeout(() => {
        document
          .querySelector<HTMLTextAreaElement>(".agent-dock-composer textarea")
          ?.focus();
      }, 0);
    };
    window.addEventListener(AGENT_PROMPT_EVENT, onPrompt);
    return () => window.removeEventListener(AGENT_PROMPT_EVENT, onPrompt);
  }, []);

  // Keyboard journeys: Escape closes the panel and restores focus to the
  // launcher; the launcher toggles with Enter/Space natively (real <button>).
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape" && open) {
      e.stopPropagation();
      setOpen(false);
      launcherRef.current?.focus();
    }
  };

  const close = useCallback(() => {
    setOpen(false);
    launcherRef.current?.focus();
  }, []);

  const clearPendingPrompt = useCallback(() => setPendingPrompt(null), []);

  return (
    <div className="agent-dock" data-testid="workspace-agent-dock-root" onKeyDown={onKeyDown}>
      {open && (
        // Opens with or without an active Workspace — a launcher that flips
        // `aria-expanded` while rendering nothing is the dead-button lie
        // (#2549 AC-6 honesty). Keyed remount per Workspace: switching
        // Workspaces is an unmount, so session state never leaks across the
        // switch and the in-flight stream aborts in cleanup.
        <WorkspaceAgentDockPanel onClose={close}>
          {activeWorkspaceId ? (
            <WorkspaceAgentConversation
              key={activeWorkspaceId}
              workspaceId={activeWorkspaceId}
              initialPrompt={pendingPrompt}
              onPromptConsumed={clearPendingPrompt}
            />
          ) : (
            <div
              className="agent-dock-conversation"
              role="complementary"
              aria-label="Workshop Agent"
              data-testid="workspace-agent-dock"
            >
              <div className="agent-dock-empty" role="status">
                No workspace selected — the Workshop Agent works inside your active Workspace.
                Create or select a Workspace, then ask here.
              </div>
            </div>
          )}
        </WorkspaceAgentDockPanel>
      )}
      <button
        ref={launcherRef}
        type="button"
        className="agent-dock-launcher"
        data-testid="workspace-agent-launcher"
        aria-expanded={open}
        aria-controls="workspace-agent-panel"
        onClick={() => {
          const next = !open;
          setOpen(next);
          if (next) {
            setTimeout(() => {
              document
                .querySelector<HTMLTextAreaElement>(".agent-dock-composer textarea")
                ?.focus();
            }, 0);
          }
        }}
        title="Workshop Agent"
      >
        <MessageCircle size={16} strokeWidth={1.5} aria-hidden />
        <span>Agent</span>
      </button>
    </div>
  );
}

function WorkspaceAgentDockPanel({
  children,
  onClose,
}: {
  children: React.ReactNode;
  onClose: () => void;
}) {
  return (
    <div id="workspace-agent-panel" className="agent-dock-panel-wrap">
      <div className="agent-dock-header">
        <span className="agent-dock-title">
          <MessageCircle size={14} strokeWidth={1.5} aria-hidden />
          Workshop Agent
        </span>
        <button
          type="button"
          className="agent-dock-close"
          onClick={onClose}
          aria-label="Close Workshop Agent"
        >
          <X size={14} aria-hidden />
        </button>
      </div>
      {children}
    </div>
  );
}
