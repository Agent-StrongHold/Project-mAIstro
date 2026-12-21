/** Phase 1 Composable Workshop Module — Fleet Board (`fleet-board`).
 *
 * Displays active child runs / specialist lanes from the shared Workspace run
 * stream with status/phase pills, repair-cycle indicators, live heartbeat age
 * and stale badges, ModelPack trust badges, and honest cost telemetry
 * (`UNKNOWN` when absent — never `$0`). Works completely standalone when
 * sibling modules (`lane-panel`, `diff-review`) are not mounted.
 */

import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import { evaluateSoftDependencies } from "../../lib/workshopModules";
import type { FleetBoardModuleProps } from "../../lib/workshopModules";
import {
  formatCostUsd,
  formatSecondsAge,
  normalizeStreamActor,
  normalizeStreamTier,
  UNKNOWN_COST,
} from "../../lib/workshopStream";
import type {
  WorkshopHeartbeatRecord,
  WorkshopQuotaPaceRecord,
  WorkshopRunRecord,
} from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

function quotaPaceTone(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === "ok" || normalized === "unlimited" || normalized === "zero_elapsed") {
    return "ws-mod-pill-ok";
  }
  if (normalized === "exhausted" || normalized === "expired") {
    return "ws-mod-pill-danger";
  }
  // UNKNOWN, hot, and not_started NEVER render green!
  return "ws-mod-pill-warn";
}

function formatQuotaPaceMetric(row: WorkshopQuotaPaceRecord): string {
  const status = row.status.toLowerCase();
  if (status === "unknown" || row.used === null || row.cap === null) {
    return "UNKNOWN";
  }
  if (row.cap <= 0) return "0/0";
  const pct = Math.round((row.used / row.cap) * 100);
  return `${pct}% used`;
}

function findLatestHeartbeatForRun(
  runId: string,
  heartbeatsByAttemptId: Record<string, WorkshopHeartbeatRecord>,
  attemptIds: readonly string[],
): WorkshopHeartbeatRecord | null {
  let latest: WorkshopHeartbeatRecord | null = null;
  const attemptSet = new Set(attemptIds);
  for (const hb of Object.values(heartbeatsByAttemptId)) {
    if (hb.run_id !== runId && !attemptSet.has(hb.attempt_id)) continue;
    if (!latest || hb.timestamp >= latest.timestamp) {
      latest = hb;
    }
  }
  return latest;
}

function deriveRunPhase(run: WorkshopRunRecord): string {
  if (run.phase && run.phase.trim()) return run.phase.trim();
  const entries = Object.entries(run.node_states ?? {});
  const runningNode = entries.find(([, state]) => state === "running");
  if (runningNode) return runningNode[0];
  const failedNode = entries.find(([, state]) => state === "failed");
  if (failedNode) return failedNode[0];
  return run.status || "queued";
}

function statusPillTone(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === "completed" || normalized === "succeeded" || normalized === "merge-ready") {
    return "ws-mod-pill-ok";
  }
  if (normalized === "failed" || normalized === "blocked" || normalized === "cancelled") {
    return "ws-mod-pill-danger";
  }
  if (normalized === "running" || normalized === "repair" || normalized === "verify") {
    return "ws-mod-pill-accent";
  }
  return "ws-mod-pill-warn";
}

