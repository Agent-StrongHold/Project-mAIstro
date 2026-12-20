// Workspace Attention (#1049) — projection over HITL pauses, failed Runs,
// unread agent messages (ex-MessageBoard), and pending optimizer proposals
// (ex-OptimizationInbox). Settling a HITL pause posts to `answer_href`;
// optimizer accept/reject posts to the canonical proposal doors. Defer/dismiss
// is preference evidence only — never a second lifecycle store.

import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, apiGet } from "../lib/api";
import type {
  AttentionItem,
  AttentionPayload,
  StackedRunDecisionAction,
  StackedRunEvidence,
} from "../lib/attention";
import {
  attentionClassLabel,
  attentionPath,
  canApprovePrefixTo,
  decideGenerationStack,
  decideOptimizerProposal,
  decideStackedRuns,
  dismissAttentionItem,
  hitlAnswerBody,
  inspectionHref,
  interruptionLabel,
  parseHitlAnswerHref,
  stackedRunEvidenceOf,
  submitHitlAnswer,
} from "../lib/attention";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useAuthorizedAction } from "../components/Elevation";
import { Card, EmptyState, Hex, LoadingSpinner, PageHeader } from "../components/shared";
import {
  remindInteraction,
  reassignInteraction,
  splitInteractionId,
} from "../lib/interactions";
import type { InteractionRecipient } from "../lib/interactions";

function classVariant(name: string): "ok" | "danger" | "warn" | "muted" | "accent" | "" {
  if (name === "time_sensitive" || name === "severity") return "danger";
  if (name === "blocking" || name === "popup") return "warn";
  if (name === "queued") return "accent";
  return "muted";
}

function topologyProposalOf(item: AttentionItem): Record<string, unknown> | null {
  const raw = item.evidence?.topology_proposal;
  if (!raw || typeof raw !== "object") return null;
  return raw as Record<string, unknown>;
}

function recipientBindingOf(evidence: Record<string, unknown>): InteractionRecipient | null {
  const raw = evidence.recipient;
  if (!raw || typeof raw !== "object") return null;
  const binding = raw as Record<string, unknown>;
  const reviewer = typeof binding.reviewer_id === "string" ? binding.reviewer_id : "";
  if (!reviewer) return null;
  return binding as unknown as InteractionRecipient;
}


function stackedStatusVariant(
  status: string,
): "ok" | "danger" | "warn" | "muted" | "accent" | "" {
  if (status === "approved") return "ok";
  if (status === "denied") return "danger";
  return "accent";
}

