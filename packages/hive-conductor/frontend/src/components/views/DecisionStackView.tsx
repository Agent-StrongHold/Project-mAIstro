/** View Template 5 — Decision Stack (`09` card stack on phone / split decision
 * list + inspector on desktop).
 *
 * Binding rules:
 *   - Displays Policy Gate approval tier, real wait age, and canonical actor badge.
 *   - Never implies the Agent sets approval tiers.
 *   - Approve and Defer go through explicit buttons with keyboard & screen-reader
 *     parity (never swipe-to-approve).
 */

import { useMemo, useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText, requiresStepConfirmation } from "../../lib/assist";
import type { ApprovalTier, CanonicalActor } from "../../lib/viewTemplates";
import { derivePolicyGateTier } from "../../lib/viewTemplates";
import type { WorkshopDataState } from "../../hooks/useWorkshopData";
import { inferActorFromAttention } from "../../hooks/useWorkshopData";
import type { AttentionItem } from "../../lib/attention";
import type { CapabilityApproval } from "../../lib/approvals";
import { useToast } from "../shared";
import {
  ActorBadge,
  AssistWalkthroughTip,
  InlineConfirmBar,
  TierBadge,
  WaitAge,
} from "./PresentationPrimitives";

type DecisionCard = {
  id: string;
  title: string;
  detail: string;
  actor: CanonicalActor;
  tier: ApprovalTier;
  authorityNote: string;
  sinceIso: string | null;
  sourceKind: "attention" | "capability" | "backlog_blocked";
  attentionItem?: AttentionItem;
  capabilityItem?: CapabilityApproval;
};

