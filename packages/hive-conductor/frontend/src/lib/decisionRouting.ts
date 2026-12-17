import { apiGet, apiPost } from "./api";

export type DecisionStagingSnapshot = {
  model_id: string;
  reason: string;
  propensity: number;
  preference_multiplier: number;
  shadow_mode: boolean;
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