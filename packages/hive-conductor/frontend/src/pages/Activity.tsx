// Workspace activity log (undo v0): "What happened, and who decided".
//
// A projection of canonical events and approval decisions served by
// GET /v1/workspaces/{id}/activity. The page never infers an actor, a status
// or an undo outcome: the actor colour comes from the server's `actor.kind`,
// the age from `age_seconds`, and the only button is the one the server marks
// `undo.available` (Revoke on a granted approval whose effect has not run).
// Everything else carries the honest outcome label the server sends.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiGet } from "../lib/api";
import type { ActivityEntry, ActivityPayload } from "../lib/activity";
import {
  ACTOR_LABELS,
  AGE_STALE_AFTER_SECONDS,
  activityPath,
  formatAge,
  revokeApproval,
  revokeRequestIdOf,
} from "../lib/activity";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useAuthorizedAction } from "../components/Elevation";
import { Card, EmptyState, LoadingSpinner, PageHeader } from "../components/shared";

const UNDO_STYLE: Record<string, { color: string; background: string }> = {
  ok: { color: "var(--undo-ok-fg)", background: "var(--undo-ok-bg)" },
  partial: { color: "var(--undo-partial-fg)", background: "var(--undo-partial-bg)" },
  logged: { color: "var(--undo-logged-fg)", background: "transparent" },
};

function ActorBadge({ entry }: { entry: ActivityEntry }) {
  const kind = entry.actor.kind;
  return (
    <span
      data-testid="activity-actor"
      data-actor-kind={kind}
      style={{
        display: "inline-flex",
        gap: 6,
        alignItems: "baseline",
        fontSize: 12,
        padding: "2px 8px",
        borderRadius: 999,
        color: `var(--actor-${kind})`,
        background: `var(--actor-${kind}-soft)`,
      }}
    >
      <strong>{ACTOR_LABELS[kind]}</strong>
      <span>{entry.actor.name}</span>
    </span>
  );
}

function UndoCell({
  entry,
  busy,
  onRevoke,
}: {
  entry: ActivityEntry;
  busy: boolean;
  onRevoke: (requestId: string) => void;
}) {
  const requestId =
    entry.undo.available && entry.undo.action ? revokeRequestIdOf(entry.undo.action.href) : null;
  if (requestId) {
    return (
      <button
        type="button"
        disabled={busy}
        data-testid="activity-revoke"
        aria-label={`Revoke approval: ${entry.action}`}
        onClick={() => onRevoke(requestId)}
      >
        {busy ? "Revoking…" : entry.undo.label}
      </button>
    );
  }
  const style = UNDO_STYLE[entry.undo.token] ?? UNDO_STYLE.logged;
  return (
    <span
      data-testid="activity-undo-label"
      data-undo-token={entry.undo.token}
      style={{ fontSize: 12, padding: "2px 6px", borderRadius: 4, ...style }}
    >
      {entry.undo.label}
    </span>
  );
}

