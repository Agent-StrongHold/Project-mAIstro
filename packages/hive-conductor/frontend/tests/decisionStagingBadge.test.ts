import assert from "node:assert/strict";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { DecisionStagingBadge } from "../src/components/DecisionStagingBadge.tsx";
import type { DecisionStagingSnapshot } from "../src/lib/decisionRouting.ts";

function render(staging: DecisionStagingSnapshot): string {
  return renderToStaticMarkup(React.createElement(DecisionStagingBadge, { staging }));
}

describe("DecisionStagingBadge", () => {
  it("names the staged gateway model, its shadow mode and the reason", () => {
    const html = render({
      available: true,
      model_id: "gw-large",
      reason: "tier_large",
      propensity: 0.7,
      preference_multiplier: 1,
      shadow_mode: true,
    });

    assert.match(html, /data-testid="decision-staging-badge"/);
    assert.match(html, /staged model: gw-large \(shadow\)/);
    assert.match(html, /tier_large/);
    assert.doesNotMatch(html, /unavailable/);
  });

  it("says staging is unavailable, and why, instead of naming a model", () => {
    const html = render({
      available: false,
      unavailable_reason: "not_configured",
      message: "No LLM gateway is configured, so the agent uses the default model saved in Settings.",
    });

    assert.match(html, /data-testid="decision-staging-unavailable"/);
    assert.match(html, /staged model unavailable/);
    assert.match(html, /No LLM gateway is configured, so the agent uses the default model saved in Settings\./);
    assert.match(html, /role="status"/);
    // Not the available badge, and no "staged model: <id>" line at all.
    assert.doesNotMatch(html, /data-testid="decision-staging-badge"/);
    assert.doesNotMatch(html, /staged model:/);
  });
});
