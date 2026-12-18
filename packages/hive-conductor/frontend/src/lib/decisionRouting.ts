import { apiGet, apiPost } from "./api";

/**
 * What `GET /v1/workspaces/{id}/decision/staging` answers. Staging only names a
 * model the configured gateway serves, so with no discoverable catalog the
 * answer is `available: false` and carries no model id at all; `unavailable_reason`
 * is the failure class (e.g. `not_configured`, `auth`, `empty`) and `message` a
 * sanitized sentence to show.
 */
export type DecisionStagingSnapshot =
  | {
      available: true;
      model_id: string;
      reason: string;
      propensity: number;
      preference_multiplier: number;
      shadow_mode: boolean;
    }
  | {
      available: false;
      unavailable_reason: string;
      message: string;
    };

export type DecisionPreferencesSummary = {
  theta: number[];
  version: number;
  feedback_count: number;
  promoted_revision: number;
};

export function fetchDecisionStaging(workspaceId: string): Promise<DecisionStagingSnapshot> {
  return apiGet<DecisionStagingSnapshot>(`/v1/workspaces/${workspaceId}/decision/staging`);
}

export function fetchDecisionPreferences(): Promise<DecisionPreferencesSummary> {
  return apiGet<DecisionPreferencesSummary>("/v1/profile/decision-preferences");
}

export function resetDecisionPreferences(): Promise<{ ok: boolean }> {
  return apiPost<{ ok: boolean }>("/v1/profile/decision-preferences/reset", {});
}