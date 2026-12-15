// Personal Eisenhower Priority Matrix on Workspace Home (#2807).
//
// Read-time personal projection over canonical Attention, Goals, Backlog, and
// adaptive suggestions. Never replaces or duplicates the durable Attention
// authority (#1049):
// - Critical Attention items stay visible above the fold even when overridden
//   or when the matrix widget is hidden.
// - Drag-and-drop and the accessible Move menu call the same override endpoint.
// - Approvals/answers/delegations go through canonical HITL/optimizer/stack
//   doors (never queued offline, never silently executed on quadrant move).
// - All TypeScript types live in `../lib/home` (typed-client ratchet).

import type { ReactNode } from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { MoreHorizontal } from "lucide-react";
import { ApiError } from "../lib/api";
import {
  attentionClassLabel,
  decideOptimizerProposal,
  decideStackedRuns,
  dismissAttentionItem,
  hitlAnswerBody,
  interruptionLabel,
  parseHitlAnswerHref,
  submitHitlAnswer,
} from "../lib/attention";
import { reassignInteraction } from "../lib/interactions";
import type {
  AgentSuggestionItem,
  EisenhowerItem,
  EisenhowerOverrideScope,
  EisenhowerQuadrant,
  EisenhowerViewMode,
  HomeEisenhowerMatrixProps,
  HomeEisenhowerPayload,
} from "../lib/home";
import {
  EISENHOWER_QUADRANTS,
  axisLevelLabel,
  countEisenhowerUpdates,
  dismissAdaptiveSuggestion,
  fetchHomePriorities,
  formatDeadlineWithTz,
  formatSyncClock,
  loadHomeReturnState,
  pinResourceToHome,
  quadrantAxesTag,
  quadrantLabel,
  resetPriorityOverride,
  saveHomeReturnState,
  savePriorityPreferences,
  snoozePriorityItem,
  submitPriorityOverride,
} from "../lib/home";
import { Card, Hex, LoadingSpinner, useToast } from "./shared";

function priorityBadgeVariant(
  priorityClass: EisenhowerItem["priority_class"],
): "danger" | "warn" | "accent" | "muted" {
  switch (priorityClass) {
    case "severity":
    case "time_sensitive":
      return "danger";
    case "blocking":
      return "warn";
    case "queued":
      return "accent";
    case "follow_up":
    case "proactive":
      return "muted";
    default: {
      const exhaustive: never = priorityClass;
      return exhaustive;
    }
  }
}

function isOfflineFailure(err: unknown): boolean {
  if (typeof navigator !== "undefined" && navigator.onLine === false) return true;
  return err instanceof ApiError && err.status === 0;
}

function isRevocationFailure(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 404 || err.status === 403);
}

function isConflictFailure(err: unknown): boolean {
  return err instanceof ApiError && err.status === 409;
}

function humanPriorityBadge(item: EisenhowerItem): string {
  const cls = attentionClassLabel(item.priority_class);
  const intr = interruptionLabel(item.interruption);
  if (cls.toLowerCase() === intr.toLowerCase()) return cls;
  if (item.priority_class === "follow_up" || item.priority_class === "proactive") {
    return intr;
  }
  return cls;
}

function humanWhoCanAct(raw: string): string {
  if (/human-review-required/i.test(raw)) return "Needs your review";
  if (/auto/i.test(raw)) return "Agent-assisted";
  return raw;
}

const smallBtn = {
  fontFamily: "var(--font-body)",
  fontSize: 12,
  padding: "4px 10px",
} as const;

function QuadrantDropSection({
  quadrant,
  active,
  onDragActiveChange,
  onDropItemId,
  children,
}: {
  quadrant: EisenhowerQuadrant;
  active: boolean;
  onDragActiveChange: (quadrant: EisenhowerQuadrant | null) => void;
  onDropItemId: (quadrant: EisenhowerQuadrant, itemId: string) => void;
  children: ReactNode;
}) {
  const sectionRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const el = sectionRef.current;
    if (!el) return;
    const handleDragOver = (e: DragEvent) => {
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      onDragActiveChange(quadrant);
    };
    const handleDragLeave = (e: DragEvent) => {
      if (!el.contains(e.relatedTarget as Node | null)) {
        onDragActiveChange(null);
      }
    };
    const handleDrop = (e: DragEvent) => {
      e.preventDefault();
      onDragActiveChange(null);
      const itemId = e.dataTransfer?.getData("text/plain") ?? "";
      onDropItemId(quadrant, itemId);
    };
    el.addEventListener("dragover", handleDragOver);
    el.addEventListener("dragleave", handleDragLeave);
    el.addEventListener("drop", handleDrop);
    return () => {
      el.removeEventListener("dragover", handleDragOver);
      el.removeEventListener("dragleave", handleDragLeave);
      el.removeEventListener("drop", handleDrop);
    };
  }, [quadrant, onDragActiveChange, onDropItemId]);

  return (
    <section
      ref={sectionRef}
      aria-label={`${quadrantLabel(quadrant)} (${quadrantAxesTag(quadrant)})`}
      data-testid={`eisenhower-quadrant-${quadrant}`}
      className={`eisenhower-quadrant${active ? " eisenhower-quadrant-drop-active" : ""}`}
    >
      {children}
    </section>
  );
}

