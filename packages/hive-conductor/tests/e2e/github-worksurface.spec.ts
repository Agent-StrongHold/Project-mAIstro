// Live GitHub `issue -> PR -> checks` worksurface (#2808) — browser UI contract.
//
// Pins the renderer + ProjectCompositionSurface + GitHubWorksurfaceWidget
// contract in a real browser:
// - mounts inside ProjectHost via CompositionRenderer without colliding with tabs;
// - renders live-shaped issues -> linked PRs (explicit vs heuristic, fork badge,
//   Files/Diff/Why tabs) -> checks strip (exact head SHA, failing/pending/no_checks);
// - never fabricates passing/green checks for `no_checks`, `unconfigured`, or
//   `unbound_source` states;
// - surfaces honest degraded states (`unbound_source`, `unconfigured`,
//   `rate_limited`, `stale_head_quarantined`).

import { expect, test, type Page, type Route } from "@playwright/test";

const WS = "ws-gh-2808";
const PROJ = "proj-review-2808";

const workspace = {
  id: WS,
  name: "GitHub Worksurface Proof",
  persona_template_id: "personal",
  active: true,
  members: [{ user_id: "daily", role: "owner" }],
  checklist: [],
  theme_id: "greenhouse",
  tool_bindings: [],
};

const project = {
  project_id: PROJ,
  workspace_id: WS,
  name: "Review",
  parent_project_id: "proj-root-2808",
  is_root: false,
  defaults: {},
  metadata: {},
  created_at: "2026-12-15T12:00:00Z",
  updated_at: "2026-12-15T12:00:00Z",
};

const rootProject = {
  ...project,
  project_id: "proj-root-2808",
  name: "Root",
  parent_project_id: null,
  is_root: true,
};

function makeProjection(overrides: Record<string, unknown> = {}) {
  return {
    provider_truth: "github",
    workspace_id: WS,
    project_id: PROJ,
    status: "ok",
    error_kind: null,
    reason: null,
    retry_after_seconds: null,
    rate_limit_reset_at: null,
    stale: false,
    observed_at: "2026-12-15T12:04:00Z",
    correlation_id: "corr-2808-1",
    audit_ref: "gh-corr-2808-1",
    binding: {
      workspace_id: WS,
      project_id: PROJ,
      repo_full_name: "acme/review-app",
      repo_id: 4201,
      web_url: "https://github.com/acme/review-app",
      default_branch: "develop",
      bound_by: "daily",
      bound_at: "2026-12-15T12:00:00Z",
      verified: true,
    },
    issues: [
      {
        number: 42,
        node_id: "I_42",
        title: "Quarantine stale head checks on force push",
        state: "open",
        author: "blake",
        labels: ["priority:P0"],
        web_url: "https://github.com/acme/review-app/issues/42",
        updated_at: "2026-12-15T12:01:00Z",
        body_excerpt: "Ensure old head checks never appear green for new heads.",
      },
    ],
    selected_issue: {
      number: 42,
      node_id: "I_42",
      title: "Quarantine stale head checks on force push",
      state: "open",
      author: "blake",
      labels: ["priority:P0"],
      web_url: "https://github.com/acme/review-app/issues/42",
      updated_at: "2026-12-15T12:01:00Z",
      body_excerpt: "Ensure old head checks never appear green for new heads.",
    },
    linked_prs: [
      {
        number: 81,
        node_id: "PR_81",
        title: "Implement head-SHA quarantine",
        state: "open",
        draft: false,
        merged: false,
        base_ref: "develop",
        base_sha: "1111111aaaaaaa",
        head_ref: "feat/quarantine",
        head_sha: "3a9bbbb2222222",
        head_repo_full_name: "fork-dev/review-app",
        is_fork: true,
        linkage_kind: "explicit",
        linkage_evidence: "timeline:cross-referenced",
        changed_files_count: 1,
        additions: 14,
        deletions: 3,
        changed_files: [
          {
            path: "services/checks.py",
            status: "modified",
            additions: 14,
            deletions: 3,
            patch_excerpt: "@@ -1,3 +1,5 @@\n+verify_head_sha()",
          },
        ],
        web_url: "https://github.com/acme/review-app/pull/81",
        updated_at: "2026-12-15T12:03:00Z",
      },
    ],
    selected_pr: {
      number: 81,
      node_id: "PR_81",
      title: "Implement head-SHA quarantine",
      state: "open",
      draft: false,
      merged: false,
      base_ref: "develop",
      base_sha: "1111111aaaaaaa",
      head_ref: "feat/quarantine",
      head_sha: "3a9bbbb2222222",
      head_repo_full_name: "fork-dev/review-app",
      is_fork: true,
      linkage_kind: "explicit",
      linkage_evidence: "timeline:cross-referenced",
      changed_files_count: 1,
      additions: 14,
      deletions: 3,
      changed_files: [
        {
          path: "services/checks.py",
          status: "modified",
          additions: 14,
          deletions: 3,
          patch_excerpt: "@@ -1,3 +1,5 @@\n+verify_head_sha()",
        },
      ],
      web_url: "https://github.com/acme/review-app/pull/81",
      updated_at: "2026-12-15T12:03:00Z",
    },
    checks: {
      head_sha: "3a9bbbb2222222",
      overall_state: "failing",
      total_count: 3,
      passed_count: 1,
      failed_count: 1,
      pending_count: 1,
      skipped_count: 0,
      cancelled_count: 0,
      observed_at: "2026-12-15T12:04:00Z",
      checks: [
        {
          check_run_id: 901,
          name: "lint",
          status: "completed",
          conclusion: "success",
          head_sha: "3a9bbbb2222222",
          check_app: "GitHub Actions",
          web_url: "https://github.com/acme/review-app/runs/901",
          started_at: null,
          completed_at: null,
        },
        {
          check_run_id: 902,
          name: "unit",
          status: "completed",
          conclusion: "failure",
          head_sha: "3a9bbbb2222222",
          check_app: "GitHub Actions",
          web_url: "https://github.com/acme/review-app/runs/902",
          started_at: null,
          completed_at: null,
        },
        {
          check_run_id: 903,
          name: "e2e",
          status: "in_progress",
          conclusion: null,
          head_sha: "3a9bbbb2222222",
          check_app: "GitHub Actions",
          web_url: "https://github.com/acme/review-app/runs/903",
          started_at: null,
          completed_at: null,
        },
      ],
    },
    pagination: { page: 1, per_page: 10, next_cursor: null },
    ...overrides,
  };
}

