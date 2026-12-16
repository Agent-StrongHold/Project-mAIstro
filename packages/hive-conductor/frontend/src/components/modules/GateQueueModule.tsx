/** Phase 1 Composable Workshop Module — Gate Queue (`gate-queue`).
 *
 * CodeSaber-style *Needs you* queue surfacing:
 *   - Pending canonical HITL pauses (`hitl_node_run`)
 *   - Builders repair-budget exhaustion (`builders_repair_exhausted`) with
 *     `Grant +1 cycle`, `Take over`, and `Cancel`
 *   - `#2828` stacked dependent-Run decisions (`stacked_run_decision` /
 *     `stacked_dependent_runs`) with `Approve all`, `Approve prefix`, and `Deny`
 *
 * Every settlement routes strictly through canonical `answer_href`,
 * `cancel_href`, or stacked-Run decision routes — never a shadow store.
 */

import { useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText, requiresStepConfirmation } from "../../lib/assist";
import {
  canApprovePrefixTo,
  decideStackedRuns,
  hitlAnswerBody,
} from "../../lib/attention";
import type { AttentionItem, StackedRunEvidence } from "../../lib/attention";
import { evaluateSoftDependencies } from "../../lib/workshopModules";
import type {
  GateQueueModuleProps,
  GateSettlementRequest,
} from "../../lib/workshopModules";
import {
  normalizeStreamActor,
  normalizeStreamTier,
  settleWorkshopGate,
} from "../../lib/workshopStream";
import type { WorkshopGateRecord } from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import {
  ActorBadge,
  InlineConfirmBar,
  TierBadge,
  WaitAge,
} from "../views/PresentationPrimitives";

const GATE_SOURCE_KINDS = new Set([
  "hitl_node_run",
  "builders_repair_exhausted",
  "stacked_run_decision",
  "stacked_dependent_runs",
  "evolve_pack_promotion",
  "mandatory_effect_approval",
]);

function extractStackedEvidence(
  evidence: Record<string, unknown> | undefined,
): StackedRunEvidence | null {
  if (!evidence || typeof evidence !== "object" || !Array.isArray(evidence.nodes)) {
    return null;
  }
  return evidence as unknown as StackedRunEvidence;
}

function mergePendingGates(
  streamGates: Record<string, WorkshopGateRecord>,
  attentionItems: readonly AttentionItem[],
): WorkshopGateRecord[] {
  const byKey = new Map<string, WorkshopGateRecord>();

  for (const gate of Object.values(streamGates)) {
    if (gate.status !== "pending") continue;
    byKey.set(`${gate.source_kind}:${gate.source_id}`, gate);
  }

  for (const item of attentionItems) {
    if (!GATE_SOURCE_KINDS.has(item.source_kind)) continue;
    const key = `${item.source_kind}:${item.source_id}`;
    const existing = byKey.get(key);
    const ev = item.evidence ?? {};
    const actions = Array.isArray(ev.actions)
      ? ev.actions.filter((a): a is string => typeof a === "string")
      : existing?.actions ?? [];
    const runId =
      typeof ev.run_id === "string"
        ? ev.run_id
        : existing?.run_id ?? (item.source_id.split("/")[0] || null);
    const cancelHref = typeof ev.cancel_href === "string" ? ev.cancel_href : existing?.cancel_href ?? null;
    const pausedAt = typeof ev.paused_at === "string" ? ev.paused_at : existing?.timestamp ?? "";

    byKey.set(key, {
      gateKey: key,
      source_kind: item.source_kind,
      source_id: item.source_id,
      attention_class: item.attention_class,
      reason: item.reason,
      answer_href: item.answer_href ?? existing?.answer_href ?? null,
      cancel_href: cancelHref,
      actions,
      evidence: ev,
      run_id: runId,
      status: "pending",
      actor: existing?.actor ?? "Gate",
      tier: existing?.tier ?? item.interruption ?? item.attention_class,
      wait_age: existing?.wait_age ?? 0,
      origin: existing?.origin ?? "attention",
      timestamp: pausedAt,
    });
  }

  return [...byKey.values()];
}

