/** Phase 1 Composable Workshop Module — Attention Inbox (`attention-inbox`).
 *
 * Cross-cutting fallback projection explicitly upholding the soft-dependency
 * invariant: usable with ZERO sibling modules (`fleet-board`, `lane-panel`,
 * `diff-review`, `gate-queue`) mounted.
 *
 * Surfaces:
 *   1. Urgent gates
 *   2. Real approaching deadlines (never fabricated dates)
 *   3. Stale & unreconciled worker alerts (`stale | missing | lease_expired | exited_unreconciled`)
 *   4. Active run summaries with honest cost (`$...` or `UNKNOWN`)
 */

import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import type { AttentionItem } from "../../lib/attention";
import { evaluateSoftDependencies } from "../../lib/workshopModules";
import type { AttentionInboxModuleProps } from "../../lib/workshopModules";
import {
  formatCostUsd,
  formatSecondsAge,
  normalizeStreamActor,
  normalizeStreamTier,
  UNKNOWN_COST,
} from "../../lib/workshopStream";
import type {
  WorkshopQuotaPaceRecord,
  WorkshopStaleRecord,
  WorkshopTrunkIncidentRecord,
} from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

function collectTrunkIncidents(
  streamIncidents: Record<string, WorkshopTrunkIncidentRecord>,
  attentionItems: readonly AttentionItem[],
): WorkshopTrunkIncidentRecord[] {
  const bySig = new Map<string, WorkshopTrunkIncidentRecord>();
  for (const inc of Object.values(streamIncidents)) {
    bySig.set(inc.signature, inc);
  }
  for (const item of attentionItems) {
    if (item.source_kind !== "ci_trunk_incident") continue;
    const ev = item.evidence ?? {};
    const signature =
      typeof ev.signature === "string" && ev.signature ? ev.signature : item.source_id;
    if (bySig.has(signature)) continue;
    const affected = Array.isArray(ev.affected_run_ids)
      ? ev.affected_run_ids.filter((r): r is string => typeof r === "string")
      : [];
    const actions = Array.isArray(ev.actions)
      ? ev.actions.filter((a): a is string => typeof a === "string")
      : ["pause_affected", "resume_when_green"];
    bySig.set(signature, {
      signature,
      affected_run_ids: affected,
      affected_lanes: affected,
      lane_count: affected.length,
      classification: typeof ev.classification === "string" ? ev.classification : "trunk_incident",
      is_dependency_advisory: Boolean(ev.is_dependency_advisory),
      why: typeof ev.why === "string" && ev.why ? ev.why : item.reason,
      actions,
      actor: "System",
      tier: "blocking",
      wait_age: 0,
      origin: "builders.ci_triage",
      timestamp: "",
    });
  }
  return [...bySig.values()];
}

function inboxQuotaTone(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === "ok" || normalized === "unlimited" || normalized === "zero_elapsed") {
    return "ws-mod-pill-ok";
  }
  if (normalized === "exhausted" || normalized === "expired") {
    return "ws-mod-pill-danger";
  }
  return "ws-mod-pill-warn";
}

function inboxQuotaUsage(row: WorkshopQuotaPaceRecord): string {
  if (row.status.toLowerCase() === "unknown" || row.used === null || row.cap === null) {
    return "UNKNOWN";
  }
  if (row.cap <= 0) return "0/0";
  return `${Math.round((row.used / row.cap) * 100)}% used`;
}

function extractDeadlineIso(item: AttentionItem): string | null {
  const ev = item.evidence ?? {};
  const raw = ev.deadline ?? ev.deadline_at ?? ev.expires_at;
  if (typeof raw !== "string" || !raw.trim()) return null;
  return Number.isNaN(Date.parse(raw)) ? null : raw;
}

