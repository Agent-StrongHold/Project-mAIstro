/** View Template 3 — Stage Board (`10` canonical status columns only).
 *
 * Enforces presentation law:
 *   - Columns map STRICTLY to canonical BacklogItem statuses:
 *     `todo` (Backlog), `in_progress` (In Progress), `blocked` (Waiting), `done` (Done).
 *   - Never invents statuses or free-form columns.
 *   - On narrow viewports (`<= 720px`), shows a single-column picker bar so there
 *     is zero horizontal overflow.
 */

import { useState, type FormEvent } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText, requiresStepConfirmation } from "../../lib/assist";
import type { CanonicalBacklogStatus } from "../../lib/viewTemplates";
import { CANONICAL_STAGE_COLUMNS, derivePolicyGateTier } from "../../lib/viewTemplates";
import type { WorkshopBacklogItem, WorkshopDataState } from "../../hooks/useWorkshopData";
import { inferActorFromSource } from "../../hooks/useWorkshopData";
import { useToast } from "../shared";
import {
  ActorBadge,
  AssistWalkthroughTip,
  InlineConfirmBar,
  OriginStamp,
  TierBadge,
  WaitAge,
} from "./PresentationPrimitives";

type PendingMove = {
  item: WorkshopBacklogItem;
  targetStatus: CanonicalBacklogStatus;
  targetLabel: string;
};

