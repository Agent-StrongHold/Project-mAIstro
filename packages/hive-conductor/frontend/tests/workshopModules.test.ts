import assert from "node:assert/strict";
import { describe, it } from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { DEFAULT_ASSIST_PREFERENCES } from "../src/lib/assist.ts";
import type { AttentionItem } from "../src/lib/attention.ts";
import { ALLOWLISTED_BINDINGS, REQUIRED_TRUST_FIELDS } from "../src/lib/viewTemplates.ts";
import {
  ALL_WORKSHOP_MODULE_IDS,
  DEFAULT_RESPONSIVE_RULES,
  PHASE1_WORKSHOP_MODULE_IDS,
  WORKSHOP_MODULE_CONTRACTS,
  WORKSHOP_VIEW_LAYOUT_SCHEMA_VERSION,
  deriveRetroConsensus,
  evaluateSoftDependencies,
  getWorkshopModuleContract,
  listWorkshopModules,
  validateViewLayout,
  validateWorkshopModuleContract,
} from "../src/lib/workshopModules.ts";
import {
  UNKNOWN_COST,
  applyWorkshopStreamEvent,
  createInitialWorkshopStreamState,
  type WorkshopStreamEvent,
  type WorkshopStreamState,
} from "../src/lib/workshopStream.ts";
import {
  AttentionInboxModule,
  DiffReviewModule,
  FleetBoardModule,
  GateQueueModule,
  LanePanelModule,
  WORKSHOP_PHASE1_MODULE_COMPONENTS,
  WorkshopModuleSlot,
} from "../src/components/modules/index.ts";
import { useWorkshopStream } from "../src/hooks/useWorkshopStream.ts";
import { WorkshopStreamRegistry } from "../src/lib/workshopStream.ts";

