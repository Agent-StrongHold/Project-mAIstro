// Sticky worksurface-context-aware composer (#2809).
//
// Bound to the active Project & active nested worksurface view (`view_id`,
// visible/focused panels, selected item context), wired to the exact same
// durable `Workspace Agent` session as AppShell's dock & the Chat page —
// never a second bot or parallel store.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Mic, MicOff, Send, Sparkles, Undo2, X } from "lucide-react";
import { ApiError, apiGet, apiPost, fallbackMessage } from "../lib/api";
import { randomId } from "../lib/ids";
import type { Message } from "../lib/chatUi";
import type { ChatSessionDetail, ChatSessionKind, ChatSessionSummary, ChatStreamFrame, ChatTurnStatus, WorksurfaceTurnContext } from "../lib/chatSessions";
import { chatTurnStatusPath, fetchModelsCatalog, openChatStream, sessionPath, sessionsListPath } from "../lib/chatSessions";
import { applyChatStreamFrame, initialChatStreamAccumulator, settleChatStream } from "../lib/chatSessions";
import type { AdaptivePlaceResult, AdaptiveSlotsFullDetail, AdaptiveUndoResult } from "../lib/composition";
import { ADDABLE_MODULES, mintIdempotencyKey, projectViewAdaptivePath, regionTitle } from "../lib/composition";
import type { DictationSessionHandle } from "../lib/dictation";
import { appendTranscriptToDraft, getDictationAvailability, isFrameForActiveContext, shouldSubmitComposerKey, startOneShotDictation } from "../lib/dictation";
import type { HomeLayout } from "../lib/home";
import type { ComposerOutcomeBanner, WorksurfaceActiveContext, WorksurfaceComposerPhase } from "../lib/worksurfaceState";
import { Modal } from "./shared";

const DOCK_SESSION_KIND: ChatSessionKind = "workspace_agent";
const DOCK_SESSION_TITLE = "Workshop Agent";
const HISTORY_LIMIT = 20;

function extractSlotsFull(err: unknown): AdaptiveSlotsFullDetail | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const raw = err.detail;
  if (raw && typeof raw === "object" && (raw as { code?: unknown }).code === "adaptive_slots_full") {
    return raw as AdaptiveSlotsFullDetail;
  }
  return null;
}

function isRevisionConflict(err: unknown): { revision: number } | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const raw = err.detail;
  if (
    raw &&
    typeof raw === "object" &&
    typeof (raw as { revision?: unknown }).revision === "number" &&
    (raw as { code?: unknown }).code !== "adaptive_slots_full" &&
    (raw as { code?: unknown }).code !== "dirty_region_conflict"
  ) {
    return { revision: (raw as { revision: number }).revision };
  }
  return null;
}

