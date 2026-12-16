import assert from "node:assert/strict";
import test from "node:test";
import {
  checkHostedInstance,
  HOSTED_MODULE_REPRESENTATIONS,
  isHostedRepresentation,
  representationLabel,
  storedRepresentationFor,
} from "../src/lib/composition.ts";
import type { HomeProjectionItem, HomeProjectionSection, HomeRegion } from "../src/lib/home.ts";
import {
  buildInspectionSummary,
  canonicalHrefForBinding,
  clearConfigDraft,
  isEscapeKey,
  isGoalViewData,
  nextOverlayOnEscape,
  resolveInstanceTruthfulStatus,
  toggleOverlayMode,
  updateDraftMap,
  visibleSectionItems,
  widgetStatusLabel,
} from "../src/lib/widgetModes.ts";

function makeRegion(overrides: Partial<HomeRegion> = {}): HomeRegion {
  return {
    id: "wi-goal-1",
    kind: "goals",
    pinned: false,
    position: 0,
    size: "1",
    resource_type: "none",
    resource_id: null,
    reason: null,
    module: "goal-list",
    module_version: "1.0.0",
    representation: "compact",
    config: { limit: 2, only_active: false },
    ...overrides,
  };
}

function makeItem(index: number): HomeProjectionItem {
  return {
    resource_type: "goal",
    resource_id: `goal-${index}`,
    title: `Goal ${index}`,
    href: `/goals?goal=goal-${index}`,
    updated_at: "2026-12-15T10:00:00Z",
  };
}

test("hosted representations include compact, expanded, and inspector while unsupported modes fail closed", () => {
  assert.deepEqual([...HOSTED_MODULE_REPRESENTATIONS], ["compact", "expanded", "inspector"]);
  assert.equal(isHostedRepresentation("compact"), true);
  assert.equal(isHostedRepresentation("expanded"), true);
  assert.equal(isHostedRepresentation("inspector"), true);
  assert.equal(isHostedRepresentation("dialog"), false);
  assert.equal(isHostedRepresentation("editor"), false);
  assert.equal(isHostedRepresentation(null), false);

  assert.equal(representationLabel("compact"), "Compact");
  assert.equal(representationLabel("expanded"), "Expanded");
  assert.equal(representationLabel("inspector"), "Inspector");

  for (const rep of HOSTED_MODULE_REPRESENTATIONS) {
    assert.deepEqual(checkHostedInstance(makeRegion({ representation: rep })), { hosted: true });
    assert.equal(storedRepresentationFor(makeRegion({ representation: rep })), rep);
  }

  const unsupported = checkHostedInstance(makeRegion({ representation: "dialog" }));
  assert.equal(unsupported.hosted, false);
  if (!unsupported.hosted) {
    assert.match(unsupported.reason, /does not support representation dialog/);
  }
  assert.equal(storedRepresentationFor(makeRegion({ representation: "dialog" })), "compact");
});

test("visibleSectionItems respects compact limit and surfaces full projection in expanded/inspector", () => {
  const items = [makeItem(1), makeItem(2), makeItem(3), makeItem(4)];
  assert.equal(visibleSectionItems(items, { limit: 2 }, "compact").length, 2);
  assert.equal(visibleSectionItems(items, { limit: 2 }, "expanded").length, 4);
  assert.equal(visibleSectionItems(items, { limit: 2 }, "inspector").length, 4);
  assert.equal(visibleSectionItems(items, undefined, "compact").length, 4);
});

test("resolveInstanceTruthfulStatus reports honest states for bound and unbound widgets", () => {
  const boundGoal = makeRegion({
    module: "goal-card",
    resource_type: "goal",
    resource_id: "goal-1",
  });

  // Loading before snapshot arrives
  assert.equal(resolveInstanceTruthfulStatus(boundGoal, null, null).status, "loading");

  // Offline fetch failure
  const offline = resolveInstanceTruthfulStatus(boundGoal, null, {
    binding: "goal:goal-1",
    failed: "Network unreachable",
  });
  assert.equal(offline.status, "offline");
  assert.equal(offline.reason, "Network unreachable");

  // Denied canonical read
  const denied = resolveInstanceTruthfulStatus(boundGoal, null, {
    binding: "goal:goal-1",
    data: {
      instance_id: "wi-goal-1",
      workspace_id: "ws-1",
      resource_type: "goal",
      resource_id: "goal-1",
      status: "denied",
      reason: "missing or not visible to this caller",
      data: null,
    },
  });
  assert.equal(denied.status, "denied");
  assert.equal(denied.reason, "missing or not visible to this caller");

  // Unavailable section projection
  const unavailableSection: HomeProjectionSection = {
    kind: "goals",
    status: "unavailable",
    items: [],
    reason: "Goal store offline",
  };
  const unavailable = resolveInstanceTruthfulStatus(makeRegion(), unavailableSection, null);
  assert.equal(unavailable.status, "unavailable");
  assert.equal(unavailable.reason, "Goal store offline");

  // Empty note vs populated note
  assert.equal(
    resolveInstanceTruthfulStatus(makeRegion({ kind: "note", module: "note", config: { text: "" } }), null, null).status,
    "empty",
  );
  assert.equal(
    resolveInstanceTruthfulStatus(makeRegion({ kind: "note", module: "note", config: { text: "hello" } }), null, null).status,
    "ok",
  );

  // Every status label resolves cleanly
  assert.equal(widgetStatusLabel("ok"), "Live");
  assert.equal(widgetStatusLabel("denied"), "Not visible");
  assert.equal(widgetStatusLabel("offline"), "Offline");
});

