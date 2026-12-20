/** Project-scoped GitHub `issue -> PR -> checks` worksurface client (#2808).
 *
 * All wire types live here under `src/lib/` so components and pages stay free
 * of local hand-typed response declarations (typed-client ratchet). Every HTTP
 * call rides the shared `src/lib/api.ts` helpers — never raw `fetch`.
 */

import { apiDelete, apiGet, apiPost, apiPut } from "./api";
import type { HomeRegion } from "./home";

export type GitHubWorksurfaceModuleId =
  | "github-issues"
  | "github-change-inspector"
  | "github-checks";

export type GitHubErrorKind =
  | "unconfigured"
  | "unbound_source"
  | "disconnected_credential"
  | "restricted_object"
  | "rate_limited"
  | "timeout"
  | "network_error"
  | "stale_head_quarantined";

export type GitHubWorksurfaceStatus = "ok" | "empty" | GitHubErrorKind;

export type GitHubChecksOverallState =
  | "passing"
  | "failing"
  | "pending"
  | "no_checks"
  | "cancelled"
  | "skipped"
  | "degraded";

export type ProjectGitHubBinding = {
  workspace_id: string;
  project_id: string;
  repo_full_name: string;
  repo_id: number | null;
  web_url: string;
  default_branch: string | null;
  bound_by: string;
  bound_at: string;
  verified: boolean;
};

export type ProjectGitHubBindingResponse = {
  workspace_id: string;
  project_id: string;
  bound: boolean;
  binding: ProjectGitHubBinding | null;
};

export type GitHubIssueSummary = {
  number: number;
  node_id: string;
  title: string;
  state: string;
  author: string;
  labels: string[];
  web_url: string | null;
  updated_at: string | null;
  body_excerpt: string;
};

export type GitHubChangedFile = {
  path: string;
  status: string;
  additions: number;
  deletions: number;
  patch_excerpt: string;
};

export type GitHubLinkedPR = {
  number: number;
  node_id: string;
  title: string;
  state: string;
  draft: boolean;
  merged: boolean;
  base_ref: string;
  base_sha: string;
  head_ref: string;
  head_sha: string;
  head_repo_full_name: string | null;
  is_fork: boolean;
  linkage_kind: "explicit" | "heuristic";
  linkage_evidence: string;
  changed_files_count: number;
  additions: number;
  deletions: number;
  changed_files: GitHubChangedFile[];
  web_url: string | null;
  updated_at: string | null;
};

export type GitHubCheckRun = {
  check_run_id: number;
  name: string;
  status: "queued" | "in_progress" | "completed" | "pending" | "unknown";
  conclusion:
    | "success"
    | "failure"
    | "neutral"
    | "cancelled"
    | "skipped"
    | "timed_out"
    | "action_required"
    | "stale"
    | null;
  head_sha: string;
  check_app: string | null;
  web_url: string | null;
  started_at: string | null;
  completed_at: string | null;
};

export type GitHubChecksSummary = {
  head_sha: string;
  overall_state: GitHubChecksOverallState;
  total_count: number;
  passed_count: number;
  failed_count: number;
  pending_count: number;
  skipped_count: number;
  cancelled_count: number;
  observed_at: string;
  checks: GitHubCheckRun[];
};

export type GitHubWorksurfaceProjection = {
  provider_truth: "github";
  workspace_id: string;
  project_id: string;
  status: GitHubWorksurfaceStatus;
  error_kind: GitHubErrorKind | null;
  reason: string | null;
  retry_after_seconds: number | null;
  rate_limit_reset_at: string | null;
  stale: boolean;
  observed_at: string;
  correlation_id: string;
  audit_ref: string;
  binding: ProjectGitHubBinding | null;
  issues: GitHubIssueSummary[];
  selected_issue: GitHubIssueSummary | null;
  linked_prs: GitHubLinkedPR[];
  selected_pr: GitHubLinkedPR | null;
  checks: GitHubChecksSummary | null;
  pagination: {
    page?: number;
    per_page?: number;
    next_cursor?: string | null;
  };
};

export type GitHubAdaptiveRequestResponse = {
  ok: boolean;
  module: GitHubWorksurfaceModuleId;
  instance_id: string;
  reused: boolean;
  composed: boolean;
  revision: number;
  regions: HomeRegion[];
  correlation_id: string;
  audit_ref: string;
  projection: GitHubWorksurfaceProjection;
};

export type ProjectCompositionResponse = {
  workspace_id: string;
  project_id: string;
  revision: number;
  updatedAt: string;
  regions: HomeRegion[];
};

export type GitHubWorksurfaceQuery = {
  state?: "open" | "closed" | "all";
  page?: number;
  per_page?: number;
  issue_number?: number | null;
  pr_number?: number | null;
  head_sha?: string | null;
  only_failing?: boolean;
  force_refresh?: boolean;
};

export type GitHubStatusTone = "success" | "danger" | "warn" | "neutral";

export function isGitHubWorksurfaceModule(moduleId: string): moduleId is GitHubWorksurfaceModuleId {
  return (
    moduleId === "github-issues" ||
    moduleId === "github-change-inspector" ||
    moduleId === "github-checks"
  );
}

