/** View Template 1 — Front Page (`03` generative editorial front page, WS-D4).
 *
 * Pin-and-Agent-fills-gaps contract:
 *   - User-pinned cards stay fixed in their slot and NEVER move.
 *   - Empty slots are filled by `"Agent picked"` dashed proposals that ALWAYS
 *     state a real reason, canonical actor badge, Policy Gate tier, wait age,
 *     and offer `Pin` (locks into that slot) and `Not this` (replaces/clears
 *     that open slot without moving any pinned cards).
 *   - Projects live canonical Workspace data only (Attention, Backlog, Goals,
 *     Home Regions) — never fabricates fake statuses or deadlines.
 */

import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import type { AssistPreferences } from "../../lib/assist";
import { assistText, requiresStepConfirmation } from "../../lib/assist";
import type { FrontPageSlotState } from "../../lib/homeSpaces";
import {
  dismissFrontPageSuggestion,
  pinFrontPageItem,
  restoreDismissedSuggestions,
  unpinFrontPageItem,
} from "../../lib/homeSpaces";
import type { ApprovalTier, CanonicalActor } from "../../lib/viewTemplates";
import { derivePolicyGateTier, resolveFrontPageSlots } from "../../lib/viewTemplates";
import type { WorkshopDataState } from "../../hooks/useWorkshopData";
import { inferActorFromAttention, inferActorFromSource } from "../../hooks/useWorkshopData";
import {
  ActorBadge,
  AssistWalkthroughTip,
  InlineConfirmBar,
  OriginStamp,
  TierBadge,
  WaitAge,
} from "./PresentationPrimitives";

export type FrontPageCandidate = {
  id: string;
  title: string;
  summary: string;
  actor: CanonicalActor;
  tier: ApprovalTier;
  sinceIso: string | null;
  reason: string;
  href: string;
  kindLabel: string;
};

type PendingAction = {
  prompt: string;
  confirmLabel: string;
  run: () => void;
};