test("buildInspectionSummary preserves canonical goal view, selected item, and unsaved draft metadata", () => {
  const goalRegion = makeRegion({
    id: "wi-goal-card",
    module: "goal-card",
    representation: "expanded",
    pinned: true,
    resource_type: "goal",
    resource_id: "goal-9",
    config: { show_runs: true },
  });
  const goalPayload = {
    goal_id: "goal-9",
    workspace_id: "ws-1",
    project_id: "proj-1",
    desired_state: "Ship expanded widget mode",
    goal_state: "active",
    goal_state_source: "recorded",
    goal_revision_seen: "2",
    goal_revisions: ["2"],
    accountable_agent_id: null,
    success_condition: null,
    stop_condition: null,
    success_conditions: [],
    stop_conditions: [],
    parent_goal_id: null,
    execution_disposition: "evidence_settled",
    blocker: null,
    selected_graphs: [],
    unmatched_pipelines: [],
    subgoals: [],
    run_count: 1,
    runs: [
      {
        run_id: "run-99",
        canonical_run_id: "run-99",
        dag_id: "dag-1",
        status: "completed",
        goal_revision: "2",
        graph_id: "graph-1",
        graph_name: "Plan",
        started_at: null,
        finished_at: null,
        error: null,
        parent_run_id: null,
        parent_node_run_id: null,
        actor_principal_id: null,
        persona_id: null,
        provenance: {},
      },
    ],
  };

  assert.equal(isGoalViewData(goalPayload), true);
  assert.equal(isGoalViewData({ goal_id: "missing-runs" }), false);

  const goalSummary = buildInspectionSummary(
    goalRegion,
    null,
    {
      binding: "goal:goal-9",
      data: {
        instance_id: "wi-goal-card",
        workspace_id: "ws-1",
        resource_type: "goal",
        resource_id: "goal-9",
        status: "ok",
        reason: null,
        data: goalPayload,
      },
    },
    { configDraft: { show_runs: false } },
  );

  assert.equal(goalSummary.status, "ok");
  assert.equal(goalSummary.storedRepresentation, "expanded");
  assert.equal(goalSummary.canonicalHref, "/goals?goal=goal-9");
  assert.equal(goalSummary.hasUnsavedDraft, true);
  assert.notEqual(goalSummary.goalView, null);
  assert.equal(goalSummary.goalView?.goal_id, "goal-9");

  // Unbound section with selected item preserves item reference in Inspector
  const listRegion = makeRegion({ id: "wi-list", module: "goal-list" });
  const section: HomeProjectionSection = {
    kind: "goals",
    status: "ok",
    items: [makeItem(1), makeItem(2)],
  };
  const listSummary = buildInspectionSummary(listRegion, section, null, {
    selectedItemKey: "goal:goal-2",
  });
  assert.equal(listSummary.resourceType, "goal");
  assert.equal(listSummary.resourceId, "goal-2");
  assert.equal(listSummary.canonicalHref, "/goals?goal=goal-2");
  assert.equal(listSummary.selectedItem?.title, "Goal 2");

  // Canonical href helper returns null for unknown/none
  assert.equal(canonicalHrefForBinding("none", null), null);
  assert.equal(canonicalHrefForBinding("unknown_type", "id-1"), null);
  assert.equal(canonicalHrefForBinding("backlog_item", "bi 1"), "/backlog?item=bi%201");
});

