// GitHub `issue -> PR -> checks` worksurface widget (#2808).
//
// Renders the three governed first-party GitHub representations inside
// CompositionRenderer (`github-issues`, `github-change-inspector`,
// `github-checks`). Uses Greenhouse design tokens from `workspace-tokens.css`,
// surfaces honest degraded/unconfigured states, never fabricates passing
// checks, separates provider truth from local Goal/Run truth, and treats all
// GitHub text/patches as untrusted plain text.

import { useCallback, useEffect, useState } from "react";
import { ApiError, apiGet } from "../lib/api";
import { type CompositionScope, type WidgetData, widgetDataPath } from "../lib/composition";
import { type GitHubCheckRun, type GitHubLinkedPR, type GitHubStatusTone, type GitHubWorksurfaceModuleId, type GitHubWorksurfaceProjection, checksStatusLabel, checksStatusTone, degradedHeadline, fetchProjectGitHubWorksurface, formatShortSha, isTrustedGitHubHref } from "../lib/githubWorksurface";
import type { HomeRegion } from "../lib/home";

const monoChipStyle = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-xs, 12px)",
  padding: "2px 8px",
  borderRadius: "var(--radius-pill, 9999px)",
  display: "inline-flex",
  alignItems: "center",
  gap: 4,
} as const;

const pillButtonStyle = {
  fontFamily: "var(--font-body)",
  fontSize: "var(--text-xs, 12px)",
  padding: "4px 10px",
  borderRadius: "var(--radius-sm, 12px)",
  border: "1px solid var(--border-soft)",
  background: "var(--surface)",
  color: "var(--fg)",
  cursor: "pointer",
} as const;

function toneColors(tone: GitHubStatusTone): { background: string; color: string; border: string } {
  switch (tone) {
    case "success":
      return {
        background: "var(--success-soft)",
        color: "var(--success)",
        border: "1px solid var(--success)",
      };
    case "danger":
      return {
        background: "var(--danger-soft)",
        color: "var(--danger)",
        border: "1px solid var(--danger)",
      };
    case "warn":
      return {
        background: "var(--warn-soft)",
        color: "var(--warn)",
        border: "1px solid var(--warn)",
      };
    case "neutral":
      return {
        background: "var(--face-empty-bg, var(--glass))",
        color: "var(--face-empty-fg, var(--muted))",
        border: "1px solid var(--border-soft)",
      };
    default: {
      const _exhaustive: never = tone;
      return _exhaustive;
    }
  }
}

function checkRunTone(run: GitHubCheckRun): GitHubStatusTone {
  if (run.conclusion === "success") return "success";
  if (
    run.conclusion === "failure" ||
    run.conclusion === "timed_out" ||
    run.conclusion === "action_required"
  ) {
    return "danger";
  }
  if (
    run.status === "queued" ||
    run.status === "in_progress" ||
    run.status === "pending" ||
    run.conclusion === null ||
    run.conclusion === "cancelled"
  ) {
    return "warn";
  }
  return "neutral";
}

function DegradedNotice({
  projection,
  onRetry,
}: {
  projection: GitHubWorksurfaceProjection;
  onRetry: () => void;
}) {
  const isAuthOrConfig =
    projection.status === "unconfigured" ||
    projection.status === "unbound_source" ||
    projection.status === "disconnected_credential" ||
    projection.status === "restricted_object";
  return (
    <div
      data-testid={`github-worksurface-${projection.status}`}
      role={isAuthOrConfig ? "status" : "alert"}
      style={{
        padding: "10px 12px",
        borderRadius: "var(--radius-sm, 12px)",
        background: isAuthOrConfig ? "var(--face-denied-bg)" : "var(--face-error-bg)",
        color: isAuthOrConfig ? "var(--face-denied-fg)" : "var(--face-error-fg)",
        border: isAuthOrConfig
          ? "1px solid var(--border-soft)"
          : "1px solid var(--face-error-border)",
        fontSize: "var(--text-sm, 13px)",
        display: "grid",
        gap: 6,
      }}
    >
      <strong>{degradedHeadline(projection.status)}</strong>
      <p style={{ margin: 0 }}>{projection.reason ?? "GitHub data is currently unavailable."}</p>
      {projection.retry_after_seconds != null && (
        <span style={{ fontFamily: "var(--font-mono)", fontSize: "var(--text-xs, 12px)" }}>
          Retry after {projection.retry_after_seconds}s
          {projection.rate_limit_reset_at ? ` (resets ${projection.rate_limit_reset_at})` : ""}
        </span>
      )}
      <div>
        <button type="button" style={pillButtonStyle} onClick={onRetry}>
          Refresh
        </button>
      </div>
    </div>
  );
}