export function StageBoardView({
  data,
  assist,
}: {
  data: WorkshopDataState;
  assist: AssistPreferences;
}) {
  const toast = useToast();
  const [mobileCol, setMobileCol] = useState<CanonicalBacklogStatus>("todo");
  const [newTitle, setNewTitle] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [pendingMove, setPendingMove] = useState<PendingMove | null>(null);

  async function executeMove(item: WorkshopBacklogItem, status: CanonicalBacklogStatus) {
    setBusyId(item.id);
    try {
      await data.transitionBacklogStatus(item, status);
      toast(`Moved "${item.title}" to ${status.replace("_", " ")}`, "ok");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Status update failed", "error");
    } finally {
      setBusyId(null);
    }
  }

  function requestMove(item: WorkshopBacklogItem, targetStatus: CanonicalBacklogStatus, targetLabel: string) {
    if (requiresStepConfirmation(assist)) {
      setPendingMove({ item, targetStatus, targetLabel });
      return;
    }
    void executeMove(item, targetStatus);
  }

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    const trimmed = newTitle.trim();
    if (!trimmed) return;
    setBusyId("create");
    try {
      await data.createBacklogItem(trimmed, "todo");
      setNewTitle("");
      toast(`Created "${trimmed}" in Backlog`, "ok");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Couldn't create item", "error");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--ws-gap)" }} data-testid="view-stage-board">
      <AssistWalkthroughTip
        assist={assist}
        title="How Work Columns work"
        body="Each column matches one real work status stored by the system: Not started yet, Working on it, Waiting on someone, and Finished. Move items left or right using the status menu on each card."
      />

      {pendingMove && (
        <InlineConfirmBar
          prompt={`Move "${pendingMove.item.title}" to ${pendingMove.targetLabel}?`}
          confirmLabel={`Move to ${pendingMove.targetLabel}`}
          busy={busyId === pendingMove.item.id}
          onConfirm={() => {
            const { item, targetStatus } = pendingMove;
            setPendingMove(null);
            void executeMove(item, targetStatus);
          }}
          onCancel={() => setPendingMove(null)}
        />
      )}

      <form
        onSubmit={(e) => void handleCreate(e)}
        style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}
        aria-label="Add backlog item to Stage Board"
      >
        <input
          id="ws-board-new-item"
          aria-label="New work item title"
          className="ws-input"
          style={{ flex: "1 1 240px", maxWidth: 460 }}
          value={newTitle}
          onChange={(e) => setNewTitle(e.target.value)}
          placeholder="Add item to Backlog…"
        />
        <button
          type="submit"
          className="ws-btn ws-btn-primary"
          disabled={!newTitle.trim() || busyId === "create"}
        >
          Add to Backlog
        </button>
        <span style={{ fontSize: 13, color: "var(--muted)" }}>
          Canonical statuses only · governed by /v1/backlog
        </span>
      </form>

      {/* Mobile column switcher (<= 720px) */}
      <div className="ws-stage-mobile-picker" role="tablist" aria-label="Board status columns">
        {CANONICAL_STAGE_COLUMNS.map((col) => {
          const count = data.backlog.filter((i) => i.status === col.status).length;
          return (
            <button
              key={col.status}
              type="button"
              role="tab"
              aria-selected={mobileCol === col.status}
              className={`ws-btn${mobileCol === col.status ? " ws-btn-primary" : ""}`}
              style={{ flex: "1 1 auto" }}
              onClick={() => setMobileCol(col.status)}
            >
              {assistText(col.label, col.plainLabel, assist)} ({count})
            </button>
          );
        })}
      </div>

      <div className="ws-stage-board" data-testid="stage-board-columns">
        {CANONICAL_STAGE_COLUMNS.map((col) => {
          const colItems = data.backlog.filter((i) => i.status === col.status);
          const colTitle = assistText(col.label, col.plainLabel, assist);
          return (
            <section
              key={col.status}
              className="ws-stage-col"
              data-canonical-status={col.status}
              data-mobile-hidden={mobileCol !== col.status ? "true" : "false"}
              aria-label={colTitle}
            >
              <div className="ws-stage-col-head" data-status={col.status}>
                <h3>{colTitle}</h3>
                <span className="ws-stage-count">{colItems.length}</span>
              </div>

              {colItems.length === 0 ? (
                <p style={{ margin: "6px 0", fontSize: 14, color: "var(--muted)" }}>
                  No items in {colTitle}.
                </p>
              ) : (
                colItems.map((item) => {
                  const tierInfo = derivePolicyGateTier({
                    autonomyMode: item.autonomy_mode,
                    risk: item.risk,
                    deadlineAt: item.due_at,
                  });
                  return (
                    <article key={item.id} className="ws-card" data-testid={`board-card-${item.id}`}>
                      <div className="ws-meta-row">
                        {item.pinned ? (
                          <OriginStamp origin="pinned" assist={assist} />
                        ) : inferActorFromSource(item.source) === "agent" ? (
                          <OriginStamp origin="picked" assist={assist} />
                        ) : null}
                        <ActorBadge actor={inferActorFromSource(item.source)} assist={assist} />
                      </div>
                      <h4 style={{ margin: 0, fontSize: 16, lineHeight: 1.35, overflowWrap: "anywhere" }}>
                        {item.title}
                      </h4>
                      {item.blocked_reason && col.status === "blocked" && (
                        <p style={{ margin: 0, fontSize: 13, color: "var(--warn)" }}>
                          Waiting: {item.blocked_reason}
                        </p>
                      )}
                      <div className="ws-meta-row">
                        <TierBadge tier={tierInfo.tier} assist={assist} />
                        <WaitAge sinceIso={item.updated_at || item.created_at} />
                      </div>
                      <div style={{ marginTop: 4 }}>
                        <select
                          id={`move-${item.id}`}
                          aria-label={`Status for ${item.title}`}
                          className="ws-select"
                          style={{ width: "100%" }}
                          value={item.status}
                          disabled={busyId === item.id}
                          onChange={(e) => {
                            const nextStatus = e.target.value as CanonicalBacklogStatus;
                            const nextCol = CANONICAL_STAGE_COLUMNS.find((c) => c.status === nextStatus);
                            if (nextStatus !== item.status && nextCol) {
                              requestMove(
                                item,
                                nextStatus,
                                assistText(nextCol.label, nextCol.plainLabel, assist),
                              );
                            }
                          }}
                        >
                          {CANONICAL_STAGE_COLUMNS.map((opt) => (
                            <option key={opt.status} value={opt.status}>
                              {assistText(opt.label, opt.plainLabel, assist)}
                            </option>
                          ))}
                        </select>
                      </div>
                    </article>
                  );
                })
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}
