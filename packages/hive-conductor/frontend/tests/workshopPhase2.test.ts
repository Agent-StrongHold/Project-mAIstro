import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

// Minimal localStorage shim for pack install/uninstall tests.
function installStorageShim() {
  const store = new Map<string, string>();
  Object.defineProperty(globalThis, "localStorage", {
    value: {
      getItem: (key: string) => (store.has(key) ? (store.get(key) ?? null) : null),
      setItem: (key: string, val: string) => store.set(key, String(val)),
      removeItem: (key: string) => store.delete(key),
      clear: () => store.clear(),
    },
    configurable: true,
    writable: true,
  });
}

installStorageShim();

import { DEFAULT_ASSIST_PREFERENCES } from "../src/lib/assist.ts";
import {
  STARTER_PERSONA_PACK_IDS,
  TEMPLATE_PACKS,
  getHomeSpaces,
  getInstalledPackIds,
  getTemplatePack,
  installTemplatePack,
  resetHomeSpaces,
  resetHomeSpacesCacheForTest,
  uninstallTemplatePack,
} from "../src/lib/homeSpaces.ts";
import { computeSevenDayVelocity } from "../src/lib/workshopModules.ts";
import {
  ALLOWED_WORKSHOP_STREAM_EVENT_TYPES,
  applyRunHunks,
  applyWorkshopStreamEvent,
  buildApplyHunksRequest,
  createInitialWorkshopStreamState,
  fetchWorkshopAutoActions,
  fetchWorkshopLibraryStatus,
  normalizeHunkDecision,
  parseWorkshopStreamEvent,
  triggerWorkshopEvent,
  updateWorkshopAutoActions,
  type ApplyRunHunksResponse,
  type DiffReviewHunk,
  type WorkshopLibraryStatusResponse,
  type WorkshopStreamEvent,
} from "../src/lib/workshopStream.ts";
import {
  AttentionInboxModule,
  CommandThreadModule,
  DiffReviewModule,
  FleetBoardModule,
  GateQueueModule,
  GraphCanvasModule,
  KanbanModule,
  LibraryModule,
  WORKSHOP_PHASE2_MODULE_COMPONENTS,
  WORKSHOP_PHASE2_MODULE_IDS,
  WorkshopModuleSlot,
} from "../src/components/modules/index.ts";

beforeEach(() => {
  installStorageShim();
  resetHomeSpacesCacheForTest();
  resetHomeSpaces();
});