export function GateQueueModule({
  workspaceId,
  assist,
  streamState,
  attentionItems = [],
  onSettleGate,
  mountedModules,
}: GateQueueModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<{ tone: "ok" | "danger"; text: string } | null>(null);
  const [pendingConfirm, setPendingConfirm] = useState<{
    prompt: string;
    confirmLabel: string;
    request: GateSettlementRequest;
    gateKey: string;
    stackRootRunId?: string;
  } | null>(null);

  const gates = mergePendingGates(stream.gatesById, attentionItems);
  const softDeps = evaluateSoftDependencies("gate-queue", mountedModules ?? []);

  async function executeSettlement(
    gateKey: string,
    request: GateSettlementRequest,
    stackRootRunId?: string,
  ) {
    setBusyKey(gateKey);
    setFeedback(null);
    try {
      if (onSettleGate) {
        await onSettleGate(request);
      } else if (request.stackAction && workspaceId && stackRootRunId) {
        await decideStackedRuns(workspaceId, stackRootRunId, {
          action: request.stackAction,
          targetRunId: request.targetRunId,
        });
      } else {
        await settleWorkshopGate(request.answerHref, request.body ?? {}, {
          cancelHref: request.cancelHref,
          action: request.action,
        });
      }
      setFeedback({ tone: "ok", text: `Recorded "${request.action}" via canonical gate.` });
    } catch (err) {
      setFeedback({
        tone: "danger",
        text: err instanceof Error ? err.message : "Gate settlement failed.",
      });
    } finally {
      setBusyKey(null);
    }
  }

  function requestSettlement(
    gateKey: string,
    prompt: string,
    confirmLabel: string,
    request: GateSettlementRequest,
    stackRootRunId?: string,
  ) {
    if (requiresStepConfirmation(resolvedAssist)) {
      setPendingConfirm({ prompt, confirmLabel, request, gateKey, stackRootRunId });
      return;
    }
    void executeSettlement(gateKey, request, stackRootRunId);
  }

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Gate Queue", "Needs Your OK", resolvedAssist)}
      data-module-id="gate-queue"
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-gate-queue"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Needs You", "Needs Your OK", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle">
            {gates.length} pending {gates.length === 1 ? "gate" : "gates"}
          </p>
        </div>
      </header>

      {feedback && (
        <div
          className={`ws-mod-alert ${feedback.tone === "ok" ? "ws-mod-alert-ok" : "ws-mod-alert-danger"}`}
          role={feedback.tone === "danger" ? "alert" : "status"}
        >
          {feedback.text}
        </div>
      )}

      {pendingConfirm && (
        <InlineConfirmBar
          prompt={pendingConfirm.prompt}
          confirmLabel={pendingConfirm.confirmLabel}
          busy={busyKey !== null}
          onConfirm={() => {
            const next = pendingConfirm;
            setPendingConfirm(null);
            void executeSettlement(next.gateKey, next.request, next.stackRootRunId);
          }}
          onCancel={() => setPendingConfirm(null)}
        />
      )}

      {gates.length === 0 ? (
        <article className="ws-card" data-testid="gate-queue-empty">
          <div className="ws-meta-row">
            <ActorBadge actor="gate" assist={resolvedAssist} />
            <TierBadge tier="acts_alone" assist={resolvedAssist} />
            <WaitAge sinceIso={null} />
            <span className="ws-origin-stamp ws-mod-origin" data-origin="attention">
              attention
            </span>
          </div>
          <p className="ws-mod-empty-copy">
            {assistText(
              "Needs you queue is clear — no HITL pauses, repair exhaustions, or stacked runs waiting.",
              "Nothing is waiting for your approval right now.",
              resolvedAssist,
            )}
          </p>
        </article>
      ) : (
        <div className="ws-mod-stack">
          {gates.map((gate) => {
            const actor = normalizeStreamActor(gate.actor || "Gate");
            const tier = normalizeStreamTier(gate.tier || gate.attention_class);
            const isBusy = busyKey === gate.gateKey;
            const isRepairExhausted = gate.source_kind === "builders_repair_exhausted";
            const isMandatoryEffect =
              gate.source_kind === "mandatory_effect_approval" || Boolean(gate.mandatory_approval);
            const effectClass =
              gate.effect_class ??
              (typeof gate.evidence?.effect_class === "string"
                ? gate.evidence.effect_class
                : null);
            const isStacked =
              gate.source_kind === "stacked_run_decision" ||
              gate.source_kind === "stacked_dependent_runs";
            const stack = isStacked ? extractStackedEvidence(gate.evidence) : null;
            const cancelHref =
              gate.cancel_href ??
              (gate.run_id ? `/v1/dag-runs/${encodeURIComponent(gate.run_id)}/cancel` : null);
            const pausedReason = gate.evidence?.paused_reason;

            return (
              <article
                key={gate.gateKey}
                className="ws-card ws-mod-card"
                data-gate-kind={gate.source_kind}
                data-mandatory-effect={effectClass ?? undefined}
                data-testid={`gate-card-${gate.source_kind}`}
              >
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <div className="ws-meta-row">
                    <ActorBadge actor={actor} assist={resolvedAssist} />
                    <TierBadge tier={tier} assist={resolvedAssist} />
                  </div>
                  <WaitAge sinceIso={gate.timestamp || null} />
                </div>

                <div className="ws-meta-row">
                  <span className="ws-origin-stamp ws-mod-origin" data-origin={gate.origin}>
                    {gate.origin}
                  </span>
                  <span className="ws-mod-pill ws-mod-pill-warn">{gate.source_kind}</span>
                  {isMandatoryEffect && (
                    <span
                      className="ws-mod-pill ws-mod-pill-danger"
                      data-testid="gate-mandatory-effect-badge"
                    >
                      APPROVAL REQUIRED: {effectClass ?? "mandatory_effect"}
                    </span>
                  )}
                  {gate.run_id && <span className="ws-mod-mono">{gate.run_id}</span>}
                </div>

                <p className="ws-mod-body-copy">{gate.reason}</p>

                {/* Stacked dependent-Run chain preview (#2828) */}
                {stack && (
                  <div className="ws-mod-subblock" data-testid="gate-stacked-chain">
                    <div className="ws-meta-row">
                      {stack.nodes.map((node) => (
                        <span
                          key={node.run_id}
                          className={`ws-mod-pill ${
                            node.decision_status === "approved"
                              ? "ws-mod-pill-ok"
                              : node.decision_status === "denied"
                                ? "ws-mod-pill-danger"
                                : "ws-mod-pill-warn"
                          }`}
                        >
                          {node.run_id}: {node.decision_status}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {/* Gate settlement actions */}
                {isRepairExhausted ? (
                  <div className="ws-actions-row">
                    <button
                      type="button"
                      className="ws-btn ws-btn-primary"
                      disabled={isBusy || (!gate.answer_href && !onSettleGate)}
                      onClick={() =>
                        requestSettlement(
                          gate.gateKey,
                          `Grant +1 repair cycle on run ${gate.run_id ?? gate.source_id}?`,
                          "Grant +1 cycle",
                          {
                            sourceKind: gate.source_kind,
                            sourceId: gate.source_id,
                            runId: gate.run_id,
                            action: "grant_plus_one_cycle",
                            answerHref: gate.answer_href,
                            body: { verdict: "grant_plus_one_cycle" },
                          },
                        )
                      }
                    >
                      Grant +1 cycle
                    </button>
                    <button
                      type="button"
                      className="ws-btn"
                      disabled={isBusy || (!gate.answer_href && !onSettleGate)}
                      onClick={() =>
                        requestSettlement(
                          gate.gateKey,
                          `Take over run ${gate.run_id ?? gate.source_id} manually?`,
                          "Take over",
                          {
                            sourceKind: gate.source_kind,
                            sourceId: gate.source_id,
                            runId: gate.run_id,
                            action: "take_over",
                            answerHref: gate.answer_href,
                            body: { verdict: "take_over" },
                          },
                        )
                      }
                    >
                      Take over
                    </button>
                    <button
                      type="button"
                      className="ws-btn ws-btn-danger"
                      disabled={isBusy || (!cancelHref && !onSettleGate)}
                      onClick={() =>
                        requestSettlement(
                          gate.gateKey,
                          `Cancel run ${gate.run_id ?? gate.source_id}?`,
                          "Cancel run",
                          {
                            sourceKind: gate.source_kind,
                            sourceId: gate.source_id,
                            runId: gate.run_id,
                            action: "cancel",
                            answerHref: null,
                            cancelHref,
                          },
                        )
                      }
                    >
                      Cancel
                    </button>
                  </div>
                ) : isStacked ? (
                  <div className="ws-actions-row">
                    <button
                      type="button"
                      className="ws-btn ws-btn-primary"
                      disabled={isBusy || (stack !== null && !stack.can_approve_all && !onSettleGate)}
                      onClick={() =>
                        requestSettlement(
                          gate.gateKey,
                          `Approve all dependent runs in stack ${stack?.root_run_id ?? gate.source_id}?`,
                          "Approve all",
                          {
                            sourceKind: gate.source_kind,
                            sourceId: gate.source_id,
                            runId: gate.run_id,
                            action: "approve_all",
                            answerHref: gate.answer_href,
                            stackAction: "approve_all",
                          },
                          stack?.root_run_id ?? gate.source_id,
                        )
                      }
                    >
                      Approve all
                    </button>
                    {stack &&
                      stack.nodes
                        .filter((node) => canApprovePrefixTo(stack, node.run_id))
                        .slice(0, 1)
                        .map((node) => (
                          <button
                            key={node.run_id}
                            type="button"
                            className="ws-btn"
                            disabled={isBusy}
                            onClick={() =>
                              requestSettlement(
                                gate.gateKey,
                                `Approve prefix through ${node.run_id}?`,
                                `Approve prefix (${node.run_id})`,
                                {
                                  sourceKind: gate.source_kind,
                                  sourceId: gate.source_id,
                                  runId: node.run_id,
                                  action: "approve_prefix",
                                  answerHref: gate.answer_href,
                                  stackAction: "approve_prefix",
                                  targetRunId: node.run_id,
                                },
                                stack.root_run_id,
                              )
                            }
                          >
                            Approve prefix
                          </button>
                        ))}
                    <button
                      type="button"
                      className="ws-btn ws-btn-danger"
                      disabled={isBusy}
                      onClick={() =>
                        requestSettlement(
                          gate.gateKey,
                          `Deny dependent run stack ${stack?.root_run_id ?? gate.source_id}?`,
                          "Deny stack",
                          {
                            sourceKind: gate.source_kind,
                            sourceId: gate.source_id,
                            runId: gate.run_id,
                            action: "deny",
                            answerHref: gate.answer_href,
                            stackAction: "deny",
                            targetRunId: stack?.nodes.find((n) => n.decision_status === "pending")?.run_id,
                          },
                          stack?.root_run_id ?? gate.source_id,
                        )
                      }
                    >
                      Deny
                    </button>
                  </div>
                ) : (
                  <div className="ws-actions-row">
                    <button
                      type="button"
                      className="ws-btn ws-btn-primary"
                      disabled={isBusy || (!gate.answer_href && !onSettleGate)}
                      onClick={() =>
                        requestSettlement(
                          gate.gateKey,
                          `Approve "${gate.reason}"?`,
                          "Approve",
                          {
                            sourceKind: gate.source_kind,
                            sourceId: gate.source_id,
                            runId: gate.run_id,
                            action: "approve",
                            answerHref: gate.answer_href,
                            body: hitlAnswerBody(pausedReason, "approve", gate.evidence),
                          },
                        )
                      }
                    >
                      {assistText("Approve", "Approve & continue", resolvedAssist)}
                    </button>
                    <button
                      type="button"
                      className="ws-btn ws-btn-danger"
                      disabled={isBusy || (!gate.answer_href && !onSettleGate)}
                      onClick={() =>
                        requestSettlement(
                          gate.gateKey,
                          `Deny "${gate.reason}"?`,
                          "Deny",
                          {
                            sourceKind: gate.source_kind,
                            sourceId: gate.source_id,
                            runId: gate.run_id,
                            action: "deny",
                            answerHref: gate.answer_href,
                            body: hitlAnswerBody(pausedReason, "deny", gate.evidence),
                          },
                        )
                      }
                    >
                      Deny
                    </button>
                    {!isMandatoryEffect && (
                      <button
                        type="button"
                        className="ws-btn"
                        disabled={isBusy || (!gate.answer_href && !onSettleGate)}
                        onClick={() =>
                          requestSettlement(
                            gate.gateKey,
                            `Always allow this gate class for "${gate.source_id}"?`,
                            "Always allow",
                            {
                              sourceKind: gate.source_kind,
                              sourceId: gate.source_id,
                              runId: gate.run_id,
                              action: "always",
                              answerHref: gate.answer_href,
                              body: {
                                ...hitlAnswerBody(pausedReason, "approve", gate.evidence),
                                scope: "always",
                              },
                            },
                          )
                        }
                      >
                        Always
                      </button>
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