export function DecisionStackView({
  data,
  assist,
}: {
  data: WorkshopDataState;
  assist: AssistPreferences;
}) {
  const toast = useToast();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmState, setConfirmState] = useState<{
    prompt: string;
    confirmLabel: string;
    run: () => Promise<void>;
  } | null>(null);

  const cards = useMemo<DecisionCard[]>(() => {
    const out: DecisionCard[] = [];

    for (const cap of data.capabilityApprovals) {
      const tierInfo = derivePolicyGateTier({ attentionClass: "blocking" });
      out.push({
        id: `cap:${cap.request_id}`,
        title: cap.rationale || `Approve action: ${cap.action}`,
        detail: `Action "${cap.action}" requested by ${cap.requester} (Policy Gate tier: ${cap.tier}).`,
        actor: "gate",
        tier: tierInfo.tier,
        authorityNote: tierInfo.authorityNote,
        sinceIso: null,
        sourceKind: "capability",
        capabilityItem: cap,
      });
    }

    for (const item of data.attention) {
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
        detail: `Attention class: ${item.attention_class} · Source: ${item.source_kind}. Actions execute through the canonical gate route.`,
        actor: inferActorFromAttention(item),
        tier: tierInfo.tier,
        authorityNote: tierInfo.authorityNote,
        sinceIso: pausedAt,
        sourceKind: "attention",
        attentionItem: item,
      });
    }

    // Also project backlog items explicitly marked canonical `blocked` (Waiting)
    // so users reviewing waiting work on mobile see every waiting item with its real age.
    for (const b of data.backlog.filter((row) => row.status === "blocked")) {
      const tierInfo = derivePolicyGateTier({
        autonomyMode: b.autonomy_mode,
        risk: b.risk,
        deadlineAt: b.due_at,
      });
      out.push({
        id: `blocked:${b.id}`,
        title: b.title,
        detail:
          b.blocked_reason ||
          b.description ||
          "This item is currently in canonical status Waiting (blocked) and needs review to resume.",
        actor: "gate",
        tier: tierInfo.tier,
        authorityNote: tierInfo.authorityNote,
        sinceIso: b.updated_at || b.created_at,
        sourceKind: "backlog_blocked",
      });
    }

    return out;
  }, [data.attention, data.backlog, data.capabilityApprovals]);

  const activeCard = cards.find((c) => c.id === selectedId) ?? cards[0] ?? null;
  const activeIdx = activeCard ? cards.findIndex((c) => c.id === activeCard.id) : -1;

  function triggerDecision(card: DecisionCard, verb: "approve" | "defer") {
    const run = async () => {
      setBusyId(card.id);
      try {
        if (card.sourceKind === "capability" && card.capabilityItem) {
          const res = await data.resolveCapabilityApproval(
            card.capabilityItem.request_id,
            verb === "approve",
          );
          toast(res.message, res.ok ? "ok" : "error");
        } else if (card.sourceKind === "attention" && card.attentionItem) {
          const res =
            verb === "approve"
              ? await data.approveAttentionOrHitl(card.attentionItem)
              : await data.deferAttentionItem(card.attentionItem);
          toast(res.message, res.ok ? "ok" : "error");
        } else if (card.sourceKind === "backlog_blocked") {
          const rawId = card.id.replace(/^blocked:/, "");
          const target = data.backlog.find((b) => b.id === rawId);
          if (target) {
            await data.transitionBacklogStatus(
              target,
              verb === "approve" ? "in_progress" : "todo",
            );
            toast(
              verb === "approve"
                ? `Unblocked "${target.title}" → In Progress`
                : `Deferred "${target.title}" → Backlog`,
              "ok",
            );
          }
        }
      } catch (err) {
        toast(err instanceof Error ? err.message : "Decision action failed", "error");
      } finally {
        setBusyId(null);
      }
    };

    if (requiresStepConfirmation(assist)) {
      setConfirmState({
        prompt:
          verb === "approve"
            ? `Approve "${card.title}"?`
            : `Defer "${card.title}" for later review?`,
        confirmLabel: verb === "approve" ? "Confirm Approve" : "Confirm Defer",
        run,
      });
      return;
    }
    void run();
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--ws-gap)" }} data-testid="view-decision-stack">
      <AssistWalkthroughTip
        assist={assist}
        title="How Decisions work"
        body="Each card shows one decision waiting on you, how long it has been waiting, and the rule set by the Policy Gate. Use Approve or Defer buttons — nothing approves automatically on swipe."
      />

      {confirmState && (
        <InlineConfirmBar
          prompt={confirmState.prompt}
          confirmLabel={confirmState.confirmLabel}
          busy={busyId !== null}
          onConfirm={() => {
            const fn = confirmState.run;
            setConfirmState(null);
            void fn();
          }}
          onCancel={() => setConfirmState(null)}
        />
      )}

      {cards.length === 0 ? (
        <div className="ws-card" data-testid="decision-stack-empty">
          <div className="ws-meta-row">
            <ActorBadge actor="gate" assist={assist} />
            <span className="ws-wait-age">0 waiting</span>
          </div>
          <h3 style={{ margin: 0, fontSize: 20 }}>All decisions clear</h3>
          <p style={{ margin: 0, color: "var(--muted)" }}>
            No capability approvals, HITL pauses, or Waiting items require your decision right now.
          </p>
        </div>
      ) : (
        <div className="ws-decision-split">
          {/* Queue list (desktop left column / mobile switcher) */}
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }} role="listbox" aria-label="Waiting decisions">
            {cards.map((card, i) => {
              const isCurrent = activeCard?.id === card.id;
              return (
                <button
                  key={card.id}
                  type="button"
                  role="option"
                  aria-selected={isCurrent}
                  className="ws-card"
                  style={{
                    textAlign: "left",
                    cursor: "pointer",
                    borderColor: isCurrent ? "var(--accent)" : undefined,
                    background: isCurrent ? "var(--ws-accent-tint)" : undefined,
                  }}
                  onClick={() => setSelectedId(card.id)}
                >
                  <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                    <span className="ws-wait-age">
                      #{i + 1} of {cards.length}
                    </span>
                    <WaitAge sinceIso={card.sinceIso} />
                  </div>
                  <strong style={{ fontSize: 16, overflowWrap: "anywhere" }}>{card.title}</strong>
                  <div className="ws-meta-row">
                    <ActorBadge actor={card.actor} assist={assist} />
                    <TierBadge tier={card.tier} assist={assist} />
                  </div>
                </button>
              );
            })}
          </div>

          {/* Focused Decision Card Stack */}
          {activeCard && (
            <div className="ws-decision-stack-wrap" data-testid="decision-active-card">
              {cards.length > 1 && <div className="ws-decision-ghost" aria-hidden="true" />}
              <article className="ws-card ws-decision-active-card">
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <div className="ws-meta-row">
                    <ActorBadge actor={activeCard.actor} assist={assist} />
                    <TierBadge tier={activeCard.tier} assist={assist} />
                  </div>
                  <WaitAge sinceIso={activeCard.sinceIso} />
                </div>

                <h3 style={{ margin: "4px 0 0", fontSize: 22, lineHeight: 1.25, overflowWrap: "anywhere" }}>
                  {activeCard.title}
                </h3>
                <p style={{ margin: 0, color: "var(--fg-2)" }}>{activeCard.detail}</p>

                <div className="ws-reason-box">
                  <strong>Policy Gate authority:</strong> {activeCard.authorityNote}
                </div>

                <div className="ws-actions-row">
                  <button
                    type="button"
                    className="ws-btn ws-btn-primary"
                    style={{ flex: "1 1 130px" }}
                    disabled={busyId === activeCard.id}
                    onClick={() => triggerDecision(activeCard, "approve")}
                  >
                    {assistText("Approve", "Approve & continue", assist)}
                  </button>
                  <button
                    type="button"
                    className="ws-btn"
                    style={{ flex: "1 1 130px" }}
                    disabled={busyId === activeCard.id}
                    onClick={() => triggerDecision(activeCard, "defer")}
                  >
                    {assistText("Defer", "Decide later", assist)}
                  </button>
                  {cards.length > 1 && (
                    <button
                      type="button"
                      className="ws-btn ws-btn-ghost"
                      onClick={() => {
                        const next = cards[(activeIdx + 1) % cards.length];
                        if (next) setSelectedId(next.id);
                      }}
                    >
                      Next ({activeIdx + 1}/{cards.length})
                    </button>
                  )}
                </div>
              </article>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