export function WorksurfaceComposer({
  context,
  onLayoutUpdated,
  onFocusRegion,
  onRefreshLayout,
  onCreateNewView,
}: {
  context: WorksurfaceActiveContext;
  onLayoutUpdated: (next: HomeLayout) => void;
  onFocusRegion: (regionId: string) => void;
  onRefreshLayout: () => Promise<void>;
  onCreateNewView: (suggestedTitle?: string) => Promise<void>;
}) {
  const { workspaceId, projectId, projectName, viewId, viewTitle, layoutRevision, regions, selectedInstanceIds, dirtyRegionIds, availableModules } = context;
  const contextKey = `${workspaceId}:${projectId}:${viewId}`;

  // Per-view in-memory draft map (never localStorage as durable authority; #2809 AC3/AC4).
  const [draftsByKey, setDraftsByKey] = useState<Record<string, string>>({});
  const draft = draftsByKey[contextKey] ?? "";
  const draftsRef = useRef<Record<string, string>>({});
  const [inputMode, setInputMode] = useState<"text" | "dictation">("text");

  // Shared canonical Workspace Agent session + model catalog
  const [model, setModel] = useState<string>("");
  const [session, setSession] = useState<ChatSessionSummary | null>(null);
  const [turns, setTurns] = useState<Message[]>([]);
  const [sessionError, setSessionError] = useState<string | null>(null);

  // Explicit phase state machine (#2809 AC2)
  const [phase, setPhase] = useState<WorksurfaceComposerPhase>("idle");
  const [phaseDetail, setPhaseDetail] = useState<string>("");
  const [rawBanner, setBanner] = useState<ComposerOutcomeBanner | null>(null);
  const banner = rawBanner && (!rawBanner.originKey || rawBanner.originKey === contextKey) ? rawBanner : null;
  const [whyOpen, setWhyOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [mobileSheetOpen, setMobileSheetOpen] = useState(false);

  // Consent-gated one-shot dictation (#2809 AC1/AC2)
  const [dictationConsent, setDictationConsent] = useState(false);
  const [consentModalOpen, setConsentModalOpen] = useState(false);
  const dictationRef = useRef<DictationSessionHandle | null>(null);

  // Governed "Bring here" module selector (populated from GET .../composition/modules)
  const moduleOptions = useMemo(() => {
    if (availableModules.length > 0) {
      return availableModules.map((m) => ({ module_id: m.module_id, label: m.title }));
    }
    return ADDABLE_MODULES;
  }, [availableModules]);
  const [bringModule, setBringModule] = useState<string>("run-list");

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const composingRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const activeContextKeyRef = useRef(contextKey);
  const activeContextRef = useRef(context);
  const activeTurnIdRef = useRef<string | null>(null);
  const activePromptRef = useRef<string>("");
  const returnFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    activeContextRef.current = context;
  }, [context]);

  // Context switch isolation (#2809 AC3): abort active dictation immediately
  // when (workspace, project, view) changes; drafts & banners are derived per key.
  useEffect(() => {
    const prevKey = activeContextKeyRef.current;
    activeContextKeyRef.current = contextKey;
    if (prevKey !== contextKey && dictationRef.current) {
      dictationRef.current.cancel("context_changed");
      dictationRef.current = null;
    }
  }, [contextKey]);

  // Keep draft map in sync for the active context key
  const updateDraft = useCallback(
    (next: string) => {
      draftsRef.current = { ...draftsRef.current, [contextKey]: next };
      setDraftsByKey((prev) => ({ ...prev, [contextKey]: next }));
    },
    [contextKey],
  );

  // Restore an unsent draft to its originating view if the request was rejected
  // or dropped before completion, without clobbering anything newly typed.
  const restoreOriginDraft = useCallback((originKey: string, text: string) => {
    if (!text) return;
    if (!draftsRef.current[originKey]) {
      draftsRef.current = { ...draftsRef.current, [originKey]: text };
      setDraftsByKey((prev) => (prev[originKey] ? prev : { ...prev, [originKey]: text }));
    }
  }, []);

  // Auto-expand textarea up to 4 lines, then scroll (#2809 Interaction design)
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    const maxHeight = 96; // ~4 lines at 20-22px line-height + padding
    const nextHeight = Math.min(el.scrollHeight, maxHeight);
    el.style.height = `${Math.max(36, nextHeight)}px`;
    el.style.overflowY = el.scrollHeight > maxHeight ? "auto" : "hidden";
  }, [draft]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      dictationRef.current?.cancel("cancelled");
      abortRef.current?.abort();
    };
  }, []);

  // Load model catalog
  useEffect(() => {
    let alive = true;
    fetchModelsCatalog()
      .then((res) => res.json())
      .then((data) => {
        if (!alive) return;
        const arr = Array.isArray(data) ? data : data.models || data.data || [];
        const list = arr
          .map((m: { id?: string; name?: string } | string) =>
            typeof m === "string" ? m : m.id || m.name || "",
          )
          .filter(Boolean);
        if (list.length > 0) setModel(list[0]);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  // Hydrate the ONE canonical Workspace Agent session for this Workspace
  // (component is keyed by workspaceId, so Workspace switches remount cleanly)
  useEffect(() => {
    let cancelled = false;

    void (async () => {
      try {
        const list = await apiGet<ChatSessionSummary[]>(sessionsListPath(workspaceId));
        if (cancelled) return;
        const existing = list.find((s) => s.kind === DOCK_SESSION_KIND);
        if (existing) {
          const detail = await apiGet<ChatSessionDetail>(sessionPath(existing.id));
          if (cancelled) return;
          setTurns(
            detail.messages
              .filter((m) => m.role === "user" || m.role === "assistant")
              .map((m) => ({
                id: m.id,
                role: m.role as Message["role"],
                content: m.content,
                timestamp: m.timestamp ? new Date(m.timestamp) : new Date(),
              })),
          );
          setSession(existing);
        } else {
          const created = await apiPost<ChatSessionDetail>("/v1/chat/sessions", {
            title: DOCK_SESSION_TITLE,
            workspace_id: workspaceId,
            kind: DOCK_SESSION_KIND,
          });
          if (cancelled) return;
          setTurns(
            created.messages
              .filter((m) => m.role === "user" || m.role === "assistant")
              .map((m) => ({
                id: m.id,
                role: m.role as Message["role"],
                content: m.content,
                timestamp: m.timestamp ? new Date(m.timestamp) : new Date(),
              })),
          );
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
      } catch (err) {
        if (cancelled) return;
        setSession(null);
        setSessionError(
          err instanceof ApiError
            ? err.message
            : "Workspace Agent chat is unavailable right now.",
        );
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [workspaceId]);

  const fixedCount = useMemo(
    () => regions.filter((r) => r.slot_role !== "adaptive").length,
    [regions],
  );
  const adaptiveRegions = useMemo(
    () => regions.filter((r) => r.slot_role === "adaptive"),
    [regions],
  );
  const lockedAdaptiveCount = useMemo(
    () => adaptiveRegions.filter((r) => r.pinned).length,
    [adaptiveRegions],
  );
  const selectedRegions = useMemo(
    () => regions.filter((r) => selectedInstanceIds.includes(r.id)),
    [regions, selectedInstanceIds],
  );

  // Revocation handler (#2809 AC3): clear cached previews/undo & stop capture
  const handlePossibleRevocation = useCallback((err: unknown) => {
    if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
      if (dictationRef.current) {
        dictationRef.current.cancel("cancelled");
        dictationRef.current = null;
      }
      setWhyOpen(false);
    }
  }, []);

  // Build server-verified context hint attached to each turn
  const buildTurnContext = useCallback(
    (requestId: string): WorksurfaceTurnContext => ({
      workspace_id: workspaceId,
      project_id: projectId,
      view_id: viewId,
      layout_revision: layoutRevision,
      selection_ref: selectedRegions[0]?.id,
      selection_label: selectedRegions[0] ? regionTitle(selectedRegions[0]) : undefined,
      selection_refs: selectedRegions.map((r) => r.id),
      selection_labels: selectedRegions.map((r) => regionTitle(r)),
      visible_panels: regions.map((r) => ({
        instance_id: r.id,
        module: r.module,
        slot_role: r.slot_role ?? "fixed",
        pinned: r.pinned,
      })),
      request_id: requestId,
      input_mode: inputMode,
    }),
    [workspaceId, projectId, viewId, layoutRevision, selectedRegions, regions, inputMode],
  );

  // Send a conversational turn through the canonical `/v1/chat/stream` pipeline
  const sendTurn = useCallback(
    async (text: string, retryTurnId?: string) => {
      const trimmed = text.trim();
      if (!trimmed || phase !== "idle" || !session || !model) return;

      const originWs = workspaceId;
      const originProject = projectId;
      const originView = viewId;
      const originKey = `${originWs}:${originProject}:${originView}`;
      const turnId = retryTurnId ?? randomId();
      const requestId = `req-${randomId().slice(0, 12)}`;

      activeTurnIdRef.current = turnId;
      activePromptRef.current = trimmed;

      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;

      setPhase("admitting");
      setPhaseDetail("Admitting request in Workspace Agent…");
      setBanner(null);
      setWhyOpen(false);

      // Refresh the canonical shared Workspace session transcript before sending
      // so messages exchanged through the Dock remain in conversational history.
      let latestTurns = turns;
      try {
        const detail = await apiGet<ChatSessionDetail>(sessionPath(session.id));
        const synced: Message[] = detail.messages
          .filter((m) => m.role === "user" || m.role === "assistant")
          .map((m) => ({
            id: m.id,
            role: m.role as Message["role"],
            content: m.content,
            timestamp: m.timestamp ? new Date(m.timestamp) : new Date(),
          }));
        latestTurns = synced;
        setTurns(synced);
      } catch {
        // Fall back to in-memory turns if transcript refresh fails transiently.
      }

      const prior = latestTurns
        .filter((m) => m.content)
        .map((m) => ({ role: m.role, content: m.content }));
      const outbound = [...prior, { role: "user" as const, content: trimmed }].slice(
        -HISTORY_LIMIT,
      );

      if (!retryTurnId) {
        updateDraft("");
        setInputMode("text");
      }

      try {
        const res = await openChatStream(
          {
            model,
            messages: outbound,
            workspace_id: originWs,
            session_id: session.id,
            project_id: originProject,
            view_id: originView,
            request_id: requestId,
            turn_id: turnId,
            worksurface_context: buildTurnContext(requestId),
          },
          controller.signal,
        );

        if (!res.ok || !res.body) {
          restoreOriginDraft(originKey, trimmed);
          const msg = fallbackMessage(res.status);
          if (res.status === 401 || res.status === 403) {
            setBanner({
              kind: "error",
              text: `Access denied (${res.status}): ${msg}`,
              originKey,
            });
          } else {
            setBanner({
              kind: "error",
              text: msg,
              originKey,
              turnId,
              canCheckStatus: true,
              canRetry: true,
              retryPrompt: trimmed,
            });
          }
          return;
        }

        setPhase("streaming");
        setPhaseDetail("Workspace Agent is working on your request…");

        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        // #3144: the stream's frames fold into a typed accumulator; the
        // outcome is what the canonical Run recorded, and a transport EOF
        // alone is never success.
        let streamAcc = initialChatStreamAccumulator();
        let frameMatchedActive = true;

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
            const current = activeContextRef.current;
            const matches = isFrameForActiveContext(
              evt.context,
              {
                workspaceId: current.workspaceId,
                projectId: current.projectId,
                viewId: current.viewId,
              },
              {
                workspaceId: originWs,
                projectId: originProject,
                viewId: originView,
              },
            );
            if (!matches) {
              // Late result belongs to originating context — NEVER bind to the new view (#2809 AC3).
              frameMatchedActive = false;
              continue;
            }
            if (evt.type === "status" && evt.message) {
              setPhaseDetail(evt.message);
            } else if (evt.type === "delta" || evt.type === "done") {
              streamAcc = applyChatStreamFrame(streamAcc, evt);
            }
          }
        }

        if (!frameMatchedActive || activeContextKeyRef.current !== originKey) {
          return;
        }

        const outcome = settleChatStream(streamAcc);

        const userMsg: Message = {
          id: `${turnId}:u`,
          role: "user",
          content: trimmed,
          timestamp: new Date(),
        };
        // #3144: only a completed terminal frame is an answer. Failure,
        // cancellation, a Run still open, and a transport EOF each render
        // their own truth — with the partial output preserved and the draft
        // restored for retry — and none of them paints an assistant success.
        if (outcome.kind === "completed") {
          const assistantMsg: Message = {
            id: `${turnId}:a`,
            role: "assistant",
            content: outcome.content || "(no response)",
            timestamp: new Date(),
          };
          setTurns((prev) => [...prev, userMsg, assistantMsg]);
          setBanner({
            kind: "ok",
            text: outcome.content
              ? outcome.content.length > 160
                ? `${outcome.content.slice(0, 157)}…`
                : outcome.content
              : "Workspace Agent answered in your conversation.",
            originKey,
            runId: outcome.runId,
            turnId,
          });
          return;
        }
        setTurns((prev) => [...prev, userMsg]);
        if (outcome.kind === "failed") {
          setBanner({
            kind: "error",
            text: outcome.error
              ? `Workspace Agent turn failed (${outcome.error}). Your draft is preserved — retry when ready.`
              : "Workspace Agent turn failed. Your draft is preserved — retry when ready.",
            originKey,
            runId: outcome.runId,
            turnId: outcome.turnId ?? turnId,
            canCheckStatus: true,
            canRetry: true,
            retryPrompt: trimmed,
          });
          return;
        }
        if (outcome.kind === "cancelled") {
          setBanner({
            kind: "info",
            text: "Workspace Agent turn was cancelled on the server — nothing was committed. Safe to retry.",
            originKey,
            runId: outcome.runId,
            turnId: outcome.turnId ?? turnId,
            canCheckStatus: true,
            canRetry: true,
            retryPrompt: trimmed,
          });
          return;
        }
        if (outcome.kind === "pending") {
          setBanner({
            kind: "warn",
            text: "Workspace Agent turn is still running on the server. Check status before retrying — a retry is refused while the Run is open.",
            originKey,
            runId: outcome.runId,
            turnId: outcome.turnId ?? turnId,
            canCheckStatus: true,
          });
          return;
        }
        // Transport ended with no truthful terminal status (#3144): unknown,
        // never success.
        setBanner({
          kind: "warn",
          text: "The connection ended before a terminal answer arrived. Completion is unknown — check status before retrying.",
          originKey,
          runId: outcome.runId,
          turnId,
          canCheckStatus: true,
          canRetry: true,
          retryPrompt: trimmed,
        });
      } catch (err) {
        restoreOriginDraft(originKey, trimmed);
        if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
          // Distinguish confirmed cancel vs unknown completion (#2809 AC2).
          setBanner({
            kind: "warn",
            text: "Request cancelled in the browser. Server completion is unknown — check status before retrying.",
            originKey,
            turnId,
            canCheckStatus: true,
            canRetry: true,
            retryPrompt: trimmed,
          });
          return;
        }
        const offline = typeof navigator !== "undefined" && navigator.onLine === false;
        setBanner({
          kind: "error",
          text: offline
            ? "You appear to be offline. Your draft is preserved — reconnect and check status before retrying."
            : err instanceof Error
              ? err.message
              : "Connection dropped before the response completed.",
          originKey,
          turnId,
          canCheckStatus: true,
          canRetry: true,
          retryPrompt: trimmed,
        });
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
        }
        setPhase("idle");
        setPhaseDetail("");
      }
    },
    [
      phase,
      session,
      model,
      workspaceId,
      projectId,
      viewId,
      turns,
      updateDraft,
      restoreOriginDraft,
      buildTurnContext,
    ],
  );

  // Refresh by turn/request ID before retrying (#2809 AC2)
  const checkTurnStatus = useCallback(async (turnId: string) => {
    try {
      const status = await apiGet<ChatTurnStatus>(chatTurnStatusPath(turnId));
      if (status.status === "completed") {
        setBanner({
          kind: "ok",
          text: status.content
            ? `Turn already completed (Run ${status.run_id ?? "recorded"}): ${status.content.slice(0, 140)}`
            : `Turn already completed on the server (Run ${status.run_id ?? "recorded"}). No retry needed.`,
          originKey: activeContextKeyRef.current,
          runId: status.run_id,
          turnId,
        });
      } else if (status.status === "cancelled") {
        setBanner({
          kind: "info",
          text: "Confirmed cancelled on the server — no turn was committed. Safe to retry.",
          originKey: activeContextKeyRef.current,
          turnId,
          canRetry: Boolean(activePromptRef.current),
          retryPrompt: activePromptRef.current,
        });
      } else {
        setBanner({
          kind: "info",
          text: `Server status for this request: ${status.status}.`,
          originKey: activeContextKeyRef.current,
          turnId,
          canCheckStatus: true,
        });
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        // Absent receipt is NOT proof of nonexecution (server restart or ring eviction).
        setBanner({
          kind: "warn",
          text: "Completion status is unknown (no server receipt found — the server may have restarted or evicted older receipts). Check the conversation transcript before retrying to avoid duplicate execution.",
          originKey: activeContextKeyRef.current,
          turnId,
          canCheckStatus: true,
          canRetry: Boolean(activePromptRef.current),
          retryPrompt: activePromptRef.current,
        });
      } else {
        setBanner({
          kind: "error",
          text: err instanceof ApiError ? err.message : "Could not check request status.",
          originKey: activeContextKeyRef.current,
          turnId,
          canCheckStatus: true,
        });
      }
    }
  }, []);

  // Governed "bring it here" adaptive placement (#2809 Contract #3-#5)
  const runBringItHere = useCallback(
    async (moduleId: string, opts?: { replaceRegionId?: string; reason?: string }) => {
      if (phase !== "idle") return;
      const originWs = workspaceId;
      const originProject = projectId;
      const originView = viewId;
      const originKey = `${originWs}:${originProject}:${originView}`;
      const requestId = `place-${randomId().slice(0, 12)}`;
      const label =
        moduleOptions.find((m) => m.module_id === moduleId)?.label ?? moduleId;

      setPhase("placing");
      setPhaseDetail(`Opening ${label} in Agent space…`);
      setWhyOpen(false);

      try {
        const res = await apiPost<AdaptivePlaceResult>(
          projectViewAdaptivePath(originWs, originProject, originView, "place"),
          {
            module: moduleId,
            reason: opts?.reason ?? `Requested ${label} in ${viewTitle}`,
            replaceRegionId: opts?.replaceRegionId,
            dirtyRegionIds,
            requestId,
            expectedRevision: layoutRevision,
            idempotencyKey: mintIdempotencyKey("bring"),
          },
        );
        // Context-isolation guard (#2809 AC3): never apply late layout results to a new view!
        if (activeContextKeyRef.current !== originKey) return;

        if (res.outcome === "focused_existing" && res.matchedRegionId) {
          onFocusRegion(res.matchedRegionId);
          setBanner({
            kind: "info",
            text: `${label} is already open in this view — highlighted without duplicating.`,
            reason: res.reason,
            provenance: res.provenance,
            originKey,
            undo: null,
          });
        } else {
          onLayoutUpdated({
            revision: res.revision,
            updatedAt: res.updatedAt,
            regions: res.regions,
          });
          const slotNum =
            res.placedRegion?.adaptive_slot !== undefined && res.placedRegion?.adaptive_slot !== null
              ? res.placedRegion.adaptive_slot + 1
              : 1;
          setBanner({
            kind: "ok",
            text:
              res.outcome === "replaced"
                ? `${label} · replaced Adaptive 0${slotNum} (rev ${res.revision}).`
                : `${label} · opened in Adaptive 0${slotNum} beside your panels (rev ${res.revision}).`,
            reason: res.reason,
            provenance: res.provenance,
            undo: res.undo,
            originKey,
          });
        }
      } catch (err) {
        if (activeContextKeyRef.current !== originKey) return;
        handlePossibleRevocation(err);

        const full = extractSlotsFull(err);
        if (full) {
          setBanner({
            kind: "warn",
            text:
              full.replaceable.length > 0
                ? `Both adaptive slots are occupied. Choose a slot to replace for ${label}, open a new view, or cancel.`
                : `Both adaptive slots are busy (${full.lockedCount} locked, ${full.dirtyBlocked.length} being edited). Open a new view or cancel.`,
            originKey,
            slotsFull: {
              module: moduleId,
              reason: opts?.reason,
              replaceable: full.replaceable,
              lockedCount: full.lockedCount,
              dirtyBlocked: full.dirtyBlocked,
            },
          });
          return;
        }

        const conflict = isRevisionConflict(err);
        if (conflict) {
          setBanner({
            kind: "warn",
            text: `Your layout changed on the server (rev ${conflict.revision}). Refresh and choose where to open ${label}.`,
            originKey,
            canRefreshLayout: true,
          });
          return;
        }

        if (err instanceof ApiError && err.status === 403) {
          setBanner({
            kind: "error",
            text: err.message || "Locked adaptive slots cannot be overwritten. Unlock a slot or open a new view.",
            originKey,
          });
          return;
        }

        setBanner({
          kind: "error",
          text: err instanceof ApiError ? err.message : `Couldn't open ${label} here.`,
          originKey,
        });
      } finally {
        setPhase("idle");
        setPhaseDetail("");
      }
    },
    [phase, workspaceId, projectId, viewId, viewTitle, layoutRevision, dirtyRegionIds, moduleOptions, onFocusRegion, onLayoutUpdated, handlePossibleRevocation],
  );

  // Surgical Undo layout (#2809 Contract #5)
  const runUndoLayout = useCallback(
    async (undoToken: string) => {
      if (phase !== "idle") return;
      const originKey = `${workspaceId}:${projectId}:${viewId}`;
      setPhase("placing");
      setPhaseDetail("Undoing last adaptive layout placement…");
      setWhyOpen(false);

      try {
        const res = await apiPost<AdaptiveUndoResult>(
          projectViewAdaptivePath(workspaceId, projectId, viewId, "undo"),
          {
            undoToken,
            dirtyRegionIds,
            expectedRevision: layoutRevision,
            idempotencyKey: mintIdempotencyKey("undo"),
          },
        );
        if (activeContextKeyRef.current !== originKey) return;
        onLayoutUpdated({
          revision: res.revision,
          updatedAt: res.updatedAt,
          regions: res.regions,
        });
        setBanner({
          kind: "info",
          text: res.restoredRegion
            ? `Layout undone — restored ${regionTitle(res.restoredRegion)} (rev ${res.revision}).`
            : `Layout undone — removed the temporary panel (rev ${res.revision}).`,
          originKey,
          undo: null,
        });
      } catch (err) {
        if (activeContextKeyRef.current !== originKey) return;
        handlePossibleRevocation(err);
        setBanner({
          kind: "warn",
          text:
            err instanceof ApiError
              ? err.message
              : "Could not undo that layout placement.",
          originKey,
          canRefreshLayout: err instanceof ApiError && err.status === 409,
        });
      } finally {
        setPhase("idle");
        setPhaseDetail("");
      }
    },
    [phase, workspaceId, projectId, viewId, layoutRevision, dirtyRegionIds, onLayoutUpdated, handlePossibleRevocation],
  );

  // Consent-gated one-shot dictation trigger (#2809 AC1/AC2)
  const beginDictation = useCallback(
    (consentConfirmed: boolean) => {
      const originKey = activeContextKeyRef.current;
      const handle = startOneShotDictation({
        consentGranted: consentConfirmed,
        contextKey: originKey,
        getCurrentContextKey: () => activeContextKeyRef.current,
        onStart: () => {
          setPhase("capturing");
          setPhaseDetail("Listening once… speak, then review transcript before sending.");
          setBanner(null);
        },
        onTranscript: (transcript) => {
          const next = appendTranscriptToDraft(draftsRef.current[originKey] ?? "", transcript);
          draftsRef.current = { ...draftsRef.current, [originKey]: next };
          setDraftsByKey((prev) => ({ ...prev, [originKey]: next }));
          if (activeContextKeyRef.current === originKey) {
            setInputMode("dictation");
            setBanner({
              kind: "info",
              text: "Transcript ready — review or edit below, then press Send.",
              originKey,
            });
            textareaRef.current?.focus();
          }
        },
        onError: (_code, message) => {
          setBanner({
            kind: _code === "cancelled" ? "info" : "warn",
            text: message,
            originKey,
          });
        },
        onEnd: () => {
          dictationRef.current = null;
          setPhase((prev) => (prev === "capturing" ? "idle" : prev));
          setPhaseDetail("");
        },
      });
      dictationRef.current = handle;
    },
    [],
  );

  const onMicClick = () => {
    if (phase === "capturing" && dictationRef.current) {
      dictationRef.current.stop();
      return;
    }
    if (phase !== "idle") return;
    const availability = getDictationAvailability();
    if (!availability.available) {
      setBanner({
        kind: "warn",
        text: availability.message,
        originKey: contextKey,
      });
      textareaRef.current?.focus();
      return;
    }
    if (!dictationConsent) {
      setConsentModalOpen(true);
      return;
    }
    beginDictation(true);
  };

  // Phase-aware Cancel (#2809 AC2)
  const onCancelActivePhase = () => {
    if (phase === "capturing" && dictationRef.current) {
      dictationRef.current.cancel("cancelled");
      dictationRef.current = null;
      setPhase("idle");
      setPhaseDetail("");
      return;
    }
    if ((phase === "admitting" || phase === "streaming") && abortRef.current) {
      abortRef.current.abort();
      return;
    }
    if (phase === "placing") {
      setPhase("idle");
      setPhaseDetail("");
      setBanner({
        kind: "warn",
        text: "Placement cancelled locally. Refresh layout to confirm server state.",
        originKey: contextKey,
        canRefreshLayout: true,
      });
    }
  };

  const canSend = Boolean(session && model && !sessionError && draft.trim() && phase === "idle");

  return (
    <footer
      className="worksurface-composer"
      aria-label="Worksurface Agent composer"
      data-testid="worksurface-composer"
      data-phase={phase}
      data-context-key={contextKey}
    >
      {/* Transparent context chips row: what is in focus / attached to this turn */}
      <div className="worksurface-composer-head">
        <span className="worksurface-composer-agent">
          <Sparkles size={14} strokeWidth={1.75} aria-hidden />
          <span>Workspace Agent</span>
        </span>

        <div className="worksurface-context-chips" aria-label="Attached worksurface context">
          <span className="worksurface-context-chip" data-testid="composer-context-view">
            {projectName} &#8250; {viewTitle} &#183; rev {layoutRevision}
          </span>
          <span className="worksurface-context-chip worksurface-context-chip--meta" data-testid="composer-context-panels">
            {fixedCount} fixed &#183; {adaptiveRegions.length}/2 adaptive ({lockedAdaptiveCount} locked)
          </span>
          {selectedRegions.map((sel) => (
            <span
              key={sel.id}
              className="worksurface-context-chip worksurface-context-chip--selection"
              data-testid="composer-context-selection"
            >
              Focus: {regionTitle(sel)}
            </span>
          ))}
          {selectedRegions.length > 0 && (
            <button
              type="button"
              className="worksurface-chip-clear"
              data-testid="composer-clear-selection"
              onClick={context.onClearSelection}
            >
              Clear selection
            </button>
          )}
        </div>

        <div className="worksurface-composer-meta-actions">
          <button
            type="button"
            className="worksurface-ctrl-btn"
            data-testid="composer-toggle-details"
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen((v) => !v)}
          >
            {detailsOpen ? "Hide conversation" : `Conversation (${turns.length})`}
          </button>
          <button
            type="button"
            className="worksurface-ctrl-btn worksurface-mobile-sheet-trigger"
            data-testid="composer-mobile-results-btn"
            onClick={(e) => {
              returnFocusRef.current = e.currentTarget;
              setMobileSheetOpen(true);
            }}
          >
            Results
          </button>
        </div>
      </div>

      {/* Main composer form: auto-expanding textarea + Bring here + Mic + Send */}
      <form
        className="worksurface-composer-row"
        onSubmit={(e) => {
          e.preventDefault();
          void sendTurn(draft);
        }}
      >
        <textarea
          ref={textareaRef}
          rows={1}
          value={draft}
          disabled={phase === "admitting" || phase === "streaming"}
          className="worksurface-composer-input"
          data-testid="worksurface-composer-input"
          aria-label={`Message Workspace Agent in ${viewTitle}`}
          placeholder={
            sessionError
              ? "Chat unavailable — use Bring here to place panels"
              : `Ask Workspace Agent about ${viewTitle}… (Enter to send, Shift+Enter for newline)`
          }
          onChange={(e) => {
            updateDraft(e.target.value);
            if (inputMode === "dictation" && !e.target.value.trim()) {
              setInputMode("text");
            }
          }}
          onCompositionStart={() => {
            composingRef.current = true;
          }}
          onCompositionEnd={() => {
            composingRef.current = false;
          }}
          onKeyDown={(e) => {
            if (shouldSubmitComposerKey(e, composingRef.current)) {
              e.preventDefault();
              void sendTurn(draft);
            }
          }}
        />

        {/* Governed "Bring here" control using authorized module catalog */}
        <div className="worksurface-bring-group">
          <select
            id="worksurface-bring-select"
            className="worksurface-bring-select"
            data-testid="composer-bring-select"
            aria-label="Choose panel to bring here"
            value={bringModule}
            disabled={phase !== "idle"}
            onChange={(e) => setBringModule(e.target.value)}
          >
            {moduleOptions.map((opt) => (
              <option key={opt.module_id} value={opt.module_id}>
                {opt.label}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="worksurface-ctrl-btn"
            data-testid="composer-bring-btn"
            disabled={phase !== "idle"}
            onClick={() => void runBringItHere(bringModule)}
          >
            Bring here
          </button>
        </div>

        {/* Consent-gated one-shot Mic dictation */}
        <button
          type="button"
          className={`worksurface-mic-btn${phase === "capturing" ? " recording" : ""}`}
          data-testid="composer-mic-btn"
          aria-pressed={phase === "capturing"}
          aria-label={phase === "capturing" ? "Stop listening" : "Dictate message"}
          disabled={phase !== "idle" && phase !== "capturing"}
          onClick={onMicClick}
        >
          {phase === "capturing" ? (
            <>
              <MicOff size={15} aria-hidden />
              <span>Stop</span>
            </>
          ) : (
            <>
              <Mic size={15} aria-hidden />
              <span>Mic</span>
            </>
          )}
        </button>

        <button
          type="submit"
          className="worksurface-primary-btn worksurface-send-btn"
          data-testid="composer-send-btn"
          disabled={!canSend}
          aria-label="Send message to Workspace Agent"
        >
          <Send size={14} aria-hidden />
          <span>Send</span>
        </button>
      </form>

      {/* Live phase progress strip with phase-aware Cancel */}
      {phase !== "idle" && (
        <div
          className="worksurface-composer-status worksurface-composer-status--info"
          role="status"
          aria-live="polite"
          data-testid="composer-phase-status"
        >
          <span>{phaseDetail || "Working…"}</span>
          <div className="worksurface-status-actions">
            <button
              type="button"
              className="worksurface-ctrl-btn"
              data-testid="composer-cancel-btn"
              onClick={onCancelActivePhase}
            >
              Cancel
            </button>
            <button
              type="button"
              className="worksurface-ctrl-btn"
              onClick={() => setDetailsOpen(true)}
            >
              Show details
            </button>
          </div>
        </div>
      )}

      {/* Polite status & outcome bar: Why here?, Undo layout, Replace/New view/Cancel, Check status */}
      {phase === "idle" && banner && (
        <div
          className={`worksurface-composer-status worksurface-composer-status--${banner.kind}`}
          role="status"
          aria-live="polite"
          data-testid="composer-outcome-banner"
        >
          <span className="worksurface-status-text">{banner.text}</span>
          <div className="worksurface-status-actions">
            {banner.reason && (
              <button
                type="button"
                className="worksurface-ctrl-btn"
                data-testid="composer-why-btn"
                aria-expanded={whyOpen}
                onClick={() => setWhyOpen((v) => !v)}
              >
                Why here?
              </button>
            )}
            {banner.undo && (
              <button
                type="button"
                className="worksurface-ctrl-btn"
                data-testid="composer-undo-layout-btn"
                onClick={() => void runUndoLayout(banner.undo!.token)}
              >
                <Undo2 size={13} aria-hidden />
                <span>Undo layout</span>
              </button>
            )}
            {banner.canCheckStatus && banner.turnId && (
              <button
                type="button"
                className="worksurface-ctrl-btn"
                data-testid="composer-check-status-btn"
                onClick={() => void checkTurnStatus(banner.turnId!)}
              >
                Check status
              </button>
            )}
            {banner.canRetry && banner.retryPrompt && banner.turnId && (
              <button
                type="button"
                className="worksurface-primary-btn"
                data-testid="composer-retry-btn"
                onClick={() => void sendTurn(banner.retryPrompt!, banner.turnId!)}
              >
                Retry
              </button>
            )}
            {banner.canRefreshLayout && (
              <button
                type="button"
                className="worksurface-ctrl-btn"
                data-testid="composer-refresh-layout-btn"
                onClick={() => {
                  setBanner(null);
                  void onRefreshLayout();
                }}
              >
                Refresh layout
              </button>
            )}
            <button
              type="button"
              className="worksurface-chip-clear"
              aria-label="Dismiss status"
              onClick={() => {
                setBanner(null);
                setWhyOpen(false);
              }}
            >
              <X size={13} aria-hidden />
            </button>
          </div>
        </div>
      )}

      {/* Full adaptive rail explicit choices: Replace ... / New view / Cancel (#2809 Contract #5) */}
      {phase === "idle" && banner?.slotsFull && (
        <div className="worksurface-choice-bar" data-testid="composer-slots-full-choices">
          {banner.slotsFull.replaceable.map((slot) => (
            <button
              key={slot.id}
              type="button"
              className="worksurface-ctrl-btn"
              data-testid={`composer-replace-slot-${slot.adaptiveSlot ?? 0}`}
              onClick={() =>
                void runBringItHere(banner.slotsFull!.module, {
                  replaceRegionId: slot.id,
                  reason: banner.slotsFull!.reason,
                })
              }
            >
              Replace {slot.title} (Slot {(slot.adaptiveSlot ?? 0) + 1})
            </button>
          ))}
          <button
            type="button"
            className="worksurface-ctrl-btn"
            data-testid="composer-new-view-choice"
            onClick={() => {
              const modLabel =
                moduleOptions.find((m) => m.module_id === banner.slotsFull?.module)?.label ??
                "Workspace";
              setBanner(null);
              void onCreateNewView(modLabel);
            }}
          >
            New view
          </button>
          <button
            type="button"
            className="worksurface-chip-clear"
            data-testid="composer-cancel-choice"
            onClick={() => setBanner(null)}
          >
            Cancel
          </button>
        </div>
      )}

      {/* Transparent provenance card for "Why here?" (never hidden model reasoning) */}
      {whyOpen && banner?.reason && (
        <div className="worksurface-why-card" data-testid="composer-why-card">
          <div>
            <strong>Why placed here:</strong> {banner.reason}
          </div>
          {banner.provenance && (
            <div className="worksurface-why-meta">
              {banner.provenance.module && <span>Module: {banner.provenance.module}</span>}
              {banner.provenance.requestId && <span>Request: {banner.provenance.requestId}</span>}
              {banner.provenance.runId && <span>Run: {banner.provenance.runId}</span>}
              <span>Protected fixed &amp; locked panels were left untouched.</span>
            </div>
          )}
        </div>
      )}

      {/* Inline conversation & Run citations drawer (same durable session as Chat & Dock) */}
      {detailsOpen && (
        <div
          className="worksurface-conversation-drawer"
          role="log"
          aria-live="polite"
          aria-label="Workspace Agent conversation"
          data-testid="composer-conversation-drawer"
        >
          <div className="worksurface-conversation-drawer-head">
            <span>Shared Workspace Agent session ({turns.length} messages)</span>
            <Link to="/chat" className="worksurface-chat-link">
              Open full Chat &#8599;
            </Link>
          </div>
          {sessionError ? (
            <p className="muted" style={{ margin: 0 }}>{sessionError}</p>
          ) : turns.length === 0 ? (
            <p className="muted" style={{ margin: 0 }}>
              No conversation messages yet. Ask a question or bring a panel into Agent space.
            </p>
          ) : (
            <div className="worksurface-conversation-list">
              {turns.slice(-6).map((t) => (
                <div
                  key={t.id}
                  className={`worksurface-conv-msg worksurface-conv-msg--${t.role}`}
                >
                  <strong>{t.role === "user" ? "You" : "Agent"}:</strong> {t.content}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Explicit dictation privacy consent dialog (#2809 Interaction design) */}
      <Modal
        open={consentModalOpen}
        onClose={() => setConsentModalOpen(false)}
        title="Dictate to Workspace Agent"
        description="Your browser may send microphone audio to its speech recognition service for remote audio processing."
      >
        <div style={{ display: "grid", gap: 12 }} data-testid="dictation-consent-dialog">
          <p style={{ margin: 0, fontSize: 13 }}>
            Dictation listens once (never always-on) and places the transcript into the text box so
            you can review or edit it before sending. Nothing is submitted automatically, and your
            existing draft is always preserved.
          </p>
          <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
            <button
              type="button"
              className="worksurface-ctrl-btn"
              data-testid="dictation-consent-cancel"
              onClick={() => setConsentModalOpen(false)}
            >
              Cancel
            </button>
            <button
              type="button"
              className="worksurface-primary-btn"
              data-testid="dictation-consent-accept"
              onClick={() => {
                setConsentModalOpen(false);
                setDictationConsent(true);
                beginDictation(true);
              }}
            >
              Start listening
            </button>
          </div>
        </div>
      </Modal>

      {/* Mobile labeled results sheet with Back returning focus to exact selection */}
      <Modal
        open={mobileSheetOpen}
        onClose={() => {
          setMobileSheetOpen(false);
          window.setTimeout(() => returnFocusRef.current?.focus(), 0);
        }}
        title={`Agent results · ${viewTitle}`}
        description="Adaptive panels and recent Workspace Agent replies for this view."
      >
        <div style={{ display: "grid", gap: 12 }} data-testid="composer-mobile-sheet">
          {banner && <p style={{ margin: 0, fontSize: 13 }}>{banner.text}</p>}
          <div style={{ display: "grid", gap: 6 }}>
            <strong style={{ fontSize: 13 }}>Adaptive space ({adaptiveRegions.length}/2)</strong>
            {adaptiveRegions.length === 0 ? (
              <p className="muted" style={{ margin: 0 }}>No adaptive panels open yet.</p>
            ) : (
              adaptiveRegions.map((r) => (
                <div key={r.id} className="worksurface-mobile-sheet-item">
                  <span>{regionTitle(r)}</span>
                  <span className="muted">{r.pinned ? "Locked" : "Temporary"}</span>
                </div>
              ))
            )}
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button
              type="button"
              className="worksurface-primary-btn"
              data-testid="composer-mobile-sheet-back"
              onClick={() => {
                setMobileSheetOpen(false);
                window.setTimeout(() => returnFocusRef.current?.focus(), 0);
              }}
            >
              Back
            </button>
          </div>
        </div>
      </Modal>
    </footer>
  );
}