function buildRichStreamState(): WorkshopStreamState {
  let state = createInitialWorkshopStreamState("ws-eng");
  const events: WorkshopStreamEvent[] = [
    {
      event_type: "snapshot",
      seq: 1,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T18:00:00Z",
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
            run_id: "run-alpha",
            dag_id: "builders-feature",
            status: "running",
            started_at: "2026-12-16T17:50:00Z",
            finished_at: null,
            node_states: { implement: "running" },
            cost_usd: UNKNOWN_COST,
            phase: "repair",
            repair_cycles_used: 2,
            repair_cycles_max: 3,
            model_pack: "builder-v2",
            model_pack_trust: "verified",
          },
          {
            run_id: "run-beta",
            dag_id: "builders-review",
            status: "failed",
            started_at: "2026-12-16T17:30:00Z",
            finished_at: "2026-12-16T17:45:00Z",
            node_states: { verify: "failed" },
            cost_usd: 0.37,
          },
        ],
        attention_summary: { highest_class: "blocking" },
        pending_gates_count: 2,
        stale_runs_count: 1,
      },
    },
    {
      event_type: "attempt.started",
      seq: 2,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:51:00Z",
      run_id: "run-alpha",
      node_run_id: "nr-1",
      attempt_id: "att-2",
      actor: "Agent",
      tier: "info",
      wait_age: 60,
      origin: "runs",
      payload: {
        node_id: "implement",
        node_name: "Mason Builder",
        ordinal: 2,
        status: "running",
        runtime_id: "pod-4",
        started_at: "2026-12-16T17:51:00Z",
        finished_at: null,
        fence: 2,
      },
    },
    {
      event_type: "attempt.heartbeat",
      seq: 3,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:59:40Z",
      run_id: "run-alpha",
      node_run_id: "nr-1",
      attempt_id: "att-2",
      actor: "System",
      tier: "info",
      wait_age: 20,
      origin: "runs.lease",
      payload: {
        issued_at: "2026-12-16T17:59:40Z",
        expires_at: "2026-12-16T18:04:40Z",
        age_s: 20,
        healthy: true,
      },
    },
    {
      event_type: "attempt.op",
      seq: 4,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:52:00Z",
      run_id: "run-alpha",
      node_run_id: "nr-1",
      attempt_id: "att-2",
      actor: "Agent",
      tier: "info",
      wait_age: 15,
      origin: "runs.events",
      payload: {
        event_type: "op",
        op: "run_pytest",
        role: "builder",
        capability: "test_exec",
        node_id: "implement",
        status: "passed",
        seq: 7,
      },
    },
    {
      event_type: "attempt.retro",
      seq: 5,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:53:00Z",
      run_id: "run-alpha",
      node_run_id: "nr-1",
      attempt_id: "att-1",
      actor: "System",
      tier: "info",
      wait_age: 30,
      origin: "builders.retro",
      payload: {
        source: "mined",
        outcome: "timeout",
        what_tried: ["Ran full integration suite"],
        what_worked: ["Isolated schema tests"],
        what_didnt: ["Keep fixture DB scoped"],
        what_next: ["Scope pytest to unit target"],
        files_changed: ["packages/maistro-core/src/maistro/builders/verifier.py"],
        created_at: "2026-12-16T17:53:00Z",
      },
    },
    {
      event_type: "attempt.retro",
      seq: 6,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:58:00Z",
      run_id: "run-alpha",
      node_run_id: "nr-1",
      attempt_id: "att-2",
      actor: "Agent",
      tier: "info",
      wait_age: 10,
      origin: "builders.retro",
      payload: {
        source: "agent",
        outcome: "needs_repair",
        what_tried: ["Added read-only verifier test"],
        what_worked: ["Isolated schema tests"],
        what_didnt: ["Tree digest mismatch on temp file"],
        what_next: ["Write temp files outside worktree"],
        files_changed: ["packages/maistro-core/tests/builders/test_independent_verifier.py"],
        created_at: "2026-12-16T17:58:00Z",
      },
    },
    {
      event_type: "verification.verdict",
      seq: 7,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:59:00Z",
      run_id: "run-alpha",
      node_run_id: "nr-2",
      attempt_id: "att-v1",
      actor: "Gate",
      tier: "blocking",
      wait_age: 5,
      origin: "builders.verifier",
      payload: {
        verdict: "BLOCKED",
        tampered: true,
        findings: [
          {
            severity: "critical",
            code: "TREE_DIGEST_TAMPERED",
            message: "Verifier modified candidate worktree",
            path: "src/foo.py",
            ac_id: "@AC-2",
          },
        ],
        acceptance: [{ ac_id: "@AC-2", status: "fail", evidence: "digest mismatch" }],
        derived_acs: ["@AC-1", "@AC-2"],
        ac_issues: ["Unsourced declared AC: @AC-99"],
        tree_digest_before: "aaa111",
        tree_digest_after: "bbb222",
        secondary_lanes: [
          { lane: "fast_local", verdict: "MERGE-READY", model: "local-7b" },
          { lane: "adversarial", verdict: "NEEDS-DEEP-REVIEW", model: "adv-model" },
          { lane: "refuter", verdict: "BLOCKED", model: "refuter-model" },
        ],
        summary: "Fail-closed due to worktree tampering.",
        hunks: [
          {
            id: "hunk-1",
            path: "src/foo.py",
            header: "@@ -1,2 +1,3 @@",
            diff: "+# verify guard",
          },
        ],
      },
    },
    {
      event_type: "gate.queued",
      seq: 8,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:59:10Z",
      run_id: "run-beta",
      node_run_id: null,
      attempt_id: null,
      actor: "Gate",
      tier: "blocking",
      wait_age: 45,
      origin: "attention",
      payload: {
        source_kind: "builders_repair_exhausted",
        source_id: "run-beta",
        attention_class: "blocking",
        reason: "Builders repair budget exhausted on run run-beta",
        answer_href: "/v1/hitl/run-beta/repair_gate/answer",
        cancel_href: "/v1/dag-runs/run-beta/cancel",
        actions: ["grant_plus_one_cycle", "take_over", "cancel"],
      },
    },
    {
      event_type: "run.stale",
      seq: 9,
      workspace_id: "ws-eng",
      timestamp: "2026-12-16T17:59:50Z",
      run_id: "run-alpha",
      node_run_id: null,
      attempt_id: "att-2",
      actor: "System",
      tier: "blocking",
      wait_age: 410,
      origin: "attention",
      payload: {
        run_id: "run-alpha",
        telemetry_state: "exited_unreconciled",
        heartbeat_age_s: 410,
        threshold_s: 300,
        attention_class: "severity",
        reason: "Run run-alpha worker exited without reconciling Run lifecycle",
      },
    },
  ];

  for (const ev of events) {
    state = applyWorkshopStreamEvent(state, ev);
  }
  return state;
}

