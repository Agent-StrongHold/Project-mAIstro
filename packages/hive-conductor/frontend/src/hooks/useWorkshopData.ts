/** Canonical Workspace data projection hook for Layer 3 View templates.
 *
 * Reads ONLY from real backend routes — never invents statuses, deadlines,
 * or fabricated records. When a service returns empty or unavailable, the
 * honest state is passed straight to the View template.
 */

import { useCallback, useEffect, useState } from "react";
import { ApiError, apiGet, apiPatch, apiPost } from "../lib/api";
import type { HomeLayout, HomeProjections } from "../lib/home";
import { layoutPath, projectionsPath } from "../lib/home";
import type { AttentionItem, AttentionPayload } from "../lib/attention";
import { attentionPath, dismissAttentionItem, submitHitlAnswer, parseHitlAnswerHref, hitlAnswerBody } from "../lib/attention";
import type { GoalView } from "../lib/goalInspection";
import type { CapabilityApproval, CapabilityApprovalsList, PendingHitlWork } from "../lib/approvals";
import { CAPABILITY_APPROVALS_PATH, HITL_PENDING_PATH, capabilityApprovalPath } from "../lib/approvals";
import type { CanonicalActor, CanonicalBacklogStatus } from "../lib/viewTemplates";
import { useAuthorization } from "../context/AuthorizationContext";

export type WorkshopBacklogItem = {
  id: string;
  title: string;
  description: string;
  status: CanonicalBacklogStatus;
  priority: number;
  pinned: boolean;
  paused: boolean;
  paused_reason: string | null;
  blocked_reason: string | null;
  risk: "low" | "medium" | "high";
  autonomy_mode: string;
  source: string;
  goal_id: string | null;
  workspace_id: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  due_at?: string | null;
  completed_at?: string | null;
};

export type WorkshopMemoryEntry = {
  id: string;
  key: string;
  value: string;
  namespace: string;
  tags: string[];
  created_at?: string | null;
  updated_at?: string | null;
};

export type WorkshopDataState = {
  loading: boolean;
  error: string | null;
  layout: HomeLayout | null;
  projections: HomeProjections | null;
  backlog: WorkshopBacklogItem[];
  attention: AttentionItem[];
  goals: GoalView[];
  memories: WorkshopMemoryEntry[];
  capabilityApprovals: CapabilityApproval[];
  hitlPending: PendingHitlWork[];
  refresh: () => Promise<void>;
  createBacklogItem: (title: string, status?: CanonicalBacklogStatus) => Promise<WorkshopBacklogItem | null>;
  transitionBacklogStatus: (item: WorkshopBacklogItem, status: CanonicalBacklogStatus) => Promise<boolean>;
  createMemoryEntry: (title: string, body: string, namespace?: string) => Promise<boolean>;
  approveAttentionOrHitl: (item: AttentionItem) => Promise<{ ok: boolean; message: string }>;
  deferAttentionItem: (item: AttentionItem) => Promise<{ ok: boolean; message: string }>;
  resolveCapabilityApproval: (requestId: string, approved: boolean) => Promise<{ ok: boolean; message: string }>;
};

export function inferActorFromSource(source?: string | null, ownerId?: string | null): CanonicalActor {
  const s = (source ?? "").toLowerCase();
  if (s.includes("gate") || s.includes("policy") || s.includes("approval")) return "gate";
  if (s.includes("agent") || s.includes("sorrel") || s.includes("optimizer") || s.includes("auto")) {
    return "agent";
  }
  if (s.includes("system") || s.includes("cron") || s.includes("reconcil")) return "system";
  if (ownerId && ownerId.toLowerCase().includes("system")) return "system";
  return "you";
}

export function inferActorFromAttention(item: AttentionItem): CanonicalActor {
  if (item.source_kind === "hitl_node_run" || item.source_kind === "stacked_run_decision") {
    return "gate";
  }
  if (item.source_kind === "optimizer_proposal" || item.source_kind === "agent_message") {
    return "agent";
  }
  if (item.source_kind === "failed_run") return "system";
  return "gate";
}

