/**
 * Standing-approval offer banner (D5 earned trust).
 *
 * The server projects offers from settled approval history: N consecutive
 * approvals by you of one exact tool version, zero denials, no live grant and
 * no "Not now" in the last 30 days. This component only shows that projection
 * and sends the answer — it never counts a streak itself. "Yes" opts in through
 * task-scoped elevation (the same scope that answers approvals); "Not now"
 * quiets the offer server-side so it does not nag on the next visit.
 */

import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../lib/api";
import {
  STANDING_APPROVAL_GRANT_PERMISSION,
  declineStandingApprovalOffer,
  grantStandingApproval,
  loadStandingApprovalOffers,
  standingActionLabel,
} from "../lib/standingApprovals";
import type { StandingApprovalOffer } from "../lib/standingApprovals";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useAuthorizedAction } from "./Elevation";
import { useToast } from "./shared";

export function StandingApprovalOffers() {
  const { activeWorkspaceId } = useWorkspaces();
  const authorizedAction = useAuthorizedAction();
  const toast = useToast();
  const [offers, setOffers] = useState<StandingApprovalOffer[]>([]);
  const [enforcementOn, setEnforcementOn] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async (workspaceId: string) => {
    try {
      const body = await loadStandingApprovalOffers(workspaceId);
      setOffers(body.offers);
      setEnforcementOn(body.enforcement_enabled);
    } catch {
      // No offer is the honest fallback: an unavailable projection must not
      // invent one, and the approvals below still work without it.
      setOffers([]);
    }
  }, []);

  useEffect(() => {
    if (!activeWorkspaceId) return;
    const boot = window.setTimeout(() => void load(activeWorkspaceId), 0);
    return () => window.clearTimeout(boot);
  }, [activeWorkspaceId, load]);

  if (!activeWorkspaceId || offers.length === 0) return null;

  async function answer(offer: StandingApprovalOffer, accept: boolean) {
    const key = `${offer.action_kind}:${offer.tool_digest}`;
    setBusy(key);
    try {
      if (accept) {
        await authorizedAction(STANDING_APPROVAL_GRANT_PERMISSION, () =>
          grantStandingApproval(offer),
        );
        toast(
          enforcementOn
            ? "Standing approval saved — revoke it any time in Settings"
            : "Standing approval recorded, not active: you will still be asked. Revoke it any time in Settings",
          "ok",
        );
      } else {
        await declineStandingApprovalOffer(offer);
      }
      if (activeWorkspaceId) await load(activeWorkspaceId);
    } catch (e) {
      toast(e instanceof ApiError ? e.message : "Couldn't save your answer", "error");
    } finally {
      setBusy(null);
    }
  }

  return (
    <section aria-label="Standing approval offers" style={{ marginBottom: 20, display: "flex", flexDirection: "column", gap: 10 }}>
      {offers.map((offer) => {
        const key = `${offer.action_kind}:${offer.tool_digest}`;
        return (
          <aside
            key={key}
            data-testid="standing-approval-offer"
            style={{
              padding: "12px 16px",
              borderRadius: "var(--radius-md)",
              background: "var(--actor-agent-soft)",
              border: "1px solid var(--border-soft)",
              color: "var(--fg)",
              fontFamily: "var(--font-body)",
              fontSize: "var(--text-sm)",
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 12,
              flexWrap: "wrap",
            }}
          >
            <div>
              <strong>
                You've approved {standingActionLabel(offer.action_kind)}{" "}
                {offer.consecutive_approvals} times.{" "}
                {enforcementOn ? "Let the agent do these on its own?" : "Record a standing approval for these?"}
              </strong>
              <div style={{ fontSize: "var(--text-xs)", color: "var(--muted)", marginTop: 4 }}>
                Covers only this version of the tool, only reversible effects, and only work you start.
                {enforcementOn
                  ? " Logged and revocable in Settings."
                  : " Logged and revocable in Settings. Not active yet: standing approvals are switched off on this server, so you will still be asked."}
              </div>
            </div>
            <div style={{ display: "flex", gap: 8 }}>
              <button
                type="button"
                className="btn btn-accent"
                disabled={busy === key}
                onClick={() => void answer(offer, true)}
              >
                Yes
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy === key}
                onClick={() => void answer(offer, false)}
              >
                Not now
              </button>
            </div>
          </aside>
        );
      })}
    </section>
  );
}