describe("Slice 1D — Canonical Bindings, Module Contracts & View DSL Validation", () => {
  it("extends ALLOWLISTED_BINDINGS with run_stream, verification_verdict, attempt_retro, quota_pace", () => {
    const bindingSet = new Set<string>(ALLOWLISTED_BINDINGS);
    assert.equal(bindingSet.has("run_stream"), true);
    assert.equal(bindingSet.has("verification_verdict"), true);
    assert.equal(bindingSet.has("attempt_retro"), true);
    assert.equal(bindingSet.has("quota_pace"), true);
  });

  it("validates every registered Phase 1 and Phase 2 Workshop module contract", () => {
    assert.equal(PHASE1_WORKSHOP_MODULE_IDS.length, 5);
    assert.equal(ALL_WORKSHOP_MODULE_IDS.length, 9);
    assert.equal(listWorkshopModules(1).length, 5);
    assert.equal(listWorkshopModules(2).length, 4);
    assert.equal(Object.keys(WORKSHOP_PHASE1_MODULE_COMPONENTS).length, 5);

    for (const contract of WORKSHOP_MODULE_CONTRACTS) {
      const check = validateWorkshopModuleContract(contract);
      assert.equal(check.ok, true, `Contract ${contract.id} must validate`);
      assert.equal(contract.standaloneSafe, true);
      assert.deepEqual([...contract.requiredTrustFields], [...REQUIRED_TRUST_FIELDS]);
    }
  });

  it("rejects malformed module contracts missing trust fields or using non-allowlisted bindings", () => {
    const base = getWorkshopModuleContract("fleet-board")!;
    const invalid = validateWorkshopModuleContract({
      ...base,
      requiredBindings: ["workspace", "nonexistent_binding" as never],
      requiredTrustFields: ["actor", "tier"] as never,
      softDependencies: ["fleet-board"],
    });
    assert.equal(invalid.ok, false);
    if (!invalid.ok) {
      assert.ok(invalid.errors.some((e) => e.includes("nonexistent_binding")));
      assert.ok(invalid.errors.some((e) => e.includes("wait_age")));
      assert.ok(invalid.errors.some((e) => e.includes("origin")));
      assert.ok(invalid.errors.some((e) => e.includes("itself")));
    }
  });

  it("validates versioned declarative View DSL layouts and enforces responsive phone safety", () => {
    const validLayout = validateViewLayout({
      schemaVersion: WORKSHOP_VIEW_LAYOUT_SCHEMA_VERSION,
      layoutId: "eng-workspace-v1",
      title: "Engineering Cockpit",
      slots: [
        { slotId: "s-fleet", moduleId: "fleet-board", region: "primary", colSpan: 7, pinned: true },
        { slotId: "s-lane", moduleId: "lane-panel", region: "secondary", colSpan: 5 },
        { slotId: "s-gates", moduleId: "gate-queue", region: "sidebar", colSpan: 4 },
      ],
      responsive: DEFAULT_RESPONSIVE_RULES,
    });
    assert.equal(validLayout.ok, true);

    const badLayout = validateViewLayout({
      schemaVersion: 99,
      layoutId: "",
      title: "Broken",
      slots: [
        { slotId: "dup", moduleId: "not-a-module", region: "primary", colSpan: 20 },
        { slotId: "dup", moduleId: "fleet-board", region: "mars" },
      ],
      responsive: [
        { breakpoint: "wide", columns: 12 },
        { breakpoint: "phone", columns: 3 },
      ],
    });
    assert.equal(badLayout.ok, false);
    if (!badLayout.ok) {
      assert.ok(badLayout.errors.some((e) => e.includes("schemaVersion")));
      assert.ok(badLayout.errors.some((e) => e.includes("Duplicate slotId")));
      assert.ok(badLayout.errors.some((e) => e.includes("not-a-module")));
      assert.ok(badLayout.errors.some((e) => e.includes("Phone responsive rule")));
      assert.ok(badLayout.errors.some((e) => e.includes('breakpoint "tablet"')));
    }
  });

  it("soft-dependency evaluation always permits standalone rendering when siblings are absent", () => {
    const standalone = evaluateSoftDependencies("fleet-board", ["fleet-board"]);
    assert.equal(standalone.canRender, true);
    assert.equal(standalone.mode, "standalone");
    assert.deepEqual(standalone.absentSiblings, ["lane-panel", "diff-review"]);

    const linked = evaluateSoftDependencies("fleet-board", ["fleet-board", "lane-panel"]);
    assert.equal(linked.canRender, true);
    assert.equal(linked.mode, "linked");
    assert.deepEqual(linked.presentSiblings, ["lane-panel"]);
  });

  it("derives recurring cross-attempt consensus across Agent and Mined retrospectives", () => {
    const state = buildRichStreamState();
    const consensus = deriveRetroConsensus(state.retrosByRunId["run-alpha"]);
    assert.ok(consensus.some((line) => line.includes("Isolated schema tests (2 attempts)")));
  });
});