export default function Activity() {
  const { activeWorkspaceId, ready: workspacesReady } = useWorkspaces();
  const authorizedAction = useAuthorizedAction();
  const [payload, setPayload] = useState<ActivityPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const loadGenerationRef = useRef(0);
  const activeWorkspaceIdRef = useRef(activeWorkspaceId);
  useEffect(() => {
    activeWorkspaceIdRef.current = activeWorkspaceId;
  }, [activeWorkspaceId]);

  const load = useCallback(async () => {
    const workspaceId = activeWorkspaceIdRef.current;
    const generation = ++loadGenerationRef.current;
    const current = () =>
      generation === loadGenerationRef.current && activeWorkspaceIdRef.current === workspaceId;
    if (!workspaceId) {
      setPayload(null);
      setError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const data = await apiGet<ActivityPayload>(activityPath(workspaceId));
      if (!current()) return;
      setPayload(data);
      setError(null);
    } catch (e) {
      if (!current()) return;
      setError(e instanceof ApiError ? e.message : "Couldn't load the activity log.");
      setPayload(null);
    } finally {
      if (current()) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!workspacesReady) return;
    const first = setTimeout(() => void load(), 0);
    return () => {
      clearTimeout(first);
      loadGenerationRef.current += 1;
    };
  }, [load, workspacesReady, activeWorkspaceId]);

  const onRevoke = useCallback(
    async (requestId: string) => {
      setBusyId(requestId);
      setNotice(null);
      try {
        await authorizedAction("dags.write", () => revokeApproval(requestId));
        setNotice("Approval revoked. Its effect will not run.");
      } catch (e) {
        // A 409 means the effect claimed the approval first: say so plainly.
        setNotice(
          e instanceof ApiError && e.status === 409
            ? `Couldn't revoke: ${e.message}`
            : e instanceof ApiError
              ? e.message
              : "Couldn't revoke the approval.",
        );
      } finally {
        setBusyId(null);
        void load();
      }
    },
    [authorizedAction, load],
  );

  const entries = payload?.entries ?? [];

  return (
    <div style={{ padding: 16 }} data-testid="workspace-activity">
      <PageHeader
        title="Activity"
        subtitle="What happened, and who decided. Revoke appears only on an approval whose effect has not run yet; nothing else can be undone, and each entry says so."
        helpHref="/docs#workspaces"
      />
      {!workspacesReady || loading ? (
        <div aria-busy="true" aria-label="Loading activity">
          <LoadingSpinner />
        </div>
      ) : !activeWorkspaceId ? (
        <EmptyState title="No Workspace selected" action="Open a Workspace tab to load activity" />
      ) : error ? (
        <Card>
          <p
            style={{ margin: 0, color: "var(--face-error-fg)" }}
            data-testid="activity-error"
            role="alert"
          >
            {error}
          </p>
          <button type="button" onClick={() => void load()} style={{ marginTop: 8 }}>
            Retry
          </button>
        </Card>
      ) : (
        <>
          {notice ? (
            <p role="status" data-testid="activity-notice" style={{ fontSize: 13 }}>
              {notice}
            </p>
          ) : null}
          {payload && !payload.events_available ? (
            <p data-testid="activity-events-unavailable" style={{ fontSize: 13, color: "var(--face-error-fg)" }}>
              The canonical event stream is unavailable, so this log may be incomplete.
            </p>
          ) : null}
          {payload && !payload.approvals_available ? (
            <p data-testid="activity-approvals-unavailable" style={{ fontSize: 13, color: "var(--face-error-fg)" }}>
              Approval decisions are unavailable, so no revoke can be offered right now.
            </p>
          ) : null}
          {entries.length === 0 ? (
            <EmptyState title="Nothing recorded in this Workspace yet" />
          ) : (
            <ol
              style={{ listStyle: "none", margin: "12px 0 0", padding: 0, display: "grid", gap: 8 }}
              data-testid="activity-entries"
            >
              {entries.map((entry) => {
                const stale = entry.age_seconds >= AGE_STALE_AFTER_SECONDS;
                return (
                  <li key={entry.id} data-testid="activity-entry">
                    <Card>
                      <div
                        style={{ display: "flex", flexWrap: "wrap", gap: 10, alignItems: "center" }}
                      >
                        <ActorBadge entry={entry} />
                        <span style={{ flex: "1 1 240px", fontSize: 14 }}>{entry.action}</span>
                        <time
                          dateTime={entry.at}
                          title={entry.at}
                          data-testid="activity-age"
                          style={{
                            fontSize: 12,
                            color: stale ? "var(--age-stale)" : "var(--age-fresh)",
                          }}
                        >
                          {formatAge(entry.age_seconds)}
                        </time>
                        <UndoCell
                          entry={entry}
                          busy={busyId !== null && busyId === entry.request_id}
                          onRevoke={(requestId) => void onRevoke(requestId)}
                        />
                      </div>
                    </Card>
                  </li>
                );
              })}
            </ol>
          )}
        </>
      )}
    </div>
  );
}
