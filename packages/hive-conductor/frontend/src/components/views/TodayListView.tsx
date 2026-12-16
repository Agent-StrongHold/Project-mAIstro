/** View Template 2 — Today List (`07` calm prioritized linear list).
 *
 * Calm alternative for Home and Do:
 *   - Shows waiting decisions and active backlog items in one readable column.
 *   - Every row displays canonical wait age, Policy Gate tier badge, and
 *     canonical actor badge.
 *   - Includes real quick-add creating a canonical `/v1/backlog` item.
 */

import { useState, type FormEvent } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText, requiresStepConfirmation } from "../../lib/assist";
import { derivePolicyGateTier } from "../../lib/viewTemplates";
import type { WorkshopBacklogItem, WorkshopDataState } from "../../hooks/useWorkshopData";
import { inferActorFromAttention, inferActorFromSource } from "../../hooks/useWorkshopData";
import type { AttentionItem } from "../../lib/attention";
import { useToast } from "../shared";
import {
  ActorBadge,
  AssistWalkthroughTip,
  InlineConfirmBar,
  OriginStamp,
  TierBadge,
  WaitAge,
} from "./PresentationPrimitives";

type PendingStep = {
  prompt: string;
  confirmLabel: string;
  run: () => Promise<void>;
};

export function TodayListView({
  data,
  assist,
}: {
  data: WorkshopDataState;
  assist: AssistPreferences;
}) {
  const toast = useToast();
  const [draftTitle, setDraftTitle] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [pendingStep, setPendingStep] = useState<PendingStep | null>(null);

  async function runOrConfirm(step: PendingStep) {
    if (requiresStepConfirmation(assist)) {
      setPendingStep(step);
      return;
    }
    await step.run();
  }

  async function handleQuickAdd(e: FormEvent) {
    e.preventDefault();
    const trimmed = draftTitle.trim();
    if (!trimmed) return;
    setBusyId("quick-add");
    try {
      await data.createBacklogItem(trimmed, "todo");
      setDraftTitle("");
      toast(`Added "${trimmed}" to Backlog`, "ok");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Couldn't add item", "error");
    } finally {
      setBusyId(null);
    }
  }

  function handleComplete(item: WorkshopBacklogItem) {
    const nextStatus = item.status === "done" ? "todo" : "done";
    void runOrConfirm({
      prompt:
        nextStatus === "done"
          ? `Mark "${item.title}" as Done?`
          : `Move "${item.title}" back to Backlog?`,
      confirmLabel: nextStatus === "done" ? "Mark Done" : "Reopen item",
      run: async () => {
        setBusyId(item.id);
        try {
          await data.transitionBacklogStatus(item, nextStatus);
          toast(`Updated "${item.title}"`, "ok");
        } catch (err) {
          toast(err instanceof Error ? err.message : "Update failed", "error");
        } finally {
          setBusyId(null);
        }
      },
    });
  }

  function handleApproveAttention(item: AttentionItem) {
    void runOrConfirm({
      prompt: `Approve "${item.reason || item.source_id}" through the canonical gate?`,
      confirmLabel: "Approve",
      run: async () => {
        setBusyId(item.source_id);
        try {
          const res = await data.approveAttentionOrHitl(item);
          toast(res.message, res.ok ? "ok" : "error");
        } catch (err) {
          toast(err instanceof Error ? err.message : "Approval failed", "error");
        } finally {
          setBusyId(null);
        }
      },
    });
  }

  const activeItems = data.backlog.filter((b) => b.status !== "done");
  const doneItems = data.backlog.filter((b) => b.status === "done");

  return (
    <div className="ws-today-col" data-testid="view-today-list">
      <AssistWalkthroughTip
        assist={assist}
        title="How Today's List works"
        body="Items that need your decision appear first, followed by active tasks. Each row shows who originated it, how long it has waited, and the approval rule set by the Policy Gate."
      />

      {pendingStep && (
        <InlineConfirmBar
          prompt={pendingStep.prompt}
          confirmLabel={pendingStep.confirmLabel}
          busy={busyId !== null}
          onConfirm={() => {
            const fn = pendingStep.run;
            setPendingStep(null);
            void fn();
          }}
          onCancel={() => setPendingStep(null)}
        />
      )}

      <form
        onSubmit={(e) => void handleQuickAdd(e)}
        style={{ display: "flex", gap: 8, flexWrap: "wrap" }}
        aria-label="Add a task to today's list"
      >
        <input
          id="ws-today-quick-add"
          aria-label="Add task title"
          className="ws-input"
          style={{ flex: "1 1 240px" }}
          value={draftTitle}
          onChange={(e) => setDraftTitle(e.target.value)}
          placeholder={assistText(
            "Add a task to Backlog…",
            "Type something you want to get done…",
            assist,
          )}
        />
        <button
          type="submit"
          className="ws-btn ws-btn-primary"
          disabled={!draftTitle.trim() || busyId === "quick-add"}
        >
          {assistText("Add task", "Add to list", assist)}
        </button>
      </form>

      {data.attention.length > 0 && (
        <section aria-label="Waiting decisions" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <h3 style={{ margin: 0, fontSize: 18 }}>
            {assistText("Waiting for you", "Decisions waiting for your OK", assist)} ({data.attention.length})
          </h3>
          <ul className="ws-today-list">
            {data.attention.map((item) => {
              const pausedAt =
                typeof item.evidence?.paused_at === "string"
                  ? item.evidence.paused_at
                  : typeof item.evidence?.updated_at === "string"
                    ? item.evidence.updated_at
                    : null;
              const tierInfo = derivePolicyGateTier({ attentionClass: item.attention_class });
              return (
                <li key={`${item.source_kind}:${item.source_id}`} className="ws-today-row">
                  <div className="ws-today-row-main">
                    <div className="ws-meta-row">
                      <ActorBadge actor={inferActorFromAttention(item)} assist={assist} />
                      <TierBadge tier={tierInfo.tier} assist={assist} />
                      <WaitAge sinceIso={pausedAt} />
                    </div>
                    <p className="ws-today-row-title">{item.reason || item.source_id}</p>
                  </div>
                  <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="ws-btn ws-btn-primary"
                      disabled={busyId === item.source_id}
                      onClick={() => handleApproveAttention(item)}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      className="ws-btn"
                      disabled={busyId === item.source_id}
                      onClick={() => void data.deferAttentionItem(item)}
                    >
                      Defer
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <section aria-label="Active tasks" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <h3 style={{ margin: 0, fontSize: 18 }}>
          {assistText("In focus", "To do now", assist)} ({activeItems.length})
        </h3>
        {activeItems.length === 0 ? (
          <div className="ws-card">
            <p style={{ margin: 0, color: "var(--muted)" }}>
              No active items in this Workspace backlog yet. Use the field above to add one.
            </p>
          </div>
        ) : (
          <ul className="ws-today-list">
            {activeItems.map((item) => {
              const tierInfo = derivePolicyGateTier({
                autonomyMode: item.autonomy_mode,
                risk: item.risk,
                deadlineAt: item.due_at,
              });
              return (
                <li key={item.id} className="ws-today-row">
                  <div className="ws-today-row-main">
                    <div className="ws-meta-row">
                      {item.pinned ? (
                        <OriginStamp origin="pinned" assist={assist} />
                      ) : inferActorFromSource(item.source) === "agent" ? (
                        <OriginStamp origin="picked" assist={assist} />
                      ) : null}
                      <ActorBadge actor={inferActorFromSource(item.source)} assist={assist} />
                      <TierBadge tier={tierInfo.tier} assist={assist} />
                      <WaitAge sinceIso={item.updated_at || item.created_at} />
                    </div>
                    <p className="ws-today-row-title">{item.title}</p>
                    {item.description && (
                      <p style={{ margin: 0, color: "var(--muted)", fontSize: 14 }}>{item.description}</p>
                    )}
                  </div>
                  <button
                    type="button"
                    className="ws-btn"
                    disabled={busyId === item.id}
                    onClick={() => handleComplete(item)}
                  >
                    {assistText("Mark done", "Finish", assist)}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {doneItems.length > 0 && (
        <section aria-label="Completed tasks" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <h3 style={{ margin: 0, fontSize: 16, color: "var(--muted)" }}>
            {assistText("Done", "Finished", assist)} ({doneItems.length})
          </h3>
          <ul className="ws-today-list">
            {doneItems.map((item) => (
              <li key={item.id} className="ws-today-row" style={{ opacity: 0.8 }}>
                <div className="ws-today-row-main">
                  <div className="ws-meta-row">
                    <ActorBadge actor={inferActorFromSource(item.source)} assist={assist} />
                    <WaitAge sinceIso={item.updated_at || item.created_at} />
                  </div>
                  <p className="ws-today-row-title" style={{ textDecoration: "line-through" }}>
                    {item.title}
                  </p>
                </div>
                <button
                  type="button"
                  className="ws-btn ws-btn-ghost"
                  disabled={busyId === item.id}
                  onClick={() => handleComplete(item)}
                >
                  Reopen
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
