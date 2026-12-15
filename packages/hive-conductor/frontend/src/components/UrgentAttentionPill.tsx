// Toolbar alert for urgent-tier Attention items (D4). Reads the server's
// `tier_summary` from the Workspace Attention projection; it never counts or
// classifies items itself. Hidden when nothing is urgent, when the caller
// lacks the Attention read grant, or when the projection is unavailable.

import { useEffect, useState } from "react";
import { NavLink } from "react-router-dom";
import { apiGet } from "../lib/api";
import { urgentCount } from "../lib/actionTier";
import type { AttentionPayload } from "../lib/attention";
import { attentionPath } from "../lib/attention";
import { useAuthorization } from "../context/AuthorizationContext";
import { useWorkspaces } from "../context/WorkspaceContext";

/** Same grant `routes/attention.py` enforces for reads. */
const ATTENTION_READ_PERMISSION = "dags.write";
const REFRESH_MS = 60_000;

export function UrgentAttentionPill() {
  const { activeWorkspaceId, ready } = useWorkspaces();
  const authorization = useAuthorization();
  const allowed = authorization.can(ATTENTION_READ_PERMISSION);
  const [state, setState] = useState<{ workspaceId: string; count: number } | null>(null);

  useEffect(() => {
    if (!ready || !activeWorkspaceId || !allowed) return;
    let cancelled = false;
    const workspaceId = activeWorkspaceId;
    const load = async () => {
      try {
        const body = await apiGet<AttentionPayload>(attentionPath(workspaceId));
        if (!cancelled) setState({ workspaceId, count: urgentCount(body.tier_summary) });
      } catch {
        // A failed read is not evidence of zero urgency; hide rather than guess.
        if (!cancelled) setState(null);
      }
    };
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [activeWorkspaceId, ready, allowed]);

  const count =
    allowed && state && state.workspaceId === activeWorkspaceId ? state.count : 0;
  if (count <= 0) return null;
  return (
    <NavLink
      to="/attention"
      data-testid="urgent-attention-pill"
      title="Urgent: approval required before a deadline inside the urgency threshold"
      style={{
        alignSelf: "center",
        padding: "2px 10px",
        borderRadius: "var(--radius-pill, 9999px)",
        border: "1px solid var(--danger)",
        background: "var(--danger-soft)",
        color: "var(--danger)",
        fontSize: 12,
        fontWeight: 600,
        textDecoration: "none",
        whiteSpace: "nowrap",
      }}
    >
      {count} urgent
    </NavLink>
  );
}
