import type { DecisionStagingSnapshot } from "../lib/decisionRouting";

const STAGING_BAR_STYLE = {
  padding: "8px 12px",
  fontSize: "0.85rem",
  borderBottom: "1px dashed var(--border-subtle, #8884)",
};

/**
 * The Workshop Agent dock's staged-model bar (SPEC-121626-d7f3). With no
 * discoverable gateway model it says staging is unavailable and why, rather
 * than naming a model the gateway does not serve.
 */
export function DecisionStagingBadge({ staging }: { staging: DecisionStagingSnapshot }) {
  if (!staging.available) {
    return (
      <div
        className="agent-dock-staging"
        role="status"
        data-testid="decision-staging-unavailable"
        style={STAGING_BAR_STYLE}
      >
        <strong>Agent</strong> staged model unavailable · {staging.message}
      </div>
    );
  }
  return (
    <div
      className="agent-dock-staging"
      role="status"
      data-testid="decision-staging-badge"
      style={STAGING_BAR_STYLE}
    >
      <strong>Agent</strong> staged model: {staging.model_id}
      {staging.shadow_mode ? " (shadow)" : ""} · {staging.reason}
    </div>
  );
}