describe("Slice 2G — Stream reducer extensions & Event Bus / Library API client helpers", () => {
  it("applies ci.trunk_incident, quota.pace (UNKNOWN != 0%), and worktree.salvaged exhaustively", () => {
    assert.ok(ALLOWED_WORKSHOP_STREAM_EVENT_TYPES.includes("ci.trunk_incident"));
    assert.ok(ALLOWED_WORKSHOP_STREAM_EVENT_TYPES.includes("quota.pace"));
    assert.ok(ALLOWED_WORKSHOP_STREAM_EVENT_TYPES.includes("worktree.salvaged"));

    let state = createInitialWorkshopStreamState("ws-p2");
    const events: WorkshopStreamEvent[] = [
      {
        event_type: "ci.trunk_incident",
        seq: 10,
        workspace_id: "ws-p2",
        timestamp: "2026-12-16T19:00:00Z",
        run_id: "run-1",
        node_run_id: null,
        attempt_id: null,
        actor: "System",
        tier: "blocking",
        wait_age: 0,
        origin: "builders.ci_triage",
        payload: {
          signature: "pip-audit:GHSA-1111-2222-3333",
          affected_run_ids: ["run-1", "run-2"],
          classification: "trunk_incident",
          is_dependency_advisory: true,
          why: "Verified dependency advisory affects all active runs.",
          actions: ["pause_affected", "resume_when_green"],
        },
      },
      {
        event_type: "quota.pace",
        seq: 11,
        workspace_id: "ws-p2",
        timestamp: "2026-12-16T19:01:00Z",
        run_id: null,
        node_run_id: null,
        attempt_id: null,
        actor: "System",
        tier: "queued",
        wait_age: 0,
        origin: "quota.pacing",
        payload: {
          provider: "gateway-stale",
          window: "hourly",
          status: "unknown",
          remaining: null,
          cap: null,
          used: null,
          hours_left: null,
          per_hour_budget: null,
          burn_ratio: null,
          variance_pct: null,
          pressure_multiplier: null,
          advisory_only: true,
          eligible_for_dispatch: false,
          shadow_price: null,
        },
      },
      {
        event_type: "quota.pace",
        seq: 12,
        workspace_id: "ws-p2",
        timestamp: "2026-12-16T19:01:05Z",
        run_id: null,
        node_run_id: null,
        attempt_id: null,
        actor: "System",
        tier: "queued",
        wait_age: 0,
        origin: "quota.pacing",
        payload: {
          provider: "gateway-primary",
          window: "hourly",
          status: "hot",
          remaining: 200,
          cap: 1000,
          used: 800,
          hours_left: 0.5,
          per_hour_budget: 400,
          burn_ratio: 1.6,
          variance_pct: 60,
          pressure_multiplier: 2.5,
          advisory_only: true,
          eligible_for_dispatch: true,
          shadow_price: 0.025,
        },
      },
      {
        event_type: "worktree.salvaged",
        seq: 13,
        workspace_id: "ws-p2",
        timestamp: "2026-12-16T19:02:00Z",
        run_id: "run-1",
        node_run_id: "nr-1",
        attempt_id: "att-1",
        actor: "System",
        tier: "info",
        wait_age: 5,
        origin: "builders.worktree_resume",
        payload: {
          branch: "feat/salvage-demo",
          source: "quarantine_salvage",
          tree_digest: "sha256:beef",
          files_salvaged: ["app.py", "notes.txt"],
          conflicts: [],
        },
      },
    ];

    for (const ev of events) {
      const parsed = parseWorkshopStreamEvent(ev);
      assert.ok(parsed, `Event ${ev.event_type} must parse`);
      state = applyWorkshopStreamEvent(state, parsed);
    }

    assert.equal(state.lastSeq, 13);
    assert.deepEqual(
      state.trunkIncidentsBySignature["pip-audit:GHSA-1111-2222-3333"]?.affected_run_ids,
      ["run-1", "run-2"],
    );
    assert.equal(state.quotaPaceByProvider["gateway-stale"]?.status, "unknown");
    assert.equal(state.quotaPaceByProvider["gateway-stale"]?.used, null);
    assert.equal(state.quotaPaceByProvider["gateway-primary"]?.shadow_price, 0.025);
    assert.equal(state.worktreeEventsByRunId["run-1"]?.[0]?.branch, "feat/salvage-demo");
  });

  it("calls canonical Workshop auto-actions, events, and library-status endpoints", async () => {
    const calls: Array<{ method: string; path: string; body?: unknown }> = [];
    await fetchWorkshopAutoActions("ws/alpha", async <T>(path: string) => {
      calls.push({ method: "GET", path });
      return { workspace_id: "ws/alpha", auto_actions: [], recent_receipts: [] } as T;
    });
    await updateWorkshopAutoActions(
      "ws/alpha",
      [{ rule_id: "r1", trigger: "backlog_status_changed", enabled: true, target_column: "in_progress", action: "spawn_builders_dag" }],
      async <T>(path: string, body?: unknown) => {
        calls.push({ method: "PUT", path, body });
        return { workspace_id: "ws/alpha", auto_actions: [] } as T;
      },
    );
    await triggerWorkshopEvent(
      "ws/alpha",
      { trigger: "backlog_status_changed", target_column: "in_progress" },
      async <T>(path: string, body?: unknown) => {
        calls.push({ method: "POST", path, body });
        return { action_taken: "none", holds: [], run_id: null, wake_agent: false, gate_event: null, salvage_artifact: null, receipt: {} } as T;
      },
    );
    await fetchWorkshopLibraryStatus("ws/alpha", async <T>(path: string) => {
      calls.push({ method: "GET", path });
      return { workspace_id: "ws/alpha", model_packs: [], shadow_agreement: [], promotions: [], computed_at: "" } as T;
    });

    assert.deepEqual(
      calls.map((c) => `${c.method} ${c.path}`),
      [
        "GET /v1/workspaces/ws%2Falpha/workshop/auto-actions",
        "PUT /v1/workspaces/ws%2Falpha/workshop/auto-actions",
        "POST /v1/workspaces/ws%2Falpha/workshop/events",
        "GET /v1/workspaces/ws%2Falpha/workshop/library-status",
      ],
    );
  });
});