/** Render one dependent-Run stack as ONE Attention decision (#2885). */
function StackedRunDecisionPanel({
  stack,
  canMutate,
  busy,
  reason,
  onReasonChange,
  onDecide,
}: {
  stack: StackedRunEvidence;
  canMutate: boolean;
  busy: boolean;
  reason: string;
  onReasonChange: (value: string) => void;
  onDecide: (action: StackedRunDecisionAction, targetRunId?: string) => void;
}) {
  return (
    <div
      style={{
        display: "grid",
        gap: 8,
        border: "1px solid var(--line)",
        padding: "8px 10px",
      }}
      data-testid={`attention-stack-${stack.root_run_id}`}
    >
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
        <strong style={{ fontSize: 13 }}>
          Dependent Run Stack ({stack.nodes.length} generations)
        </strong>
        <Hex variant={stackedStatusVariant(stack.overall_status)}>{stack.overall_status}</Hex>
        <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--pencil)" }}>
          {stack.approved_count} approved · {stack.pending_count} pending · {stack.denied_count} denied
        </span>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
        <button
          type="button"
          disabled={!canMutate || !stack.can_approve_all}
          data-testid="attention-stack-approve-all"
          onClick={() => onDecide("approve_all")}
        >
          {busy ? "Working…" : "Approve all"}
        </button>
        <label
          htmlFor={`attention-stack-reason-${stack.root_run_id}`}
          style={{ fontSize: 12, color: "var(--pencil)", flex: "1 1 220px" }}
        >
          Decision reason / correction for Agent
          <input
            type="text"
            id={`attention-stack-reason-${stack.root_run_id}`}
            value={reason}
            onChange={(e) => onReasonChange(e.target.value)}
            disabled={!canMutate}
            placeholder="Reason (sent to Agent as correction on deny)"
            aria-label={`Decision reason for stack ${stack.root_run_id}`}
            data-testid="attention-stack-reason"
            style={{ display: "block", width: "100%", marginTop: 4 }}
          />
        </label>
      </div>

      <ol
        style={{
          margin: 0,
          paddingLeft: 18,
          display: "grid",
          gap: 6,
        }}
        data-testid="attention-stack-nodes"
      >
        {stack.nodes.map((node) => {
          const prefixEligible = node.depth > 0 && canApprovePrefixTo(stack, node.run_id);
          return (
            <li
              key={node.run_id}
              style={{
                border: "1px solid var(--line)",
                padding: "6px 8px",
                marginLeft: Math.min(node.depth * 14, 56),
                display: "grid",
                gap: 4,
              }}
              data-testid={`attention-stack-node-${node.run_id}`}
              data-decision-status={node.decision_status}
            >
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>
                  #{node.order} {node.run_id}
                </span>
                <Hex variant={stackedStatusVariant(node.decision_status)}>
                  {node.cascade_from_run_id ? "auto-denied" : node.decision_status}
                </Hex>
                <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--pencil)" }}>
                  {node.parent_run_id ? `depends on ${node.parent_run_id}` : "root run"}
                </span>
              </div>
              {node.blocked_by_run_id ? (
                <div
                  style={{ fontSize: 11, color: "var(--pencil)" }}
                  data-testid={`attention-stack-blocked-${node.run_id}`}
                >
                  Approve disabled until parent {node.blocked_by_run_id} is approved
                </div>
              ) : null}
              {node.reason ? (
                <div style={{ fontSize: 12, color: "var(--pencil)", fontFamily: "var(--mono)" }}>
                  {node.reason}
                  {node.decided_by ? ` — by ${node.decided_by}` : ""}
                </div>
              ) : null}
              {node.decision_status === "pending" ? (
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                  <button
                    type="button"
                    disabled={!canMutate || !node.can_approve}
                    title={
                      node.blocked_by_run_id
                        ? `Parent ${node.blocked_by_run_id} must be approved first`
                        : `Approve ${node.run_id}`
                    }
                    data-testid={`attention-stack-approve-${node.run_id}`}
                    onClick={() => onDecide("approve_node", node.run_id)}
                  >
                    Approve
                  </button>
                  {prefixEligible ? (
                    <button
                      type="button"
                      disabled={!canMutate}
                      data-testid={`attention-stack-approve-prefix-${node.run_id}`}
                      onClick={() => onDecide("approve_prefix", node.run_id)}
                    >
                      Approve prefix (1..{node.order})
                    </button>
                  ) : null}
                  <button
                    type="button"
                    disabled={!canMutate || !node.can_deny}
                    data-testid={`attention-stack-deny-${node.run_id}`}
                    onClick={() => onDecide("deny", node.run_id)}
                  >
                    Deny (cascades down)
                  </button>
                </div>
              ) : null}
            </li>
          );
        })}
      </ol>

      {stack.corrections.length > 0 ? (
        <div
          style={{
            border: "1px solid var(--line)",
            padding: "6px 8px",
            fontSize: 12,
            fontFamily: "var(--mono)",
          }}
          data-testid="attention-stack-corrections"
        >
          <strong>Agent correction (#2828):</strong>
          {stack.corrections.map((entry) => (
            <div key={`${entry.run_id}:${entry.revision}`} style={{ marginTop: 4 }}>
              {entry.corrective_result}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/** Render the pause subject (question / draft / document) before HITL controls. */
function PausePayload({ evidence }: { evidence: Record<string, unknown> }) {
  const raw = evidence.payload;
  if (!raw || typeof raw !== "object") return null;
  const payload = raw as Record<string, unknown>;
  const title = typeof payload.title === "string" ? payload.title.trim() : "";
  const question =
    typeof payload.question === "string"
      ? payload.question
      : payload.question && typeof payload.question === "object"
        ? JSON.stringify(payload.question, null, 2)
        : "";
  const draft = typeof payload.draft === "string" ? payload.draft : "";
  const document = typeof payload.document === "string" ? payload.document : "";
  const context =
    typeof payload.context_markdown === "string" ? payload.context_markdown : "";
  const choices = Array.isArray(payload.choices)
    ? payload.choices.filter((c): c is string => typeof c === "string")
    : [];
  const body = question || draft || document;
  if (!title && !body && !context && choices.length === 0) return null;

  const label = question ? "Question" : draft ? "Draft" : document ? "Document" : "Pause payload";

  return (
    <div
      style={{
        margin: 0,
        fontSize: 12,
        color: "var(--pencil)",
        border: "1px solid var(--line)",
        padding: "6px 8px",
        display: "grid",
        gap: 4,
      }}
      data-testid="attention-pause-payload"
    >
      <strong style={{ color: "var(--ink)" }}>{label}</strong>
      {title ? <div style={{ fontFamily: "var(--mono)" }}>{title}</div> : null}
      {body ? (
        <pre
          style={{
            margin: 0,
            whiteSpace: "pre-wrap",
            fontFamily: "var(--mono)",
            fontSize: 12,
          }}
        >
          {body}
        </pre>
      ) : null}
      {context ? (
        <pre
          style={{
            margin: 0,
            whiteSpace: "pre-wrap",
            fontFamily: "var(--mono)",
            fontSize: 11,
            opacity: 0.85,
          }}
        >
          {context}
        </pre>
      ) : null}
      {choices.length > 0 ? (
        <div style={{ fontFamily: "var(--mono)" }}>Choices: {choices.join(" · ")}</div>
      ) : null}
    </div>
  );
}

function AttentionRow({
  item,
  workspaceId,
  mutationsEnabled,
  onInspect,
  onAnswered,
}: {
  item: AttentionItem;
  workspaceId: string;
  /** False when displayed items belong to a Workspace that is no longer active. */
  mutationsEnabled: boolean;
  onInspect: (href: string) => void;
  onAnswered: () => void;
}) {
  const door = parseHitlAnswerHref(item.answer_href);
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [applyOutcome, setApplyOutcome] = useState<string | null>(null);
  const [applyDetail, setApplyDetail] = useState<string | null>(null);
  // Interaction management (#2722): idempotent reminder + reviewer reassign.
  const [reassignTo, setReassignTo] = useState("");
  const [reminderNote, setReminderNote] = useState<string | null>(null);
  const [stackReason, setStackReason] = useState("");
  // Both the HITL answer door and the optimizer proposal doors are dags.write
  // protected ops (#336): a 403 must route through the canonical elevation
  // affordance instead of dying as an unreachable denial.
  const authorizedAction = useAuthorizedAction();
  const canMutate = mutationsEnabled && !busy;

  const pausedReason = item.evidence?.paused_reason;
  const needsVerdict =
    pausedReason === "awaiting_human_approval" ||
    pausedReason === "awaiting_human_review" ||
    pausedReason === "awaiting_role_delegate";
  const isOptimizer = item.source_kind === "optimizer_proposal";
  const isMessage = item.source_kind === "agent_message";
  // One pending generation stack = one decision (#2870): the item's evidence
  // names the doors; the first pending Run is the approve/deny target.
  const isGenerationStack = item.source_kind === "evolve_generation_stack";
  const stackRunId = isGenerationStack ? (item.source_id.split("/")[1] ?? "") : "";
  const stackedRun = stackedRunEvidenceOf(item);
  const recipient = recipientBindingOf(item.evidence ?? {});
  const topology = isOptimizer ? topologyProposalOf(item) : null;
  const topologyImprovement =
    typeof topology?.expected_improvement === "string" ? topology.expected_improvement : "";
  const inspectLabel =
    isMessage || isOptimizer ? "Stay on Attention" : "Open run";

  const submit = async (text: string) => {
    if (!mutationsEnabled || !door || !text.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await authorizedAction("dags.write", () =>
        submitHitlAnswer(
          door.runId,
          door.nodeId,
          hitlAnswerBody(pausedReason, text, item.evidence),
        ),
      );
      setAnswer("");
      onAnswered();
    } catch (e) {
      // ApiError carries the backend 403 detail; Elevation rejection carries
      // "Elevation cancelled for <permission>". Surface the cause verbatim
      // instead of a generic dead-end message (#336), like WorkspaceTabs.
      setError(e instanceof Error ? e.message : "Couldn't submit answer.");
    } finally {
      setBusy(false);
    }
  };

  const hide = async (action: "dismiss" | "defer") => {
    if (!mutationsEnabled || busy) return;
    setBusy(true);
    setError(null);
    try {
      await dismissAttentionItem(workspaceId, item.source_kind, item.source_id, action);
      onAnswered();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't update Attention preference.");
    } finally {
      setBusy(false);
    }
  };

  // Interaction management (#2722): the reminder door is idempotent server-
  // side, so a double-click collapses into one logical reminder; reassignment
  // rides the canonical HITL reassign door and the store revokes the stale
  // binding in the same write.
  const interactionIds = item.source_kind === "hitl_node_run" ? splitInteractionId(item.source_id) : null;

  const remind = async () => {
    if (!mutationsEnabled || !interactionIds || busy) return;
    setBusy(true);
    setError(null);
    try {
      await authorizedAction("dags.write", () =>
        remindInteraction(workspaceId, interactionIds.runId, interactionIds.nodeId),
      );
      setReminderNote("Reminder requested (repeated requests stay one reminder)");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't request reminder.");
    } finally {
      setBusy(false);
    }
  };

  const reassign = async () => {
    if (!mutationsEnabled || !interactionIds || !reassignTo.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      await authorizedAction("dags.write", () =>
        reassignInteraction(interactionIds.runId, interactionIds.nodeId, reassignTo.trim()),
      );
      setReassignTo("");
      onAnswered();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't reassign interaction.");
    } finally {
      setBusy(false);
    }
  };

  const decideStack = async (action: StackedRunDecisionAction, targetRunId?: string) => {
    if (!mutationsEnabled || !stackedRun || busy) return;
    setBusy(true);
    setError(null);
    try {
      await authorizedAction("dags.write", () =>
        decideStackedRuns(workspaceId, stackedRun.root_run_id, {
          action,
          ...(targetRunId ? { targetRunId } : {}),
          ...(stackReason.trim() ? { reason: stackReason.trim() } : {}),
        }),
      );
      setStackReason("");
      onAnswered();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't record stacked Run decision.");
    } finally {
      setBusy(false);
    }
  };

  const decideProposal = async (decision: "accept" | "reject") => {
    if (!mutationsEnabled || !isOptimizer || busy) return;
    setBusy(true);
    setError(null);
    setApplyOutcome(null);
    setApplyDetail(null);
    try {
      const result = await authorizedAction("dags.write", () =>
        decideOptimizerProposal(item.source_id, decision),
      );
      const body =
        result && typeof result === "object" ? (result as Record<string, unknown>) : {};
      const outcome =
        typeof body.apply_outcome === "string" ? body.apply_outcome : decision === "accept" ? "recorded" : "rejected";
      const detail = typeof body.apply_detail === "string" ? body.apply_detail : "";
      setApplyOutcome(outcome);
      setApplyDetail(detail || null);
      // Keep the row visible when accept did not fully apply so the operator
      // can see follow-up (manual edit / escalation) before the projection drops it.
      if (decision === "reject" || outcome === "applied") {
        onAnswered();
      }
    } catch (e) {
      // Same cause-explicit posture as the HITL answer door above.
      setError(e instanceof Error ? e.message : `Couldn't ${decision} proposal.`);
    } finally {
      setBusy(false);
    }
  };

  const decideGeneration = async (decision: "approve-all" | "approve" | "reject") => {
    if (!mutationsEnabled || !isGenerationStack || !stackRunId || busy) return;
    setBusy(true);
    setError(null);
    try {
      await decideGenerationStack(stackRunId, decision);
      onAnswered();
    } catch (e) {
      // Cause-explicit: a 409 (already decided / undecided ancestor) or 403
      // names the real refusal, like the HITL and optimizer doors above.
      setError(e instanceof Error ? e.message : `Couldn't ${decision} generation.`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <li
      style={{
        border: "1px solid var(--line)",
        padding: "10px 12px",
        display: "grid",
        gap: 6,
      }}
      data-testid={`attention-item-${item.rank}`}
      data-source-kind={item.source_kind}
      data-interruption={item.interruption ?? ""}
    >
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "baseline" }}>
        <Hex variant={classVariant(item.attention_class)}>
          {attentionClassLabel(item.attention_class)}
        </Hex>
        {item.interruption ? (
          <Hex variant={classVariant(item.interruption)}>
            {interruptionLabel(item.interruption)}
          </Hex>
        ) : null}
        <span style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}>
          #{item.rank} · {item.source_kind}
        </span>
      </div>
      <p style={{ margin: 0, fontSize: 14 }}>{item.reason}</p>
      <PausePayload evidence={item.evidence ?? {}} />
      {isMessage && typeof item.evidence?.body === "string" && item.evidence.body ? (
        <p
          style={{
            margin: 0,
            fontSize: 12,
            color: "var(--pencil)",
            whiteSpace: "pre-wrap",
            fontFamily: "var(--mono)",
          }}
        >
          {item.evidence.body}
        </p>
      ) : null}
      {topology ? (
        <div
          style={{
            margin: 0,
            fontSize: 12,
            color: "var(--pencil)",
            fontFamily: "var(--mono)",
            border: "1px solid var(--line)",
            padding: "6px 8px",
          }}
          data-testid="attention-topology-proposal"
        >
          <strong style={{ color: "var(--ink)" }}>Topology mutation:</strong>{" "}
          {String(topology.from_value ?? "—")} → {String(topology.to_value ?? "—")}
          {topologyImprovement ? (
            <div style={{ marginTop: 4 }}>{topologyImprovement}</div>
          ) : null}
        </div>
      ) : null}
      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
        <button type="button" onClick={() => onInspect(inspectionHref(item))}>
          {inspectLabel}
        </button>
        <button
          type="button"
          disabled={!canMutate}
          data-testid="attention-defer"
          onClick={() => void hide("defer")}
        >
          Defer
        </button>
        <button
          type="button"
          disabled={!canMutate}
          data-testid="attention-dismiss"
          onClick={() => void hide("dismiss")}
        >
          Dismiss
        </button>
      </div>
      {stackedRun ? (
        <StackedRunDecisionPanel
          stack={stackedRun}
          canMutate={canMutate}
          busy={busy}
          reason={stackReason}
          onReasonChange={setStackReason}
          onDecide={(action, targetRunId) => void decideStack(action, targetRunId)}
        />
      ) : null}
      {isOptimizer ? (
        <div style={{ display: "grid", gap: 6 }} data-testid="attention-optimizer-decide">
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              disabled={!canMutate}
              data-testid="attention-optimizer-accept"
              onClick={() => void decideProposal("accept")}
            >
              {busy ? "Working…" : "Accept proposal"}
            </button>
            <button
              type="button"
              disabled={!canMutate}
              data-testid="attention-optimizer-reject"
              onClick={() => void decideProposal("reject")}
            >
              Reject proposal
            </button>
          </div>
          {applyOutcome ? (
            <div
              style={{
                fontSize: 12,
                color: applyOutcome === "applied" ? "var(--ink)" : "#c4452a",
                fontFamily: "var(--mono)",
                border: "1px solid var(--line)",
                padding: "6px 8px",
              }}
              data-testid="attention-optimizer-apply-outcome"
            >
              Apply outcome: {applyOutcome}
              {applyDetail ? <div style={{ marginTop: 4 }}>{applyDetail}</div> : null}
              {applyOutcome !== "applied" && applyOutcome !== "rejected" ? (
                <div style={{ marginTop: 4 }}>
                  Proposal remains listed until apply succeeds or you reject it.
                </div>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {isGenerationStack ? (
        <div style={{ display: "grid", gap: 6 }} data-testid="attention-generation-decide">
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              disabled={!canMutate}
              data-testid="attention-generation-approve-all"
              onClick={() => void decideGeneration("approve-all")}
            >
              {busy ? "Working…" : "Approve all"}
            </button>
            <button
              type="button"
              disabled={!canMutate}
              data-testid="attention-generation-approve"
              onClick={() => void decideGeneration("approve")}
            >
              Approve 1
            </button>
            <button
              type="button"
              disabled={!canMutate}
              data-testid="attention-generation-reject"
              onClick={() => void decideGeneration("reject")}
            >
              Deny 1
            </button>
          </div>
        </div>
      ) : null}
      {door ? (
        <div
          style={{ display: "grid", gap: 6, marginTop: 4 }}
          data-testid={`attention-answer-${item.rank}`}
        >
          {interactionIds ? (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: 8,
                alignItems: "center",
                fontSize: 12,
                color: "var(--pencil)",
                fontFamily: "var(--mono)",
              }}
              data-testid={`attention-interaction-${item.rank}`}
            >
              {recipient ? (
                <span>
                  Reviewer: {recipient.reviewer_id}
                  {recipient.reviewer_reassigned_from
                    ? ` (reassigned from ${recipient.reviewer_reassigned_from})`
                    : ""}
                </span>
              ) : null}
              {typeof item.evidence?.delivery_status === "string" ? (
                <span>Delivery: {item.evidence.delivery_status}</span>
              ) : null}
              <button
                type="button"
                disabled={!canMutate}
                data-testid="attention-interaction-remind"
                onClick={() => void remind()}
              >
                {busy ? "Working…" : "Remind"}
              </button>
              <input
                type="text"
                value={reassignTo}
                onChange={(e) => setReassignTo(e.target.value)}
                disabled={!canMutate}
                placeholder="Reassign to principal id"
                aria-label={`Reassign ${item.source_id} to`}
                style={{ maxWidth: 220 }}
              />
              <button
                type="button"
                disabled={!canMutate || !reassignTo.trim()}
                data-testid="attention-interaction-reassign"
                onClick={() => void reassign()}
              >
                Reassign
              </button>
              {reminderNote ? <span>{reminderNote}</span> : null}
            </div>
          ) : null}
          {!mutationsEnabled ? (
            <span style={{ fontSize: 12, color: "var(--pencil)" }} data-testid="attention-stale-workspace">
              Workspace changed — answer controls disabled until Attention reloads.
            </span>
          ) : needsVerdict ? (
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              <button
                type="button"
                disabled={!canMutate}
                data-testid="attention-approve"
                onClick={() => void submit("approved")}
              >
                {busy ? "Submitting…" : "Approve"}
              </button>
              <button
                type="button"
                disabled={!canMutate}
                data-testid="attention-reject"
                onClick={() => void submit("rejected")}
              >
                Reject
              </button>
              <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--pencil)" }}>
                {door.path}
              </span>
            </div>
          ) : (
            <>
              <label style={{ fontSize: 12, color: "var(--pencil)" }}>
                Answer (same door as CLI / API)
                <input
                  type="text"
                  value={answer}
                  onChange={(e) => setAnswer(e.target.value)}
                  disabled={!canMutate}
                  aria-label={`Answer for ${item.source_id}`}
                  style={{ display: "block", width: "100%", marginTop: 4 }}
                />
              </label>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <button
                  type="button"
                  disabled={!canMutate || !answer.trim()}
                  onClick={() => void submit(answer)}
                >
                  {busy ? "Submitting…" : "Submit answer"}
                </button>
                <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--pencil)" }}>
                  {door.path}
                </span>
              </div>
            </>
          )}
        </div>
      ) : (
        <span style={{ fontSize: 12, color: "var(--pencil)" }}>
          {isOptimizer
            ? "Settle via Accept/Reject (canonical optimizer doors)"
            : stackedRun
              ? "Decide through the shared #2828 decision stream above"
              : isMessage
                ? "Defer/Dismiss hides this message preference for the Workspace"
                : "No answer door (deadline passed or non-HITL)"}
        </span>
      )}
      {error ? (
        <p style={{ margin: 0, color: "#c4452a", fontSize: 12 }} role="alert" data-testid="attention-item-error">
          {error}
        </p>
      ) : null}
    </li>
  );
}

export default function Attention() {
  const { activeWorkspaceId, ready: workspacesReady } = useWorkspaces();
  const navigate = useNavigate();
  const [payload, setPayload] = useState<AttentionPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // Drop in-flight loads (incl. post-answer/dismiss refresh) after Workspace switch.
  const loadGenerationRef = useRef(0);
  const activeWorkspaceIdRef = useRef(activeWorkspaceId);
  // Mirror the latest Workspace id into the ref from an effect, not render:
  // refs are not render values (react-hooks/refs), and `load` only ever runs
  // from effects/handlers, which see the committed value.
  useEffect(() => {
    activeWorkspaceIdRef.current = activeWorkspaceId;
  }, [activeWorkspaceId]);

  const load = useCallback(async () => {
    const workspaceId = activeWorkspaceIdRef.current;
    const generation = ++loadGenerationRef.current;
    if (!workspaceId) {
      if (generation === loadGenerationRef.current) {
        setPayload(null);
        setError(null);
        setLoading(false);
      }
      return;
    }
    setLoading(true);
    try {
      const data = await apiGet<AttentionPayload>(attentionPath(workspaceId));
      if (
        generation !== loadGenerationRef.current ||
        activeWorkspaceIdRef.current !== workspaceId
      ) {
        return;
      }
      setPayload(data);
      setError(null);
    } catch (e) {
      if (
        generation !== loadGenerationRef.current ||
        activeWorkspaceIdRef.current !== workspaceId
      ) {
        return;
      }
      setError(e instanceof ApiError ? e.message : "Couldn't load Attention.");
      setPayload(null);
    } finally {
      if (
        generation === loadGenerationRef.current &&
        activeWorkspaceIdRef.current === workspaceId
      ) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    if (!workspacesReady) return;
    const first = setTimeout(() => void load(), 0);
    return () => {
      clearTimeout(first);
      // Abandon in-flight loads (initial or post-mutation) for the prior Workspace.
      loadGenerationRef.current += 1;
    };
  }, [load, workspacesReady, activeWorkspaceId]);

  const summary = payload?.summary;
  const items = payload?.items ?? [];
  const waitingQuality = summary?.waiting_quality;
  const mutationsEnabled =
    Boolean(activeWorkspaceId) && payload?.workspace_id === activeWorkspaceId;

  return (
    <div style={{ padding: 16 }} data-testid="workspace-attention">
      <PageHeader
        title="Attention"
        subtitle="What needs you in this Workspace — ranked from HITL pauses, failed Runs, agent messages, and optimizer suggestions. Answers stay on each source's canonical door."
        helpHref="/docs#workspaces"
      />

      {!workspacesReady || loading ? (
        <div data-testid="attention-loading" aria-busy="true" aria-label="Loading Attention">
          <LoadingSpinner />
        </div>
      ) : !activeWorkspaceId ? (
        <EmptyState title="No Workspace selected" action="Open a Workspace tab to load Attention" />
      ) : error ? (
        <Card>
          <p style={{ margin: 0, color: "#c4452a" }} data-testid="attention-error">
            {error}
          </p>
          <button type="button" onClick={() => void load()} style={{ marginTop: 8 }}>
            Retry
          </button>
        </Card>
      ) : (
        <>
          <Card>
            <div
              style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "baseline" }}
              data-testid="attention-summary"
            >
              <span style={{ fontFamily: "var(--mono)", fontSize: 12 }}>
                Highest:{" "}
                {summary?.highest_class
                  ? attentionClassLabel(summary.highest_class)
                  : "none"}
              </span>
              {summary &&
                Object.entries(summary.counts_by_class).map(([name, count]) => (
                  <Hex key={name} variant={classVariant(name)}>
                    {attentionClassLabel(name)} {count}
                  </Hex>
                ))}
              {summary?.counts_by_interruption &&
                Object.entries(summary.counts_by_interruption).map(([name, count]) => (
                  <Hex key={`i-${name}`} variant={classVariant(name)}>
                    {interruptionLabel(name)} {count}
                  </Hex>
                ))}
              {summary?.truncated ? (
                <Hex variant="warn">Truncated</Hex>
              ) : null}
              {summary?.hitl_unavailable ? (
                <Hex variant="warn" data-testid="attention-hitl-unavailable">
                  HITL pauses unavailable
                </Hex>
              ) : null}
              {(summary?.dismissed_count ?? 0) > 0 ? (
                <span style={{ fontSize: 12, color: "var(--pencil)" }} data-testid="attention-dismissed-count">
                  Hidden by preference: {summary?.dismissed_count}
                </span>
              ) : null}
              {summary && summary.rising.length > 0 ? (
                <span style={{ fontSize: 12, color: "var(--pencil)" }}>
                  Rising: {summary.rising.length}
                </span>
              ) : null}
              {waitingQuality && waitingQuality.count > 0 ? (
                <span
                  style={{ fontSize: 12, color: "var(--pencil)" }}
                  data-testid="attention-waiting-quality"
                >
                  Waiting: {waitingQuality.count}
                  {waitingQuality.valuable_source_ids.length > 0
                    ? ` · ${waitingQuality.valuable_source_ids.length} valuable`
                    : ""}
                </span>
              ) : null}
            </div>
          </Card>

          {items.length === 0 ? (
            <EmptyState title="Nothing needs attention right now" />
          ) : (
            <ul
              style={{ listStyle: "none", margin: "12px 0 0", padding: 0, display: "grid", gap: 10 }}
              data-testid="attention-items"
            >
              {items.map((item) => (
                <AttentionRow
                  key={`${item.source_kind}:${item.source_id}`}
                  item={item}
                  workspaceId={activeWorkspaceId}
                  mutationsEnabled={mutationsEnabled}
                  onInspect={(href) => navigate(href)}
                  onAnswered={() => {
                    // Dismiss/answer may finish after a Workspace switch; do not
                    // refresh B with a mutation that began on A.
                    if (activeWorkspaceIdRef.current !== activeWorkspaceId) return;
                    void load();
                  }}
                />
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
