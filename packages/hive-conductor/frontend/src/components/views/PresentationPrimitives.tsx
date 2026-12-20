/** Canonical presentation primitives shared across every View template.
 *
 * Enforces binding presentation law:
 *   - 4 canonical actors (`You`, `Agent`, `Gate`, `System`), shape + word + colour.
 *   - Approval tier attributed strictly to Policy Gate, never to the Agent.
 *   - Real wait age on every waiting item (or honest "Wait time unknown").
 *   - Pinned-by-you vs Agent-picked visual distinction.
 *   - Assist guided walkthrough tip & explicit inline confirmation bar.
 */

import { useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import type { ApprovalTier, CanonicalActor } from "../../lib/viewTemplates";
import { formatWaitAge } from "../../lib/viewTemplates";

const ACTOR_LABELS: Record<CanonicalActor, { standard: string; plain: string }> = {
  you: { standard: "You", plain: "You" },
  agent: { standard: "Agent", plain: "Agent" },
  gate: { standard: "Gate", plain: "Policy Gate" },
  system: { standard: "System", plain: "System" },
};

export function ActorBadge({
  actor,
  assist,
}: {
  actor: CanonicalActor;
  assist: AssistPreferences;
}) {
  const label = assistText(ACTOR_LABELS[actor].standard, ACTOR_LABELS[actor].plain, assist);
  return (
    <span className={`ws-actor-badge ws-actor-${actor}`} data-actor={actor}>
      {label}
    </span>
  );
}

const TIER_META: Record<ApprovalTier, { standard: string; plain: string; note: string }> = {
  acts_alone: {
    standard: "Acts alone",
    plain: "Agent handles safely",
    note: "Tier set by Policy Gate (logged; reversible where undoable)",
  },
  needs_approval: {
    standard: "Needs approval",
    plain: "Waits for your OK",
    note: "Tier set by Policy Gate — the Agent cannot change approval tiers",
  },
  urgent: {
    standard: "Urgent",
    plain: "Needs you soon",
    note: "Tier set by Policy Gate from a real deadline or blocking severity",
  },
};

export function TierBadge({
  tier,
  assist,
}: {
  tier: ApprovalTier;
  assist: AssistPreferences;
}) {
  const meta = TIER_META[tier];
  return (
    <span
      className={`ws-tier-badge ws-tier-${tier}`}
      title={meta.note}
      data-tier={tier}
    >
      {assistText(meta.standard, meta.plain, assist)}
    </span>
  );
}

export function WaitAge({ sinceIso }: { sinceIso: string | null | undefined }) {
  const info = formatWaitAge(sinceIso);
  return (
    <span
      className={`ws-wait-age${info.stale ? " stale" : ""}`}
      data-wait-unknown={info.unknown ? "true" : "false"}
    >
      {info.label}
    </span>
  );
}

export function OriginStamp({
  origin,
  assist,
}: {
  origin: "pinned" | "picked";
  assist: AssistPreferences;
}) {
  if (origin === "pinned") {
    return (
      <span className="ws-origin-stamp ws-origin-pinned" data-origin="pinned">
        {assistText("Pinned", "Kept by you", assist)}
      </span>
    );
  }
  return (
    <span className="ws-origin-stamp ws-origin-picked" data-origin="agent-picked">
      {assistText("Agent picked", "Suggested by Agent", assist)}
    </span>
  );
}

export function AssistWalkthroughTip({
  assist,
  title,
  body,
}: {
  assist: AssistPreferences;
  title: string;
  body: string;
}) {
  const [dismissed, setDismissed] = useState(false);
  if (!assist.enabled || !assist.showWalkthroughTips || dismissed) {
    return null;
  }
  return (
    <aside className="ws-assist-tip" aria-label={title} data-testid="assist-walkthrough-tip">
      <div style={{ flex: "1 1 280px", minWidth: 0 }}>
        <strong style={{ display: "block", marginBottom: 2 }}>{title}</strong>
        <span>{body}</span>
      </div>
      <button
        type="button"
        className="ws-btn ws-btn-ghost"
        onClick={() => setDismissed(true)}
      >
        Hide tip
      </button>
    </aside>
  );
}

export function InlineConfirmBar({
  prompt,
  confirmLabel,
  onConfirm,
  onCancel,
  busy = false,
}: {
  prompt: string;
  confirmLabel: string;
  onConfirm: () => void;
  onCancel: () => void;
  busy?: boolean;
}) {
  return (
    <div className="ws-confirm-bar" role="region" aria-label="Confirm step" data-testid="assist-confirm-bar">
      <p>
        {prompt}{" "}
        <span style={{ fontWeight: 400, color: "var(--muted)", fontSize: "0.9em" }}>
          (Assist reading check — Policy Gate still enforces approval rules.)
        </span>
      </p>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button
          type="button"
          className="ws-btn ws-btn-primary"
          disabled={busy}
          onClick={onConfirm}
        >
          {confirmLabel}
        </button>
        <button
          type="button"
          className="ws-btn"
          disabled={busy}
          onClick={onCancel}
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