describe("Slice 2G — Phase 1 Module Upgrades (Trunk Incidents, Quota UNKNOWN, Mandatory Effects, Local CI)", () => {
  it("FleetBoardModule & AttentionInboxModule render grouped Trunk Incidents and UNKNOWN quota badge (never green/0%)", () => {
    let state = createInitialWorkshopStreamState("ws-ops");
    state = applyWorkshopStreamEvent(state, {
      event_type: "ci.trunk_incident",
      seq: 1,
      workspace_id: "ws-ops",
      timestamp: "2026-12-16T19:00:00Z",
      run_id: "run-a",
      node_run_id: null,
      attempt_id: null,
      actor: "System",
      tier: "blocking",
      wait_age: 0,
      origin: "builders.ci_triage",
      payload: {
        signature: "test:tests/test_boot.py::test_main",
        affected_run_ids: ["run-a", "run-b"],
        classification: "trunk_incident",
        why: "Shared failure across 2 active runs.",
        actions: ["pause_affected", "resume_when_green"],
      },
    });
    state = applyWorkshopStreamEvent(state, {
      event_type: "quota.pace",
      seq: 2,
      workspace_id: "ws-ops",
      timestamp: "2026-12-16T19:00:05Z",
      run_id: null,
      node_run_id: null,
      attempt_id: null,
      actor: "System",
      tier: "queued",
      wait_age: 0,
      origin: "quota.pacing",
      payload: {
        provider: "stale-provider",
        window: "hourly",
        status: "unknown",
        remaining: null,
        cap: null,
        used: null,
        hours_left: null,
        per_hour_budget: null,
        burn_ratio: null,
        variance_pct: null,
        pressure_multiplier: null,
      },
    });

    const fleetHtml = renderToStaticMarkup(
      React.createElement(FleetBoardModule, {
        workspaceId: "ws-ops",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );
    assert.ok(fleetHtml.includes("Trunk Incident"));
    assert.ok(fleetHtml.includes("test:tests/test_boot.py::test_main"));
    assert.ok(fleetHtml.includes("Pause affected"));
    assert.ok(fleetHtml.includes("Resume when green"));
    assert.ok(fleetHtml.includes('data-quota-unknown="true"'));
    assert.ok(fleetHtml.includes("stale-provider: UNKNOWN"));
    assert.ok(!fleetHtml.includes("stale-provider: 0%"));
    assert.ok(!fleetHtml.includes('ws-mod-pill-ok" data-quota-status="unknown"'));

    const inboxHtml = renderToStaticMarkup(
      React.createElement(AttentionInboxModule, {
        workspaceId: "ws-ops",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );
    assert.ok(inboxHtml.includes("Trunk Incidents (1)"));
    assert.ok(inboxHtml.includes("Pause affected"));
    assert.ok(inboxHtml.includes("stale-provider: UNKNOWN"));
  });

  it("GateQueueModule surfaces mandatory APPROVAL_REQUIRED_EFFECTS without an Always bypass, and DiffReviewModule shows local ci-check-map blocked reason", () => {
    let state = createInitialWorkshopStreamState("ws-gate");
    state = applyWorkshopStreamEvent(state, {
      event_type: "gate.queued",
      seq: 1,
      workspace_id: "ws-gate",
      timestamp: "2026-12-16T19:05:00Z",
      run_id: "run-eff",
      node_run_id: "policy_step",
      attempt_id: null,
      actor: "Gate",
      tier: "blocking",
      wait_age: 15,
      origin: "attention",
      payload: {
        source_kind: "mandatory_effect_approval",
        source_id: "run-eff/policy_step",
        attention_class: "blocking",
        reason: "Mandatory human approval required for effect 'protected_merge'",
        answer_href: "/v1/hitl/run-eff/policy_step/answer",
        actions: ["approve", "deny"],
        effect_class: "protected_merge",
        mandatory_approval: true,
      },
    });
    state = applyWorkshopStreamEvent(state, {
      event_type: "verification.verdict",
      seq: 2,
      workspace_id: "ws-gate",
      timestamp: "2026-12-16T19:06:00Z",
      run_id: "run-eff",
      node_run_id: "verify",
      attempt_id: "att-1",
      actor: "Gate",
      tier: "blocking",
      wait_age: 0,
      origin: "builders.verifier",
      payload: {
        verdict: "BLOCKED",
        tampered: false,
        findings: [],
        acceptance: [],
        derived_acs: ["AC-13"],
        ac_issues: [],
        tree_digest_before: "abc",
        tree_digest_after: "abc",
        secondary_lanes: [],
        summary: "Local CI check blocked.",
        local_ci_checks: [
          { name: "ruff", status: "pass", duration_s: 0.4 },
          {
            name: "pg-migrate",
            status: "blocked",
            duration_s: 0,
            reason: "Postgres 17+ unavailable in local runner",
          },
        ],
      },
    });

    const gateHtml = renderToStaticMarkup(
      React.createElement(GateQueueModule, {
        workspaceId: "ws-gate",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );
    assert.ok(gateHtml.includes("APPROVAL REQUIRED: protected_merge"));
    assert.ok(gateHtml.includes("Approve"));
    assert.ok(gateHtml.includes("Deny"));
    assert.ok(!gateHtml.includes(">Always<"));

    const diffHtml = renderToStaticMarkup(
      React.createElement(DiffReviewModule, {
        workspaceId: "ws-gate",
        runId: "run-eff",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );
    assert.ok(diffHtml.includes("Local CI Check-Map"));
    assert.ok(diffHtml.includes('data-ci-status="blocked"'));
    assert.ok(diffHtml.includes("Blocked: Postgres 17+ unavailable in local runner"));
  });
});

describe("Slice 2G — 4 Remaining Phase 2 Modules & Persona Starter Packs", () => {
  it("exports all 4 Phase 2 modules cleanly in barrel and renders standalone via WorkshopModuleSlot", () => {
    assert.deepEqual(WORKSHOP_PHASE2_MODULE_IDS, [
      "kanban",
      "command-thread",
      "graph-canvas",
      "library",
    ]);
    assert.equal(Object.keys(WORKSHOP_PHASE2_MODULE_COMPONENTS).length, 4);

    const empty = createInitialWorkshopStreamState("ws-standalone");
    for (const id of WORKSHOP_PHASE2_MODULE_IDS) {
      const html = renderToStaticMarkup(
        React.createElement(WorkshopModuleSlot, {
          moduleId: id,
          workspaceId: "ws-standalone",
          assist: DEFAULT_ASSIST_PREFERENCES,
          streamState: empty,
          mountedModules: [],
        }),
      );
      assert.ok(html.includes(`data-module-id="${id}"`));
      assert.ok(html.includes('data-standalone="true"'));
      assert.ok(html.includes("data-actor="));
      assert.ok(html.includes("data-tier="));
      assert.ok(html.includes("data-origin="));
    }
  });

  it("KanbanModule renders WIP limits, WorkCampaign bar, dashed Discovery Proposals, Hold badges, Undated Siding & honest 7d velocity", () => {
    const nowMs = Date.parse("2026-12-16T20:00:00Z");
    const items = [
      {
        id: "item-1",
        title: "Wire Event Bus",
        status: "in_progress" as const,
        milestone: "M3",
        tags: ["workshop"],
        holds: [
          { kind: "dependency_blocked" as const, reason: "Waiting on #40", blocking_refs: ["#40"] },
          { kind: "external_pr_overlap" as const, reason: "PR#99 touches file", blocking_refs: ["PR#99"] },
          { kind: "surface_overlap" as const, reason: "Active run overlaps", blocking_refs: ["run-7"] },
        ],
      },
      {
        id: "item-2",
        title: "Build Graph Canvas",
        status: "in_progress" as const,
        milestone: "M3",
        tags: ["workshop"],
        due_at: "2026-12-20T00:00:00Z",
      },
      {
        id: "item-3",
        title: "Shipped Verifier",
        status: "done" as const,
        milestone: "M3",
        tags: ["workshop"],
        completed_at: "2026-12-14T12:00:00Z",
      },
    ];

    const velocity = computeSevenDayVelocity(items, nowMs);
    assert.equal(velocity.completedLast7d, 1);
    assert.equal(velocity.remainingCount, 2);
    assert.ok(velocity.etaLabel.includes("1 done in 7d"));

    const zeroVelocity = computeSevenDayVelocity([items[0]], nowMs);
    assert.equal(zeroVelocity.completedLast7d, 0);
    assert.ok(zeroVelocity.etaLabel.includes("ETA unknown"));

    const html = renderToStaticMarkup(
      React.createElement(KanbanModule, {
        workspaceId: "ws-kanban",
        assist: DEFAULT_ASSIST_PREFERENCES,
        items,
        wipLimits: { in_progress: 1 },
        autoActions: [
          {
            rule_id: "r-spawn",
            trigger: "backlog_status_changed",
            enabled: true,
            target_column: "in_progress",
            action: "spawn_builders_dag",
          },
        ],
        discoveryProposals: [
          {
            id: "prop-1",
            title: "Add mutation guard for quota pacing",
            reason: "Recent coverage gap spotted in quota module.",
          },
        ],
        campaign: {
          name: "v1.0 Workshop Launch",
          milestone: "M3",
          tags: ["workshop"],
          budgetCapUsd: 25,
          budgetSpentUsd: 4.5,
          protectedAreas: ["maistro/security/"],
        },
        nowMs,
      }),
    );

    assert.ok(html.includes('data-over-wip="true"'));
    assert.ok(html.includes("WIP limit exceeded"));
    assert.ok(html.includes("Auto: spawn_builders_dag"));
    assert.ok(html.includes("WorkCampaign: v1.0 Workshop Launch"));
    assert.ok(html.includes("Protected: maistro/security/"));
    assert.ok(html.includes("ws-card-picked"));
    assert.ok(html.includes("Pin"));
    assert.ok(html.includes("Not this"));
    assert.ok(html.includes("Dependency Hold:"));
    assert.ok(html.includes("External PR Overlap:"));
    assert.ok(html.includes("Surface Overlap:"));
    assert.ok(html.includes('data-testid="kanban-undated-siding"'));
    assert.ok(html.includes("Wire Event Bus (in_progress)"));
  });

  it("CommandThreadModule shows routing/ModelPack/shadow-price transparency and live context-weight meter", () => {
    const html = renderToStaticMarkup(
      React.createElement(CommandThreadModule, {
        workspaceId: "ws-cmd",
        assist: DEFAULT_ASSIST_PREFERENCES,
        decisions: [
          {
            id: "dec-1",
            timestamp: "2026-12-16T19:30:00Z",
            summary: "Routed feature implementation to verify-and-revise graph.",
            selectedModelPack: "builders-verified-v2",
            modelPackTrust: "verified",
            provider: "gateway-primary",
            shadowPriceUsd: 0.014,
            pressureMultiplier: 1.4,
            graphTemplate: "builders-verify-and-revise",
            executionPattern: "verify-and-revise",
            promptChars: 3000,
            retroBudgetChars: 1000,
            maxContextChars: 8000,
          },
        ],
      }),
    );

    assert.ok(html.includes("4000 / 8000 chars (50%)"));
    assert.ok(html.includes("Retro budget: 1000 chars"));
    assert.ok(html.includes("Pack: builders-verified-v2 (verified)"));
    assert.ok(html.includes("Graph: builders-verify-and-revise · verify-and-revise"));
    assert.ok(html.includes("shadow $0.01"));
  });

  it("GraphCanvasModule renders zoomable plain SVG live from WorkshopStreamState without third-party deps", () => {
    let state = createInitialWorkshopStreamState("ws-graph");
    state = applyWorkshopStreamEvent(state, {
      event_type: "snapshot",
      seq: 1,
      workspace_id: "ws-graph",
      timestamp: "2026-12-16T19:40:00Z",
      run_id: null,
      node_run_id: null,
      attempt_id: null,
      actor: "System",
      tier: "info",
      wait_age: 0,
      origin: "workshop.stream",
      payload: {
        runs: [
          {
            run_id: "run-dag-1",
            dag_id: "builders-verify-and-revise",
            status: "running",
            started_at: "2026-12-16T19:38:00Z",
            finished_at: null,
            node_states: { spec: "completed", implement: "running", verify: "pending" },
            cost_usd: "UNKNOWN",
          },
        ],
        attention_summary: {},
        pending_gates_count: 0,
        stale_runs_count: 0,
      },
    });

    const html = renderToStaticMarkup(
      React.createElement(GraphCanvasModule, {
        workspaceId: "ws-graph",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );

    assert.ok(html.includes('data-testid="graph-canvas-svg"'));
    assert.ok(html.includes('data-graph-node="spec"'));
    assert.ok(html.includes('data-graph-node="implement"'));
    assert.ok(html.includes('data-graph-node="verify"'));
    assert.ok(html.includes("75%"));
    assert.ok(html.includes("100%"));
    assert.ok(html.includes("125%"));
  });

  it("LibraryModule & Persona Starter Packs (Engineering, Ops/Reliability, Minimal) enforce opt-in OFF default, governance status & soft-dependency independence", () => {
    // All packs OFF by default
    assert.deepEqual(getInstalledPackIds(), []);
    for (const id of STARTER_PERSONA_PACK_IDS) {
      assert.ok(TEMPLATE_PACKS.some((p) => p.id === id), `Starter pack ${id} must exist`);
    }

    const eng = getTemplatePack("engineering")!;
    assert.deepEqual(eng.agents, ["Archi", "Tessa", "Mason", "Verifier", "Adversarial", "Refuter"]);
    assert.deepEqual(eng.modules, ["kanban", "fleet-board", "lane-panel", "gate-queue", "diff-review"]);
    assert.ok((eng.optionalAutoActions?.length ?? 0) >= 1);
    assert.ok(eng.recommendedLookId);

    const ops = getTemplatePack("ops-reliability")!;
    assert.deepEqual(ops.modules, ["fleet-board", "attention-inbox", "graph-canvas"]);
    assert.deepEqual(ops.graphTemplates, ["read-only-wide-scout"]);

    const minimal = getTemplatePack("minimal")!;
    assert.deepEqual(minimal.modules, []);
    assert.deepEqual(minimal.coreWidgets, ["agent-bar", "chat-dock", "goal-strip"]);
    assert.equal(minimal.spaces.length, 1);

    // Install & uninstall round-trip cleanly without breaking seeded spaces.
    installTemplatePack("engineering");
    installTemplatePack("ops-reliability");
    installTemplatePack("minimal");
    assert.deepEqual(getInstalledPackIds(), ["engineering", "ops-reliability", "minimal"]);
    assert.ok(getHomeSpaces().some((s) => s.packId === "minimal"));

    uninstallTemplatePack("engineering");
    uninstallTemplatePack("ops-reliability");
    uninstallTemplatePack("minimal");
    assert.deepEqual(getInstalledPackIds(), []);
    assert.equal(getHomeSpaces().length, 4);

    // Render LibraryModule with ModelPack trust, PackRefinery shadow agreement, and activation proofs.
    const libStatus: WorkshopLibraryStatusResponse = {
      workspace_id: "ws-lib",
      model_packs: [
        { pack_id: "p1", name: "Builders Verified", trust_tier: "verified", source: "catalog", updated_at: "" },
        { pack_id: "p2", name: "Scout Inferred", trust_tier: "inferred", source: "auto", updated_at: "" },
      ],
      shadow_agreement: [
        {
          point: "pack_refinery.route",
          total: 20,
          agree: 19,
          rate: 0.95,
          agreement_pct: 95,
          candidate_errors: 0,
          ready_for_cutover: true,
        },
      ],
      promotions: [
        {
          record_id: "template:a:v1",
          scope: "template",
          subject: "pack-pending",
          new_version: 1,
          activation_criteria: ["canary"],
          activation_status: "criteria-pending",
          raw_activation_status: "criteria_pending",
          receipts_count: 0,
          promoted_at: "2026-12-16T18:00:00Z",
        },
        {
          record_id: "template:b:v1",
          scope: "template",
          subject: "pack-unproven",
          new_version: 1,
          activation_criteria: ["canary", "soak"],
          activation_status: "activated-unproven",
          raw_activation_status: "activated_unproven",
          receipts_count: 1,
          promoted_at: "2026-12-16T18:05:00Z",
        },
        {
          record_id: "template:c:v1",
          scope: "template",
          subject: "pack-verified",
          new_version: 1,
          activation_criteria: ["canary"],
          activation_status: "verified",
          raw_activation_status: "verified",
          receipts_count: 1,
          promoted_at: "2026-12-16T18:10:00Z",
        },
      ],
      computed_at: "2026-12-16T19:50:00Z",
    };

    const html = renderToStaticMarkup(
      React.createElement(LibraryModule, {
        workspaceId: "ws-lib",
        assist: DEFAULT_ASSIST_PREFERENCES,
        libraryStatus: libStatus,
        installedPackIds: ["minimal"],
      }),
    );

    assert.ok(html.includes("Engineering"));
    assert.ok(html.includes("Ops / Reliability"));
    assert.ok(html.includes("Minimal"));
    assert.ok(html.includes("Builders Verified"));
    assert.ok(html.includes('data-trust-tier="verified"'));
    assert.ok(html.includes('data-trust-tier="inferred"'));
    assert.ok(html.includes("95.0% (19/20)"));
    assert.ok(html.includes('data-activation-status="criteria-pending"'));
    assert.ok(html.includes('data-activation-status="activated-unproven"'));
    assert.ok(html.includes('data-activation-status="verified"'));
  });
});

describe("Seam 4 & Seam 5 — Hunk decision normalization, applyRunHunks client, DiffReviewModule apply bar, and named_ops stream projection", () => {
  it("normalizes both UI and canonical HunkDecision variants exhaustively", () => {
    assert.equal(normalizeHunkDecision("accept"), "accept");
    assert.equal(normalizeHunkDecision("accepted"), "accept");
    assert.equal(normalizeHunkDecision("reject"), "reject");
    assert.equal(normalizeHunkDecision("rejected"), "reject");
    assert.equal(normalizeHunkDecision("edit"), "edit");
    assert.equal(normalizeHunkDecision("edited"), "edit");
  });

  it("builds normalized ApplyRunHunksRequest and posts to /v1/dag-runs/{runId}/hunks/apply", async () => {
    const hunks: DiffReviewHunk[] = [
      {
        id: "h-0",
        index: 0,
        path: "src/app.py",
        header: "@@ -1,3 +1,3 @@",
        diff: "@@ -1,3 +1,3 @@\n-old\n+new\n",
      },
      {
        id: "h-1",
        index: 1,
        path: "src/app.py",
        header: "@@ -10,3 +10,3 @@",
        diff: "@@ -10,3 +10,3 @@\n-a\n+b\n",
      },
    ];

    const req = buildApplyHunksRequest(
      hunks,
      { "h-0": "accepted", "h-1": "rejected" },
      {},
      true,
    );
    assert.ok(req);
    assert.equal(req.confirmed, true);
    assert.equal(req.file_header, "--- a/src/app.py\n+++ b/src/app.py\n");
    assert.deepEqual(req.decisions, { 0: "accept", 1: "reject" });

    const posted: Array<{ path: string; body: unknown }> = [];
    const response = await applyRunHunks(
      "run/42",
      {
        ...req,
        decisions: { 0: "accepted", 1: "edited" },
      },
      async <T>(path: string, body?: unknown) => {
        posted.push({ path, body });
        return {
          run_id: "run/42",
          applied: true,
          applied_indices: [0, 1],
          rejected_indices: [],
          edited_indices: [1],
          decisions: { "0": "accept", "1": "edit" },
        } as T;
      },
    );

    assert.equal(posted.length, 1);
    assert.equal(posted[0]?.path, "/v1/dag-runs/run%2F42/hunks/apply");
    const sent = posted[0]?.body as { decisions: Record<number, string>; confirmed: boolean };
    assert.deepEqual(sent.decisions, { 0: "accept", 1: "edit" });
    assert.equal(sent.confirmed, true);
    assert.equal((response as ApplyRunHunksResponse).applied, true);
  });

  it("renders confirmation-gated Apply accepted hunks bar in DiffReviewModule and applies named_ops attempt.op events", () => {
    let state = createInitialWorkshopStreamState("ws-s4");
    state = applyWorkshopStreamEvent(state, {
      event_type: "attempt.op",
      seq: 1,
      workspace_id: "ws-s4",
      timestamp: "2026-12-16T20:00:00Z",
      run_id: "run-hunk-1",
      node_run_id: "nr-1",
      attempt_id: "att-1",
      actor: "Agent",
      tier: "info",
      wait_age: 0,
      origin: "builders.named_ops",
      payload: {
        op: "tool.execute",
        step: 3,
        attempt_id: "att-1",
        tool: "read_file",
        ok: true,
        args_digest: "deadbeef01234567",
      },
    });
    assert.equal(state.opsByRunId["run-hunk-1"]?.length, 1);
    assert.equal(state.opsByRunId["run-hunk-1"]?.[0]?.op, "tool.execute");
    assert.equal(state.opsByRunId["run-hunk-1"]?.[0]?.step, 3);

    state = applyWorkshopStreamEvent(state, {
      event_type: "verification.verdict",
      seq: 2,
      workspace_id: "ws-s4",
      timestamp: "2026-12-16T20:01:00Z",
      run_id: "run-hunk-1",
      node_run_id: "nr-1",
      attempt_id: "att-1",
      actor: "Gate",
      tier: "info",
      wait_age: 0,
      origin: "builders.verifier",
      payload: {
        verdict: "MERGE-READY",
        tampered: false,
        findings: [],
        acceptance: [],
        derived_acs: ["AC-1"],
        ac_issues: [],
        tree_digest_before: "sha256:aaa",
        tree_digest_after: "sha256:aaa",
        secondary_lanes: [],
        summary: "Clean patch",
        hunks: [
          {
            id: "h-0",
            index: 0,
            path: "src/app.py",
            header: "@@ -1,2 +1,2 @@",
            diff: "@@ -1,2 +1,2 @@\n-old\n+new\n",
            decision: "accepted",
          },
        ],
      },
    });

    const html = renderToStaticMarkup(
      React.createElement(DiffReviewModule, {
        workspaceId: "ws-s4",
        runId: "run-hunk-1",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );
    assert.ok(html.includes('data-testid="diff-review-apply-bar"'));
    assert.ok(html.includes('data-testid="diff-review-apply-confirm"'));
    assert.ok(html.includes('data-testid="diff-review-apply-hunks-btn"'));
    assert.ok(html.includes("Apply accepted hunks"));
    assert.ok(html.includes("disabled"));
  });
});
