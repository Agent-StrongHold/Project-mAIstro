/** Phase 1 Composable Workshop Module — Lane Panel (`lane-panel`).
 *
 * Focused specialist Attempt view displaying:
 *   - Monotonic attempt ordinal / fence & lease heartbeat status
 *   - `NamedOp` event log from the shared run stream
 *   - Attempt Retrospective Timeline (`What tried / What worked / What didn't /
 *     What next`) with explicit `Agent` vs `System (Mined)` attribution and
 *     prior-attempt consensus
 *   - Compact steer input hook
 *   - One-click Lock-Free Evidence Export (`GET /v1/dag-runs/{run_id}/evidence`)
 *
 * Works completely standalone even when `fleet-board` or `diff-review` are absent.
 */

import { useState } from "react";
import type { FormEvent } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import {
  deriveRetroConsensus,
  evaluateSoftDependencies,
} from "../../lib/workshopModules";
import type { LanePanelModuleProps } from "../../lib/workshopModules";
import {
  downloadRunEvidence,
  fetchRunEvidence,
  formatCostUsd,
  formatSecondsAge,
  normalizeStreamActor,
  normalizeStreamTier,
} from "../../lib/workshopStream";
import type { WorkshopStreamState } from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

function resolveFocusedRunId(
  explicitRunId: string | null | undefined,
  stream: WorkshopStreamState,
): string | null {
  if (explicitRunId) return explicitRunId;
  const runIds = Object.keys(stream.runsById);
  if (runIds.length > 0) return runIds[0] ?? null;
  const attemptRunIds = Object.keys(stream.attemptsByRunId);
  if (attemptRunIds.length > 0) return attemptRunIds[0] ?? null;
  const retroRunIds = Object.keys(stream.retrosByRunId);
  if (retroRunIds.length > 0) return retroRunIds[0] ?? null;
  const opRunIds = Object.keys(stream.opsByRunId);
  return opRunIds[0] ?? null;
}

