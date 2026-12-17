/** Phase 1 Composable Workshop Module — Diff Review (`diff-review`).
 *
 * Independent Verification Card rendering:
 *   - Typed verdict badge (`MERGE-READY`, `NEEDS-REPAIR`, `NEEDS-DEEP-REVIEW`, `BLOCKED`)
 *   - Re-derived governing `@AC-n` references and any `ac_issues`
 *   - `tree_digest` immutability badge with loud danger alert when `tampered: true`
 *   - Structured `findings` and `acceptance` evidence
 *   - Secondary verify lanes (`fast_local`, `adversarial`, `refuter`)
 *   - Clean seam for per-hunk accept / reject / edit review
 *
 * Works completely standalone even when `fleet-board`, `lane-panel`, or
 * `gate-queue` are not mounted.
 */

import { useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import { evaluateSoftDependencies } from "../../lib/workshopModules";
import type {
  DiffReviewModuleProps,
  HunkApplyFeedback,
  HunkDecisionKind,
} from "../../lib/workshopModules";
import {
  applyRunHunks,
  buildApplyHunksRequest,
  normalizeHunkDecision,
  normalizeStreamActor,
  normalizeStreamTier,
} from "../../lib/workshopStream";
import type {
  DiffReviewHunk,
  SecondaryVerifyLane,
  VerificationAcceptanceItem,
  VerificationFinding,
  WorkshopStreamState,
  WorkshopVerdictRecord,
} from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

function resolveVerdictRunId(
  explicitRunId: string | null | undefined,
  stream: WorkshopStreamState,
): string | null {
  if (explicitRunId) return explicitRunId;
  const verdictRunIds = Object.keys(stream.verdictsByRunId);
  if (verdictRunIds.length > 0) return verdictRunIds[0] ?? null;
  const runIds = Object.keys(stream.runsById);
  return runIds[0] ?? null;
}

function verdictBadgeClass(verdict: string): string {
  switch (verdict) {
    case "MERGE-READY":
      return "ws-mod-pill-ok";
    case "NEEDS-REPAIR":
      return "ws-mod-pill-warn";
    case "NEEDS-DEEP-REVIEW":
      return "ws-mod-pill-warn";
    case "BLOCKED":
      return "ws-mod-pill-danger";
    default:
      return "ws-mod-pill-danger";
  }
}

function isVerdictTampered(verdict: WorkshopVerdictRecord): boolean {
  if (verdict.tampered) return true;
  if (
    verdict.tree_digest_before &&
    verdict.tree_digest_after &&
    verdict.tree_digest_before !== verdict.tree_digest_after
  ) {
    return true;
  }
  return false;
}

function renderFindingText(finding: VerificationFinding | string): string {
  if (typeof finding === "string") return finding;
  const prefix = [finding.severity, finding.code, finding.ac_id, finding.path]
    .filter(Boolean)
    .join(" · ");
  const msg = finding.message || "(no finding message)";
  return prefix ? `[${prefix}] ${msg}` : msg;
}

function renderAcceptanceText(entry: VerificationAcceptanceItem | string): string {
  if (typeof entry === "string") return entry;
  const head = [entry.ac_id, entry.status].filter(Boolean).join(": ");
  const body = entry.evidence || entry.source_ref || "";
  return head && body ? `${head} — ${body}` : head || body || "(acceptance evidence)";
}

function normalizeSecondaryLane(
  lane: SecondaryVerifyLane | Record<string, unknown>,
  idx: number,
): { laneName: string; verdict: string; model: string | null; summary: string } {
  const rec = lane as Record<string, unknown>;
  return {
    laneName: typeof rec.lane === "string" && rec.lane ? rec.lane : `lane-${idx + 1}`,
    verdict: typeof rec.verdict === "string" && rec.verdict ? rec.verdict : "unknown",
    model: typeof rec.model === "string" && rec.model ? rec.model : null,
    summary: typeof rec.summary === "string" ? rec.summary : "",
  };
}

export function DiffReviewModule({
  workspaceId,
  runId,
  assist,
  streamState,
  onHunkDecision,
  onApplyHunks,
  mountedModules,
}: DiffReviewModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const [localDecisions, setLocalDecisions] = useState<Record<string, HunkDecisionKind>>({});
  const [editedDiffs, setEditedDiffs] = useState<Record<string, string>>({});
  const [editingHunkId, setEditingHunkId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState("");
  const [applyConfirmed, setApplyConfirmed] = useState(false);
  const [applyingHunks, setApplyingHunks] = useState(false);
  const [applyFeedback, setApplyFeedback] = useState<HunkApplyFeedback | null>(null);

  const activeRunId = resolveVerdictRunId(runId, stream);
  const verdicts = activeRunId ? stream.verdictsByRunId[activeRunId] ?? [] : [];
  const softDeps = evaluateSoftDependencies("diff-review", mountedModules ?? []);

  async function applyHunkDecision(
    targetRunId: string,
    hunkId: string,
    decision: HunkDecisionKind,
    editedDiff?: string,
  ) {
    setLocalDecisions((prev) => ({ ...prev, [hunkId]: decision }));
    if (editedDiff !== undefined) {
      setEditedDiffs((prev) => ({ ...prev, [hunkId]: editedDiff }));
    }
    setApplyFeedback(null);
    if (editingHunkId === hunkId) {
      setEditingHunkId(null);
      setEditDraft("");
    }
    if (onHunkDecision) {
      await onHunkDecision(targetRunId, hunkId, decision, editedDiff);
    }
  }

  async function submitAcceptedHunks(targetRunId: string, hunks: readonly DiffReviewHunk[]) {
    if (!applyConfirmed) {
      setApplyFeedback({
        kind: "error",
        message: "Confirm applying accepted hunks before running git apply.",
      });
      return;
    }
    const payload = buildApplyHunksRequest(hunks, localDecisions, editedDiffs, true);
    if (!payload) {
      setApplyFeedback({ kind: "error", message: "No patch hunks available to apply." });
      return;
    }
    const acceptedCount = Object.values(payload.decisions).filter(
      (dec) => normalizeHunkDecision(dec) !== "reject",
    ).length;
    if (acceptedCount === 0) {
      setApplyFeedback({
        kind: "error",
        message: "Accept or edit at least one hunk before applying.",
      });
      return;
    }
    setApplyingHunks(true);
    setApplyFeedback(null);
    try {
      const response = onApplyHunks
        ? await onApplyHunks(targetRunId, payload)
        : await applyRunHunks(targetRunId, payload);
      setApplyFeedback({
        kind: "ok",
        message: `Applied ${response.applied_indices.length} hunk(s) to run ${response.run_id}.`,
      });
      setApplyConfirmed(false);
    } catch (err) {
      setApplyFeedback({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to apply selected hunks.",
      });
    } finally {
      setApplyingHunks(false);
    }
  }

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Diff Review", "Verification & Changes", resolvedAssist)}
      data-module-id="diff-review"
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-diff-review"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Diff Review", "Verification & Changes", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle">
            {activeRunId ? `Independent Verification · Run ${activeRunId}` : "No verification reports yet"}
          </p>
        </div>
      </header>

      {verdicts.length === 0 ? (
        <article className="ws-card" data-testid="diff-review-empty">
          <div className="ws-meta-row">
            <ActorBadge actor="gate" assist={resolvedAssist} />
            <TierBadge tier="acts_alone" assist={resolvedAssist} />
            <WaitAge sinceIso={null} />
            <span className="ws-origin-stamp ws-mod-origin" data-origin="builders.verifier">
              builders.verifier
            </span>
          </div>
          <p className="ws-mod-empty-copy">
            {assistText(
              "Awaiting an independent read-only verification verdict.",
              "No finished verification check to review yet.",
              resolvedAssist,
            )}
          </p>
        </article>
      ) : (
        <div className="ws-mod-stack">
          {verdicts.map((verdict, idx) => {
            const tampered = isVerdictTampered(verdict);
            const actor = normalizeStreamActor(verdict.actor || "Gate");
            const tier = normalizeStreamTier(tampered ? "blocking" : verdict.tier);
            const hunks = verdict.hunks ?? [];

            return (
              <article
                key={`${verdict.run_id}:${verdict.attempt_id ?? idx}:${verdict.verdict}`}
                className={`ws-card${tampered ? " ws-mod-card-tampered" : ""}`}
                data-verdict={verdict.verdict}
                data-tampered={tampered ? "true" : "false"}
                data-testid="diff-review-verdict-card"
              >
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <div className="ws-meta-row">
                    <ActorBadge actor={actor} assist={resolvedAssist} />
                    <TierBadge tier={tier} assist={resolvedAssist} />
                  </div>
                  <WaitAge sinceIso={verdict.timestamp} />
                </div>

                <div className="ws-meta-row">
                  <span
                    className={`ws-mod-pill ${verdictBadgeClass(verdict.verdict)}`}
                    data-testid="diff-review-verdict-badge"
                  >
                    {verdict.verdict}
                  </span>
                  <span
                    className={`ws-mod-pill ${tampered ? "ws-mod-pill-danger" : "ws-mod-pill-ok"}`}
                    data-testid="diff-review-digest-badge"
                  >
                    {tampered ? "tree_digest TAMPERED" : "tree_digest immutable"}
                  </span>
                  <span className="ws-origin-stamp ws-mod-origin" data-origin={verdict.origin}>
                    {verdict.origin}
                  </span>
                  {verdict.attempt_id && <span className="ws-mod-mono">{verdict.attempt_id}</span>}
                </div>

                {tampered && (
                  <div
                    className="ws-mod-alert ws-mod-alert-danger"
                    role="alert"
                    data-testid="diff-review-tamper-alert"
                  >
                    <strong>Worktree tampering detected:</strong> Read-only verifier mutated the
                    candidate tree digest (before:{" "}
                    <code className="ws-mod-mono">{verdict.tree_digest_before || "unknown"}</code>{" "}
                    → after:{" "}
                    <code className="ws-mod-mono">{verdict.tree_digest_after || "unknown"}</code>).
                    Execution failed closed as BLOCKED.
                  </div>
                )}

                {verdict.summary && <p className="ws-mod-body-copy">{verdict.summary}</p>}

                {/* Re-derived governing @AC-n references + AC issues */}
                {(verdict.derived_acs.length > 0 || verdict.ac_issues.length > 0) && (
                  <div className="ws-mod-subblock">
                    <h3 className="ws-mod-section-heading">Governing @AC References</h3>
                    {verdict.derived_acs.length > 0 && (
                      <div className="ws-meta-row">
                        {verdict.derived_acs.map((ac) => (
                          <span key={ac} className="ws-mod-pill ws-mod-pill-accent">
                            {ac}
                          </span>
                        ))}
                      </div>
                    )}
                    {verdict.ac_issues.length > 0 && (
                      <div className="ws-mod-alert ws-mod-alert-warn" role="status">
                        <strong>AC derivation issues:</strong>
                        <ul className="ws-mod-bullet-list">
                          {verdict.ac_issues.map((issue) => (
                            <li key={issue}>{issue}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                )}

                {/* Findings */}
                {verdict.findings.length > 0 && (
                  <div className="ws-mod-subblock">
                    <h3 className="ws-mod-section-heading">
                      Findings ({verdict.findings.length})
                    </h3>
                    <ul className="ws-mod-bullet-list">
                      {verdict.findings.map((finding, fIdx) => (
                        <li key={`finding-${fIdx}`}>{renderFindingText(finding)}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Acceptance evidence */}
                {verdict.acceptance.length > 0 && (
                  <div className="ws-mod-subblock">
                    <h3 className="ws-mod-section-heading">
                      Acceptance Evidence ({verdict.acceptance.length})
                    </h3>
                    <ul className="ws-mod-bullet-list">
                      {verdict.acceptance.map((entry, aIdx) => (
                        <li key={`ac-${aIdx}`}>{renderAcceptanceText(entry)}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Secondary verify lanes (fast_local, adversarial, refuter) */}
                {verdict.secondary_lanes.length > 0 && (
                  <div className="ws-mod-subblock" data-testid="diff-review-secondary-lanes">
                    <h3 className="ws-mod-section-heading">Secondary Verify Lanes</h3>
                    <div className="ws-mod-lane-list">
                      {verdict.secondary_lanes.map((rawLane, lIdx) => {
                        const lane = normalizeSecondaryLane(rawLane, lIdx);
                        return (
                          <div key={`${lane.laneName}-${lIdx}`} className="ws-mod-lane-row">
                            <span className="ws-mod-pill ws-mod-pill-neutral">{lane.laneName}</span>
                            <span className={`ws-mod-pill ${verdictBadgeClass(lane.verdict)}`}>
                              {lane.verdict}
                            </span>
                            {lane.model && <span className="ws-mod-mono">{lane.model}</span>}
                            {lane.summary && <span className="ws-mod-subtitle">{lane.summary}</span>}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {/* Local ci-check-map rows (including explicit blocked reasons) */}
                {(verdict.local_ci_checks?.length ?? 0) > 0 && (
                  <div className="ws-mod-subblock" data-testid="diff-review-local-ci">
                    <h3 className="ws-mod-section-heading">Local CI Check-Map</h3>
                    <div className="ws-mod-lane-list">
                      {(verdict.local_ci_checks ?? []).map((row) => {
                        const statusNorm = row.status.toLowerCase();
                        const pillTone =
                          statusNorm === "pass"
                            ? "ws-mod-pill-ok"
                            : statusNorm === "skip"
                              ? "ws-mod-pill-neutral"
                              : statusNorm === "blocked"
                                ? "ws-mod-pill-warn"
                                : "ws-mod-pill-danger";
                        const blockedDetail = row.reason || row.message || "";
                        return (
                          <div
                            key={row.name}
                            className="ws-mod-lane-row"
                            data-ci-status={statusNorm}
                            data-testid={`local-ci-row-${row.name}`}
                          >
                            <span className="ws-mod-mono">{row.name}</span>
                            <span className={`ws-mod-pill ${pillTone}`}>{statusNorm}</span>
                            {typeof row.duration_s === "number" && (
                              <span className="ws-mod-subtitle">{row.duration_s.toFixed(1)}s</span>
                            )}
                            {blockedDetail && (
                              <span className="ws-mod-subtitle">
                                {statusNorm === "blocked" ? `Blocked: ${blockedDetail}` : blockedDetail}
                              </span>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {/* Hunk-level review seam */}
                <div className="ws-mod-subblock" data-testid="diff-review-hunk-seam">
                  <h3 className="ws-mod-section-heading">Per-Hunk Review</h3>
                  {hunks.length === 0 ? (
                    <p className="ws-mod-subtitle">
                      No patch hunks attached to this verdict yet. Hunk-level accept, reject, and
                      edit controls activate automatically when patch hunks arrive.
                    </p>
                  ) : (
                    <div className="ws-mod-stack">
                      {hunks.map((hunk) => {
                        const decision = localDecisions[hunk.id] ?? hunk.decision ?? "pending";
                        const isEditing = editingHunkId === hunk.id;
                        const editTextareaId = `ws-hunk-edit-${hunk.id}`;
                        return (
                          <div key={hunk.id} className="ws-mod-hunk-card">
                            <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                              <span className="ws-mod-mono">
                                {hunk.path} {hunk.header}
                              </span>
                              <span className="ws-mod-pill ws-mod-pill-neutral">{decision}</span>
                            </div>
                            <pre className="ws-mod-diff-pre">{hunk.diff}</pre>
                            {isEditing ? (
                              <div className="ws-mod-stack">
                                <label htmlFor={editTextareaId} className="ws-mod-retro-label">
                                  Edit hunk patch
                                  <textarea
                                    id={editTextareaId}
                                    aria-label="Edit hunk patch"
                                    className="ws-input ws-mod-mono"
                                    style={{ width: "100%", marginTop: 4 }}
                                    rows={5}
                                    value={editDraft}
                                    onChange={(e) => setEditDraft(e.target.value)}
                                  />
                                </label>
                                <div className="ws-actions-row">
                                  <button
                                    type="button"
                                    className="ws-btn ws-btn-primary"
                                    onClick={() =>
                                      void applyHunkDecision(
                                        verdict.run_id,
                                        hunk.id,
                                        "edited",
                                        editDraft,
                                      )
                                    }
                                  >
                                    Save edited hunk
                                  </button>
                                  <button
                                    type="button"
                                    className="ws-btn ws-btn-ghost"
                                    onClick={() => {
                                      setEditingHunkId(null);
                                      setEditDraft("");
                                    }}
                                  >
                                    Cancel
                                  </button>
                                </div>
                              </div>
                            ) : (
                              <div className="ws-actions-row">
                                <button
                                  type="button"
                                  className="ws-btn ws-btn-primary"
                                  onClick={() =>
                                    void applyHunkDecision(verdict.run_id, hunk.id, "accepted")
                                  }
                                >
                                  Accept hunk
                                </button>
                                <button
                                  type="button"
                                  className="ws-btn ws-btn-danger"
                                  onClick={() =>
                                    void applyHunkDecision(verdict.run_id, hunk.id, "rejected")
                                  }
                                >
                                  Reject hunk
                                </button>
                                <button
                                  type="button"
                                  className="ws-btn"
                                  onClick={() => {
                                    setEditingHunkId(hunk.id);
                                    setEditDraft(hunk.diff);
                                  }}
                                >
                                  Edit hunk
                                </button>
                              </div>
                            )}
                          </div>
                        );
                      })}
                      <div className="ws-mod-subblock" data-testid="diff-review-apply-bar">
                        <label
                          style={{ display: "flex", alignItems: "center", gap: 8 }}
                          htmlFor={`ws-apply-confirm-${verdict.run_id}-${idx}`}
                        >
                          <input
                            id={`ws-apply-confirm-${verdict.run_id}-${idx}`}
                            type="checkbox"
                            aria-label="Confirm applying accepted hunks to the authorized run worktree"
                            data-testid="diff-review-apply-confirm"
                            checked={applyConfirmed}
                            onChange={(e) => setApplyConfirmed(e.target.checked)}
                          />
                          <span className="ws-mod-subtitle">
                            Confirm applying accepted hunks to the authorized run worktree
                          </span>
                        </label>
                        <div className="ws-actions-row" style={{ marginTop: 8 }}>
                          <button
                            type="button"
                            className="ws-btn ws-btn-primary"
                            data-testid="diff-review-apply-hunks-btn"
                            disabled={applyingHunks || !applyConfirmed}
                            onClick={() => void submitAcceptedHunks(verdict.run_id, hunks)}
                          >
                            {applyingHunks ? "Applying hunks..." : "Apply accepted hunks"}
                          </button>
                        </div>
                        {applyFeedback && (
                          <div
                            className={`ws-mod-alert ${applyFeedback.kind === "ok" ? "ws-mod-pill-ok" : "ws-mod-alert-danger"}`}
                            role={applyFeedback.kind === "error" ? "alert" : "status"}
                            data-testid="diff-review-apply-feedback"
                            style={{ marginTop: 8 }}
                          >
                            {applyFeedback.message}
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