export function FleetBoardModule({
  workspaceId,
  assist,
  streamState,
  selectedRunId = null,
  onSelectRun,
  onTrunkIncidentAction,
  mountedModules,
}: FleetBoardModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const runs = Object.values(stream.runsById);
  const trunkIncidents = Object.values(stream.trunkIncidentsBySignature);
  const quotaPaceRows = Object.values(stream.quotaPaceByProvider);
  const softDeps = evaluateSoftDependencies("fleet-board", mountedModules ?? []);

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Fleet Board", "Active Workers", resolvedAssist)}
      data-module-id="fleet-board"
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-fleet-board"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Fleet Board", "Active Workers", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle">
            {runs.length} {runs.length === 1 ? "run" : "runs"} · {stream.staleRunsCount} stale ·{" "}
            {stream.pendingGatesCount} waiting {stream.pendingGatesCount === 1 ? "gate" : "gates"}
            {trunkIncidents.length > 0 ? ` · ${trunkIncidents.length} trunk incident` : ""}
          </p>
        </div>
        <div className="ws-meta-row">
          <span
            className={`ws-mod-pill ${stream.connected ? "ws-mod-pill-ok" : "ws-mod-pill-warn"}`}
            data-stream-connected={stream.connected ? "true" : "false"}
          >
            {stream.connected ? "Live stream" : "Connecting"}
          </span>
        </div>
      </header>

      {stream.error && (
        <div className="ws-mod-alert ws-mod-alert-warn" role="status">
          {stream.error}
        </div>
      )}

      {/* Grouped Trunk Incident Banner */}
      {trunkIncidents.length > 0 && (
        <div className="ws-mod-stack" data-testid="fleet-trunk-incidents">
          {trunkIncidents.map((inc) => (
            <article
              key={inc.signature}
              className="ws-card ws-mod-card ws-mod-card-tampered"
              data-trunk-signature={inc.signature}
              data-testid="fleet-trunk-incident-card"
            >
              <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                <div className="ws-meta-row">
                  <ActorBadge actor={normalizeStreamActor(inc.actor || "System")} assist={resolvedAssist} />
                  <TierBadge tier={normalizeStreamTier(inc.tier || "blocking")} assist={resolvedAssist} />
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
                  {inc.affected_run_ids.length} affected {inc.affected_run_ids.length === 1 ? "run" : "runs"}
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
                  Resume when green
                </button>
              </div>
            </article>
          ))}
        </div>
      )}

      {/* Advisory Quota Pacing & Shadow-Price Strip (UNKNOWN != 0%) */}
      {quotaPaceRows.length > 0 && (
        <div className="ws-card ws-mod-card" data-testid="fleet-quota-pace-strip">
          <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
            <strong className="ws-mod-section-heading">Quota Pacing &amp; Shadow Price (Advisory)</strong>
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
                  className={`ws-mod-pill ${quotaPaceTone(row.status)}`}
                  data-quota-status={row.status.toLowerCase()}
                  data-quota-unknown={isUnknown ? "true" : "false"}
                  data-testid={`fleet-quota-${row.provider}`}
                >
                  {row.provider}: {isUnknown ? "UNKNOWN" : `${row.status.toUpperCase()} (${formatQuotaPaceMetric(row)})`}
                  {typeof row.shadow_price === "number" && Number.isFinite(row.shadow_price)
                    ? ` · shadow ${formatCostUsd(row.shadow_price)}`
                    : ""}
                </span>
              );
            })}
          </div>
        </div>
      )}

      {runs.length === 0 ? (
        <article className="ws-card" data-testid="fleet-board-empty">
          <div className="ws-meta-row">
            <ActorBadge actor="system" assist={resolvedAssist} />
            <TierBadge tier="acts_alone" assist={resolvedAssist} />
            <WaitAge sinceIso={null} />
            <span className="ws-origin-stamp ws-mod-origin" data-origin="workshop.stream">
              workshop.stream
            </span>
          </div>
          <p className="ws-mod-empty-copy">
            {assistText(
              "No active specialist runs in this Workspace right now.",
              "No workers are running right now. New runs will appear here automatically.",
              resolvedAssist,
            )}
          </p>
        </article>
      ) : (
        <div className="ws-mod-grid">
          {runs.map((run) => {
            const attempts = stream.attemptsByRunId[run.run_id] ?? [];
            const latestHb = findLatestHeartbeatForRun(
              run.run_id,
              stream.heartbeatsByAttemptId,
              attempts.map((a) => a.attempt_id),
            );
            const staleRecord = stream.staleByRunId[run.run_id];
            const isStale = Boolean(staleRecord) || (latestHb !== null && !latestHb.healthy);
            const latestVerdict = (stream.verdictsByRunId[run.run_id] ?? [])[0] ?? null;
            const phase = deriveRunPhase(run);
            const costLabel = formatCostUsd(run.cost_usd);
            const costUnknown = run.cost_usd === UNKNOWN_COST;
            const isSelected = selectedRunId === run.run_id;
            const hasRepairInfo =
              typeof run.repair_cycles_used === "number" ||
              typeof run.repair_cycles_max === "number";
            const repairUsed = run.repair_cycles_used ?? 0;
            const repairMax = run.repair_cycles_max ?? 3;

            const actor = normalizeStreamActor(staleRecord?.actor ?? run.actor);
            const tier = normalizeStreamTier(
              staleRecord?.tier ?? (isStale ? "blocking" : run.tier),
            );
            const origin = staleRecord?.origin ?? run.origin;

            return (
              <article
                key={run.run_id}
                className={`ws-card ws-mod-card${isSelected ? " ws-mod-card-selected" : ""}${isStale ? " ws-mod-card-stale" : ""}`}
                data-run-id={run.run_id}
                data-stale={isStale ? "true" : "false"}
              >
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <div className="ws-meta-row">
                    <ActorBadge actor={actor} assist={resolvedAssist} />
                    <TierBadge tier={tier} assist={resolvedAssist} />
                  </div>
                  <WaitAge sinceIso={run.started_at ?? run.timestamp} />
                </div>

                <div className="ws-mod-card-head">
                  <div style={{ minWidth: 0 }}>
                    <h3 className="ws-mod-card-title">{run.dag_id || run.run_id}</h3>
                    <span className="ws-mod-mono">{run.run_id}</span>
                  </div>
                  <span className={`ws-mod-pill ${statusPillTone(run.status)}`}>
                    {run.status} · {phase}
                  </span>
                </div>

                <div className="ws-meta-row">
                  <span
                    className="ws-origin-stamp ws-mod-origin"
                    data-origin={origin}
                  >
                    {origin}
                  </span>

                  {hasRepairInfo && (
                    <span
                      className={`ws-mod-pill ${repairUsed >= repairMax ? "ws-mod-pill-danger" : "ws-mod-pill-warn"}`}
                      data-testid={`fleet-repair-${run.run_id}`}
                    >
                      Repair {repairUsed}/{repairMax}
                    </span>
                  )}

                  {latestHb && (
                    <span
                      className={`ws-mod-pill ${latestHb.healthy ? "ws-mod-pill-ok" : "ws-mod-pill-danger"}`}
                      data-testid={`fleet-hb-${run.run_id}`}
                    >
                      Heartbeat {formatSecondsAge(latestHb.age_s)}
                    </span>
                  )}

                  {staleRecord && (
                    <span
                      className="ws-mod-pill ws-mod-pill-danger"
                      data-telemetry-state={staleRecord.telemetry_state}
                      data-testid={`fleet-stale-${run.run_id}`}
                    >
                      Stale: {staleRecord.telemetry_state}
                    </span>
                  )}

                  {run.model_pack && (
                    <span
                      className={`ws-mod-pill ${run.model_pack_trust === "verified" ? "ws-mod-pill-ok" : "ws-mod-pill-warn"}`}
                    >
                      {run.model_pack} ({run.model_pack_trust ?? "inferred"})
                    </span>
                  )}

                  {latestVerdict && (
                    <span
                      className={`ws-mod-pill ${statusPillTone(latestVerdict.verdict)}`}
                    >
                      {latestVerdict.verdict}
                    </span>
                  )}

                  <span
                    className={`ws-mod-pill ${costUnknown ? "ws-mod-pill-warn" : "ws-mod-pill-neutral"}`}
                    data-cost-unknown={costUnknown ? "true" : "false"}
                    data-testid={`fleet-cost-${run.run_id}`}
                  >
                    Cost: {costLabel}
                  </span>
                </div>

                {staleRecord && (
                  <p className="ws-mod-alert ws-mod-alert-danger" role="alert">
                    {staleRecord.reason}
                  </p>
                )}

                {onSelectRun && (
                  <div className="ws-actions-row">
                    <button
                      type="button"
                      className={`ws-btn${isSelected ? " ws-btn-primary" : ""}`}
                      aria-pressed={isSelected}
                      onClick={() => onSelectRun(run.run_id)}
                    >
                      {isSelected
                        ? assistText("Focused", "Selected", resolvedAssist)
                        : assistText("Focus lane", "Open worker detail", resolvedAssist)}
                    </button>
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