export function LanePanelModule({
  workspaceId,
  runId,
  assist,
  streamState,
  onSteerAttempt,
  onExportEvidence,
  mountedModules,
}: LanePanelModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const [steerInput, setSteerInput] = useState("");
  const [steerStatus, setSteerStatus] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportMessage, setExportMessage] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);

  const activeRunId = resolveFocusedRunId(runId, stream);
  const softDeps = evaluateSoftDependencies("lane-panel", mountedModules ?? []);

  const runRecord = activeRunId ? stream.runsById[activeRunId] ?? null : null;
  const attempts = activeRunId ? stream.attemptsByRunId[activeRunId] ?? [] : [];
  const latestAttempt = attempts.length > 0 ? attempts[attempts.length - 1] ?? null : null;
  const heartbeat = latestAttempt
    ? stream.heartbeatsByAttemptId[latestAttempt.attempt_id] ?? null
    : null;
  const staleRecord = activeRunId ? stream.staleByRunId[activeRunId] ?? null : null;
  const ops = activeRunId ? stream.opsByRunId[activeRunId] ?? [] : [];
  const retros = activeRunId ? stream.retrosByRunId[activeRunId] ?? [] : [];
  const consensus = deriveRetroConsensus(retros);

  async function handleExportEvidence() {
    if (!activeRunId || exporting) return;
    setExporting(true);
    setExportError(null);
    setExportMessage(null);
    try {
      const bundle = onExportEvidence
        ? await onExportEvidence(activeRunId)
        : await fetchRunEvidence(activeRunId);
      downloadRunEvidence(bundle);
      const costText = formatCostUsd(bundle.total_cost_usd);
      const completenessText = bundle.complete
        ? "lineage complete"
        : `lineage incomplete (${bundle.missing.length} missing)`;
      setExportMessage(`Exported evidence bundle (${completenessText} · Cost: ${costText}).`);
    } catch (err) {
      setExportError(err instanceof Error ? err.message : "Evidence export failed.");
    } finally {
      setExporting(false);
    }
  }

  async function handleSteerSubmit(e: FormEvent) {
    e.preventDefault();
    const trimmed = steerInput.trim();
    if (!activeRunId || !trimmed || !onSteerAttempt) return;
    setSteerStatus(null);
    try {
      await onSteerAttempt(activeRunId, latestAttempt?.attempt_id ?? null, trimmed);
      setSteerInput("");
      setSteerStatus("Steer guidance queued for active attempt.");
    } catch (err) {
      setSteerStatus(err instanceof Error ? err.message : "Steer dispatch failed.");
    }
  }

  const headerActor = normalizeStreamActor(latestAttempt?.actor ?? runRecord?.actor ?? "Agent");
  const headerTier = normalizeStreamTier(
    staleRecord?.tier ?? latestAttempt?.tier ?? runRecord?.tier ?? "info",
  );
  const headerOrigin = latestAttempt?.origin ?? runRecord?.origin ?? "runs";
  const steerInputId = `ws-lane-steer-${activeRunId ?? "none"}`;

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Lane Panel", "Worker Detail", resolvedAssist)}
      data-module-id="lane-panel"
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-lane-panel"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Lane Panel", "Worker Detail", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle">
            {activeRunId ? `Run ${activeRunId}` : "No specialist lane selected"}
          </p>
        </div>
        {activeRunId && (
          <button
            type="button"
            className="ws-btn ws-btn-primary"
            disabled={exporting}
            data-testid="lane-export-evidence-btn"
            onClick={() => void handleExportEvidence()}
          >
            {exporting
              ? "Exporting…"
              : assistText("Export Evidence", "Download Run Evidence", resolvedAssist)}
          </button>
        )}
      </header>

      {exportMessage && (
        <div className="ws-mod-alert ws-mod-alert-ok" role="status" data-testid="lane-export-status">
          {exportMessage}
        </div>
      )}
      {exportError && (
        <div className="ws-mod-alert ws-mod-alert-danger" role="alert">
          {exportError}
        </div>
      )}

      {!activeRunId ? (
        <article className="ws-card" data-testid="lane-panel-empty">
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
              "No active specialist attempt to inspect yet.",
              "When a worker starts, its step log and retrospective will show here.",
              resolvedAssist,
            )}
          </p>
        </article>
      ) : (
        <div className="ws-mod-stack">
          {/* Attempt identity, ordinal/fence & lease heartbeat */}
          <article className="ws-card" data-testid="lane-attempt-summary">
            <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
              <div className="ws-meta-row">
                <ActorBadge actor={headerActor} assist={resolvedAssist} />
                <TierBadge tier={headerTier} assist={resolvedAssist} />
              </div>
              <WaitAge sinceIso={latestAttempt?.started_at ?? runRecord?.started_at ?? null} />
            </div>

            <div className="ws-meta-row">
              <span className="ws-origin-stamp ws-mod-origin" data-origin={headerOrigin}>
                {headerOrigin}
              </span>
              {latestAttempt ? (
                <>
                  <span className="ws-mod-pill ws-mod-pill-accent">
                    Attempt #{latestAttempt.ordinal ?? attempts.length}
                    {latestAttempt.fence !== undefined && latestAttempt.fence !== null
                      ? ` · fence ${String(latestAttempt.fence)}`
                      : ""}
                  </span>
                  <span className="ws-mod-mono">{latestAttempt.attempt_id}</span>
                  <span className="ws-mod-pill ws-mod-pill-neutral">
                    {latestAttempt.node_name || latestAttempt.node_id || latestAttempt.status}
                  </span>
                </>
              ) : (
                <span className="ws-mod-pill ws-mod-pill-neutral">
                  Status: {runRecord?.status ?? "pending"}
                </span>
              )}

              {heartbeat ? (
                <span
                  className={`ws-mod-pill ${heartbeat.healthy ? "ws-mod-pill-ok" : "ws-mod-pill-danger"}`}
                  data-testid="lane-lease-heartbeat"
                >
                  Lease {heartbeat.healthy ? "healthy" : "stale"} ({formatSecondsAge(heartbeat.age_s)})
                </span>
              ) : staleRecord ? (
                <span
                  className="ws-mod-pill ws-mod-pill-danger"
                  data-telemetry-state={staleRecord.telemetry_state}
                >
                  Lease {staleRecord.telemetry_state}
                </span>
              ) : (
                <span className="ws-mod-pill ws-mod-pill-warn">No lease heartbeat yet</span>
              )}

              <span
                className="ws-mod-pill ws-mod-pill-neutral"
                data-cost-unknown={runRecord?.cost_usd === "UNKNOWN" ? "true" : "false"}
              >
                Cost: {formatCostUsd(runRecord?.cost_usd)}
              </span>
            </div>
          </article>

          {/* NamedOp Event Log */}
          <article className="ws-card" data-testid="lane-op-log">
            <h3 className="ws-mod-section-heading">
              {assistText("NamedOp Event Log", "Recent Worker Steps", resolvedAssist)} ({ops.length})
            </h3>
            {ops.length === 0 ? (
              <p className="ws-mod-empty-copy">No step events recorded for this run yet.</p>
            ) : (
              <ol className="ws-mod-op-list">
                {ops.map((op) => (
                  <li key={op.id} className="ws-mod-op-row">
                    <span className="ws-mod-mono">#{op.seq ?? op.stream_seq}</span>
                    <strong className="ws-mod-op-name">
                      {op.op || op.event_type || "step"}
                    </strong>
                    {op.role && <span className="ws-mod-pill ws-mod-pill-neutral">{op.role}</span>}
                    {op.capability && (
                      <span className="ws-mod-pill ws-mod-pill-accent">{op.capability}</span>
                    )}
                    {op.status && <span className="ws-mod-mono">{op.status}</span>}
                  </li>
                ))}
              </ol>
            )}
          </article>

          {/* Attempt Retrospective Timeline */}
          <article className="ws-card" data-testid="lane-retro-timeline">
            <h3 className="ws-mod-section-heading">
              {assistText("Attempt Retrospective Timeline", "What Workers Learned", resolvedAssist)} (
              {retros.length})
            </h3>

            {consensus.length > 0 && (
              <div className="ws-reason-box" data-testid="lane-retro-consensus">
                <strong>Prior-attempt consensus:</strong>
                <ul className="ws-mod-bullet-list">
                  {consensus.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            )}

            {retros.length === 0 ? (
              <p className="ws-mod-empty-copy">
                No retrospectives captured yet. Agent-authored and post-mortem mined retrospectives
                appear here after each attempt.
              </p>
            ) : (
              <div className="ws-mod-stack">
                {retros.map((retro, idx) => {
                  const isMined = retro.source !== "agent";
                  return (
                    <div
                      key={`${retro.attempt_id ?? idx}:${retro.source}`}
                      className="ws-mod-retro-card"
                      data-retro-source={retro.source}
                    >
                      <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                        <div className="ws-meta-row">
                          <ActorBadge
                            actor={isMined ? "system" : "agent"}
                            assist={resolvedAssist}
                          />
                          <TierBadge
                            tier={normalizeStreamTier(retro.tier)}
                            assist={resolvedAssist}
                          />
                          <span
                            className={`ws-mod-pill ${isMined ? "ws-mod-pill-warn" : "ws-mod-pill-accent"}`}
                          >
                            {isMined ? "System (Mined)" : "Agent"}
                          </span>
                          {retro.outcome && (
                            <span className="ws-mod-pill ws-mod-pill-neutral">{retro.outcome}</span>
                          )}
                        </div>
                        <WaitAge sinceIso={retro.created_at || retro.timestamp} />
                      </div>

                      <div className="ws-meta-row">
                        <span className="ws-origin-stamp ws-mod-origin" data-origin={retro.origin}>
                          {retro.origin}
                        </span>
                        {retro.attempt_id && <span className="ws-mod-mono">{retro.attempt_id}</span>}
                      </div>

                      <div className="ws-mod-retro-grid">
                        <div>
                          <strong className="ws-mod-retro-label">What tried</strong>
                          <ul className="ws-mod-bullet-list">
                            {(retro.what_tried.length > 0 ? retro.what_tried : ["(none recorded)"]).map(
                              (item) => (
                                <li key={`tried-${item}`}>{item}</li>
                              ),
                            )}
                          </ul>
                        </div>
                        <div>
                          <strong className="ws-mod-retro-label">What worked</strong>
                          <ul className="ws-mod-bullet-list">
                            {(retro.what_worked.length > 0 ? retro.what_worked : ["(none recorded)"]).map(
                              (item) => (
                                <li key={`worked-${item}`}>{item}</li>
                              ),
                            )}
                          </ul>
                        </div>
                        <div>
                          <strong className="ws-mod-retro-label">What didn&apos;t</strong>
                          <ul className="ws-mod-bullet-list">
                            {(retro.what_didnt.length > 0 ? retro.what_didnt : ["(none recorded)"]).map(
                              (item) => (
                                <li key={`didnt-${item}`}>{item}</li>
                              ),
                            )}
                          </ul>
                        </div>
                        <div>
                          <strong className="ws-mod-retro-label">What next</strong>
                          <ul className="ws-mod-bullet-list">
                            {(retro.what_next.length > 0 ? retro.what_next : ["(none recorded)"]).map(
                              (item) => (
                                <li key={`next-${item}`}>{item}</li>
                              ),
                            )}
                          </ul>
                        </div>
                      </div>

                      {retro.files_changed.length > 0 && (
                        <div className="ws-meta-row">
                          {retro.files_changed.map((file) => (
                            <span key={file} className="ws-mod-mono ws-mod-file-chip">
                              {file}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </article>

          {/* Compact Steer Input Hook */}
          <form
            className="ws-card ws-mod-steer-form"
            onSubmit={(e) => void handleSteerSubmit(e)}
            aria-label="Steer active specialist attempt"
            data-testid="lane-steer-form"
          >
            <div className="ws-mod-steer-row">
              <label
                htmlFor={steerInputId}
                className="ws-mod-retro-label"
                style={{ flex: "1 1 220px", marginBottom: 0 }}
              >
                {assistText("Steer active attempt", "Send guidance to worker", resolvedAssist)}
                <input
                  id={steerInputId}
                  aria-label={assistText("Steer active attempt", "Send guidance to worker", resolvedAssist)}
                  type="text"
                  className="ws-input"
                  style={{ width: "100%", marginTop: 4 }}
                  value={steerInput}
                  onChange={(e) => setSteerInput(e.target.value)}
                  disabled={!onSteerAttempt}
                  placeholder={
                    onSteerAttempt
                      ? "Add focused constraint or next hint…"
                      : "Read-only stream view (attach steer handler to send guidance)"
                  }
                />
              </label>
              <button
                type="submit"
                className="ws-btn ws-btn-primary"
                disabled={!onSteerAttempt || !steerInput.trim()}
              >
                {assistText("Steer", "Send note", resolvedAssist)}
              </button>
            </div>
            {steerStatus && (
              <p className="ws-mod-subtitle" role="status">
                {steerStatus}
              </p>
            )}
          </form>
        </div>
      )}
    </section>
  );
}