export function FrontPageView({
  data,
  slotState,
  assist,
  onOpenSpace,
}: {
  data: WorkshopDataState;
  slotState: FrontPageSlotState;
  assist: AssistPreferences;
  onOpenSpace: (spaceId: string) => void;
}) {
  const navigate = useNavigate();
  const [pendingConfirm, setPendingConfirm] = useState<PendingAction | null>(null);

  // Build real canonical candidates from live Attention, Backlog, Goals, and Home Projections.
  const candidates = useMemo<FrontPageCandidate[]>(() => {
    const out: FrontPageCandidate[] = [];

    for (const item of data.attention.slice(0, 4)) {
      const pausedAt =
        typeof item.evidence?.paused_at === "string"
          ? item.evidence.paused_at
          : typeof item.evidence?.updated_at === "string"
            ? item.evidence.updated_at
            : null;
      const deadlineAt =
        typeof item.evidence?.deadline_at === "string" ? item.evidence.deadline_at : null;
      const tierInfo = derivePolicyGateTier({
        attentionClass: item.attention_class,
        deadlineAt,
      });
      out.push({
        id: `attn:${item.source_kind}:${item.source_id}`,
        title: item.reason || `${item.source_kind} (${item.source_id})`,
        summary: `Attention item (${item.attention_class}) awaiting review through the canonical gate.`,
        actor: inferActorFromAttention(item),
        tier: tierInfo.tier,
        sinceIso: pausedAt,
        reason: `Ranked #${item.rank} in Workspace Attention (${item.attention_class}).`,
        href: "/attention",
        kindLabel: "Decision",
      });
    }

    for (const b of data.backlog.filter((row) => row.status !== "done").slice(0, 6)) {
      const tierInfo = derivePolicyGateTier({
        autonomyMode: b.autonomy_mode,
        risk: b.risk,
        deadlineAt: b.due_at,
      });
      out.push({
        id: `backlog:${b.id}`,
        title: b.title,
        summary:
          b.description ||
          (b.blocked_reason
            ? `Waiting: ${b.blocked_reason}`
            : `Canonical status: ${b.status.replace("_", " ")} (priority P${b.priority}).`),
        actor: inferActorFromSource(b.source),
        tier: tierInfo.tier,
        sinceIso: b.updated_at || b.created_at,
        reason:
          b.status === "blocked"
            ? "Currently marked Waiting in Do — surfacing so it does not stall."
            : b.status === "in_progress"
              ? "Active work currently In Progress in your Workspace backlog."
              : `Open backlog item (P${b.priority}) with no slot pinned above it.`,
        href: "/backlog",
        kindLabel: "Work Item",
      });
    }

    for (const g of data.goals.slice(0, 3)) {
      out.push({
        id: `goal:${g.goal_id}`,
        title: g.desired_state || g.goal_id,
        summary: `Execution disposition: ${g.execution_disposition.replace(/_/g, " ")}.`,
        actor: g.accountable_agent_id ? "agent" : "you",
        tier: g.execution_disposition === "waiting_human" ? "needs_approval" : "acts_alone",
        sinceIso: null,
        reason: `Workspace Goal tracked under canonical execution disposition "${g.execution_disposition.replace(/_/g, " ")}".`,
        href: `/goals?goal=${encodeURIComponent(g.goal_id)}`,
        kindLabel: "Goal",
      });
    }

    for (const m of data.memories.slice(0, 3)) {
      out.push({
        id: `memory:${m.id}`,
        title: m.key,
        summary: m.value.slice(0, 180),
        actor: "you",
        tier: "acts_alone",
        sinceIso: m.updated_at ?? m.created_at ?? null,
        reason: `Recent reference entry in Know namespace "${m.namespace}".`,
        href: "/knowledge",
        kindLabel: "Knowledge",
      });
    }

    return out;
  }, [data.attention, data.backlog, data.goals, data.memories]);

  const byId = useMemo(() => new Map(candidates.map((c) => [c.id, c])), [candidates]);

  const slots = useMemo(() => {
    const pinned: { slotIndex: number; item: FrontPageCandidate }[] = [];
    for (const [k, id] of Object.entries(slotState.pinnedBySlot)) {
      const item = byId.get(id);
      if (item) pinned.push({ slotIndex: Number(k), item });
    }
    // If user hasn't pinned slot 0 yet and we have at least one backlog/goal item owned by You,
    // keep all unpinned slots as Agent-picked until the user clicks Pin (or respect existing pins).
    const agentCandidates = candidates.map((item) => ({ item, reason: item.reason }));
    return resolveFrontPageSlots({
      slotCount: 4,
      pinned,
      agentCandidates,
      dismissedIds: new Set(slotState.dismissedIds),
    });
  }, [byId, candidates, slotState.dismissedIds, slotState.pinnedBySlot]);

  function runMaybeConfirmed(action: PendingAction) {
    if (requiresStepConfirmation(assist)) {
      setPendingConfirm(action);
      return;
    }
    action.run();
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--ws-gap)" }} data-testid="view-front-page">
      <AssistWalkthroughTip
        assist={assist}
        title="How Home Front Page works"
        body="Cards you pin stay in the exact spot you chose. Dashed cards are suggested by the Agent to fill open spots — each explains why it was picked, and you can choose Keep this here (Pin) or Hide this suggestion (Not this)."
      />

      {pendingConfirm && (
        <InlineConfirmBar
          prompt={pendingConfirm.prompt}
          confirmLabel={pendingConfirm.confirmLabel}
          onConfirm={() => {
            pendingConfirm.run();
            setPendingConfirm(null);
          }}
          onCancel={() => setPendingConfirm(null)}
        />
      )}

      {/* Editorial summary strip: shows canonical counts, never invented data */}
      <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
        <div className="ws-meta-row">
          <span style={{ fontSize: 14, color: "var(--muted)" }}>
            {assistText(
              "Pinned slots stay fixed; Agent fills only open slots with a stated reason.",
              "Your kept cards never move. The Agent only fills open spots and explains why.",
              assist,
            )}
          </span>
        </div>
        <div className="ws-meta-row">
          <ActorBadge actor="you" assist={assist} />
          <ActorBadge actor="agent" assist={assist} />
          <ActorBadge actor="gate" assist={assist} />
          <ActorBadge actor="system" assist={assist} />
          {slotState.dismissedIds.length > 0 && (
            <button
              type="button"
              className="ws-btn ws-btn-ghost"
              onClick={() => restoreDismissedSuggestions()}
            >
              Restore {slotState.dismissedIds.length} hidden
            </button>
          )}
        </div>
      </div>

      {/* 4-slot Front Page editorial grid */}
      <div className="ws-front-grid" data-testid="front-page-slots">
        {slots.map((slot) => {
          const slotClass = `ws-front-slot-${slot.slotIndex}`;
          if (slot.kind === "open") {
            return (
              <article
                key={slot.slotIndex}
                className={`ws-card ${slotClass}`}
                style={{ borderStyle: "dashed", justifyContent: "center" }}
                data-testid={`front-slot-${slot.slotIndex}`}
                data-slot-state="open"
              >
                <div className="ws-meta-row">
                  <span className="ws-wait-age">Slot {slot.slotIndex + 1} · Open</span>
                </div>
                <h3 className="ws-front-card-title" style={{ fontSize: 18 }}>
                  {assistText("Open slot", "Empty spot", assist)}
                </h3>
                <p style={{ margin: 0, color: "var(--muted)" }}>
                  Add work in Do or notes in Know, and the Agent can suggest candidates for open slots — or pin what you want here.
                </p>
                <div className="ws-actions-row">
                  <button
                    type="button"
                    className="ws-btn"
                    onClick={() => onOpenSpace("do")}
                  >
                    Open Do
                  </button>
                  <button
                    type="button"
                    className="ws-btn ws-btn-ghost"
                    onClick={() => onOpenSpace("know")}
                  >
                    Open Know
                  </button>
                </div>
              </article>
            );
          }

          const { item } = slot;
          const isPinned = slot.kind === "pinned";

          return (
            <article
              key={slot.slotIndex}
              className={`ws-card ${isPinned ? "ws-card-pinned" : "ws-card-picked"} ${slotClass}`}
              data-testid={`front-slot-${slot.slotIndex}`}
              data-slot-state={slot.kind}
              data-item-id={item.id}
            >
              <div className="ws-meta-row">
                <OriginStamp origin={isPinned ? "pinned" : "picked"} assist={assist} />
                <ActorBadge actor={item.actor} assist={assist} />
                <TierBadge tier={item.tier} assist={assist} />
                <WaitAge sinceIso={item.sinceIso} />
              </div>

              <h3 className="ws-front-card-title">{item.title}</h3>
              <p style={{ margin: 0, color: "var(--fg-2)" }}>{item.summary}</p>

              {!isPinned && (
                <div className="ws-reason-box" data-testid="agent-pick-reason">
                  <strong>{assistText("Why Agent picked this:", "Why this is shown:", assist)}</strong>{" "}
                  {slot.reason}
                </div>
              )}

              <div className="ws-actions-row">
                {isPinned ? (
                  <button
                    type="button"
                    className="ws-btn"
                    data-action="unpin-slot"
                    onClick={() =>
                      runMaybeConfirmed({
                        prompt: `Unpin "${item.title}" from Slot ${slot.slotIndex + 1}?`,
                        confirmLabel: "Unpin card",
                        run: () => unpinFrontPageItem(item.id),
                      })
                    }
                  >
                    {assistText("Unpin", "Stop keeping here", assist)}
                  </button>
                ) : (
                  <>
                    <button
                      type="button"
                      className="ws-btn ws-btn-primary"
                      data-action="pin-slot"
                      onClick={() =>
                        runMaybeConfirmed({
                          prompt: `Pin "${item.title}" into Slot ${slot.slotIndex + 1}? Pinned cards never move on their own.`,
                          confirmLabel: assistText("Pin", "Keep this here", assist),
                          run: () => pinFrontPageItem(slot.slotIndex, item.id),
                        })
                      }
                    >
                      {assistText("Pin", "Keep this here", assist)}
                    </button>
                    <button
                      type="button"
                      className="ws-btn"
                      data-action="not-this"
                      onClick={() =>
                        runMaybeConfirmed({
                          prompt: `Hide "${item.title}" from Agent suggestions? Your pinned cards will not move.`,
                          confirmLabel: assistText("Not this", "Hide this suggestion", assist),
                          run: () => dismissFrontPageSuggestion(item.id),
                        })
                      }
                    >
                      {assistText("Not this", "Hide this suggestion", assist)}
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="ws-btn ws-btn-ghost"
                  onClick={() => navigate(item.href)}
                >
                  Open {item.kindLabel}
                </button>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
}