function collectStaleAlerts(
  staleByRunId: Record<string, WorkshopStaleRecord>,
  attentionItems: readonly AttentionItem[],
): WorkshopStaleRecord[] {
  const byRun = new Map<string, WorkshopStaleRecord>();
  for (const record of Object.values(staleByRunId)) {
    byRun.set(record.run_id, record);
  }
  for (const item of attentionItems) {
    if (item.source_kind !== "stale_worker_heartbeat") continue;
    const ev = item.evidence ?? {};
    const runId = typeof ev.run_id === "string" && ev.run_id ? ev.run_id : item.source_id;
    if (byRun.has(runId)) continue;
    byRun.set(runId, {
      run_id: runId,
      attempt_id: typeof ev.attempt_id === "string" ? ev.attempt_id : null,
      telemetry_state:
        typeof ev.telemetry_state === "string" && ev.telemetry_state
          ? ev.telemetry_state
          : "missing",
      heartbeat_age_s: typeof ev.heartbeat_age_s === "number" ? ev.heartbeat_age_s : null,
      threshold_s: typeof ev.threshold_s === "number" ? ev.threshold_s : null,
      attention_class: item.attention_class,
      reason: item.reason,
      actor: "System",
      tier: item.interruption ?? item.attention_class,
      wait_age: typeof ev.heartbeat_age_s === "number" ? ev.heartbeat_age_s : 0,
      origin: "attention",
      timestamp: "",
    });
  }
  return [...byRun.values()];
}