export function isTrustedGitHubHref(url: string | null | undefined): url is string {
  if (!url) return false;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

export function formatShortSha(sha: string | null | undefined): string {
  if (!sha) return "—";
  return sha.slice(0, 7);
}

/** Exhaustive tone mapping for checks overall_state: never green unless passing. */
export function checksStatusTone(state: GitHubChecksOverallState): GitHubStatusTone {
  switch (state) {
    case "passing":
      return "success";
    case "failing":
      return "danger";
    case "pending":
    case "cancelled":
    case "degraded":
      return "warn";
    case "no_checks":
    case "skipped":
      return "neutral";
    default: {
      const _exhaustive: never = state;
      return _exhaustive;
    }
  }
}

/** Exhaustive label mapping for checks overall_state. */
export function checksStatusLabel(summary: GitHubChecksSummary): string {
  switch (summary.overall_state) {
    case "passing":
      return `${summary.passed_count}/${summary.total_count} passed`;
    case "failing":
      return `${summary.passed_count}/${summary.total_count} passed · ${summary.failed_count} failed`;
    case "pending":
      return `${summary.pending_count} pending · ${summary.passed_count}/${summary.total_count} passed`;
    case "no_checks":
      return "No checks reported for this head";
    case "cancelled":
      return `${summary.cancelled_count} cancelled`;
    case "skipped":
      return `${summary.skipped_count} skipped`;
    case "degraded":
      return "Checks degraded";
    default: {
      const _exhaustive: never = summary.overall_state;
      return _exhaustive;
    }
  }
}

/** Exhaustive status copy for degraded/unconfigured worksurface states. */
export function degradedHeadline(status: GitHubWorksurfaceStatus): string {
  switch (status) {
    case "ok":
      return "Connected";
    case "empty":
      return "No matching issues";
    case "unconfigured":
      return "GitHub credentials not configured";
    case "unbound_source":
      return "No GitHub repository bound";
    case "disconnected_credential":
      return "GitHub credential disconnected";
    case "restricted_object":
      return "Repository or object restricted";
    case "rate_limited":
      return "GitHub API rate limit reached";
    case "timeout":
      return "GitHub request timed out";
    case "network_error":
      return "GitHub upstream unreachable";
    case "stale_head_quarantined":
      return "Stale head checks quarantined";
    default: {
      const _exhaustive: never = status;
      return _exhaustive;
    }
  }
}

export function projectGitHubBindingPath(workspaceId: string, projectId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/github/binding`;
}

export function projectGitHubWorksurfacePath(
  workspaceId: string,
  projectId: string,
  query: GitHubWorksurfaceQuery = {},
): string {
  const base = `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/github/worksurface`;
  const params = new URLSearchParams();
  if (query.state) params.set("state", query.state);
  if (query.page != null) params.set("page", String(query.page));
  if (query.per_page != null) params.set("per_page", String(query.per_page));
  if (query.issue_number != null) params.set("issue_number", String(query.issue_number));
  if (query.pr_number != null) params.set("pr_number", String(query.pr_number));
  if (query.head_sha) params.set("head_sha", query.head_sha);
  if (query.only_failing) params.set("only_failing", "true");
  if (query.force_refresh) params.set("force_refresh", "true");
  const qs = params.toString();
  return qs ? `${base}?${qs}` : base;
}

export function projectGitHubAdaptiveRequestPath(workspaceId: string, projectId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/github/adaptive-request`;
}

export function projectPinPath(workspaceId: string, projectId: string, regionId: string): string {
  return `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/composition/regions/${encodeURIComponent(regionId)}/pin`;
}

export function fetchProjectComposition(
  workspaceId: string,
  projectId: string,
): Promise<ProjectCompositionResponse> {
  return apiGet<ProjectCompositionResponse>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/composition`,
  );
}

export function fetchProjectGitHubBinding(
  workspaceId: string,
  projectId: string,
): Promise<ProjectGitHubBindingResponse> {
  return apiGet<ProjectGitHubBindingResponse>(projectGitHubBindingPath(workspaceId, projectId));
}

export function bindProjectGitHubRepo(
  workspaceId: string,
  projectId: string,
  repoFullName: string,
  verifyRemote = true,
): Promise<{ ok: boolean; bound: boolean; binding: ProjectGitHubBinding }> {
  return apiPut<{ ok: boolean; bound: boolean; binding: ProjectGitHubBinding }>(
    projectGitHubBindingPath(workspaceId, projectId),
    { repo_full_name: repoFullName, verify_remote: verifyRemote },
  );
}

export function revokeProjectGitHubBinding(
  workspaceId: string,
  projectId: string,
): Promise<{ ok: boolean; revoked: boolean }> {
  return apiDelete<{ ok: boolean; revoked: boolean }>(
    projectGitHubBindingPath(workspaceId, projectId),
  );
}

export function fetchProjectGitHubWorksurface(
  workspaceId: string,
  projectId: string,
  query: GitHubWorksurfaceQuery = {},
): Promise<GitHubWorksurfaceProjection> {
  return apiGet<GitHubWorksurfaceProjection>(
    projectGitHubWorksurfacePath(workspaceId, projectId, query),
  );
}

export function submitAdaptiveGitHubRequest(
  workspaceId: string,
  projectId: string,
  body: {
    prompt: string;
    issue_number?: number | null;
    pr_number?: number | null;
    head_sha?: string | null;
  },
): Promise<GitHubAdaptiveRequestResponse> {
  return apiPost<GitHubAdaptiveRequestResponse>(
    projectGitHubAdaptiveRequestPath(workspaceId, projectId),
    body,
  );
}