export function useWorkshopData(workspaceId: string | null): WorkshopDataState {
  const auth = useAuthorization();
  const canReadAttention = auth.can("dags.write");
  const canReadApprovals = auth.can("approvals.resolve") || auth.can("approvals.read");
  const canReadHitl = auth.can("hitl.answer") || auth.can("approvals.resolve");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [projections, setProjections] = useState<HomeProjections | null>(null);
  const [backlog, setBacklog] = useState<WorkshopBacklogItem[]>([]);
  const [attention, setAttention] = useState<AttentionItem[]>([]);
  const [goals, setGoals] = useState<GoalView[]>([]);
  const [memories, setMemories] = useState<WorkshopMemoryEntry[]>([]);
  const [capabilityApprovals, setCapabilityApprovals] = useState<CapabilityApproval[]>([]);
  const [hitlPending, setHitlPending] = useState<PendingHitlWork[]>([]);

  const refresh = useCallback(async () => {
    if (!workspaceId) {
      setLayout(null);
      setProjections(null);
      setBacklog([]);
      setAttention([]);
      setGoals([]);
      setMemories([]);
      setCapabilityApprovals([]);
      setHitlPending([]);
      setError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [
        layoutRes,
        projRes,
        backlogRes,
        attnRes,
        goalsRes,
        memRes,
        capsRes,
        hitlRes,
      ] = await Promise.allSettled([
        apiGet<HomeLayout>(layoutPath(workspaceId)),
        apiGet<HomeProjections>(projectionsPath(workspaceId)),
        apiGet<{ items?: WorkshopBacklogItem[] } | WorkshopBacklogItem[]>(
          `/v1/backlog?workspace_id=${encodeURIComponent(workspaceId)}`,
        ),
        canReadAttention
          ? apiGet<AttentionPayload>(attentionPath(workspaceId))
          : Promise.resolve({
              workspace_id: workspaceId,
              items: [],
              summary: {
                counts_by_class: {},
                highest_class: null,
                rising: [],
                truncated: false,
              },
            }),
        apiGet<{ goals?: GoalView[] } | GoalView[]>(
          `/v1/workspaces/${encodeURIComponent(workspaceId)}/goals`,
        ),
        apiGet<WorkshopMemoryEntry[] | { entries?: WorkshopMemoryEntry[] }>("/v1/memory/entries"),
        canReadApprovals
          ? apiGet<CapabilityApprovalsList>(CAPABILITY_APPROVALS_PATH)
          : Promise.resolve({ pending: [] }),
        canReadHitl
          ? apiGet<PendingHitlWork[]>(HITL_PENDING_PATH)
          : Promise.resolve([]),
      ]);

      if (layoutRes.status === "fulfilled") {
        setLayout(layoutRes.value);
        setError(null);
      } else {
        const err = layoutRes.reason;
        setError(err instanceof ApiError ? err.message : "Couldn't load Workspace Home.");
      }

      if (projRes.status === "fulfilled") {
        setProjections(projRes.value);
      }

      if (backlogRes.status === "fulfilled") {
        const val = backlogRes.value;
        const list = Array.isArray(val) ? val : (val.items ?? []);
        setBacklog(list);
      } else {
        setBacklog([]);
      }

      if (attnRes.status === "fulfilled") {
        setAttention(attnRes.value.items ?? []);
      } else {
        setAttention([]);
      }

      if (goalsRes.status === "fulfilled") {
        const val = goalsRes.value;
        setGoals(Array.isArray(val) ? val : (val.goals ?? []));
      } else {
        setGoals([]);
      }

      if (memRes.status === "fulfilled") {
        const val = memRes.value;
        setMemories(Array.isArray(val) ? val : (val.entries ?? []));
      } else {
        setMemories([]);
      }

      if (capsRes.status === "fulfilled") {
        setCapabilityApprovals(capsRes.value.pending ?? []);
      } else {
        setCapabilityApprovals([]);
      }

      if (hitlRes.status === "fulfilled" && Array.isArray(hitlRes.value)) {
        setHitlPending(hitlRes.value);
      } else {
        setHitlPending([]);
      }
    } finally {
      setLoading(false);
    }
  }, [workspaceId, canReadAttention, canReadApprovals, canReadHitl]);

  useEffect(() => {
    const timer = window.setTimeout(() => void refresh(), 0); // DevSkim: ignore DS172411 until 2027-12-31 — fixed callback, no string or request data reaches the timer
    return () => window.clearTimeout(timer);
  }, [refresh]);

  const createBacklogItem = useCallback(
    async (
      title: string,
      status: CanonicalBacklogStatus = "todo",
    ): Promise<WorkshopBacklogItem | null> => {
      if (!workspaceId || !title.trim()) return null;
      const created = await apiPost<WorkshopBacklogItem>("/v1/backlog", {
        title: title.trim(),
        workspace_id: workspaceId,
        status,
        priority: 3,
        source: "human",
        risk: "low",
        autonomy_mode: "human-review-required",
      });
      setBacklog((prev) => [created, ...prev]);
      return created;
    },
    [workspaceId],
  );

  const transitionBacklogStatus = useCallback(
    async (item: WorkshopBacklogItem, status: CanonicalBacklogStatus): Promise<boolean> => {
      const updated = await apiPatch<WorkshopBacklogItem>(
        `/v1/backlog/${encodeURIComponent(item.id)}`,
        {
          expected_version: item.version,
          changes: { status },
        },
      );
      setBacklog((prev) => prev.map((row) => (row.id === updated.id ? updated : row)));
      return true;
    },
    [],
  );

  const createMemoryEntry = useCallback(
    async (title: string, body: string, namespace = "research"): Promise<boolean> => {
      if (!title.trim() && !body.trim()) return false;
      const key = (title.trim() || body.trim()).slice(0, 60);
      await apiPost("/v1/memory/entries", {
        key,
        value: body.trim() || title.trim(),
        namespace,
        tags: ["know"],
      });
      await refresh();
      return true;
    },
    [refresh],
  );

  const approveAttentionOrHitl = useCallback(
    async (item: AttentionItem): Promise<{ ok: boolean; message: string }> => {
      const parsed = parseHitlAnswerHref(item.answer_href);
      if (parsed) {
        const pausedReason = item.evidence?.paused_reason;
        const body = hitlAnswerBody(pausedReason, "approve", item.evidence);
        await submitHitlAnswer(parsed.runId, parsed.nodeId, body);
        await refresh();
        return { ok: true, message: "Approval recorded through the canonical HITL gate." };
      }
      if (workspaceId) {
        await dismissAttentionItem(workspaceId, item.source_kind, item.source_id, "dismiss");
        await refresh();
        return { ok: true, message: "Item acknowledged and cleared from active attention." };
      }
      return { ok: false, message: "No active workspace." };
    },
    [workspaceId, refresh],
  );

  const deferAttentionItem = useCallback(
    async (item: AttentionItem): Promise<{ ok: boolean; message: string }> => {
      if (!workspaceId) return { ok: false, message: "No active workspace." };
      await dismissAttentionItem(workspaceId, item.source_kind, item.source_id, "defer");
      await refresh();
      return { ok: true, message: "Deferred for later review." };
    },
    [workspaceId, refresh],
  );

  const resolveCapabilityApproval = useCallback(
    async (requestId: string, approved: boolean): Promise<{ ok: boolean; message: string }> => {
      await apiPost(capabilityApprovalPath(requestId), { approved });
      await refresh();
      return {
        ok: true,
        message: approved
          ? "Capability approval granted through Policy Gate."
          : "Capability request denied.",
      };
    },
    [refresh],
  );

  return {
    loading,
    error,
    layout,
    projections,
    backlog,
    attention,
    goals,
    memories,
    capabilityApprovals,
    hitlPending,
    refresh,
    createBacklogItem,
    transitionBacklogStatus,
    createMemoryEntry,
    approveAttentionOrHitl,
    deferAttentionItem,
    resolveCapabilityApproval,
  };
}