export function AttentionInboxModule({
  workspaceId,
  assist,
  streamState,
  attentionItems = [],
  onSelectRun,
  onSettleGate,
  onTrunkIncidentAction,
  mountedModules,
}: AttentionInboxModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const softDeps = evaluateSoftDependencies("attention-inbox", mountedModules ?? []);
  const pendingGates = Object.values(stream.gatesById).filter((g) => g.status === "pending");
  const deadlineItems = attentionItems
    .map((item) => ({ item, deadlineIso: extractDeadlineIso(item) }))
    .filter((row): row is { item: AttentionItem; deadlineIso: string } => row.deadlineIso !== null)
    .sort((a, b) => Date.parse(a.deadlineIso) - Date.parse(b.deadlineIso));
  const staleAlerts = collectStaleAlerts(stream.staleByRunId, attentionItems);
  const trunkIncidents = collectTrunkIncidents(stream.trunkIncidentsBySignature, attentionItems);
  const quotaPaceRows = Object.values(stream.quotaPaceByProvider);
  const activeRuns = Object.values(stream.runsById);

  const hasAnything =
    trunkIncidents.length > 0 ||
    quotaPaceRows.length > 0 ||
    pendingGates.length > 0 ||
    deadlineItems.length > 0 ||
    staleAlerts.length > 0 ||
    activeRuns.length > 0;

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Attention Inbox", "Important Updates", resolvedAssist)}
      data-module-id="attention-inbox"
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-attention-inbox"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Attention Inbox", "Important Updates", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle">
            {trunkIncidents.length > 0 ? `${trunkIncidents.length} trunk incident · ` : ""}
            {pendingGates.length} urgent gates · {staleAlerts.length} stale workers ·{" "}
            {activeRuns.length} runs
          </p>
        </div>
        <span className="ws-mod-pill ws-mod-pill-neutral">Standalone safe</span>
      </header>

      {!hasAnything ? (
        <article className="ws-card" data-testid="attention-inbox-empty">
          <div className="ws-meta-row">
            <ActorBadge actor="system" assist={resolvedAssist} />
            <TierBadge tier="acts_alone" assist={resolvedAssist} />
            <WaitAge sinceIso={null} />
            <span className="ws-origin-stamp ws-mod-origin" data-origin="attention">
              attention
            </span>
          </div>
          <p className="ws-mod-empty-copy">
            {assistText(
              "All clear — no urgent gates, deadlines, stale workers, or active run alerts.",
              "Everything is quiet right now.",
              resolvedAssist,
            )}
          </p>
        </article>
      ) : (
        <div className="ws-mod-stack">
          {/* 0. Grouped Trunk Incidents */}
          {trunkIncidents.length > 0 && (
            <div className="ws-mod-subblock" data-testid="inbox-trunk-incidents">
              <h3 className="ws-mod-section-heading">Trunk Incidents ({trunkIncidents.length})</h3>
              <div className="ws-mod-stack">
                {trunkIncidents.map((inc) => (
                  <article
                    key={`trunk:${inc.signature}`}
                    className="ws-card ws-mod-card ws-mod-card-tampered"
                    data-trunk-signature={inc.signature}
                  >
                    <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                      <div className="ws-meta-row">
                        <ActorBadge actor="system" assist={resolvedAssist} />
                        <TierBadge tier="urgent" assist={resolvedAssist} />
                      </div>
                      <WaitAge sinceIso={inc.timestamp || null} />
                    </div>
                    <div className="ws-meta-row">
                      <span className="ws-origin-stamp ws-mod-origin" data-origin={inc.origin}>
                        {inc.origin}
                      </span>
                      <span className="ws-mod-pill ws-mod-pill-danger">Trunk Incident</span>
                      <span className="ws-mod-mono">{inc.signature}</span>
                      <span className="ws-mod-pill ws-mod-pill-warn">
                        {inc.affected_run_ids.length} affected
                      </span>
                    </div>
                    <p className="ws-mod-body-copy">{inc.why}</p>
                    <div className="ws-actions-row">
                      <button
                        type="button"
                        className="ws-btn ws-btn-danger"
                        onClick={() =>
                          void onTrunkIncidentAction?.(inc.signature, "pause_affected", inc.affected_run_ids)
                        }
                      >
                        Pause affected
                      </button>
                      <button
                        type="button"
                        className="ws-btn"
                        onClick={() =>
                          void onTrunkIncidentAction?.(inc.signature, "resume_when_green", inc.affected_run_ids)
                        }
                      >
                        Resume
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            </div>
          )}

          {/* 0b. Advisory Quota Pacing & Shadow-Price Strip */}
          {quotaPaceRows.length > 0 && (
            <div className="ws-mod-subblock" data-testid="inbox-quota-pace">
              <h3 className="ws-mod-section-heading">Quota Pacing &amp; Shadow Price</h3>
              <div className="ws-card ws-mod-card">
                <div className="ws-meta-row">
                  <ActorBadge actor="system" assist={resolvedAssist} />
                  <TierBadge tier="acts_alone" assist={resolvedAssist} />
                  <WaitAge sinceIso={quotaPaceRows[0]?.timestamp || null} />
                  <span className="ws-origin-stamp ws-mod-origin" data-origin="quota.pacing">
                    quota.pacing
                  </span>
                </div>
                <div className="ws-meta-row">
                  {quotaPaceRows.map((row) => {
                    const isUnknown = row.status.toLowerCase() === "unknown" || row.used === null;
                    return (
                      <span
                        key={`${row.provider}:${row.window}`}
                        className={`ws-mod-pill ${inboxQuotaTone(row.status)}`}
                        data-quota-unknown={isUnknown ? "true" : "false"}
                      >
                        {row.provider}: {isUnknown ? "UNKNOWN" : `${row.status.toUpperCase()} (${inboxQuotaUsage(row)})`}
                        {typeof row.shadow_price === "number" && Number.isFinite(row.shadow_price)
                          ? ` · shadow ${formatCostUsd(row.shadow_price)}`
                          : ""}
                      </span>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
          {/* 1. Urgent Gates */}
          {pendingGates.length > 0 && (
            <div className="ws-mod-subblock" data-testid="inbox-urgent-gates">
              <h3 className="ws-mod-section-heading">Urgent Gates ({pendingGates.length})</h3>
              <div className="ws-mod-stack">
                {pendingGates.map((gate) => (
                  <article key={gate.gateKey} className="ws-card ws-mod-card">
                    <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                      <div className="ws-meta-row">
                        <ActorBadge
                          actor={normalizeStreamActor(gate.actor)}
                          assist={resolvedAssist}
                        />
                        <TierBadge
                          tier={normalizeStreamTier(gate.tier)}
                          assist={resolvedAssist}
                        />
                      </div>
                      <WaitAge sinceIso={gate.timestamp || null} />
                    </div>
                    <div className="ws-meta-row">
                      <span className="ws-origin-stamp ws-mod-origin" data-origin={gate.origin}>
                        {gate.origin}
                      </span>
                      <span className="ws-mod-pill ws-mod-pill-warn">{gate.source_kind}</span>
                    </div>
                    <p className="ws-mod-body-copy">{gate.reason}</p>
                    {onSettleGate && gate.answer_href && (
                      <div className="ws-actions-row">
                        <button
                          type="button"
                          className="ws-btn ws-btn-primary"
                          onClick={() =>
                            void onSettleGate({
                              sourceKind: gate.source_kind,
                              sourceId: gate.source_id,
                              runId: gate.run_id,
                              action: "approve",
                              answerHref: gate.answer_href,
                              body: { verdict: "approved" },
                            })
                          }
                        >
                          Approve
                        </button>
                      </div>
                    )}
                  </article>
                ))}
              </div>
            </div>
          )}

          {/* 2. Real Deadlines */}
          {deadlineItems.length > 0 && (
            <div className="ws-mod-subblock" data-testid="inbox-deadlines">
              <h3 className="ws-mod-section-heading">Deadlines ({deadlineItems.length})</h3>
              <div className="ws-mod-stack">
                {deadlineItems.map(({ item, deadlineIso }) => (
                  <article
                    key={`deadline:${item.source_kind}:${item.source_id}`}
                    className="ws-card ws-mod-card"
                  >
                    <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                      <div className="ws-meta-row">
                        <ActorBadge actor="gate" assist={resolvedAssist} />
                        <TierBadge tier="urgent" assist={resolvedAssist} />
                      </div>
                      <WaitAge sinceIso={deadlineIso} />
                    </div>
                    <div className="ws-meta-row">
                      <span className="ws-origin-stamp ws-mod-origin" data-origin="attention">
                        attention
                      </span>
                      <span className="ws-mod-pill ws-mod-pill-danger">Due {deadlineIso}</span>
                    </div>
                    <p className="ws-mod-body-copy">{item.reason}</p>
                  </article>
                ))}
              </div>
            </div>
          )}

          {/* 3. Stale & Unreconciled Worker Alerts */}
          {staleAlerts.length > 0 && (
            <div className="ws-mod-subblock" data-testid="inbox-stale-workers">
              <h3 className="ws-mod-section-heading">
                Stale &amp; Unreconciled Workers ({staleAlerts.length})
              </h3>
              <div className="ws-mod-stack">
                {staleAlerts.map((alert) => (
                  <article
                    key={`stale:${alert.run_id}`}
                    className="ws-card ws-mod-card ws-mod-card-stale"
                    data-telemetry-state={alert.telemetry_state}
                  >
                    <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                      <div className="ws-meta-row">
                        <ActorBadge
                          actor={normalizeStreamActor(alert.actor || "System")}
                          assist={resolvedAssist}
                        />
                        <TierBadge
                          tier={normalizeStreamTier(alert.tier || "blocking")}
                          assist={resolvedAssist}
                        />
                      </div>
                      <span className="ws-wait-age stale">
                        {alert.heartbeat_age_s !== null
                          ? `Heartbeat ${formatSecondsAge(alert.heartbeat_age_s)} old`
                          : "Heartbeat telemetry missing"}
                      </span>
                    </div>
                    <div className="ws-meta-row">
                      <span className="ws-origin-stamp ws-mod-origin" data-origin={alert.origin}>
                        {alert.origin}
                      </span>
                      <span className="ws-mod-pill ws-mod-pill-danger">
                        {alert.telemetry_state}
                      </span>
                      <span className="ws-mod-mono">{alert.run_id}</span>
                      {alert.threshold_s !== null && (
                        <span className="ws-mod-subtitle">threshold {alert.threshold_s}s</span>
                      )}
                    </div>
                    <p className="ws-mod-body-copy">{alert.reason}</p>
                  </article>
                ))}
              </div>
            </div>
          )}

          {/* 4. Active Run Summaries */}
          {activeRuns.length > 0 && (
            <div className="ws-mod-subblock" data-testid="inbox-active-runs">
              <h3 className="ws-mod-section-heading">Active Runs ({activeRuns.length})</h3>
              <div className="ws-mod-stack">
                {activeRuns.map((run) => {
                  const costUnknown = run.cost_usd === UNKNOWN_COST;
                  return (
                    <article key={`run:${run.run_id}`} className="ws-card ws-mod-card">
                      <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                        <div className="ws-meta-row">
                          <ActorBadge
                            actor={normalizeStreamActor(run.actor)}
                            assist={resolvedAssist}
                          />
                          <TierBadge
                            tier={normalizeStreamTier(run.tier)}
                            assist={resolvedAssist}
                          />
                        </div>
                        <WaitAge sinceIso={run.started_at ?? run.timestamp} />
                      </div>
                      <div className="ws-meta-row">
                        <span className="ws-origin-stamp ws-mod-origin" data-origin={run.origin}>
                          {run.origin}
                        </span>
                        <strong>{run.dag_id || run.run_id}</strong>
                        <span className="ws-mod-pill ws-mod-pill-neutral">{run.status}</span>
                        <span
                          className={`ws-mod-pill ${costUnknown ? "ws-mod-pill-warn" : "ws-mod-pill-neutral"}`}
                          data-cost-unknown={costUnknown ? "true" : "false"}
                        >
                          Cost: {formatCostUsd(run.cost_usd)}
                        </span>
                      </div>
                      {onSelectRun && (
                        <div className="ws-actions-row">
                          <button
                            type="button"
                            className="ws-btn"
                            onClick={() => onSelectRun(run.run_id)}
                          >
                            Inspect run
                          </button>
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
