/** Phase 2 Composable Workshop Module — Command Thread (`command-thread`, Slice 2G).
 *
 * Workspace Agent conversation & routing transparency surface:
 *   - Selected ModelPack + trust tier (`verified` vs `inferred`)
 *   - Shadow-priced provider choice & pressure multiplier
 *   - Spawned graph template & execution pattern
 *   - Live context-weight meter breaking down base prompt chars + injected
 *     prior-attempt retrospective budget vs ceiling
 */

import { useState } from "react";
import type { FormEvent } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import type { CommandThreadModuleProps } from "../../lib/workshopModules";
import { evaluateSoftDependencies } from "../../lib/workshopModules";
import {
  formatCostUsd,
  normalizeStreamActor,
} from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

export function CommandThreadModule({
  workspaceId,
  assist,
  streamState,
  decisions = [],
  promptChars,
  retroBudgetChars,
  maxContextChars = 8000,
  onSendMessage,
  mountedModules,
}: CommandThreadModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);

  const softDeps = evaluateSoftDependencies("command-thread", mountedModules ?? []);
  const latestDecision = decisions[0] ?? null;

  const effectivePromptChars = promptChars ?? latestDecision?.promptChars ?? 0;
  const effectiveRetroChars = retroBudgetChars ?? latestDecision?.retroBudgetChars ?? 0;
  const effectiveMaxChars = Math.max(1, latestDecision?.maxContextChars ?? maxContextChars);
  const totalContextChars = effectivePromptChars + effectiveRetroChars;
  const contextPct = Math.min(100, Math.round((totalContextChars / effectiveMaxChars) * 100));

  const quotaRows = Object.values(stream.quotaPaceByProvider);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    const text = draft.trim();
    if (!text || !onSendMessage) return;
    setSending(true);
    try {
      await onSendMessage(text);
      setDraft("");
    } finally {
      setSending(false);
    }
  }

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Command Thread", "Agent Conversation", resolvedAssist)}
      data-module-id="command-thread"
      data-workspace-id={workspaceId ?? undefined}
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-command-thread"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Command Thread", "Agent Conversation", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle">
            Routing transparency, ModelPack trust, shadow pricing, and live context weight
          </p>
        </div>
        <div className="ws-meta-row">
          <ActorBadge actor="agent" assist={resolvedAssist} />
          <TierBadge tier="acts_alone" assist={resolvedAssist} />
          <WaitAge sinceIso={latestDecision?.timestamp ?? null} />
          <span className="ws-origin-stamp ws-mod-origin" data-origin="workspace.agent">
            workspace.agent
          </span>
        </div>
      </header>

      {/* Live Context-Weight Meter (Prompt + Retro Budget) */}
      <div className="ws-card ws-mod-card" data-testid="command-thread-context-meter">
        <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
          <strong className="ws-mod-section-heading">Context Weight</strong>
          <span className="ws-mod-mono">
            {totalContextChars} / {effectiveMaxChars} chars ({contextPct}%)
          </span>
        </div>
        <div
          className="ws-mod-meter-track"
          role="progressbar"
          aria-label="Agent context weight"
          aria-valuenow={contextPct}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <div className="ws-mod-meter-fill" style={{ width: `${contextPct}%` }} />
        </div>
        <div className="ws-meta-row">
          <span className="ws-mod-pill ws-mod-pill-neutral">
            Prompt: {effectivePromptChars} chars
          </span>
          <span className="ws-mod-pill ws-mod-pill-accent" data-testid="command-thread-retro-budget">
            Retro budget: {effectiveRetroChars} chars
          </span>
          {quotaRows.slice(0, 2).map((row) => {
            const unknown = row.status.toLowerCase() === "unknown" || row.used === null;
            return (
              <span
                key={row.provider}
                className={`ws-mod-pill ${unknown ? "ws-mod-pill-warn" : "ws-mod-pill-neutral"}`}
              >
                {row.provider}: {unknown ? "UNKNOWN" : row.status}
                {typeof row.shadow_price === "number"
                  ? ` · shadow ${formatCostUsd(row.shadow_price)}`
                  : ""}
              </span>
            );
          })}
        </div>
      </div>

      {/* Routing & Pack Decision Feed */}
      {decisions.length === 0 ? (
        <article className="ws-card" data-testid="command-thread-empty">
          <div className="ws-meta-row">
            <ActorBadge actor="agent" assist={resolvedAssist} />
            <TierBadge tier="acts_alone" assist={resolvedAssist} />
            <WaitAge sinceIso={null} />
            <span className="ws-origin-stamp ws-mod-origin" data-origin="workspace.agent">
              workspace.agent
            </span>
          </div>
          <p className="ws-mod-empty-copy">
            No Workspace Agent routing decisions yet. Send a goal or instruction to inspect
            selected ModelPack, shadow-priced provider choice, and spawned graph template.
          </p>
        </article>
      ) : (
        <div className="ws-mod-stack" data-testid="command-thread-decisions">
          {decisions.map((decision) => (
            <article key={decision.id} className="ws-card ws-mod-card">
              <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                <div className="ws-meta-row">
                  <ActorBadge
                    actor={normalizeStreamActor(decision.actor ?? "Agent")}
                    assist={resolvedAssist}
                  />
                  <TierBadge tier="acts_alone" assist={resolvedAssist} />
                </div>
                <WaitAge sinceIso={decision.timestamp} />
              </div>
              <div className="ws-meta-row">
                <span className="ws-origin-stamp ws-mod-origin" data-origin="workspace.agent">
                  workspace.agent
                </span>
                {decision.selectedModelPack && (
                  <span
                    className={`ws-mod-pill ${decision.modelPackTrust === "verified" ? "ws-mod-pill-ok" : "ws-mod-pill-warn"}`}
                    data-testid={`decision-pack-${decision.id}`}
                  >
                    Pack: {decision.selectedModelPack} ({decision.modelPackTrust ?? "inferred"})
                  </span>
                )}
                {decision.provider && (
                  <span className="ws-mod-pill ws-mod-pill-neutral">
                    Provider: {decision.provider}
                    {typeof decision.shadowPriceUsd === "number"
                      ? ` · shadow ${formatCostUsd(decision.shadowPriceUsd)}`
                      : ""}
                    {typeof decision.pressureMultiplier === "number"
                      ? ` (${decision.pressureMultiplier.toFixed(2)}x)`
                      : ""}
                  </span>
                )}
                {decision.graphTemplate && (
                  <span className="ws-mod-pill ws-mod-pill-accent">
                    Graph: {decision.graphTemplate}
                    {decision.executionPattern ? ` · ${decision.executionPattern}` : ""}
                  </span>
                )}
              </div>
              <p className="ws-mod-body-copy">{decision.summary}</p>
            </article>
          ))}
        </div>
      )}

      {onSendMessage && (
        <form onSubmit={(e) => void handleSubmit(e)} className="ws-mod-steer-row">
          <input
            aria-label="Message Workspace Agent"
            className="ws-input"
            style={{ flex: "1 1 220px" }}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="Give the Workspace Agent a goal or steer routing…"
          />
          <button
            type="submit"
            className="ws-btn ws-btn-primary"
            disabled={!draft.trim() || sending}
          >
            {sending ? "Sending…" : "Send"}
          </button>
        </form>
      )}
    </section>
  );
}
