/** View Template 4 — Timeline River (`04` real due/completion dates only +
 * explicit Undated siding, WS-D6).
 *
 * Binding presentation law:
 *   - Items appear on the time axis ONLY at their actual due or completion date.
 *   - Undated items sit apart on an explicit **"Undated siding"** rail — the UI
 *     NEVER fabricates a date or places undated work on the timeline.
 *   - Users can explicitly assign a real date to move an item from the Undated
 *     siding onto the river, or clear a date to return it to the siding.
 */

import { useMemo, useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import { assignTimelineDate } from "../../lib/homeSpaces";
import type { ApprovalTier, CanonicalActor } from "../../lib/viewTemplates";
import { derivePolicyGateTier, partitionTimelineItems } from "../../lib/viewTemplates";
import type { WorkshopDataState } from "../../hooks/useWorkshopData";
import { inferActorFromSource } from "../../hooks/useWorkshopData";
import {
  ActorBadge,
  AssistWalkthroughTip,
  OriginStamp,
  TierBadge,
  WaitAge,
} from "./PresentationPrimitives";

type TimelineEntry = {
  id: string;
  title: string;
  kindLabel: string;
  actor: CanonicalActor;
  tier: ApprovalTier;
  pinned: boolean;
  sinceIso: string | null;
  dueAt: string | null;
  completedAt: string | null;
};

function formatDateLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function TimelineRiverView({
  data,
  timelineDates,
  assist,
}: {
  data: WorkshopDataState;
  timelineDates: Readonly<Record<string, string>>;
  assist: AssistPreferences;
}) {
  const [editingDateFor, setEditingDateFor] = useState<string | null>(null);
  const [dateInput, setDateInput] = useState("");

  const entries = useMemo<TimelineEntry[]>(() => {
    const list: TimelineEntry[] = [];

    for (const item of data.backlog) {
      const explicitDue = item.due_at ?? timelineDates[`backlog:${item.id}`] ?? null;
      const explicitDone = item.completed_at ?? (item.status === "done" ? item.updated_at : null);
      const tierInfo = derivePolicyGateTier({
        autonomyMode: item.autonomy_mode,
        risk: item.risk,
        deadlineAt: explicitDue,
      });
      list.push({
        id: `backlog:${item.id}`,
        title: item.title,
        kindLabel: "Backlog",
        actor: inferActorFromSource(item.source),
        tier: tierInfo.tier,
        pinned: item.pinned,
        sinceIso: item.updated_at || item.created_at,
        dueAt: explicitDue,
        completedAt: explicitDone,
      });
    }

    for (const g of data.goals) {
      const explicitDue = timelineDates[`goal:${g.goal_id}`] ?? null;
      list.push({
        id: `goal:${g.goal_id}`,
        title: g.desired_state || g.goal_id,
        kindLabel: "Goal",
        actor: g.accountable_agent_id ? "agent" : "you",
        tier: g.execution_disposition === "waiting_human" ? "needs_approval" : "acts_alone",
        pinned: true,
        sinceIso: null,
        dueAt: explicitDue,
        completedAt: null,
      });
    }

    for (const h of data.hitlPending) {
      const rawExpires = h.payload?.expires_at ?? h.payload?.deadline_at;
      const expiresAt = typeof rawExpires === "string" ? rawExpires : null;
      const rawPrompt = h.payload?.prompt ?? h.payload?.question;
      const promptText = typeof rawPrompt === "string" && rawPrompt.trim() ? rawPrompt : `HITL pause (${h.node_id})`;
      const tierInfo = derivePolicyGateTier({ deadlineAt: expiresAt });
      list.push({
        id: `hitl:${h.run_id}:${h.node_id}`,
        title: promptText,
        kindLabel: "Gate Pause",
        actor: "gate",
        tier: tierInfo.tier,
        pinned: false,
        sinceIso: h.paused_at ?? null,
        dueAt: expiresAt,
        completedAt: null,
      });
    }

    return list;
  }, [data.backlog, data.goals, data.hitlPending, timelineDates]);

  const { dated, undatedSiding } = useMemo(() => partitionTimelineItems(entries), [entries]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--ws-gap)" }} data-testid="view-timeline-river">
      <AssistWalkthroughTip
        assist={assist}
        title="How Dates Timeline works"
        body="Only items with a real due date or finished date appear on the timeline. Anything without a date stays in the Undated siding below until you choose a date for it."
      />

      {/* Dated Time Axis */}
      <section className="ws-river-axis" aria-label="Dated timeline river" data-testid="timeline-dated-river">
        <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 19 }}>
              {assistText("Timeline River — real dates only", "Dated Timeline", assist)} ({dated.length})
            </h3>
            <p style={{ margin: "2px 0 0", fontSize: 14, color: "var(--muted)" }}>
              Today: {new Date().toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric", year: "numeric" })} ·
              Items appear here strictly at real due or completion dates.
            </p>
          </div>
          <span className="ws-river-date-pill">Real dates only · Zero fabricated deadlines</span>
        </div>

        {dated.length === 0 ? (
          <p style={{ margin: 0, color: "var(--muted)" }}>
            No items carry a due or completion date yet. Assign a real date to any item on the Undated siding below to plot it on the river.
          </p>
        ) : (
          <div className="ws-river-track">
            {dated.map((item) => (
              <article key={item.id} className="ws-river-node" data-testid={`timeline-node-${item.id}`}>
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <span className="ws-river-date-pill">
                    {item.axisDateKind === "completed" ? "Completed" : "Due"} · {formatDateLabel(item.axisDateIso)}
                  </span>
                  <div className="ws-meta-row">
                    {item.pinned ? (
                      <OriginStamp origin="pinned" assist={assist} />
                    ) : item.actor === "agent" ? (
                      <OriginStamp origin="picked" assist={assist} />
                    ) : null}
                    <ActorBadge actor={item.actor} assist={assist} />
                    <TierBadge tier={item.tier} assist={assist} />
                    <WaitAge sinceIso={item.sinceIso} />
                  </div>
                </div>
                <h4 style={{ margin: 0, fontSize: 17, overflowWrap: "anywhere" }}>{item.title}</h4>
                {timelineDates[item.id] && (
                  <div>
                    <button
                      type="button"
                      className="ws-btn ws-btn-ghost"
                      onClick={() => assignTimelineDate(item.id, null)}
                    >
                      Move back to Undated siding
                    </button>
                  </div>
                )}
              </article>
            ))}
          </div>
        )}
      </section>

      {/* Explicit Undated Siding Rail */}
      <section className="ws-siding" aria-label="Undated siding" data-testid="timeline-undated-siding">
        <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 18 }}>
              {assistText("Undated siding", "Items without a date yet", assist)} ({undatedSiding.length})
            </h3>
            <p style={{ margin: "2px 0 0", fontSize: 14, color: "var(--muted)" }}>
              Held off the timeline until someone gives them a real due date — never guessed.
            </p>
          </div>
        </div>

        {undatedSiding.length === 0 ? (
          <p style={{ margin: 0, color: "var(--muted)" }}>
            Every tracked item currently carries a real date on the river above.
          </p>
        ) : (
          <div className="ws-siding-grid">
            {undatedSiding.map((item) => {
              const isEditing = editingDateFor === item.id;
              return (
                <article key={item.id} className="ws-card" data-testid={`siding-item-${item.id}`}>
                  <div className="ws-meta-row">
                    <ActorBadge actor={item.actor} assist={assist} />
                    <TierBadge tier={item.tier} assist={assist} />
                    <WaitAge sinceIso={item.sinceIso} />
                  </div>
                  <h4 style={{ margin: 0, fontSize: 16, overflowWrap: "anywhere" }}>{item.title}</h4>
                  <span style={{ fontSize: 13, color: "var(--muted)" }}>
                    {item.kindLabel} · No due date recorded
                  </span>
                  {isEditing ? (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault();
                        if (dateInput) {
                          assignTimelineDate(item.id, `${dateInput}T12:00:00Z`);
                        }
                        setEditingDateFor(null);
                        setDateInput("");
                      }}
                      style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}
                    >
                      <input
                        id={`date-for-${item.id}`}
                        aria-label={`Due date for ${item.title}`}
                        type="date"
                        className="ws-input"
                        style={{ flex: "1 1 140px" }}
                        value={dateInput}
                        onChange={(e) => setDateInput(e.target.value)}
                      />
                      <button type="submit" className="ws-btn ws-btn-primary" disabled={!dateInput}>
                        Set date
                      </button>
                      <button
                        type="button"
                        className="ws-btn"
                        onClick={() => {
                          setEditingDateFor(null);
                          setDateInput("");
                        }}
                      >
                        Cancel
                      </button>
                    </form>
                  ) : (
                    <div className="ws-actions-row">
                      <button
                        type="button"
                        className="ws-btn"
                        onClick={() => {
                          setEditingDateFor(item.id);
                          setDateInput(new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10));
                        }}
                      >
                        Assign due date
                      </button>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