function ProviderMetaBar({
  projection,
  refreshing,
  onRefresh,
}: {
  projection: GitHubWorksurfaceProjection;
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const verifiedTime = projection.observed_at
    ? new Date(projection.observed_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : "—";
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        gap: 8,
        flexWrap: "wrap",
        fontSize: "var(--text-xs, 12px)",
        color: "var(--meta)",
        borderBottom: "1px solid var(--border-soft)",
        paddingBottom: 6,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
        <span
          style={{
            ...monoChipStyle,
            background: "var(--accent-soft)",
            color: "var(--accent)",
          }}
          data-testid="github-provider-truth"
        >
          GitHub provider truth
        </span>
        {projection.binding && (
          <span style={{ fontFamily: "var(--font-mono)", color: "var(--fg-2)" }}>
            {projection.binding.repo_full_name}
          </span>
        )}
        {projection.stale && (
          <span
            data-testid="github-stale-badge"
            style={{
              ...monoChipStyle,
              background: "var(--warn-soft)",
              color: "var(--warn)",
            }}
          >
            Stale cached data
          </span>
        )}
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
        <span>Last verified {verifiedTime}</span>
        <button
          type="button"
          style={pillButtonStyle}
          disabled={refreshing}
          onClick={onRefresh}
        >
          {refreshing ? "Refreshing…" : "Refresh"}
        </button>
      </div>
    </div>
  );
}

function IssuesView({
  projection,
  selectedIssueNumber,
  issueState,
  onSelectIssue,
  onChangeState,
  onNextPage,
}: {
  projection: GitHubWorksurfaceProjection;
  selectedIssueNumber: number | null;
  issueState: "open" | "closed" | "all";
  onSelectIssue: (num: number) => void;
  onChangeState: (next: "open" | "closed" | "all") => void;
  onNextPage: () => void;
}) {
  return (
    <div style={{ display: "grid", gap: 8 }} data-testid="github-issues-view">
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        {(["open", "closed", "all"] as const).map((st) => (
          <button
            key={st}
            type="button"
            aria-pressed={issueState === st}
            style={{
              ...pillButtonStyle,
              background: issueState === st ? "var(--accent)" : "var(--surface)",
              color: issueState === st ? "var(--accent-on)" : "var(--fg)",
            }}
            onClick={() => onChangeState(st)}
          >
            {st}
          </button>
        ))}
      </div>
      {projection.issues.length === 0 ? (
        <p style={{ margin: 0, color: "var(--muted)", fontSize: "var(--text-sm, 13px)" }} data-testid="github-issues-empty">
          No {issueState} issues in {projection.binding?.repo_full_name ?? "this repository"}.
        </p>
      ) : (
        <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
          {projection.issues.map((issue) => {
            const active = selectedIssueNumber === issue.number;
            return (
              <li key={issue.number}>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    padding: "6px 8px",
                    borderRadius: "var(--radius-sm, 12px)",
                    border: active ? "1px solid var(--accent)" : "1px solid var(--border-soft)",
                    background: active ? "var(--accent-soft)" : "var(--surface)",
                  }}
                >
                  <button
                    type="button"
                    aria-pressed={active}
                    onClick={() => onSelectIssue(issue.number)}
                    style={{
                      flex: 1,
                      textAlign: "left",
                      background: "transparent",
                      border: "none",
                      padding: 0,
                      cursor: "pointer",
                      color: "var(--fg)",
                      fontSize: "var(--text-sm, 13px)",
                    }}
                  >
                    <span style={{ fontFamily: "var(--font-mono)", color: "var(--meta)", marginRight: 6 }}>
                      #{issue.number}
                    </span>
                    {issue.title}
                  </button>
                  {isTrustedGitHubHref(issue.web_url) && (
                    <a
                      href={issue.web_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      style={{ fontSize: "var(--text-xs, 12px)", color: "var(--accent)" }}
                    >
                      GitHub ↗
                    </a>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      {projection.pagination.next_cursor && (
        <div>
          <button type="button" style={pillButtonStyle} onClick={onNextPage}>
            Next page ({projection.pagination.next_cursor})
          </button>
        </div>
      )}
    </div>
  );
}

function ChangeInspectorView({
  projection,
  selectedPr,
  tab,
  showHeuristic,
  onSelectPr,
  onChangeTab,
}: {
  projection: GitHubWorksurfaceProjection;
  selectedPr: GitHubLinkedPR | null;
  tab: "files" | "diff" | "why";
  showHeuristic: boolean;
  onSelectPr: (num: number) => void;
  onChangeTab: (next: "files" | "diff" | "why") => void;
}) {
  const visiblePrs = showHeuristic
    ? projection.linked_prs
    : projection.linked_prs.filter((pr) => pr.linkage_kind === "explicit");

  if (visiblePrs.length === 0) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: "var(--text-sm, 13px)" }} data-testid="github-no-linked-prs">
        No linked pull requests found for{" "}
        {projection.selected_issue ? `issue #${projection.selected_issue.number}` : "the current selection"}.
      </p>
    );
  }

  const activePr =
    (selectedPr && visiblePrs.find((p) => p.number === selectedPr.number)) ?? visiblePrs[0];

  return (
    <div style={{ display: "grid", gap: 8 }} data-testid="github-change-inspector-view">
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        {visiblePrs.map((pr) => (
          <button
            key={pr.number}
            type="button"
            aria-pressed={activePr.number === pr.number}
            onClick={() => onSelectPr(pr.number)}
            style={{
              ...pillButtonStyle,
              background: activePr.number === pr.number ? "var(--accent)" : "var(--surface)",
              color: activePr.number === pr.number ? "var(--accent-on)" : "var(--fg)",
            }}
          >
            #{pr.number} · {pr.state}
            {pr.merged ? " (merged)" : ""}
          </button>
        ))}
      </div>

      <div
        style={{
          padding: "8px 10px",
          borderRadius: "var(--radius-sm, 12px)",
          border: "1px solid var(--border-soft)",
          background: "var(--surface)",
          display: "grid",
          gap: 6,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
          <strong style={{ fontSize: "var(--text-sm, 13px)", color: "var(--fg)" }}>
            PR #{activePr.number}: {activePr.title}
          </strong>
          {isTrustedGitHubHref(activePr.web_url) && (
            <a
              href={activePr.web_url}
              target="_blank"
              rel="noopener noreferrer"
              style={{ fontSize: "var(--text-xs, 12px)", color: "var(--accent)" }}
            >
              Open PR ↗
            </a>
          )}
        </div>

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
          <span
            data-testid={`github-linkage-${activePr.linkage_kind}`}
            style={{
              ...monoChipStyle,
              background: activePr.linkage_kind === "explicit" ? "var(--success-soft)" : "var(--warn-soft)",
              color: activePr.linkage_kind === "explicit" ? "var(--success)" : "var(--warn)",
            }}
          >
            {activePr.linkage_kind === "explicit" ? "Explicit link" : "Heuristic mention"} ·{" "}
            {activePr.linkage_evidence}
          </span>
          <span
            data-testid="github-pr-sha-range"
            style={{
              ...monoChipStyle,
              background: "var(--surface-warm)",
              color: "var(--fg-2)",
              border: "1px solid var(--border-soft)",
            }}
          >
            {formatShortSha(activePr.base_sha)} → {formatShortSha(activePr.head_sha)}
          </span>
          {activePr.is_fork && (
            <span
              data-testid="github-fork-badge"
              style={{
                ...monoChipStyle,
                background: "var(--warn-soft)",
                color: "var(--warn)",
              }}
            >
              Fork PR ({activePr.head_repo_full_name})
            </span>
          )}
        </div>

        <div style={{ display: "flex", gap: 6 }} role="tablist" aria-label="Change inspector tabs">
          {(["files", "diff", "why"] as const).map((t) => (
            <button
              key={t}
              type="button"
              role="tab"
              aria-selected={tab === t}
              onClick={() => onChangeTab(t)}
              style={{
                ...pillButtonStyle,
                background: tab === t ? "var(--accent-soft)" : "var(--surface)",
                color: tab === t ? "var(--accent)" : "var(--fg-2)",
              }}
            >
              {t === "files" ? "Files" : t === "diff" ? "Diff" : "Why"}
            </button>
          ))}
        </div>

        {tab === "files" && (
          <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 4 }}>
            {activePr.changed_files.length === 0 ? (
              <li style={{ fontSize: "var(--text-xs, 12px)", color: "var(--muted)" }}>
                No changed files reported.
              </li>
            ) : (
              activePr.changed_files.map((file) => (
                <li
                  key={file.path}
                  style={{
                    fontFamily: "var(--font-mono)",
                    fontSize: "var(--text-xs, 12px)",
                    color: "var(--fg-2)",
                    display: "flex",
                    justifyContent: "space-between",
                    gap: 8,
                  }}
                >
                  <span>{file.path}</span>
                  <span>
                    +{file.additions} −{file.deletions}
                  </span>
                </li>
              ))
            )}
          </ul>
        )}

        {tab === "diff" && (
          <div style={{ display: "grid", gap: 6, maxHeight: 220, overflowY: "auto" }}>
            {activePr.changed_files.map((file) => (
              <div key={file.path}>
                <div style={{ fontFamily: "var(--font-mono)", fontSize: "var(--text-xs, 12px)", color: "var(--meta)" }}>
                  {file.path}
                </div>
                <pre
                  style={{
                    margin: "4px 0 0",
                    padding: 8,
                    borderRadius: "var(--radius-sm, 12px)",
                    background: "var(--surface-warm)",
                    border: "1px solid var(--border-soft)",
                    fontFamily: "var(--font-mono)",
                    fontSize: "var(--text-xs, 12px)",
                    whiteSpace: "pre-wrap",
                    overflowX: "auto",
                  }}
                >
                  {file.patch_excerpt || "(binary or patch omitted by GitHub)"}
                </pre>
              </div>
            ))}
          </div>
        )}

        {tab === "why" && (
          <div style={{ fontSize: "var(--text-sm, 13px)", color: "var(--fg-2)", display: "grid", gap: 4 }}>
            <div>
              Linkage provenance: <strong>{activePr.linkage_kind}</strong> ({activePr.linkage_evidence})
            </div>
            <div>
              PR state: <strong>{activePr.state}</strong>
              {activePr.merged
                ? " · merged (GitHub merge does not automatically mark local Goal/Run resolved)"
                : ""}
            </div>
            <div style={{ fontFamily: "var(--font-mono)", fontSize: "var(--text-xs, 12px)", color: "var(--meta)" }}>
              base {activePr.base_ref}@{formatShortSha(activePr.base_sha)} ← head {activePr.head_ref}@
              {formatShortSha(activePr.head_sha)}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function ChecksView({
  projection,
  onlyFailing,
  onToggleOnlyFailing,
}: {
  projection: GitHubWorksurfaceProjection;
  onlyFailing: boolean;
  onToggleOnlyFailing: () => void;
}) {
  const checks = projection.checks;
  if (!checks) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: "var(--text-sm, 13px)" }} data-testid="github-checks-unselected">
        Select a linked pull request to inspect check runs for its exact head SHA.
      </p>
    );
  }
  const summaryTone = checksStatusTone(checks.overall_state);
  const summaryColors = toneColors(summaryTone);
  const visibleChecks = onlyFailing
    ? checks.checks.filter(
        (c) =>
          c.conclusion === "failure" ||
          c.conclusion === "timed_out" ||
          c.conclusion === "action_required",
      )
    : checks.checks;

  return (
    <div style={{ display: "grid", gap: 8 }} data-testid="github-checks-view">
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
          <span
            data-testid={`github-checks-overall-${checks.overall_state}`}
            style={{ ...monoChipStyle, ...summaryColors }}
          >
            {checksStatusLabel(checks)}
          </span>
          <span
            data-testid="github-checks-head-sha"
            style={{
              ...monoChipStyle,
              background: "var(--surface-warm)",
              color: "var(--fg-2)",
              border: "1px solid var(--border-soft)",
            }}
          >
            head {formatShortSha(checks.head_sha)}
          </span>
        </div>
        <button
          type="button"
          aria-pressed={onlyFailing}
          style={pillButtonStyle}
          onClick={onToggleOnlyFailing}
        >
          {onlyFailing ? "Showing failing only" : "Filter failing"}
        </button>
      </div>

      {visibleChecks.length === 0 ? (
        <p style={{ margin: 0, color: "var(--muted)", fontSize: "var(--text-sm, 13px)" }} data-testid="github-checks-empty">
          {checks.overall_state === "no_checks"
            ? "No check runs have been reported for this head commit (not treated as passing)."
            : onlyFailing
              ? "No failing checks on this head."
              : "No check runs to display."}
        </p>
      ) : (
        <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
          {visibleChecks.map((run) => {
            const colors = toneColors(checkRunTone(run));
            return (
              <li
                key={run.check_run_id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 8,
                  padding: "6px 8px",
                  borderRadius: "var(--radius-sm, 12px)",
                  border: "1px solid var(--border-soft)",
                  background: "var(--surface)",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <span style={{ ...monoChipStyle, ...colors }}>
                    {run.conclusion ?? run.status}
                  </span>
                  <span style={{ fontSize: "var(--text-sm, 13px)", color: "var(--fg)" }}>
                    {run.name}
                  </span>
                </div>
                {isTrustedGitHubHref(run.web_url) && (
                  <a
                    href={run.web_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    style={{ fontSize: "var(--text-xs, 12px)", color: "var(--accent)" }}
                  >
                    Open job ↗
                  </a>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export function GitHubWorksurfaceWidget({
  scope,
  region,
  moduleId,
}: {
  scope: CompositionScope;
  region: HomeRegion;
  moduleId: GitHubWorksurfaceModuleId;
}) {
  const configKey = JSON.stringify(region.config ?? {});
  const configState =
    region.config?.state === "closed" || region.config?.state === "all" ? region.config.state : "open";
  const configTab =
    region.config?.tab === "diff" || region.config?.tab === "why" ? region.config.tab : "files";
  const configIssue =
    typeof region.config?.selected_issue === "number"
      ? region.config.selected_issue
      : typeof region.config?.issue_number === "number"
        ? region.config.issue_number
        : null;
  const configPr = typeof region.config?.pr_number === "number" ? region.config.pr_number : null;
  const configOnlyFailing = Boolean(region.config?.only_failing);

  const [projection, setProjection] = useState<GitHubWorksurfaceProjection | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issueState, setIssueState] = useState<"open" | "closed" | "all">(configState);
  const [page, setPage] = useState(1);
  const [selectedIssue, setSelectedIssue] = useState<number | null>(configIssue);
  const [selectedPrNumber, setSelectedPrNumber] = useState<number | null>(configPr);
  const [tab, setTab] = useState<"files" | "diff" | "why">(configTab);
  const [onlyFailing, setOnlyFailing] = useState<boolean>(configOnlyFailing);

  // Synchronize local selection/filter state whenever an adaptive or manual
  // reconfiguration updates region.config on a reused region ID.
  useEffect(() => {
    setIssueState(configState);
    setTab(configTab);
    setSelectedIssue(configIssue);
    setSelectedPrNumber(configPr);
    setOnlyFailing(configOnlyFailing);
    setPage(1);
  }, [region.id, configKey, configState, configTab, configIssue, configPr, configOnlyFailing]);

  const loadInitialFromWidgetData = useCallback(async () => {
    if (scope.host !== "project" || !scope.projectId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const response = await apiGet<WidgetData>(widgetDataPath(scope, region.id));
      const payload = response.data as GitHubWorksurfaceProjection | null;
      if (payload && payload.provider_truth === "github") {
        setProjection(payload);
        setSelectedIssue(configIssue ?? payload.selected_issue?.number ?? null);
        setSelectedPrNumber(configPr ?? payload.selected_pr?.number ?? null);
      } else {
        setError(response.reason || "GitHub widget data is unavailable.");
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load GitHub worksurface data.");
    } finally {
      setLoading(false);
    }
  }, [scope, region.id, configKey, configIssue, configPr]);

  const queryLive = useCallback(
    async (opts: {
      nextState?: "open" | "closed" | "all";
      nextPage?: number;
      nextIssue?: number | null;
      nextPr?: number | null;
      nextOnlyFailing?: boolean;
      forceRefresh?: boolean;
    }) => {
      if (scope.host !== "project" || !scope.projectId) return;
      setRefreshing(true);
      setError(null);
      try {
        const next = await fetchProjectGitHubWorksurface(scope.workspaceId, scope.projectId, {
          state: opts.nextState ?? issueState,
          page: opts.nextPage ?? page,
          per_page: typeof region.config?.limit === "number" ? region.config.limit : 10,
          issue_number: opts.nextIssue !== undefined ? opts.nextIssue : selectedIssue,
          pr_number: opts.nextPr !== undefined ? opts.nextPr : selectedPrNumber,
          only_failing: opts.nextOnlyFailing !== undefined ? opts.nextOnlyFailing : onlyFailing,
          force_refresh: opts.forceRefresh ?? false,
        });
        setProjection(next);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Could not refresh GitHub worksurface.");
      } finally {
        setRefreshing(false);
      }
    },
    [scope.host, scope.workspaceId, scope.projectId, issueState, page, region.config, selectedIssue, selectedPrNumber, onlyFailing],
  );

  useEffect(() => {
    const timer = setTimeout(() => void loadInitialFromWidgetData(), 0);
    return () => clearTimeout(timer);
  }, [loadInitialFromWidgetData]);

  if (scope.host !== "project" || !scope.projectId) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: "var(--text-sm, 13px)" }} data-testid="github-project-scope-required">
        Open a Project to bind an authorized GitHub repository and inspect live issues, linked PRs, and checks.
      </p>
    );
  }

  if (loading) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: "var(--text-sm, 13px)" }} data-testid="github-worksurface-loading">
        Loading GitHub worksurface…
      </p>
    );
  }

  if (error) {
    return (
      <div role="alert" style={{ color: "var(--face-error-fg)", fontSize: "var(--text-sm, 13px)", display: "grid", gap: 6 }}>
        <p style={{ margin: 0 }}>{error}</p>
        <div>
          <button type="button" style={pillButtonStyle} onClick={() => void loadInitialFromWidgetData()}>
            Retry
          </button>
        </div>
      </div>
    );
  }

  if (!projection) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: "var(--text-sm, 13px)" }}>
        GitHub worksurface projection is not available.
      </p>
    );
  }

  const isDegraded =
    projection.status !== "ok" && projection.status !== "empty";

  const matchedPr =
    selectedPrNumber === null
      ? null
      : (projection.linked_prs.find((p) => p.number === selectedPrNumber) ?? null);
  const activePr = matchedPr ?? projection.selected_pr;

  return (
    <div style={{ display: "grid", gap: 8 }} data-testid={`github-widget-${moduleId}`}>
      <ProviderMetaBar
        projection={projection}
        refreshing={refreshing}
        onRefresh={() => void queryLive({ forceRefresh: true })}
      />

      {projection.stale && projection.reason && (
        <p style={{ margin: 0, fontSize: "var(--text-xs, 12px)", color: "var(--warn)" }}>
          {projection.reason}
        </p>
      )}

      {isDegraded ? (
        <DegradedNotice
          projection={projection}
          onRetry={() => void queryLive({ forceRefresh: true })}
        />
      ) : moduleId === "github-issues" ? (
        <IssuesView
          projection={projection}
          selectedIssueNumber={selectedIssue ?? projection.selected_issue?.number ?? null}
          issueState={issueState}
          onSelectIssue={(num) => {
            setSelectedIssue(num);
            void queryLive({ nextIssue: num, nextPr: null });
          }}
          onChangeState={(next) => {
            setIssueState(next);
            setPage(1);
            void queryLive({ nextState: next, nextPage: 1 });
          }}
          onNextPage={() => {
            const nextPage = page + 1;
            setPage(nextPage);
            void queryLive({ nextPage });
          }}
        />
      ) : moduleId === "github-change-inspector" ? (
        <ChangeInspectorView
          projection={projection}
          selectedPr={activePr}
          tab={tab}
          showHeuristic={region.config?.show_heuristic_links !== false}
          onSelectPr={(num) => {
            setSelectedPrNumber(num);
            void queryLive({ nextPr: num });
          }}
          onChangeTab={setTab}
        />
      ) : (
        <ChecksView
          projection={projection}
          onlyFailing={onlyFailing}
          onToggleOnlyFailing={() => {
            const next = !onlyFailing;
            setOnlyFailing(next);
            void queryLive({ nextOnlyFailing: next });
          }}
        />
      )}
    </div>
  );
}