describe("Slice 1D — Phase 1 Composable Modules standalone SSR rendering & trust invariants", () => {
  it("renders all 5 Phase 1 modules cleanly standalone on empty stream with all 4 trust fields", () => {
    const empty = createInitialWorkshopStreamState("ws-empty");

    for (const moduleId of PHASE1_WORKSHOP_MODULE_IDS) {
      const html = renderToStaticMarkup(
        React.createElement(WorkshopModuleSlot, {
          moduleId,
          workspaceId: "ws-empty",
          assist: DEFAULT_ASSIST_PREFERENCES,
          streamState: empty,
          mountedModules: [moduleId],
        }),
      );
      assert.ok(html.includes(`data-module-id="${moduleId}"`), `${moduleId} renders root marker`);
      assert.ok(html.includes('data-standalone="true"'), `${moduleId} works standalone`);
      assert.ok(html.includes("data-actor="), `${moduleId} renders actor trust field`);
      assert.ok(html.includes("data-tier="), `${moduleId} renders tier trust field`);
      assert.ok(html.includes("ws-wait-age"), `${moduleId} renders wait_age trust field`);
      assert.ok(html.includes("data-origin="), `${moduleId} renders origin trust field`);
    }
  });

  it("FleetBoardModule renders UNKNOWN cost honestly (never $0), repair cycle, ModelPack & stale badge", () => {
    const state = buildRichStreamState();
    const html = renderToStaticMarkup(
      React.createElement(FleetBoardModule, {
        workspaceId: "ws-eng",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
        mountedModules: ["fleet-board"],
      }),
    );

    assert.ok(html.includes("Cost: UNKNOWN"), "must render explicit UNKNOWN cost");
    assert.ok(html.includes('data-cost-unknown="true"'));
    assert.ok(!html.includes("Cost: $0.00"), "must never coerce UNKNOWN cost to $0.00");
    assert.ok(html.includes("Cost: $0.37"), "must render real numeric cost");
    assert.ok(html.includes("Repair 2/3"));
    assert.ok(html.includes("builder-v2 (verified)"));
    assert.ok(html.includes("exited_unreconciled"));
    assert.ok(html.includes("Heartbeat 20s"));
  });

  it("LanePanelModule renders NamedOp log, Agent vs System (Mined) retros, consensus, steer & evidence export", () => {
    const state = buildRichStreamState();
    const html = renderToStaticMarkup(
      React.createElement(LanePanelModule, {
        workspaceId: "ws-eng",
        runId: "run-alpha",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
        mountedModules: ["lane-panel"],
      }),
    );

    assert.ok(html.includes("Attempt #2"));
    assert.ok(html.includes("fence 2"));
    assert.ok(html.includes("Lease healthy (20s)"));
    assert.ok(html.includes("run_pytest"));
    assert.ok(html.includes("System (Mined)"));
    assert.ok(html.includes("What tried"));
    assert.ok(html.includes("What worked"));
    assert.ok(html.includes("What didn&#x27;t"));
    assert.ok(html.includes("What next"));
    assert.ok(html.includes("Isolated schema tests (2 attempts)"));
    assert.ok(html.includes("Export Evidence"));
    assert.ok(html.includes("Steer active attempt"));
  });

  it("DiffReviewModule renders loud tamper danger alert, governing @AC-n, secondary lanes & hunk review seam", () => {
    const state = buildRichStreamState();
    const html = renderToStaticMarkup(
      React.createElement(DiffReviewModule, {
        workspaceId: "ws-eng",
        runId: "run-alpha",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
        mountedModules: ["diff-review"],
      }),
    );

    assert.ok(html.includes('data-tampered="true"'));
    assert.ok(html.includes('role="alert"'));
    assert.ok(html.includes("Worktree tampering detected"));
    assert.ok(html.includes("tree_digest TAMPERED"));
    assert.ok(html.includes("aaa111"));
    assert.ok(html.includes("bbb222"));
    assert.ok(html.includes("BLOCKED"));
    assert.ok(html.includes("@AC-1"));
    assert.ok(html.includes("@AC-2"));
    assert.ok(html.includes("Unsourced declared AC: @AC-99"));
    assert.ok(html.includes("fast_local"));
    assert.ok(html.includes("adversarial"));
    assert.ok(html.includes("refuter"));
    assert.ok(html.includes("Accept hunk"));
    assert.ok(html.includes("Reject hunk"));
    assert.ok(html.includes("Edit hunk"));
  });

  it("GateQueueModule renders repair exhaustion actions and #2828 stacked dependent-Run decisions", () => {
    const state = buildRichStreamState();
    const stackedAttention: AttentionItem = {
      source_kind: "stacked_run_decision",
      source_id: "run-root",
      workspace_id: "ws-eng",
      attention_class: "queued",
      interruption: "queued",
      rank: 1,
      reason: "Stacked dependent Runs (2 runs, 2 pending): run-root -> run-child",
      answer_href: null,
      evidence: {
        stack_id: "stack-1",
        root_run_id: "run-root",
        overall_status: "pending",
        pending_count: 2,
        approved_count: 0,
        denied_count: 0,
        can_approve_all: true,
        decide_href: "/v1/workspaces/ws-eng/attention/stacks/run-root/decide",
        nodes: [
          {
            run_id: "run-root",
            parent_run_id: null,
            workspace_id: "ws-eng",
            project_id: "p-1",
            depth: 0,
            order: 0,
            run_status: "paused",
            revision: "1",
            decision_status: "pending",
            decision_id: null,
            decided_at: null,
            decided_by: null,
            reason: null,
            cascade_from_run_id: null,
            corrective_result: null,
            can_approve: true,
            can_deny: true,
            blocked_by_run_id: null,
          },
          {
            run_id: "run-child",
            parent_run_id: "run-root",
            workspace_id: "ws-eng",
            project_id: "p-1",
            depth: 1,
            order: 1,
            run_status: "paused",
            revision: "1",
            decision_status: "pending",
            decision_id: null,
            decided_at: null,
            decided_by: null,
            reason: null,
            cascade_from_run_id: null,
            corrective_result: null,
            can_approve: true,
            can_deny: true,
            blocked_by_run_id: null,
          },
        ],
        decision_history: [],
        corrections: [],
      },
    };

    const html = renderToStaticMarkup(
      React.createElement(GateQueueModule, {
        workspaceId: "ws-eng",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
        attentionItems: [stackedAttention],
        mountedModules: ["gate-queue"],
      }),
    );

    // Repair-budget exhaustion actions
    assert.ok(html.includes("Grant +1 cycle"));
    assert.ok(html.includes("Take over"));
    assert.ok(html.includes("Cancel"));

    // #2828 stacked dependent-Run actions & chain
    assert.ok(html.includes("run-root: pending"));
    assert.ok(html.includes("run-child: pending"));
    assert.ok(html.includes("Approve all"));
    assert.ok(html.includes("Approve prefix"));
    assert.ok(html.includes("Deny"));
  });

  it("AttentionInboxModule works standalone with zero other modules and surfaces gates, deadlines, stale workers & UNKNOWN cost", () => {
    const state = buildRichStreamState();
    const deadlineItem: AttentionItem = {
      source_kind: "hitl_node_run",
      source_id: "run-due/node-1",
      workspace_id: "ws-eng",
      attention_class: "time_sensitive",
      interruption: "popup",
      rank: 1,
      reason: "Release approval due soon",
      answer_href: "/v1/hitl/run-due/node-1/answer",
      evidence: {
        deadline: "2026-12-17T12:00:00Z",
      },
    };

    const html = renderToStaticMarkup(
      React.createElement(AttentionInboxModule, {
        workspaceId: "ws-eng",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
        attentionItems: [deadlineItem],
        mountedModules: [],
      }),
    );

    assert.ok(html.includes("Standalone safe"));
    assert.ok(html.includes("Urgent Gates (1)"));
    assert.ok(html.includes("Deadlines (1)"));
    assert.ok(html.includes("2026-12-17T12:00:00Z"));
    assert.ok(html.includes("Stale &amp; Unreconciled Workers (1)"));
    assert.ok(html.includes("exited_unreconciled"));
    assert.ok(html.includes("Active Runs (2)"));
    assert.ok(html.includes("Cost: UNKNOWN"));
  });

  it("WorkshopModuleSlot renders honest Phase 2 placeholders carrying all 4 trust fields", () => {
    const empty = createInitialWorkshopStreamState("ws-1");
    for (const phase2Id of ["kanban", "command-thread", "graph-canvas", "library"] as const) {
      const html = renderToStaticMarkup(
        React.createElement(WorkshopModuleSlot, {
          moduleId: phase2Id,
          workspaceId: "ws-1",
          assist: DEFAULT_ASSIST_PREFERENCES,
          streamState: empty,
        }),
      );
      assert.ok(html.includes(`data-module-id="${phase2Id}"`));
      assert.ok(html.includes('data-module-status="unmounted-phase2"'));
      assert.ok(html.includes("data-actor="));
      assert.ok(html.includes("data-tier="));
      assert.ok(html.includes("data-origin="));
    }
  });

  it("DiffReviewModule renders clean MERGE-READY verdict without tamper alert when tree_digest is immutable", () => {
    let state = createInitialWorkshopStreamState("ws-clean");
    state = applyWorkshopStreamEvent(state, {
      event_type: "verification.verdict",
      seq: 1,
      workspace_id: "ws-clean",
      timestamp: "2026-12-16T18:05:00Z",
      run_id: "run-clean",
      node_run_id: "nr-v",
      attempt_id: "att-v",
      actor: "Gate",
      tier: "info",
      wait_age: 2,
      origin: "builders.verifier",
      payload: {
        verdict: "MERGE-READY",
        tampered: false,
        findings: [],
        acceptance: [{ ac_id: "@AC-9", status: "pass", evidence: "All 5 modules verified" }],
        derived_acs: ["@AC-9"],
        ac_issues: [],
        tree_digest_before: "deadbeef",
        tree_digest_after: "deadbeef",
        secondary_lanes: [{ lane: "fast_local", verdict: "MERGE-READY" }],
        summary: "Clean read-only verification passed.",
      },
    });

    const html = renderToStaticMarkup(
      React.createElement(DiffReviewModule, {
        workspaceId: "ws-clean",
        runId: "run-clean",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );

    assert.ok(html.includes("MERGE-READY"));
    assert.ok(html.includes('data-tampered="false"'));
    assert.ok(html.includes("tree_digest immutable"));
    assert.ok(!html.includes("Worktree tampering detected"));
    assert.ok(!html.includes("diff-review-tamper-alert"));
  });

  it("GateQueueModule renders Approve / Deny / Always buttons for canonical HITL pauses", () => {
    let state = createInitialWorkshopStreamState("ws-hitl");
    state = applyWorkshopStreamEvent(state, {
      event_type: "gate.queued",
      seq: 1,
      workspace_id: "ws-hitl",
      timestamp: "2026-12-16T18:06:00Z",
      run_id: "run-hitl",
      node_run_id: "nr-1",
      attempt_id: null,
      actor: "Gate",
      tier: "queued",
      wait_age: 30,
      origin: "attention",
      payload: {
        source_kind: "hitl_node_run",
        source_id: "run-hitl/approve_deploy",
        attention_class: "queued",
        reason: "Approve deployment step on run-hitl",
        answer_href: "/v1/hitl/run-hitl/approve_deploy/answer",
        actions: ["approve", "deny"],
      },
    });

    const html = renderToStaticMarkup(
      React.createElement(GateQueueModule, {
        workspaceId: "ws-hitl",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );

    assert.ok(html.includes("Approve"));
    assert.ok(html.includes("Deny"));
    assert.ok(html.includes("Always"));
    assert.ok(html.includes("Approve deployment step on run-hitl"));
  });

  it("AttentionInboxModule surfaces all 4 stale telemetry states (stale, missing, lease_expired, exited_unreconciled)", () => {
    let state = createInitialWorkshopStreamState("ws-stale");
    const states = ["stale", "missing", "lease_expired", "exited_unreconciled"] as const;
    states.forEach((telemetryState, idx) => {
      state = applyWorkshopStreamEvent(state, {
        event_type: "run.stale",
        seq: idx + 1,
        workspace_id: "ws-stale",
        timestamp: "2026-12-16T18:07:00Z",
        run_id: `run-${telemetryState}`,
        node_run_id: null,
        attempt_id: null,
        actor: "System",
        tier: "blocking",
        wait_age: 400,
        origin: "attention",
        payload: {
          run_id: `run-${telemetryState}`,
          telemetry_state: telemetryState,
          heartbeat_age_s: telemetryState === "missing" ? null : 400,
          threshold_s: 300,
          attention_class: "blocking",
          reason: `Worker alert: ${telemetryState}`,
        },
      });
    });

    const html = renderToStaticMarkup(
      React.createElement(AttentionInboxModule, {
        workspaceId: "ws-stale",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );

    for (const telemetryState of states) {
      assert.ok(
        html.includes(`data-telemetry-state="${telemetryState}"`),
        `AttentionInboxModule must render telemetry_state=${telemetryState}`,
      );
    }
  });

  it("FleetBoardModule omits focus control when standalone and shows Focused when selected", () => {
    const state = buildRichStreamState();
    const standaloneHtml = renderToStaticMarkup(
      React.createElement(FleetBoardModule, {
        workspaceId: "ws-eng",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
      }),
    );
    assert.ok(!standaloneHtml.includes("Focus lane"));

    const linkedHtml = renderToStaticMarkup(
      React.createElement(FleetBoardModule, {
        workspaceId: "ws-eng",
        assist: DEFAULT_ASSIST_PREFERENCES,
        streamState: state,
        selectedRunId: "run-alpha",
        onSelectRun: () => {},
      }),
    );
    assert.ok(linkedHtml.includes("Focused"));
    assert.ok(linkedHtml.includes("Focus lane"));
  });

  it("useWorkshopStream renders safely during SSR without opening spurious EventSources", () => {
    let factoryCalls = 0;
    const registry = new WorkshopStreamRegistry({
      eventSourceFactory: () => {
        factoryCalls += 1;
        throw new Error("should not open during SSR");
      },
    });
    function Probe() {
      const snap = useWorkshopStream("ws-ssr", undefined, registry);
      return React.createElement("div", { "data-seq": snap.lastSeq });
    }
    const html = renderToStaticMarkup(React.createElement(Probe));
    assert.equal(html, '<div data-seq="0"></div>');
    assert.equal(factoryCalls, 0);
  });
});
