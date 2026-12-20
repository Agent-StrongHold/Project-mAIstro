/** Phase 2 Composable Workshop Module — Kanban Board (`kanban`, Slice 2G).
 *
 * Extends the canonical Stage Board grammar with:
 *   - Canonical status columns ONLY (`todo`, `in_progress`, `blocked`, `done`)
 *   - Configurable WIP limits per column
 *   - Opt-in Event Bus automatic-action indicators on target columns
 *   - WorkCampaign narrowing bar (SPEC-092626-1831: milestone, tags, budget cap, protected areas)
 *   - Dashed reversible Discovery Proposals (`Pin` / `Not this` with stated reason)
 *   - Explicit Hold badges (`Dependency Hold`, `External PR Overlap`, `Surface Overlap`)
 *   - Real dates only: undated work listed on an explicit Undated Siding rail
 *   - Honest 7-day velocity & ETA (never fabricating dates or velocity)
 */

import { useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import type { CanonicalBacklogStatus } from "../../lib/viewTemplates";
import {
  CANONICAL_STAGE_COLUMNS,
  derivePolicyGateTier,
  partitionTimelineItems,
} from "../../lib/viewTemplates";
import type {
  KanbanHoldKind,
  KanbanModuleProps,
} from "../../lib/workshopModules";
import {
  computeSevenDayVelocity,
  evaluateSoftDependencies,
} from "../../lib/workshopModules";
import { formatCostUsd, normalizeStreamActor } from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { ActorBadge, OriginStamp, TierBadge, WaitAge } from "../views/PresentationPrimitives";

function assertNeverHold(kind: never): never {
  throw new Error(`Unhandled KanbanHoldKind: ${String(kind)}`);
}

function holdBadgeLabel(kind: KanbanHoldKind): string {
  switch (kind) {
    case "dependency_blocked":
      return "Dependency Hold";
    case "external_pr_overlap":
      return "External PR Overlap";
    case "surface_overlap":
      return "Surface Overlap";
    default:
      return assertNeverHold(kind);
  }
}

export function KanbanModule({
  workspaceId,
  assist,
  items = [],
  wipLimits = {},
  autoActions = [],
  discoveryProposals = [],
  campaign = null,
  nowMs,
  onTransitionItem,
  onPinProposal,
  onDismissProposal,
  mountedModules,
}: KanbanModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const [dismissedProposalIds, setDismissedProposalIds] = useState<string[]>([]);
  const [pinnedProposalIds, setPinnedProposalIds] = useState<string[]>([]);
  const [activeMilestoneFilter, setActiveMilestoneFilter] = useState<string>(
    campaign?.milestone ?? "",
  );
  const [activeTagFilter, setActiveTagFilter] = useState<string>("");

  const softDeps = evaluateSoftDependencies("kanban", mountedModules ?? []);

  const filteredItems = items.filter((item) => {
    if (activeMilestoneFilter && item.milestone !== activeMilestoneFilter) {
      return false;
    }
    if (activeTagFilter && !(item.tags ?? []).includes(activeTagFilter)) {
      return false;
    }
    return true;
  });

  const visibleProposals = discoveryProposals.filter(
    (p) => !dismissedProposalIds.includes(p.id) && !pinnedProposalIds.includes(p.id),
  );

  const timelinePartition = partitionTimelineItems(
    filteredItems.map((i) => ({
      id: i.id,
      dueAt: i.due_at ?? null,
      completedAt: i.completed_at ?? null,
      item: i,
    })),
  );

  const velocity = computeSevenDayVelocity(filteredItems, nowMs);
  const allCampaignTags = [
    ...new Set([
      ...(campaign?.tags ?? []),
      ...items.flatMap((i) => i.tags ?? []),
    ]),
  ];

  const enabledAutoByColumn = new Map<string, string[]>();
  for (const rule of autoActions) {
    if (!rule.enabled) continue;
    const col = rule.target_column || "*";
    const list = enabledAutoByColumn.get(col) ?? [];
    list.push(rule.action);
    enabledAutoByColumn.set(col, list);
  }

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Kanban Board", "Work Columns", resolvedAssist)}
      data-module-id="kanban"
      data-workspace-id={workspaceId ?? undefined}
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-kanban"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Kanban Board", "Work Columns", resolvedAssist)}
          </h2>
          <p className="ws-mod-subtitle" data-testid="kanban-velocity">
            {filteredItems.length} {filteredItems.length === 1 ? "item" : "items"} · 7d velocity:{" "}
            {velocity.etaLabel}
          </p>
        </div>
        <div className="ws-meta-row">
          <ActorBadge actor="system" assist={resolvedAssist} />
          <TierBadge tier="acts_alone" assist={resolvedAssist} />
          <WaitAge sinceIso={filteredItems[0]?.updated_at ?? null} />
          <span className="ws-origin-stamp ws-mod-origin" data-origin="backlog">
            backlog
          </span>
        </div>
      </header>

      {/* WorkCampaign Narrowing Bar (SPEC-092626-1831) */}
      {campaign && (
        <div className="ws-card ws-mod-card" data-testid="kanban-campaign-bar">
          <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
            <strong className="ws-mod-section-heading">
              WorkCampaign{campaign.name ? `: ${campaign.name}` : ""}
            </strong>
            <span className="ws-origin-stamp ws-mod-origin" data-origin="campaign">
              campaign
            </span>
          </div>
          <div className="ws-meta-row">
            {campaign.milestone && (
              <button
                type="button"
                className={`ws-btn${activeMilestoneFilter === campaign.milestone ? " ws-btn-primary" : ""}`}
                onClick={() =>
                  setActiveMilestoneFilter((prev) =>
                    prev === campaign.milestone ? "" : (campaign.milestone ?? ""),
                  )
                }
              >
                Milestone: {campaign.milestone}
              </button>
            )}
            {allCampaignTags.map((tag) => (
              <button
                key={tag}
                type="button"
                className={`ws-btn${activeTagFilter === tag ? " ws-btn-primary" : ""}`}
                onClick={() => setActiveTagFilter((prev) => (prev === tag ? "" : tag))}
              >
                #{tag}
              </button>
            ))}
            <span className="ws-mod-pill ws-mod-pill-neutral" data-testid="kanban-campaign-budget">
              Budget cap:{" "}
              {typeof campaign.budgetCapUsd === "number"
                ? formatCostUsd(campaign.budgetCapUsd)
                : "Uncapped"}
              {typeof campaign.budgetSpentUsd === "number"
                ? ` (spent ${formatCostUsd(campaign.budgetSpentUsd)})`
                : ""}
            </span>
            {(campaign.protectedAreas ?? []).map((area) => (
              <span
                key={area}
                className="ws-mod-pill ws-mod-pill-danger"
                data-testid={`kanban-protected-${area}`}
              >
                Protected: {area}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Dashed Reversible Discovery Proposals (Pin / Not this) */}
      {visibleProposals.length > 0 && (
        <div className="ws-mod-subblock" data-testid="kanban-discovery-proposals">
          <h3 className="ws-mod-section-heading">
            Agent Discovery Proposals ({visibleProposals.length})
          </h3>
          <div className="ws-mod-grid">
            {visibleProposals.map((proposal) => (
              <article
                key={proposal.id}
                className="ws-card ws-card-picked"
                data-proposal-id={proposal.id}
                data-testid={`kanban-proposal-${proposal.id}`}
              >
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <div className="ws-meta-row">
                    <OriginStamp origin="picked" assist={resolvedAssist} />
                    <ActorBadge actor="agent" assist={resolvedAssist} />
                    <TierBadge tier="needs_approval" assist={resolvedAssist} />
                  </div>
                  <WaitAge sinceIso={null} />
                </div>
                <h4 className="ws-mod-card-title">{proposal.title}</h4>
                <div className="ws-reason-box">
                  <strong>Why suggested:</strong> {proposal.reason}
                </div>
                <div className="ws-actions-row">
                  <button
                    type="button"
                    className="ws-btn ws-btn-primary"
                    onClick={() => {
                      setPinnedProposalIds((prev) => [...prev, proposal.id]);
                      void onPinProposal?.(proposal);
                    }}
                  >
                    Pin
                  </button>
                  <button
                    type="button"
                    className="ws-btn"
                    onClick={() => {
                      setDismissedProposalIds((prev) => [...prev, proposal.id]);
                      void onDismissProposal?.(proposal.id);
                    }}
                  >
                    Not this
                  </button>
                </div>
              </article>
            ))}
          </div>
        </div>
      )}

      {/* Canonical Status Columns ONLY (todo, in_progress, blocked, done) */}
      <div className="ws-stage-board" data-testid="kanban-columns">
        {CANONICAL_STAGE_COLUMNS.map((col) => {
          const colItems = filteredItems.filter((i) => i.status === col.status);
          const colTitle = assistText(col.label, col.plainLabel, resolvedAssist);
          const wipLimit = wipLimits[col.status];
          const overWip = typeof wipLimit === "number" && colItems.length > wipLimit;
          const colAutoActions = enabledAutoByColumn.get(col.status) ?? [];

          return (
            <section
              key={col.status}
              className="ws-stage-col"
              data-canonical-status={col.status}
              data-over-wip={overWip ? "true" : "false"}
              aria-label={colTitle}
            >
              <div className="ws-stage-col-head" data-status={col.status}>
                <h3>{colTitle}</h3>
                <span className="ws-stage-count" data-testid={`kanban-wip-${col.status}`}>
                  {colItems.length}
                  {typeof wipLimit === "number" ? ` / WIP ${wipLimit}` : ""}
                </span>
              </div>

              {overWip && (
                <p className="ws-mod-alert ws-mod-alert-warn" role="status">
                  WIP limit exceeded ({colItems.length} &gt; {wipLimit}).
                </p>
              )}

              {colAutoActions.length > 0 && (
                <div className="ws-meta-row" data-testid={`kanban-auto-indicator-${col.status}`}>
                  {colAutoActions.map((act) => (
                    <span key={act} className="ws-mod-pill ws-mod-pill-accent">
                      Auto: {act}
                    </span>
                  ))}
                </div>
              )}

              {colItems.length === 0 ? (
                <p className="ws-mod-empty-copy">No items in {colTitle}.</p>
              ) : (
                colItems.map((item) => {
                  const tierInfo = derivePolicyGateTier({
                    autonomyMode: item.autonomy_mode,
                    risk: item.risk,
                    deadlineAt: item.due_at,
                    nowMs,
                  });
                  const actor = normalizeStreamActor(item.source || "You");
                  return (
                    <article
                      key={item.id}
                      className="ws-card ws-mod-card"
                      data-kanban-card={item.id}
                    >
                      <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                        <div className="ws-meta-row">
                          {item.pinned && <OriginStamp origin="pinned" assist={resolvedAssist} />}
                          <ActorBadge actor={actor} assist={resolvedAssist} />
                          <TierBadge tier={tierInfo.tier} assist={resolvedAssist} />
                        </div>
                        <WaitAge sinceIso={item.updated_at || item.created_at || null} />
                      </div>
                      <div className="ws-meta-row">
                        <span
                          className="ws-origin-stamp ws-mod-origin"
                          data-origin={item.source || "backlog"}
                        >
                          {item.source || "backlog"}
                        </span>
                        {item.due_at && (
                          <span className="ws-mod-pill ws-mod-pill-neutral">
                            Due {item.due_at.slice(0, 10)}
                          </span>
                        )}
                      </div>
                      <h4 className="ws-mod-card-title">{item.title}</h4>
                      {(item.holds ?? []).length > 0 && (
                        <div className="ws-mod-subblock" data-testid={`kanban-holds-${item.id}`}>
                          {(item.holds ?? []).map((hold, hIdx) => (
                            <div
                              key={`${hold.kind}-${hIdx}`}
                              className="ws-mod-alert ws-mod-alert-warn"
                              data-hold-kind={hold.kind}
                            >
                              <strong>{holdBadgeLabel(hold.kind)}:</strong> {hold.reason}
                              {(hold.blocking_refs?.length ?? 0) > 0
                                ? ` (${(hold.blocking_refs ?? []).join(", ")})`
                                : ""}
                            </div>
                          ))}
                        </div>
                      )}
                      {item.blocked_reason && col.status === "blocked" && (
                        <p className="ws-mod-subtitle">Waiting: {item.blocked_reason}</p>
                      )}
                      {onTransitionItem && (
                        <select
                          aria-label={`Move ${item.title}`}
                          className="ws-select"
                          value={item.status}
                          onChange={(e) => {
                            const next = e.target.value as CanonicalBacklogStatus;
                            if (next !== item.status) {
                              void onTransitionItem(item, next);
                            }
                          }}
                        >
                          {CANONICAL_STAGE_COLUMNS.map((opt) => (
                            <option key={opt.status} value={opt.status}>
                              {assistText(opt.label, opt.plainLabel, resolvedAssist)}
                            </option>
                          ))}
                        </select>
                      )}
                    </article>
                  );
                })
              )}
            </section>
          );
        })}
      </div>

      {/* Real-dates-only rule: undated items kept explicitly on Undated Siding */}
      {timelinePartition.undatedSiding.length > 0 && (
        <aside
          className="ws-siding"
          aria-label="Undated items siding"
          data-testid="kanban-undated-siding"
        >
          <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
            <h3 className="ws-mod-section-heading">
              Undated Siding ({timelinePartition.undatedSiding.length})
            </h3>
            <span className="ws-mod-subtitle">
              Real dates only — undated items never receive fabricated due dates.
            </span>
          </div>
          <div className="ws-meta-row">
            {timelinePartition.undatedSiding.map((entry) => (
              <span key={entry.id} className="ws-mod-pill ws-mod-pill-neutral">
                {entry.item.title} ({entry.item.status})
              </span>
            ))}
          </div>
        </aside>
      )}
    </section>
  );
}