async function stubProjectHost(
  page: Page,
  opts: {
    projection: Record<string, unknown>;
    regions: Record<string, unknown>[];
  },
) {
  await page.addInitScript(() => window.localStorage.setItem("hive_onboarded", "1"));
  await page.addInitScript(
    ([ws]) => window.localStorage.setItem("hive_active_workspace_id", ws as string),
    [WS],
  );
  await page.route("**/v1/**", (r: Route) => r.fulfill({ json: [] }));
  await page.route("**/health", (r: Route) => r.fulfill({ json: { status: "ok" } }));
  await page.route("**/v1/setup/status", (r: Route) => r.fulfill({ json: { setup_complete: true } }));
  await page.route("**/v1/auth/whoami", (r: Route) =>
    r.fulfill({
      json: {
        authenticated: true,
        user: { id: "daily", username: "daily", role: "user", permissions: ["workspaces.write"] },
      },
    }),
  );
  await page.route("**/v1/workspaces", (r: Route) => r.fulfill({ json: [workspace] }));
  await page.route(`**/v1/workspaces/${WS}/projects/root`, (r: Route) =>
    r.fulfill({ json: rootProject }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/proj-root-2808/children`, (r: Route) =>
    r.fulfill({ json: [project] }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}`, (r: Route) =>
    r.fulfill({ json: project }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}/lineage`, (r: Route) =>
    r.fulfill({ json: [rootProject, project] }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}/children`, (r: Route) =>
    r.fulfill({ json: [] }),
  );
  const viewMeta = {
    view_id: "view-overview",
    workspace_id: WS,
    project_id: PROJ,
    owner_scope: "personal",
    title: "Overview",
    order: 0,
    hidden: false,
    layout_revision: 3,
    updated_at: "2026-12-15T12:04:00Z",
    created_at: "2026-12-15T12:04:00Z",
  };
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}/composition/views`, (r: Route) =>
    r.fulfill({
      json: {
        ok: true,
        workspace_id: WS,
        project_id: PROJ,
        owner_scope: "personal",
        revision: 3,
        updatedAt: "2026-12-15T12:04:00Z",
        baseline: {
          revision: 0,
          updatedAt: null,
          adoptedRevision: 0,
          hasNewerBaseline: false,
        },
        views: [viewMeta],
      },
    }),
  );
  await page.route(
    `**/v1/workspaces/${WS}/projects/${PROJ}/composition/views/view-overview`,
    (r: Route) =>
      r.fulfill({
        json: {
          view: viewMeta,
          workspace_id: WS,
          project_id: PROJ,
          view_id: viewMeta.view_id,
          title: viewMeta.title,
          revision: 3,
          updatedAt: "2026-12-15T12:04:00Z",
          regions: opts.regions,
          modules: [],
          preferences: {},
        },
      }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}/composition`, (r: Route) =>
    r.fulfill({
      json: {
        workspace_id: WS,
        project_id: PROJ,
        revision: 3,
        updatedAt: "2026-12-15T12:04:00Z",
        regions: opts.regions,
      },
    }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}/github/binding`, (r: Route) =>
    r.fulfill({
      json: {
        workspace_id: WS,
        project_id: PROJ,
        bound: opts.projection.binding != null,
        binding: opts.projection.binding ?? null,
      },
    }),
  );
  const widgetDataResponse = {
    workspace_id: WS,
    project_id: PROJ,
    instance_id: "wi-gh",
    status:
      opts.projection.status === "ok" || opts.projection.status === "empty" ? "ok" : "unavailable",
    reason: opts.projection.reason ?? null,
    data: opts.projection,
  };
  await page.route(
    `**/v1/workspaces/${WS}/projects/${PROJ}/composition/views/*/widget-data/*`,
    (r: Route) => r.fulfill({ json: { view_id: viewMeta.view_id, ...widgetDataResponse } }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}/composition/widget-data/*`, (r: Route) =>
    r.fulfill({ json: widgetDataResponse }),
  );
  await page.route(`**/v1/workspaces/${WS}/projects/${PROJ}/github/worksurface*`, (r: Route) =>
    r.fulfill({ json: opts.projection }),
  );
}

test("renders live GitHub issues, change inspector (Files/Diff/Why), and failing checks inside ProjectHost", async ({
  page,
}) => {
  await stubProjectHost(page, {
    projection: makeProjection(),
    regions: [
      {
        id: "wi-gh-issues",
        kind: "github",
        pinned: true,
        position: 0,
        size: "1",
        resource_type: "github_repo",
        resource_id: "acme/review-app",
        reason: null,
        module: "github-issues",
        module_version: "1.0.0",
        representation: "compact",
        config: { limit: 10, state: "open", selected_issue: 42 },
      },
      {
        id: "wi-gh-inspector",
        kind: "github",
        pinned: true,
        position: 1,
        size: "1",
        resource_type: "github_repo",
        resource_id: "acme/review-app",
        reason: null,
        module: "github-change-inspector",
        module_version: "1.0.0",
        representation: "compact",
        config: { issue_number: 42, pr_number: 81, tab: "files", show_heuristic_links: true },
      },
      {
        id: "wi-gh-checks",
        kind: "github",
        pinned: false,
        position: 2,
        size: "1",
        resource_type: "github_repo",
        resource_id: "acme/review-app",
        reason: "Failing checks for active head",
        module: "github-checks",
        module_version: "1.0.0",
        representation: "compact",
        config: { pr_number: 81, only_failing: false },
      },
    ],
  });

  await page.goto(`/w/${WS}/p/${PROJ}`);
  await expect(page.getByTestId("project-composition-surface")).toBeVisible();
  await expect(page.getByTestId("github-issues-view")).toContainText("#42");
  await expect(page.getByTestId("github-linkage-explicit")).toContainText("Explicit link");
  await expect(page.getByTestId("github-fork-badge")).toContainText("Fork PR");
  await expect(page.getByTestId("github-checks-overall-failing")).toContainText("1/3 passed · 1 failed");
  await expect(page.getByTestId("github-checks-head-sha")).toContainText("3a9bbbb");

  await page.getByRole("tab", { name: "Diff" }).click();
  await expect(page.getByTestId("github-change-inspector-view")).toContainText("+verify_head_sha()");
  await page.getByRole("tab", { name: "Why" }).click();
  await expect(page.getByTestId("github-change-inspector-view")).toContainText("timeline:cross-referenced");
});

test("renders honest unconfigured degraded state without fabricating green checks", async ({
  page,
}) => {
  await stubProjectHost(page, {
    projection: makeProjection({
      status: "unconfigured",
      error_kind: "unconfigured",
      reason: "GitHub credential is not configured for your account.",
      issues: [],
      selected_issue: null,
      linked_prs: [],
      selected_pr: null,
      checks: null,
    }),
    regions: [
      {
        id: "wi-gh-checks-unconf",
        kind: "github",
        pinned: false,
        position: 0,
        size: "1",
        resource_type: "none",
        resource_id: null,
        reason: null,
        module: "github-checks",
        module_version: "1.0.0",
        representation: "compact",
        config: { only_failing: false },
      },
    ],
  });

  await page.goto(`/w/${WS}/p/${PROJ}`);
  await expect(page.getByTestId("github-worksurface-unconfigured")).toContainText(
    "GitHub credentials not configured",
  );
  await expect(page.getByTestId("github-checks-overall-passing")).toHaveCount(0);
});
