/**
 * Settings list of your standing approvals (D5 earned trust), with Revoke.
 *
 * Shows exactly the server's grant records for the active Workspace. Revoking
 * reduces authority, so it needs no elevation; the server audits it and the
 * same offer stays quiet for 30 days.
 */

import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../lib/api";
import {
  loadStandingApprovals,
  revokeStandingApproval,
  standingActionLabel,
} from "../lib/standingApprovals";
import type { StandingApprovalGrant } from "../lib/standingApprovals";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useToast } from "./shared";

export function StandingApprovalsSettings() {
  const { activeWorkspaceId } = useWorkspaces();
  const toast = useToast();
  const [grants, setGrants] = useState<StandingApprovalGrant[] | null>(null);
  const [enforcementOn, setEnforcementOn] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async (workspaceId: string) => {
    setError(null);
    try {
      const body = await loadStandingApprovals(workspaceId);
      setGrants(body.items);
      setEnforcementOn(body.enforcement_enabled);
    } catch (e) {
      setGrants([]);
      setError(e instanceof ApiError ? e.message : "Couldn't load standing approvals.");
    }
  }, []);

  useEffect(() => {
    if (!activeWorkspaceId) return;
    const boot = window.setTimeout(() => void load(activeWorkspaceId), 0);
    return () => window.clearTimeout(boot);
  }, [activeWorkspaceId, load]);

  async function revoke(grant: StandingApprovalGrant) {
    setBusy(grant.id);
    try {
      await revokeStandingApproval(grant.id);
      toast("Revoked — the agent will ask again", "ok");
      if (activeWorkspaceId) await load(activeWorkspaceId);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Revoke failed", "error");
    } finally {
      setBusy(null);
    }
  }

  if (!activeWorkspaceId) return null;

  return (
    <section
      aria-labelledby="standing-approvals-heading"
      className="card"
      style={{ marginBottom: 16, maxWidth: 640 }}
    >
      <h2 id="standing-approvals-heading" style={{ fontFamily: "var(--font-display)", fontSize: "var(--text-lg)", margin: 0 }}>
        Standing approvals
      </h2>
      <p style={{ fontSize: "var(--text-xs)", color: "var(--muted)", margin: "4px 0 10px" }}>
        Actions you let the agent take without asking, for one tool version each.
        {enforcementOn
          ? " Active on this server."
          : " Recorded but not active: standing approvals are switched off on this server, so you are still asked every time."}
      </p>
      {error && (
        <p role="alert" style={{ color: "var(--danger)", fontSize: "var(--text-sm)" }}>
          {error}
        </p>
      )}
      {grants !== null && grants.length === 0 && !error ? (
        <p style={{ fontSize: "var(--text-sm)", color: "var(--muted)", margin: 0 }}>
          None yet. After you approve the same action three times in a row, you'll be offered one.
        </p>
      ) : (
        <ul style={{ listStyle: "none", padding: 0, margin: 0, display: "flex", flexDirection: "column", gap: 8 }}>
          {(grants ?? []).map((grant) => (
            <li
              key={grant.id}
              data-testid="standing-approval-grant"
              style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, borderBottom: "1px dotted var(--border-soft)", paddingBottom: 8 }}
            >
              <div style={{ fontSize: "var(--text-sm)" }}>
                <strong>{standingActionLabel(grant.action_kind)}</strong>
                <div style={{ fontSize: "var(--text-xs)", color: "var(--muted)", fontFamily: "var(--font-mono)" }}>
                  granted {grant.granted_at} · version {grant.tool_digest.slice(0, 12)}
                </div>
              </div>
              <button
                type="button"
                className="btn"
                disabled={busy === grant.id}
                onClick={() => void revoke(grant)}
              >
                Revoke
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
