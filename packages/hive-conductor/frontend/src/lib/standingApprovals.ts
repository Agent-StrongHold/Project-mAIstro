/** Standing approvals (D5 earned trust) wire contract. Under `lib/` for
 * typed-client: shapes come from the generated OpenAPI types, and every call
 * goes through the shared HTTP client. Offers are a server projection over
 * settled approvals — the UI never computes a streak or an eligibility. */

import type { components } from "../api/types.gen";
import { apiGet, apiPost } from "./api";

export type StandingApprovalOffer = components["schemas"]["StandingApprovalOffer"];
export type StandingApprovalGrant = components["schemas"]["StandingApprovalGrant"];
export type StandingApprovalOffersResponse =
  components["schemas"]["StandingApprovalOffersResponse"];
export type StandingApprovalGrantsResponse =
  components["schemas"]["StandingApprovalGrantsResponse"];
export type StandingApprovalGrantResponse =
  components["schemas"]["StandingApprovalGrantResponse"];
export type StandingApprovalDeclineResponse =
  components["schemas"]["StandingApprovalDeclineResponse"];

/** Opting in delegates approval answers; same scope as answering them. */
export const STANDING_APPROVAL_GRANT_PERMISSION = "dags.write";

const BASE = "/v1/standing-approvals";

function offerRef(offer: StandingApprovalOffer) {
  return {
    workspace_id: offer.workspace_id,
    action_kind: offer.action_kind,
    tool_digest: offer.tool_digest,
  };
}

export function loadStandingApprovalOffers(
  workspaceId: string,
): Promise<StandingApprovalOffersResponse> {
  return apiGet<StandingApprovalOffersResponse>(
    `${BASE}/offers?workspace_id=${encodeURIComponent(workspaceId)}`,
  );
}

export function loadStandingApprovals(
  workspaceId: string,
): Promise<StandingApprovalGrantsResponse> {
  return apiGet<StandingApprovalGrantsResponse>(
    `${BASE}?workspace_id=${encodeURIComponent(workspaceId)}`,
  );
}

export function grantStandingApproval(
  offer: StandingApprovalOffer,
): Promise<StandingApprovalGrantResponse> {
  return apiPost<StandingApprovalGrantResponse>(`${BASE}/grants`, offerRef(offer));
}

export function declineStandingApprovalOffer(
  offer: StandingApprovalOffer,
): Promise<StandingApprovalDeclineResponse> {
  return apiPost<StandingApprovalDeclineResponse>(`${BASE}/offers/decline`, offerRef(offer));
}

export function revokeStandingApproval(grantId: string): Promise<StandingApprovalGrantResponse> {
  return apiPost<StandingApprovalGrantResponse>(
    `${BASE}/${encodeURIComponent(grantId)}/revoke`,
    {},
  );
}

/** Human label for an action kind (`invoke:legacy_tool:web_search` → `web_search`). */
export function standingActionLabel(actionKind: string): string {
  const parts = actionKind.split(":");
  return parts[parts.length - 1] || actionKind;
}