function EisenhowerCard({
  item,
  busy,
  expanded,
  moveOpen,
  delegateOpen,
  answerOpen,
  onFocusCard,
  onBlurCard,
  onToggleWhy,
  onToggleMove,
  onToggleDelegate,
  onToggleAnswer,
  onMoveSubmit,
  onResetOverride,
  onCanonicalApprove,
  onCanonicalReject,
  onCanonicalAnswer,
  onDelegateSubmit,
  onSnooze,
  onDismissSuggestion,
  onPinToHome,
  onOpenOriginal,
  onDragStartItem,
}: {
  item: EisenhowerItem;
  busy: boolean;
  expanded: boolean;
  moveOpen: boolean;
  delegateOpen: boolean;
  answerOpen: boolean;
  onFocusCard: (itemId: string) => void;
  onBlurCard: (itemId: string) => void;
  onToggleWhy: (itemId: string) => void;
  onToggleMove: (itemId: string) => void;
  onToggleDelegate: (itemId: string) => void;
  onToggleAnswer: (itemId: string) => void;
  onMoveSubmit: (
    item: EisenhowerItem,
    quadrant: EisenhowerQuadrant,
    scope: EisenhowerOverrideScope,
    reason: string,
  ) => void;
  onResetOverride: (item: EisenhowerItem) => void;
  onCanonicalApprove: (item: EisenhowerItem) => void;
  onCanonicalReject: (item: EisenhowerItem) => void;
  onCanonicalAnswer: (item: EisenhowerItem, answerText: string) => void;
  onDelegateSubmit: (item: EisenhowerItem, reviewerId: string, note: string) => void;
  onSnooze: (item: EisenhowerItem) => void;
  onDismissSuggestion: (item: EisenhowerItem) => void;
  onPinToHome: (item: EisenhowerItem) => void;
  onOpenOriginal: (item: EisenhowerItem) => void;
  onDragStartItem: (item: EisenhowerItem) => void;
}) {
  const [targetQuadrant, setTargetQuadrant] = useState<EisenhowerQuadrant>(item.quadrant);
  const [moveScope, setMoveScope] = useState<EisenhowerOverrideScope>("item");
  const [moveReason, setMoveReason] = useState("");
  const [reviewerId, setReviewerId] = useState("");
  const [delegateNote, setDelegateNote] = useState("");
  const [answerText, setAnswerText] = useState("");
  const [cardMenuOpen, setCardMenuOpen] = useState(false);
  const cardMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!cardMenuOpen) return;
    const onDocClick = (event: MouseEvent) => {
      if (cardMenuRef.current && !cardMenuRef.current.contains(event.target as Node)) {
        setCardMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setCardMenuOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [cardMenuOpen]);

  const permitted = new Set(item.permitted_actions ?? []);
  const safeId = item.item_id.replace(/[^A-Za-z0-9_-]/g, "_");
  const isHitl = item.source_kind === "hitl_node_run";
  const badgeVariant = priorityBadgeVariant(item.priority_class);
  const badgeClass =
    badgeVariant === "danger"
      ? "runs-pill-danger"
      : badgeVariant === "warn"
        ? "runs-pill-warn"
        : badgeVariant === "accent"
          ? "runs-pill-accent"
          : "runs-pill-muted";

  return (
    <article
      className="eisenhower-card"
      data-testid={`eisenhower-card-${safeId}`}
      data-item-id={item.item_id}
      data-quadrant={item.quadrant}
      onFocusCapture={() => onFocusCard(item.item_id)}
      onBlurCapture={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          onBlurCard(item.item_id);
        }
      }}
    >
      <div className="eisenhower-card-inner">
        <div className="eisenhower-card-top">
          <div className="eisenhower-card-badges">
            <button
              type="button"
              className="eisenhower-drag-btn"
              disabled={busy}
              draggable={!busy}
              aria-label={`Drag or move ${item.title}`}
              title="Drag onto another quadrant, or press to move"
              data-testid={`eisenhower-drag-${safeId}`}
              onDragStart={(e) => {
                e.dataTransfer.setData("text/plain", item.item_id);
                e.dataTransfer.effectAllowed = "move";
                onDragStartItem(item);
              }}
              onClick={() => onToggleMove(item.item_id)}
            >
              ⋮⋮
            </button>
            <span className="eisenhower-project-chip">{item.project_ref.project_name}</span>
            <span className={`runs-status-pill ${badgeClass}`}>{humanPriorityBadge(item)}</span>
            {item.escalation_broke_snooze && (
              <span className="runs-status-pill runs-pill-danger">Escalated</span>
            )}
            {item.is_suggestion && (
              <span className="runs-status-pill runs-pill-muted">Suggestion</span>
            )}
            {item.override_provenance && (
              <span className="runs-status-pill runs-pill-accent">
                {item.override_provenance.scope === "preference" ? "Preference" : "Moved"}
              </span>
            )}
          </div>

          <div className="eisenhower-card-controls">
            {permitted.has("approve") ? (
              <button
                type="button"
                className="eisenhower-primary-action"
                disabled={busy}
                data-testid={`eisenhower-approve-${safeId}`}
                onClick={() => onCanonicalApprove(item)}
              >
                {item.source_kind === "optimizer_proposal"
                  ? "Accept"
                  : item.source_kind === "stacked_run_decision"
                    ? "Approve all"
                    : "Approve"}
              </button>
            ) : permitted.has("answer") ? (
              <button
                type="button"
                className="eisenhower-primary-action"
                disabled={busy}
                aria-expanded={answerOpen}
                data-testid={`eisenhower-answer-toggle-${safeId}`}
                onClick={() => onToggleAnswer(item.item_id)}
              >
                Answer
              </button>
            ) : (
              <button
                type="button"
                className="eisenhower-primary-action"
                disabled={busy}
                data-testid={`eisenhower-open-${safeId}`}
                onClick={() => onOpenOriginal(item)}
              >
                Open
              </button>
            )}

            <div className="widget-overflow-wrap" ref={cardMenuRef}>
              <button
                type="button"
                className="widget-icon-btn"
                aria-haspopup="menu"
                aria-expanded={cardMenuOpen}
                aria-label={`More actions for ${item.title}`}
                disabled={busy}
                onClick={() => setCardMenuOpen((v) => !v)}
              >
                <MoreHorizontal size={15} strokeWidth={1.8} aria-hidden="true" />
              </button>
              {cardMenuOpen && (
                <div className="widget-overflow-menu" role="menu" aria-label={`Actions for ${item.title}`}>
                  {(permitted.has("approve") || permitted.has("answer")) && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item"
                      data-testid={`eisenhower-open-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onOpenOriginal(item);
                      }}
                    >
                      Open source
                    </button>
                  )}
                  {permitted.has("reject") && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item chrome-menu-item-danger"
                      data-testid={`eisenhower-reject-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onCanonicalReject(item);
                      }}
                    >
                      Reject
                    </button>
                  )}
                  <button
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item"
                    data-testid={`eisenhower-why-${safeId}`}
                    onClick={() => {
                      setCardMenuOpen(false);
                      onToggleWhy(item.item_id);
                    }}
                  >
                    {expanded ? "Hide why" : "Why this order?"}
                  </button>
                  {permitted.has("move") && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item"
                      data-testid={`eisenhower-move-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onToggleMove(item.item_id);
                      }}
                    >
                      Move quadrant
                    </button>
                  )}
                  {permitted.has("reset_override") && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item"
                      data-testid={`eisenhower-reset-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onResetOverride(item);
                      }}
                    >
                      Reset override
                    </button>
                  )}
                  {permitted.has("delegate") && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item"
                      data-testid={`eisenhower-delegate-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onToggleDelegate(item.item_id);
                      }}
                    >
                      Delegate
                    </button>
                  )}
                  {permitted.has("snooze") && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item"
                      data-testid={`eisenhower-snooze-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onSnooze(item);
                      }}
                    >
                      Snooze
                    </button>
                  )}
                  {permitted.has("dismiss_suggestion") && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item"
                      data-testid={`eisenhower-dismiss-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onDismissSuggestion(item);
                      }}
                    >
                      Dismiss suggestion
                    </button>
                  )}
                  {permitted.has("pin_to_home") && (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item"
                      data-testid={`eisenhower-pin-${safeId}`}
                      onClick={() => {
                        setCardMenuOpen(false);
                        onPinToHome(item);
                      }}
                    >
                      Pin to Home
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* Headline: short action verb + canonical title */}
        <div className="eisenhower-card-title">
          <span className="eisenhower-card-verb">{item.action_verb}:</span> {item.title}
        </div>

        {/* Calm human-readable metadata */}
        <div className="eisenhower-card-meta">
          {item.due_at ? <span>Due {formatDeadlineWithTz(item.due_at)}</span> : null}
          {item.urgency.level !== "unknown" && (
            <span>Urgency: {axisLevelLabel(item.urgency.level)}</span>
          )}
          {item.importance.level !== "unknown" && (
            <span>Importance: {axisLevelLabel(item.importance.level)}</span>
          )}
          <span>{humanWhoCanAct(item.who_can_act)}</span>
        </div>

        {item.consequence_of_waiting && !/^unknown\b/i.test(item.consequence_of_waiting) && (
          <div className="eisenhower-card-consequence">{item.consequence_of_waiting}</div>
        )}

      {/* Inline HITL Answer panel */}
      {answerOpen && permitted.has("answer") && (
        <form
          className="eisenhower-inline-panel"
          onSubmit={(e) => {
            e.preventDefault();
            if (answerText.trim()) {
              onCanonicalAnswer(item, answerText.trim());
              setAnswerText("");
            }
          }}
        >
          <label htmlFor={`ans-${safeId}`}>
            Canonical HITL answer (posts directly to {item.answer_href})
            <input
              id={`ans-${safeId}`}
              type="text"
              aria-label={`Canonical HITL answer for ${item.title}`}
              value={answerText}
              onChange={(e) => setAnswerText(e.target.value)}
              placeholder="Enter answer…"
              style={{ display: "block", width: "100%", marginTop: 4 }}
            />
          </label>
          <div style={{ display: "flex", gap: 6 }}>
            <button type="submit" style={smallBtn} disabled={busy || !answerText.trim()}>
              Submit answer
            </button>
            <button type="button" style={smallBtn} onClick={() => onToggleAnswer(item.item_id)}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {/* Inline Move / Personal Override panel (identical outcome to drag-and-drop) */}
      {moveOpen && (
        <form
          className="eisenhower-inline-panel"
          data-testid={`eisenhower-move-form-${safeId}`}
          onSubmit={(e) => {
            e.preventDefault();
            onMoveSubmit(item, targetQuadrant, moveScope, moveReason);
          }}
        >
          <div style={{ color: "var(--pencil)" }}>
            Personal override only — never delegates, dismisses, or changes deadlines.
          </div>
          <label htmlFor={`move-quad-${safeId}`}>
            Destination quadrant
            <select
              id={`move-quad-${safeId}`}
              value={targetQuadrant}
              onChange={(e) => setTargetQuadrant(e.target.value as EisenhowerQuadrant)}
              style={{ display: "block", marginTop: 4 }}
            >
              {EISENHOWER_QUADRANTS.map((q) => (
                <option key={q} value={q}>
                  {quadrantAxesTag(q)} — {quadrantLabel(q)}
                </option>
              ))}
            </select>
          </label>
          <label htmlFor={`move-scope-${safeId}`}>
            Override scope
            <select
              id={`move-scope-${safeId}`}
              value={moveScope}
              onChange={(e) => setMoveScope(e.target.value as EisenhowerOverrideScope)}
              style={{ display: "block", marginTop: 4 }}
            >
              <option value="item">Only this item (default)</option>
              <option value="preference">Remember preference for {item.source_kind} in this Project</option>
            </select>
          </label>
          <label htmlFor={`move-reason-${safeId}`}>
            Reason (recorded with revision {item.source_revision})
            <input
              id={`move-reason-${safeId}`}
              type="text"
              aria-label={`Override reason for ${item.title}`}
              value={moveReason}
              onChange={(e) => setMoveReason(e.target.value)}
              placeholder="Optional personal note…"
              style={{ display: "block", width: "100%", marginTop: 4 }}
            />
          </label>
          <div style={{ display: "flex", gap: 6 }}>
            <button type="submit" style={smallBtn} disabled={busy}>
              Apply move
            </button>
            {item.override_provenance && (
              <button
                type="button"
                style={smallBtn}
                disabled={busy}
                onClick={() => onResetOverride(item)}
              >
                Reset to computed ({quadrantLabel(item.computed_quadrant)})
              </button>
            )}
            <button type="button" style={smallBtn} onClick={() => onToggleMove(item.item_id)}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {/* Inline Scoped Delegation Proposal panel */}
      {delegateOpen && (
        <form
          className="eisenhower-inline-panel"
          data-testid={`eisenhower-delegate-form-${safeId}`}
          onSubmit={(e) => {
            e.preventDefault();
            if (isHitl && reviewerId.trim()) {
              onDelegateSubmit(item, reviewerId.trim(), delegateNote.trim());
              setReviewerId("");
              setDelegateNote("");
            }
          }}
        >
          {isHitl ? (
            <>
              <div>
                <strong>Scoped delegation proposal:</strong> rebinds this canonical HITL pause via{" "}
                <code>/v1/hitl/.../reassign</code> without silently settling it.
              </div>
              <label htmlFor={`del-reviewer-${safeId}`}>
                Target reviewer principal ID
                <input
                  id={`del-reviewer-${safeId}`}
                  type="text"
                  aria-label={`Target reviewer for ${item.title}`}
                  value={reviewerId}
                  onChange={(e) => setReviewerId(e.target.value)}
                  placeholder="e.g. alice"
                  style={{ display: "block", width: "100%", marginTop: 4 }}
                />
              </label>
              <label htmlFor={`del-note-${safeId}`}>
                Delegation note (optional)
                <input
                  id={`del-note-${safeId}`}
                  type="text"
                  aria-label={`Delegation note for ${item.title}`}
                  value={delegateNote}
                  onChange={(e) => setDelegateNote(e.target.value)}
                  placeholder="Why delegating this decision…"
                  style={{ display: "block", width: "100%", marginTop: 4 }}
                />
              </label>
              <div style={{ display: "flex", gap: 6 }}>
                <button type="submit" style={smallBtn} disabled={busy || !reviewerId.trim()}>
                  Propose &amp; reassign reviewer
                </button>
                <button
                  type="button"
                  style={smallBtn}
                  onClick={() => onToggleDelegate(item.item_id)}
                >
                  Cancel
                </button>
              </div>
            </>
          ) : (
            <>
              <div>
                <strong>Scoped delegation proposal:</strong> moving to &ldquo;Consider
                delegating&rdquo; never auto-assigns work. Open the owning surface to assign an
                authorized owner or agent for <code>{item.source_id}</code>.
              </div>
              <div style={{ display: "flex", gap: 6 }}>
                <button type="button" style={smallBtn} onClick={() => onOpenOriginal(item)}>
                  Open owning surface
                </button>
                <button
                  type="button"
                  style={smallBtn}
                  onClick={() => onToggleDelegate(item.item_id)}
                >
                  Close
                </button>
              </div>
            </>
          )}
        </form>
      )}

      {/* Inline "Why" evidence expansion */}
      {expanded && (
        <div className="eisenhower-inline-panel" data-testid={`eisenhower-evidence-${safeId}`}>
          <div>
            <strong>Why here:</strong> {item.why}
          </div>
          {item.promotion_reason && (
            <div>
              <strong>Promotion:</strong> {item.promotion_reason}
            </div>
          )}
          <div>
            <strong>Urgency ({axisLevelLabel(item.urgency.level)}, confidence {item.urgency.confidence}):</strong>{" "}
            {item.urgency.summary}
          </div>
          <div>
            <strong>Importance ({axisLevelLabel(item.importance.level)}, confidence {item.importance.confidence}):</strong>{" "}
            {item.importance.summary}
          </div>
          {((item.urgency.evidence_refs ?? []).length > 0 ||
            (item.importance.evidence_refs ?? []).length > 0) && (
            <ul style={{ margin: 0, paddingLeft: 16 }}>
              {[...(item.urgency.evidence_refs ?? []), ...(item.importance.evidence_refs ?? [])].map(
                (ref, idx) => (
                  <li key={`${ref.kind}-${ref.ref_id}-${idx}`}>
                    <code>{ref.kind}</code> · {ref.label}: {ref.value} (<code>{ref.ref_id}</code>)
                  </li>
                ),
              )}
            </ul>
          )}
          {item.override_provenance && (
            <div>
              <strong>Override provenance:</strong> moved to{" "}
              {quadrantLabel(item.override_provenance.quadrant)} ({item.override_provenance.scope})
              at {formatSyncClock(item.override_provenance.recorded_at)} against revision{" "}
              <code>{item.override_provenance.recorded_revision}</code>
              {item.override_provenance.reason ? ` — "${item.override_provenance.reason}"` : ""}
              {item.override_provenance.stale_against_source ? " (source updated since override)" : ""}
            </div>
          )}
          <div style={{ fontFamily: "var(--mono)", color: "var(--pencil)" }}>
            Canonical: {item.source_kind} / {item.source_id} · Rev: {item.source_revision} ·
            Computed: {quadrantLabel(item.computed_quadrant)}
          </div>
        </div>
      )}
      </div>
    </article>
  );
}

export function HomeEisenhowerMatrix({
  workspaceId,
  layoutRevision,
  onLayoutChanged,
  onRevoked,
  onNavigate,
}: HomeEisenhowerMatrixProps) {
  const toast = useToast();
  const [payload, setPayload] = useState<HomeEisenhowerPayload | null>(null);
  const [pendingRefresh, setPendingRefresh] = useState<HomeEisenhowerPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyItemId, setBusyItemId] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState("");

  const [projectFilter, setProjectFilter] = useState<string | null>(null);
  const [viewMode, setViewMode] = useState<EisenhowerViewMode>("matrix");
  const [widgetHidden, setWidgetHidden] = useState(false);
  const [showOrderingHelp, setShowOrderingHelp] = useState(false);

  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [moveOpenId, setMoveOpenId] = useState<string | null>(null);
  const [delegateOpenId, setDelegateOpenId] = useState<string | null>(null);
  const [answerOpenId, setAnswerOpenId] = useState<string | null>(null);
  const [focusedItemId, setFocusedItemId] = useState<string | null>(null);
  const [draggedItem, setDraggedItem] = useState<EisenhowerItem | null>(null);
  const [dragOverQuadrant, setDragOverQuadrant] = useState<EisenhowerQuadrant | null>(null);

  const restoredRef = useRef(false);
  const interacting =
    focusedItemId !== null ||
    moveOpenId !== null ||
    delegateOpenId !== null ||
    answerOpenId !== null;

  const clearAllOnRevocation = useCallback(() => {
    setPayload(null);
    setPendingRefresh(null);
    setExpandedIds({});
    setMoveOpenId(null);
    setDelegateOpenId(null);
    setAnswerOpenId(null);
    setFocusedItemId(null);
    setLoadError("Access to this Workspace or Project was revoked.");
    setAnnouncement("Access revoked — cleared local Home priorities and previews.");
    onRevoked();
  }, [onRevoked]);

  const loadPriorities = useCallback(
    async (opts?: { projectId?: string | null; forceApply?: boolean }) => {
      const targetProject = opts && "projectId" in opts ? opts.projectId : projectFilter;
      try {
        const next = await fetchHomePriorities(workspaceId, targetProject);
        setLoadError(null);
        setActionError(null);
        setWidgetHidden(next.preferences.widget_hidden);
        if (!restoredRef.current) {
          setViewMode(next.preferences.view_mode);
        }
        // Focused-card stability: never move the card while the user is interacting
        // with it unless this refresh was triggered by their own explicit action.
        if (!opts?.forceApply && interacting && payload !== null) {
          const diff = countEisenhowerUpdates(payload, next);
          if (diff > 0) {
            setPendingRefresh(next);
            setAnnouncement(`${diff} priority update(s) available.`);
            return;
          }
        }
        setPayload(next);
        setPendingRefresh(null);
      } catch (err) {
        if (isRevocationFailure(err)) {
          clearAllOnRevocation();
          return;
        }
        const message = isOfflineFailure(err)
          ? "Unable to load Home priorities — offline or server unreachable."
          : err instanceof ApiError
            ? err.message
            : "Unable to load Home priorities.";
        setLoadError(message);
        setAnnouncement(message);
      } finally {
        setLoading(false);
      }
    },
    [workspaceId, projectFilter, interacting, payload, clearAllOnRevocation],
  );

  // Restore saved filter/view/scroll when returning from an inspector.
  useEffect(() => {
    restoredRef.current = false;
    const saved = loadHomeReturnState(workspaceId);
    const initialProject = saved?.projectId ?? null;
    const timer = setTimeout(() => {
      setProjectFilter(initialProject);
      if (saved) setViewMode(saved.viewMode);
      setLoading(true);
      void loadPriorities({ projectId: initialProject, forceApply: true }).then(() => {
        restoredRef.current = true;
        if (saved && saved.scrollY > 0) {
          window.scrollTo({ top: saved.scrollY });
        }
      });
    }, 0);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId]);

  const applyPendingRefresh = () => {
    if (!pendingRefresh) return;
    setPayload(pendingRefresh);
    setPendingRefresh(null);
    setAnnouncement("Applied priority updates.");
  };

  const handleActionError = useCallback(
    async (err: unknown, actionLabel: string) => {
      if (isRevocationFailure(err)) {
        clearAllOnRevocation();
        return;
      }
      if (isOfflineFailure(err)) {
        const msg =
          "Offline or server unreachable — nothing was submitted or queued. Retry when connected.";
        setActionError(msg);
        setAnnouncement(msg);
        toast(msg, "error");
        return;
      }
      if (isConflictFailure(err)) {
        const msg = "This item was already answered or changed — Home refreshed.";
        setActionError(msg);
        setAnnouncement(msg);
        toast(msg, "warn");
        await loadPriorities({ forceApply: true });
        return;
      }
      const msg = err instanceof ApiError ? err.message : `Couldn't ${actionLabel}.`;
      setActionError(msg);
      setAnnouncement(msg);
      toast(msg, "error");
    },
    [clearAllOnRevocation, loadPriorities, toast],
  );

  const onMoveSubmit = async (
    item: EisenhowerItem,
    quadrant: EisenhowerQuadrant,
    scope: EisenhowerOverrideScope,
    reason: string,
  ) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      await submitPriorityOverride(workspaceId, {
        itemId: item.item_id,
        quadrant,
        scope,
        reason,
        expectedRevision: item.source_revision,
      });
      setMoveOpenId(null);
      setAnnouncement(
        `Moved "${item.title}" to ${quadrantLabel(quadrant)} (${scope === "preference" ? "saved preference" : "this item only"}).`,
      );
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "move priority item");
    } finally {
      setBusyItemId(null);
    }
  };

  const onResetOverride = async (item: EisenhowerItem) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      await resetPriorityOverride(workspaceId, item.item_id, "all");
      setMoveOpenId(null);
      setAnnouncement(`Reset personal override for "${item.title}".`);
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "reset override");
    } finally {
      setBusyItemId(null);
    }
  };

  const onCanonicalApprove = async (item: EisenhowerItem) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      if (item.source_kind === "hitl_node_run") {
        const parsed = parseHitlAnswerHref(item.answer_href ?? null);
        if (!parsed) throw new Error("Missing canonical HITL answer route.");
        const body = hitlAnswerBody(item.evidence?.paused_reason, "approve", item.evidence);
        await submitHitlAnswer(parsed.runId, parsed.nodeId, body);
      } else if (item.source_kind === "optimizer_proposal") {
        await decideOptimizerProposal(item.source_id, "accept");
      } else if (item.source_kind === "stacked_run_decision") {
        await decideStackedRuns(workspaceId, item.source_id, { action: "approve_all" });
      }
      setAnnouncement(`Recorded canonical approval for "${item.title}".`);
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "approve item");
    } finally {
      setBusyItemId(null);
    }
  };

  const onCanonicalReject = async (item: EisenhowerItem) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      if (item.source_kind === "hitl_node_run") {
        const parsed = parseHitlAnswerHref(item.answer_href ?? null);
        if (!parsed) throw new Error("Missing canonical HITL answer route.");
        const body = hitlAnswerBody(item.evidence?.paused_reason, "reject", item.evidence);
        await submitHitlAnswer(parsed.runId, parsed.nodeId, body);
      } else if (item.source_kind === "optimizer_proposal") {
        await decideOptimizerProposal(item.source_id, "reject");
      }
      setAnnouncement(`Recorded canonical rejection for "${item.title}".`);
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "reject item");
    } finally {
      setBusyItemId(null);
    }
  };

  const onCanonicalAnswer = async (item: EisenhowerItem, answerText: string) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      const parsed = parseHitlAnswerHref(item.answer_href ?? null);
      if (!parsed) throw new Error("Missing canonical HITL answer route.");
      const body = hitlAnswerBody(item.evidence?.paused_reason, answerText, item.evidence);
      await submitHitlAnswer(parsed.runId, parsed.nodeId, body);
      setAnswerOpenId(null);
      setAnnouncement(`Submitted canonical HITL answer for "${item.title}".`);
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "submit HITL answer");
    } finally {
      setBusyItemId(null);
    }
  };

  const onDelegateSubmit = async (item: EisenhowerItem, reviewerId: string, note: string) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      const parsed = parseHitlAnswerHref(item.answer_href ?? null);
      if (!parsed) throw new Error("Canonical HITL reassign route unavailable.");
      await reassignInteraction(parsed.runId, parsed.nodeId, reviewerId, note || undefined);
      setDelegateOpenId(null);
      setAnnouncement(`Reassigned "${item.title}" to reviewer ${reviewerId}.`);
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "delegate item");
    } finally {
      setBusyItemId(null);
    }
  };

  const onSnooze = async (item: EisenhowerItem) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      await snoozePriorityItem(workspaceId, {
        itemId: item.item_id,
        reason: "Snoozed from Home Eisenhower matrix",
        expectedRevision: item.source_revision,
      });
      setAnnouncement(
        `Snoozed "${item.title}" locally (not answered; severity escalation will still surface it).`,
      );
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "snooze item");
    } finally {
      setBusyItemId(null);
    }
  };

  const onDismissSuggestion = async (item: EisenhowerItem) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      await dismissAttentionItem(workspaceId, item.source_kind, item.source_id, "dismiss");
      setAnnouncement(
        `Dismissed suggestion "${item.title}" without changing personal priority preferences.`,
      );
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "dismiss suggestion");
    } finally {
      setBusyItemId(null);
    }
  };

  const onPinToHome = async (item: EisenhowerItem) => {
    setBusyItemId(item.item_id);
    setActionError(null);
    try {
      const nextLayout = await pinResourceToHome(
        workspaceId,
        item.resource_type,
        item.resource_id,
        `Pinned from Home priorities (${item.project_ref.project_name})`,
        layoutRevision,
      );
      onLayoutChanged(nextLayout);
      setAnnouncement(`Pinned reference to "${item.title}" on Home.`);
      toast("Pinned canonical reference to Home.", "ok");
    } catch (err) {
      await handleActionError(err, "pin to Home");
    } finally {
      setBusyItemId(null);
    }
  };

  const onPinAdaptiveSuggestion = async (s: AgentSuggestionItem) => {
    setBusyItemId(s.key);
    setActionError(null);
    try {
      const nextLayout = await pinResourceToHome(
        workspaceId,
        s.resource_type,
        s.resource_id,
        s.explain,
        layoutRevision,
      );
      onLayoutChanged(nextLayout);
      setAnnouncement(`Pinned suggestion "${s.title}" to Home.`);
      toast("Pinned canonical reference to Home.", "ok");
    } catch (err) {
      await handleActionError(err, "pin suggestion to Home");
    } finally {
      setBusyItemId(null);
    }
  };

  const onDismissAdaptiveSuggestion = async (s: AgentSuggestionItem) => {
    setBusyItemId(s.key);
    setActionError(null);
    try {
      await dismissAdaptiveSuggestion(workspaceId, s.item_type, s.resource_id);
      setAnnouncement(
        `Dismissed agent suggestion "${s.title}" (priority preferences unchanged).`,
      );
      await loadPriorities({ forceApply: true });
    } catch (err) {
      await handleActionError(err, "dismiss agent suggestion");
    } finally {
      setBusyItemId(null);
    }
  };

  const onOpenOriginal = (item: EisenhowerItem) => {
    saveHomeReturnState(workspaceId, {
      projectId: projectFilter,
      viewMode,
      lastItemId: item.item_id,
      scrollY: typeof window !== "undefined" ? window.scrollY : 0,
    });
    onNavigate(item.href);
  };

  const onChangeProjectFilter = (nextProjectId: string) => {
    const normalized = nextProjectId || null;
    setProjectFilter(normalized);
    void loadPriorities({ projectId: normalized, forceApply: true });
  };

  const onChangeViewMode = async (nextMode: EisenhowerViewMode) => {
    setViewMode(nextMode);
    try {
      await savePriorityPreferences(workspaceId, { viewMode: nextMode });
    } catch {
      // Keep UI switch responsive even if preference save fails
    }
  };

  const onToggleWidgetHidden = async () => {
    const nextHidden = !widgetHidden;
    setWidgetHidden(nextHidden);
    setAnnouncement(
      nextHidden
        ? "Hid Eisenhower matrix widget. Critical Attention escalations remain active."
        : "Shown Eisenhower matrix widget.",
    );
    try {
      await savePriorityPreferences(workspaceId, { widgetHidden: nextHidden });
    } catch (err) {
      await handleActionError(err, "update widget visibility");
    }
  };

  const onDropItemId = useCallback(
    (targetQuadrant: EisenhowerQuadrant, draggedId: string) => {
      setDragOverQuadrant(null);
      const item =
        draggedItem ?? (payload?.items ?? []).find((candidate) => candidate.item_id === draggedId);
      setDraggedItem(null);
      if (!item || item.quadrant === targetQuadrant) return;
      // Drag-and-drop uses the EXACT same override path as the accessible Move menu (default: item-only).
      void onMoveSubmit(item, targetQuadrant, "item", "Moved via drag-and-drop");
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [draggedItem, payload],
  );

  const unavailableSources = useMemo(
    () => (payload?.sources ?? []).filter((s) => s.status === "unavailable"),
    [payload],
  );
  const criticalItems = payload?.critical_items ?? [];
  const allItems = payload?.items ?? [];
  const pendingDiffCount = pendingRefresh ? countEisenhowerUpdates(payload, pendingRefresh) : 0;

  return (
    <section
      className="eisenhower-surface"
      aria-label="Personal Eisenhower priorities"
      data-testid="home-eisenhower"
    >
      {/* Screen-reader live region for accessible announcements */}
      <div
        role="status"
        aria-live="polite"
        data-testid="eisenhower-live-status"
        style={{
          position: "absolute",
          width: 1,
          height: 1,
          overflow: "hidden",
          clipPath: "inset(50%)",
        }}
      >
        {announcement}
      </div>

      {/* Header strip */}
      <Card>
        <div className="eisenhower-toolbar">
          <div>
            <div style={{ fontWeight: 700, fontSize: 15 }}>
              Home ·{" "}
              {projectFilter
                ? (payload?.authorized_projects ?? []).find((p) => p.project_id === projectFilter)
                    ?.project_name ?? "Selected Project"
                : "All authorized Projects"}
            </div>
            <div style={{ fontSize: 13, color: "var(--pencil)", marginTop: 2 }}>
              {payload ? (
                <>
                  <strong>{payload.counts.decisions_needing_you}</strong> decisions need you ·{" "}
                  <strong>{payload.counts.can_wait}</strong> can wait
                  {payload.counts.snoozed > 0 ? ` · ${payload.counts.snoozed} snoozed` : ""}
                </>
              ) : (
                "Personal priority projection over canonical Attention, Goals, and Backlog."
              )}
            </div>
          </div>
          <div className="eisenhower-toolbar-group">
            <span
              style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--pencil)" }}
              data-testid="eisenhower-last-synced"
            >
              Last synced {formatSyncClock(payload?.last_synced_at)}
            </span>
            <button
              type="button"
              style={smallBtn}
              data-testid="eisenhower-open-attention"
              onClick={() => onNavigate("/attention")}
            >
              Open Attention
            </button>
          </div>
        </div>

        {/* Pending refresh banner when focused card prevented auto-reordering */}
        {pendingRefresh && pendingDiffCount > 0 && (
          <div
            style={{
              marginTop: 10,
              padding: "8px 10px",
              borderRadius: 10,
              border: "1px solid var(--accent, #2f7d4f)",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 8,
            }}
            data-testid="eisenhower-pending-updates"
          >
            <span style={{ fontSize: 13 }}>
              {pendingDiffCount} update{pendingDiffCount === 1 ? "" : "s"} ready (paused while you
              are interacting with a card)
            </span>
            <button type="button" style={smallBtn} onClick={applyPendingRefresh}>
              Apply {pendingDiffCount} update{pendingDiffCount === 1 ? "" : "s"}
            </button>
          </div>
        )}

        {/* Source outage banners ("Unavailable · last synced …", never zero) */}
        {unavailableSources.length > 0 && (
          <div
            style={{ marginTop: 10, display: "grid", gap: 6 }}
            data-testid="eisenhower-source-outages"
          >
            {unavailableSources.map((src) => (
              <div
                key={src.source}
                role="alert"
                style={{
                  fontSize: 12,
                  padding: "6px 10px",
                  borderRadius: 8,
                  border: "1px solid var(--warn, #784d0e)",
                }}
              >
                <strong>{src.source}</strong>: Unavailable · last synced{" "}
                {formatSyncClock(src.synced_at)}
                {src.reason ? ` (${src.reason})` : ""}
              </div>
            ))}
          </div>
        )}

        {actionError && (
          <div
            role="alert"
            data-testid="eisenhower-action-error"
            style={{ marginTop: 10, fontSize: 13, color: "var(--danger, #a41f15)" }}
          >
            {actionError}
          </div>
        )}
      </Card>

      {/* Loading / Unable-to-load states */}
      {loading && !payload ? (
        <div data-testid="eisenhower-loading" aria-busy="true">
          <LoadingSpinner />
        </div>
      ) : loadError && !payload ? (
        <Card>
          <p
            style={{ margin: 0, color: "var(--danger, #a41f15)" }}
            data-testid="eisenhower-load-error"
          >
            {loadError}
          </p>
          <button
            type="button"
            style={{ ...smallBtn, marginTop: 8 }}
            onClick={() => void loadPriorities({ forceApply: true })}
          >
            Retry
          </button>
        </Card>
      ) : payload ? (
        <>
          {/* CRITICAL ATTENTION ESCALATION BAND — ALWAYS ABOVE THE FOLD (even when hidden or overridden) */}
          {criticalItems.length > 0 && (
            <section
              className="eisenhower-critical-band"
              aria-label="Critical Attention escalations"
              data-testid="eisenhower-critical-band"
            >
              <div className="eisenhower-toolbar">
                <div>
                  <strong>
                    Critical Attention ({criticalItems.length}) — always visible above the matrix
                  </strong>
                  <div style={{ fontSize: 12, color: "var(--pencil)" }}>
                    Severity, time-sensitive, and blocking items stay pinned here even after a
                    personal preference edit or while the matrix widget is hidden.
                  </div>
                </div>
              </div>
              <div style={{ display: "grid", gap: 8 }}>
                {criticalItems.map((item) => (
                  <EisenhowerCard
                    key={`critical-${item.item_id}`}
                    item={item}
                    busy={busyItemId === item.item_id}
                    expanded={Boolean(expandedIds[item.item_id])}
                    moveOpen={moveOpenId === item.item_id}
                    delegateOpen={delegateOpenId === item.item_id}
                    answerOpen={answerOpenId === item.item_id}
                    onFocusCard={setFocusedItemId}
                    onBlurCard={(id) => setFocusedItemId((prev) => (prev === id ? null : prev))}
                    onToggleWhy={(id) =>
                      setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }))
                    }
                    onToggleMove={(id) => setMoveOpenId((prev) => (prev === id ? null : id))}
                    onToggleDelegate={(id) =>
                      setDelegateOpenId((prev) => (prev === id ? null : id))
                    }
                    onToggleAnswer={(id) => setAnswerOpenId((prev) => (prev === id ? null : id))}
                    onMoveSubmit={onMoveSubmit}
                    onResetOverride={onResetOverride}
                    onCanonicalApprove={onCanonicalApprove}
                    onCanonicalReject={onCanonicalReject}
                    onCanonicalAnswer={onCanonicalAnswer}
                    onDelegateSubmit={onDelegateSubmit}
                    onSnooze={onSnooze}
                    onDismissSuggestion={onDismissSuggestion}
                    onPinToHome={onPinToHome}
                    onOpenOriginal={onOpenOriginal}
                    onDragStartItem={setDraggedItem}
                  />
                ))}
              </div>
            </section>
          )}

          {/* Filter & View Toolbar */}
          <div className="eisenhower-toolbar" data-testid="eisenhower-toolbar">
            <div className="eisenhower-toolbar-group">
              <label
                htmlFor="eisenhower-project-filter"
                style={{ fontSize: 12, fontFamily: "var(--mono)", display: "flex", gap: 6, alignItems: "center" }}
              >
                Project scope
                <select
                  id="eisenhower-project-filter"
                  value={projectFilter ?? ""}
                  onChange={(e) => onChangeProjectFilter(e.target.value)}
                  style={{ fontFamily: "var(--mono)", fontSize: 12 }}
                >
                  <option value="">All authorized Projects</option>
                  {(payload.authorized_projects ?? []).map((proj) => (
                    <option key={proj.project_id} value={proj.project_id}>
                      {proj.project_name} ({proj.item_count})
                    </option>
                  ))}
                </select>
              </label>

              <div role="group" aria-label="Priority view mode" style={{ display: "flex", gap: 4 }}>
                <button
                  type="button"
                  style={smallBtn}
                  aria-pressed={viewMode === "matrix"}
                  data-testid="eisenhower-view-matrix"
                  onClick={() => void onChangeViewMode("matrix")}
                >
                  Matrix
                </button>
                <button
                  type="button"
                  style={smallBtn}
                  aria-pressed={viewMode === "list"}
                  data-testid="eisenhower-view-list"
                  onClick={() => void onChangeViewMode("list")}
                >
                  List
                </button>
              </div>

              <button
                type="button"
                style={smallBtn}
                aria-expanded={showOrderingHelp}
                data-testid="eisenhower-why-order"
                onClick={() => setShowOrderingHelp((v) => !v)}
              >
                Why this order?
              </button>
            </div>

            <div className="eisenhower-toolbar-group">
              <button
                type="button"
                style={smallBtn}
                data-testid="eisenhower-refresh"
                onClick={() => void loadPriorities()}
              >
                Refresh
              </button>
              <button
                type="button"
                style={smallBtn}
                data-testid="eisenhower-toggle-hidden"
                onClick={() => void onToggleWidgetHidden()}
              >
                {widgetHidden ? "Show priority matrix" : "Hide priority matrix"}
              </button>
            </div>
          </div>

          {showOrderingHelp && (
            <Card>
              <div style={{ fontSize: 13 }} data-testid="eisenhower-ordering-policy">
                <strong>Ordering &amp; Authority:</strong> {payload.ordering_policy}
              </div>
            </Card>
          )}

          {/* Distinct empty/no-projects/hidden states */}
          {widgetHidden ? (
            <Card>
              <div style={{ fontSize: 13, color: "var(--pencil)" }} data-testid="eisenhower-hidden-notice">
                Personal Eisenhower matrix is hidden. Critical Attention escalations remain active
                above.
              </div>
            </Card>
          ) : payload.state === "no_authorized_projects" ? (
            <Card>
              <div data-testid="eisenhower-no-projects" style={{ fontSize: 14 }}>
                <strong>No authorized projects</strong> — you do not currently have Project access
                in this Workspace.
              </div>
            </Card>
          ) : allItems.length === 0 && unavailableSources.length === 0 ? (
            <Card>
              <div data-testid="eisenhower-nothing-needs-you" style={{ fontSize: 14 }}>
                <strong>Nothing needs you right now.</strong> All canonical Attention, Goal, and
                Backlog queues in scope are clear.
              </div>
            </Card>
          ) : viewMode === "matrix" ? (
            /* 2x2 Eisenhower Matrix (collapses to ordered groups on mobile) */
            <div className="eisenhower-grid" data-testid="eisenhower-matrix-grid">
              {EISENHOWER_QUADRANTS.map((quadrant) => {
                const items = payload.quadrants[quadrant] ?? [];
                return (
                  <QuadrantDropSection
                    key={quadrant}
                    quadrant={quadrant}
                    active={dragOverQuadrant === quadrant}
                    onDragActiveChange={setDragOverQuadrant}
                    onDropItemId={onDropItemId}
                  >
                    <header
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "baseline",
                        gap: 8,
                      }}
                    >
                      <div>
                        <div style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--pencil)" }}>
                          {quadrantAxesTag(quadrant)}
                        </div>
                        <h3 style={{ margin: "2px 0 0", fontSize: 16 }}>{quadrantLabel(quadrant)}</h3>
                      </div>
                      <Hex variant="muted">{items.length}</Hex>
                    </header>

                    {items.length === 0 ? (
                      <p style={{ margin: 0, fontSize: 12, color: "var(--pencil)" }}>
                        No items in {quadrantLabel(quadrant).toLowerCase()}.
                      </p>
                    ) : (
                      items.map((item) => (
                        <EisenhowerCard
                          key={item.item_id}
                          item={item}
                          busy={busyItemId === item.item_id}
                          expanded={Boolean(expandedIds[item.item_id])}
                          moveOpen={moveOpenId === item.item_id}
                          delegateOpen={delegateOpenId === item.item_id}
                          answerOpen={answerOpenId === item.item_id}
                          onFocusCard={setFocusedItemId}
                          onBlurCard={(id) =>
                            setFocusedItemId((prev) => (prev === id ? null : prev))
                          }
                          onToggleWhy={(id) =>
                            setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }))
                          }
                          onToggleMove={(id) =>
                            setMoveOpenId((prev) => (prev === id ? null : id))
                          }
                          onToggleDelegate={(id) =>
                            setDelegateOpenId((prev) => (prev === id ? null : id))
                          }
                          onToggleAnswer={(id) =>
                            setAnswerOpenId((prev) => (prev === id ? null : id))
                          }
                          onMoveSubmit={onMoveSubmit}
                          onResetOverride={onResetOverride}
                          onCanonicalApprove={onCanonicalApprove}
                          onCanonicalReject={onCanonicalReject}
                          onCanonicalAnswer={onCanonicalAnswer}
                          onDelegateSubmit={onDelegateSubmit}
                          onSnooze={onSnooze}
                          onDismissSuggestion={onDismissSuggestion}
                          onPinToHome={onPinToHome}
                          onOpenOriginal={onOpenOriginal}
                          onDragStartItem={setDraggedItem}
                        />
                      ))
                    )}
                  </QuadrantDropSection>
                );
              })}
            </div>
          ) : (
            /* Accessible compact List / Table view over identical canonical data */
            <Card>
              <div style={{ overflowX: "auto" }} data-testid="eisenhower-list-view">
                <table className="eisenhower-list-table">
                  <thead>
                    <tr>
                      <th scope="col">Priority &amp; Quadrant</th>
                      <th scope="col">Project</th>
                      <th scope="col">Action &amp; Item</th>
                      <th scope="col">Urgency / Importance</th>
                      <th scope="col">Deadline</th>
                      <th scope="col">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {allItems.map((item) => {
                      const permitted = new Set(item.permitted_actions ?? []);
                      return (
                        <tr key={item.item_id}>
                          <td>
                            <Hex variant={priorityBadgeVariant(item.priority_class)}>
                              {attentionClassLabel(item.priority_class)}
                            </Hex>
                            <div style={{ fontSize: 12, marginTop: 4 }}>
                              {quadrantLabel(item.quadrant)}
                            </div>
                          </td>
                          <td>{item.project_ref.project_name}</td>
                          <td>
                            <strong>{item.action_verb}:</strong> {item.title}
                            <div style={{ fontSize: 12, color: "var(--pencil)" }}>
                              {item.consequence_of_waiting}
                            </div>
                          </td>
                          <td style={{ fontFamily: "var(--mono)", fontSize: 12 }}>
                            U: {axisLevelLabel(item.urgency.level)} · I:{" "}
                            {axisLevelLabel(item.importance.level)}
                          </td>
                          <td style={{ fontFamily: "var(--mono)", fontSize: 12 }}>
                            {formatDeadlineWithTz(item.due_at)}
                          </td>
                          <td>
                            <div className="eisenhower-card-actions">
                              {permitted.has("approve") && (
                                <button
                                  type="button"
                                  style={smallBtn}
                                  disabled={busyItemId === item.item_id}
                                  onClick={() => void onCanonicalApprove(item)}
                                >
                                  Approve
                                </button>
                              )}
                              <button
                                type="button"
                                style={smallBtn}
                                onClick={() => onOpenOriginal(item)}
                              >
                                Open
                              </button>
                              <button
                                type="button"
                                style={smallBtn}
                                disabled={busyItemId === item.item_id}
                                onClick={() => void onSnooze(item)}
                              >
                                Snooze
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
          )}

          {/* Below the matrix: While away (Goal outcomes) + Agent suggestions */}
          <div className="eisenhower-below-grid">
            <Card>
              <h3 style={{ margin: "0 0 8px", fontSize: 15 }}>
                While away · outcomes grouped by Goal
              </h3>
              {(payload.goal_outcomes ?? []).length === 0 ? (
                <p style={{ margin: 0, fontSize: 13, color: "var(--pencil)" }}>
                  No recent Goal outcomes in scope.
                </p>
              ) : (
                <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 8 }}>
                  {(payload.goal_outcomes ?? []).map((g) => (
                    <li
                      key={g.goal_id}
                      style={{
                        border: "1px solid var(--rule, rgba(20,30,50,0.12))",
                        borderRadius: 10,
                        padding: 8,
                        fontSize: 13,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                        <strong>{g.title}</strong>
                        <Hex variant="muted">{g.project_ref.project_name}</Hex>
                      </div>
                      <div style={{ fontSize: 12, color: "var(--pencil)", marginTop: 4 }}>
                        {g.disposition} · {g.settled_count} completed · {g.active_count} active ·{" "}
                        {g.blocked_count} blocked ({g.run_count} total)
                      </div>
                      <button
                        type="button"
                        style={{ ...smallBtn, marginTop: 6 }}
                        onClick={() => onNavigate(g.href)}
                      >
                        Open Goal
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </Card>

            <Card>
              <h3 style={{ margin: "0 0 8px", fontSize: 15 }}>
                Agent suggestions · Why here?
              </h3>
              {(payload.agent_suggestions ?? []).length === 0 ? (
                <p style={{ margin: 0, fontSize: 13, color: "var(--pencil)" }}>
                  No adaptive suggestions right now.
                </p>
              ) : (
                <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 8 }}>
                  {(payload.agent_suggestions ?? []).map((s) => (
                    <li
                      key={s.key}
                      style={{
                        border: "1px solid var(--rule, rgba(20,30,50,0.12))",
                        borderRadius: 10,
                        padding: 8,
                        fontSize: 13,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                        <strong>{s.title}</strong>
                        <Hex variant="muted">{s.project_ref.project_name}</Hex>
                      </div>
                      <div style={{ fontSize: 12, color: "var(--pencil)", marginTop: 4 }}>
                        Why here: {s.explain}
                      </div>
                      <div className="eisenhower-card-actions" style={{ marginTop: 6 }}>
                        <button
                          type="button"
                          style={smallBtn}
                          onClick={() => onNavigate(s.href)}
                        >
                          Open
                        </button>
                        <button
                          type="button"
                          style={smallBtn}
                          disabled={busyItemId === s.key}
                          onClick={() => void onDismissAdaptiveSuggestion(s)}
                        >
                          Dismiss
                        </button>
                        {payload.viewer_can_pin && (
                          <button
                            type="button"
                            style={smallBtn}
                            disabled={busyItemId === s.key}
                            onClick={() => void onPinAdaptiveSuggestion(s)}
                          >
                            Pin to Home
                          </button>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </>
      ) : null}
    </section>
  );
}
