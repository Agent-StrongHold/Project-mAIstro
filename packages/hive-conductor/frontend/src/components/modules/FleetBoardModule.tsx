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
  WorkshopRunRecord,
} from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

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
  mountedModules,
}: FleetBoardModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const runs = Object.values(stream.runsById);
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