test("overlay state transitions, Escape dismissal, and draft persistence across mode switches", () => {
  let overlay = toggleOverlayMode(null, "wi-1", "expanded");
  assert.deepEqual(overlay, { instanceId: "wi-1", mode: "expanded" });

  // Direct Expanded -> Inspector switch
  overlay = toggleOverlayMode(overlay, "wi-1", "inspector");
  assert.deepEqual(overlay, { instanceId: "wi-1", mode: "inspector" });

  // Clicking Inspector again toggles it closed
  assert.equal(toggleOverlayMode(overlay, "wi-1", "inspector"), null);

  // Escape always closes the active overlay
  assert.equal(isEscapeKey("Escape"), true);
  assert.equal(isEscapeKey("Enter"), false);
  assert.equal(nextOverlayOnEscape(overlay), null);

  // Draft map preserves both config draft and selected item, and clearing config keeps selection
  let drafts = updateDraftMap({}, "wi-1", { selectedItemKey: "goal:goal-1" });
  drafts = updateDraftMap(drafts, "wi-1", { configDraft: { limit: 12 } });
  assert.deepEqual(drafts["wi-1"], {
    selectedItemKey: "goal:goal-1",
    configDraft: { limit: 12 },
  });

  drafts = clearConfigDraft(drafts, "wi-1");
  assert.deepEqual(drafts["wi-1"], { selectedItemKey: "goal:goal-1" });
});

test("canonical detail extraction covers backlog_item, run, and truthful unsupported/unavailable states", () => {
  const backlogRegion = makeRegion({
    id: "wi-backlog-1",
    kind: "backlog",
    module: "backlog-card",
    resource_type: "backlog_item",
    resource_id: "item-42",
    config: { show_dependencies: true },
  });
  const backlogSummary = buildInspectionSummary(backlogRegion, null, {
    binding: "backlog_item:item-42",
    data: {
      instance_id: "wi-backlog-1",
      workspace_id: "ws-1",
      resource_type: "backlog_item",
      resource_id: "item-42",
      status: "ok",
      reason: null,
      data: {
        item: {
          id: "item-42",
          title: "Wire inspector drawer",
          status: "in_progress",
          priority: 1,
          updated_at: "2026-12-15T12:00:00Z",
        },
        dependencies: ["item-41"],
      },
    },
  });
  assert.equal(backlogSummary.status, "ok");
  assert.equal(backlogSummary.canonicalHref, "/backlog?item=item-42");
  assert.deepEqual(
    backlogSummary.detailFields.map((f) => [f.label, f.value]),
    [
      ["Item ID", "item-42"],
      ["Title", "Wire inspector drawer"],
      ["Status", "in_progress"],
      ["Priority", "1"],
      ["Updated", "2026-12-15T12:00:00Z"],
      ["Dependencies", "1"],
    ],
  );

  const runRegion = makeRegion({
    id: "wi-run-1",
    kind: "runs",
    module: "run-card",
    resource_type: "run",
    resource_id: "run-7",
    config: {},
  });
  const runSummary = buildInspectionSummary(runRegion, null, {
    binding: "run:run-7",
    data: {
      instance_id: "wi-run-1",
      workspace_id: "ws-1",
      resource_type: "run",
      resource_id: "run-7",
      status: "ok",
      reason: null,
      data: {
        run_id: "run-7",
        dag_id: "build-pipeline",
        status: "failed",
        error: "exit code 1",
      },
    },
  });
  assert.equal(runSummary.status, "ok");
  assert.equal(runSummary.canonicalHref, "/dag-runs?run=run-7");
  assert.deepEqual(
    runSummary.detailFields.map((f) => [f.label, f.value]),
    [
      ["Run ID", "run-7"],
      ["DAG", "build-pipeline"],
      ["Status", "failed"],
      ["Error", "exit code 1"],
    ],
  );

  // Unsupported and unavailable bound states stay truthful and yield empty detail fields
  const unsupported = buildInspectionSummary(runRegion, null, {
    binding: "run:run-7",
    data: {
      instance_id: "wi-run-1",
      workspace_id: "ws-1",
      resource_type: "run",
      resource_id: "run-7",
      status: "unsupported",
      reason: "no compact read yet",
      data: null,
    },
  });
  assert.equal(unsupported.status, "unsupported");
  assert.equal(unsupported.statusReason, "no compact read yet");
  assert.deepEqual(unsupported.detailFields, []);

  // Switching overlay from one widget instance to another preserves independent drafts
  let overlay = toggleOverlayMode(null, "wi-a", "expanded");
  overlay = toggleOverlayMode(overlay, "wi-b", "inspector");
  assert.deepEqual(overlay, { instanceId: "wi-b", mode: "inspector" });
  assert.equal(isEscapeKey("Esc"), true);
});
