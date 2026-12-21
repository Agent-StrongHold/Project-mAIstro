import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

import {
  ALLOWED_WORKSHOP_STREAM_EVENT_TYPES,
  UNKNOWN_COST,
  WorkshopStreamRegistry,
  applyWorkshopStreamEvent,
  createInitialWorkshopStreamState,
  downloadRunEvidence,
  fetchRunEvidence,
  formatCostUsd,
  normalizeCostUsd,
  parseWorkshopStreamEvent,
  settleWorkshopGate,
  subscribeWorkshopRuns,
  workshopStreamUrl,
  type DownloadArtifact,
  type EventSourceLike,
  type EventSourceMessageEventLike,
  type RunEvidenceBundle,
  type WorkshopStreamEvent,
} from "../src/lib/workshopStream.ts";

class FakeEventSource implements EventSourceLike {
  readonly url: string;
  readonly init: { withCredentials?: boolean } | undefined;
  readonly listeners = new Map<string, Set<(ev: EventSourceMessageEventLike) => void>>();
  closed = false;
  onopen: ((event: unknown) => void) | null = null;
  onerror: ((event: unknown) => void) | null = null;

  constructor(url: string, init?: { withCredentials?: boolean }) {
    this.url = url;
    this.init = init;
  }

  addEventListener(type: string, listener: (ev: EventSourceMessageEventLike) => void): void {
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set();
      this.listeners.set(type, set);
    }
    set.add(listener);
  }

  removeEventListener(type: string, listener: (ev: EventSourceMessageEventLike) => void): void {
    this.listeners.get(type)?.delete(listener);
  }

  close(): void {
    this.closed = true;
  }

  emitOpen(): void {
    this.onopen?.({});
  }

  emitError(): void {
    this.onerror?.(new Error("dropped"));
  }

  emit(eventType: string, payload: unknown): void {
    const raw = typeof payload === "string" ? payload : JSON.stringify(payload);
    for (const fn of this.listeners.get(eventType) ?? []) {
      fn({ data: raw });
    }
  }
}

function makeEnvelope<T extends WorkshopStreamEvent["event_type"]>(
  eventType: T,
  seq: number,
  payload: Extract<WorkshopStreamEvent, { event_type: T }>["payload"],
  overrides: Partial<WorkshopStreamEvent> = {},
): Extract<WorkshopStreamEvent, { event_type: T }> {
  return {
    event_type: eventType,
    seq,
    workspace_id: "ws-1",
    timestamp: "2026-12-16T18:00:00Z",
    run_id: "run-1",
    node_run_id: "nr-1",
    attempt_id: "att-1",
    actor: "System",
    tier: "info",
    wait_age: 12,
    origin: "workshop.stream",
    payload,
    ...overrides,
  } as Extract<WorkshopStreamEvent, { event_type: T }>;
}

describe("workshopStream — exhaustive SSE reducer over all 9 event types", () => {
  let state = createInitialWorkshopStreamState("ws-1");

  beforeEach(() => {
    state = createInitialWorkshopStreamState("ws-1");
  });

  it("handles every allowlisted SSE event_type cleanly and updates normalized maps", () => {
    assert.equal(ALLOWED_WORKSHOP_STREAM_EVENT_TYPES.length, 12);

    // 1. snapshot (including explicit UNKNOWN cost preservation!)
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "snapshot",
        1,
        {
          runs: [
            {
              run_id: "run-1",
              dag_id: "builders-feature",
              status: "running",
              started_at: "2026-12-16T17:55:00Z",
              finished_at: null,
              node_states: { implement: "running" },
              cost_usd: UNKNOWN_COST,
              repair_cycles_used: 1,
              repair_cycles_max: 3,
              model_pack: "claude-pack",
              model_pack_trust: "verified",
            },
            {
              run_id: "run-2",
              dag_id: "builders-fix",
              status: "completed",
              started_at: "2026-12-16T17:40:00Z",
              finished_at: "2026-12-16T17:50:00Z",
              node_states: { verify: "completed" },
              cost_usd: 0.42,
            },
          ],
          attention_summary: { highest_class: "blocking" },
          pending_gates_count: 1,
          stale_runs_count: 0,
        },
        { run_id: null, node_run_id: null, attempt_id: null },
      ),
    );
    assert.equal(state.connected, true);
    assert.equal(state.lastSeq, 1);
    assert.equal(state.runsById["run-1"].cost_usd, UNKNOWN_COST);
    assert.equal(state.runsById["run-2"].cost_usd, 0.42);

    // 2. attempt.started
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "attempt.started",
        2,
        {
          node_id: "implement",
          node_name: "Mason Implement",
          ordinal: 1,
          status: "running",
          runtime_id: "worker-1",
          started_at: "2026-12-16T17:55:10Z",
          finished_at: null,
          fence: 1,
        },
        { actor: "Agent", origin: "runs" },
      ),
    );
    assert.equal(state.attemptsByRunId["run-1"].length, 1);
    assert.equal(state.attemptsByRunId["run-1"][0].node_name, "Mason Implement");

    // 3. attempt.heartbeat
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "attempt.heartbeat",
        3,
        {
          issued_at: "2026-12-16T17:59:45Z",
          expires_at: "2026-12-16T18:04:45Z",
          age_s: 15,
          healthy: true,
        },
        { actor: "System", origin: "runs.lease" },
      ),
    );
    assert.equal(state.heartbeatsByAttemptId["att-1"].healthy, true);
    assert.equal(state.heartbeatsByAttemptId["att-1"].age_s, 15);

    // 4. attempt.op
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "attempt.op",
        4,
        {
          event_type: "pm_node_started",
          op: "edit_file",
          role: "builder",
          capability: "code_edit",
          node_id: "implement",
          status: "running",
          seq: 10,
          timestamp: "2026-12-16T17:56:00Z",
        },
        { actor: "Agent", origin: "runs.events" },
      ),
    );
    assert.equal(state.opsByRunId["run-1"].length, 1);
    assert.equal(state.opsByRunId["run-1"][0].op, "edit_file");

    // 5. attempt.retro
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "attempt.retro",
        5,
        {
          source: "agent",
          outcome: "needs_repair",
          what_tried: ["Updated verifier schema"],
          what_worked: ["Unit tests pass"],
          what_didnt: ["Type check failed on narrow union"],
          what_next: ["Add exhaustive never guard"],
          files_changed: ["src/lib/workshopStream.ts"],
          created_at: "2026-12-16T17:58:00Z",
        },
        { actor: "Agent", origin: "builders.retro" },
      ),
    );
    assert.equal(state.retrosByRunId["run-1"].length, 1);
    assert.equal(state.retrosByRunId["run-1"][0].source, "agent");

    // 6. verification.verdict
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "verification.verdict",
        6,
        {
          verdict: "NEEDS-REPAIR",
          tampered: false,
          findings: [{ severity: "high", code: "AC-9", message: "Missing origin stamp" }],
          acceptance: [{ ac_id: "@AC-9", status: "fail", evidence: "Missing origin" }],
          derived_acs: ["@AC-9"],
          ac_issues: [],
          tree_digest_before: "abc123",
          tree_digest_after: "abc123",
          secondary_lanes: [{ lane: "fast_local", verdict: "MERGE-READY" }],
          summary: "1 finding requires repair.",
        },
        { actor: "Gate", origin: "builders.verifier" },
      ),
    );
    assert.equal(state.verdictsByRunId["run-1"].length, 1);
    assert.equal(state.verdictsByRunId["run-1"][0].verdict, "NEEDS-REPAIR");

    // 7. gate.queued
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "gate.queued",
        7,
        {
          source_kind: "hitl_node_run",
          source_id: "run-1/approval_gate",
          attention_class: "queued",
          reason: "Run run-1 awaits your approval",
          answer_href: "/v1/hitl/run-1/approval_gate/answer",
          actions: ["approve", "deny"],
        },
        { actor: "Gate", tier: "queued", origin: "attention" },
      ),
    );
    assert.equal(state.pendingGatesCount, 1);
    assert.equal(state.gatesById["hitl_node_run:run-1/approval_gate"].status, "pending");

    // 8. gate.resolved
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "gate.resolved",
        8,
        {
          source_id: "run-1/approval_gate",
          resolution: "approved",
          resolved_at: "2026-12-16T18:01:00Z",
        },
        { actor: "You", tier: "info", origin: "hitl" },
      ),
    );
    assert.equal(state.pendingGatesCount, 0);
    assert.equal(state.gatesById["hitl_node_run:run-1/approval_gate"].status, "resolved");
    assert.equal(state.gatesById["hitl_node_run:run-1/approval_gate"].resolution, "approved");

    // 9. run.stale
    state = applyWorkshopStreamEvent(
      state,
      makeEnvelope(
        "run.stale",
        9,
        {
          run_id: "run-1",
          telemetry_state: "lease_expired",
          heartbeat_age_s: 420,
          threshold_s: 300,
          attention_class: "severity",
          reason: "Worker lease expired on att-1",
        },
        { actor: "System", tier: "blocking", origin: "attention" },
      ),
    );
    assert.equal(state.staleRunsCount, 1);
    assert.equal(state.staleByRunId["run-1"].telemetry_state, "lease_expired");
    assert.equal(state.lastSeq, 9);
  });

  describe("stale records follow the server's current view", () => {
    const stalePayload = {
      run_id: "run-1",
      telemetry_state: "lease_expired",
      heartbeat_age_s: 420,
      threshold_s: 300,
      attention_class: "severity",
      reason: "Worker lease expired on att-1",
    };
    const snapshotWith = (
      seq: number,
      status: string,
      staleRunsCount: number,
      runIds: string[] = ["run-1"],
    ) =>
      makeEnvelope("snapshot", seq, {
        runs: runIds.map((run_id) => ({
          run_id,
          dag_id: "dag-1",
          status,
          started_at: null,
          finished_at: null,
          node_states: {},
          cost_usd: 0,
        })),
        attention_summary: {},
        pending_gates_count: 0,
        stale_runs_count: staleRunsCount,
      });

    it("a live heartbeat clears the run's stale record", () => {
      let next = applyWorkshopStreamEvent(state, makeEnvelope("run.stale", 1, stalePayload));
      assert.equal(next.staleRunsCount, 1);
      next = applyWorkshopStreamEvent(
        next,
        makeEnvelope("attempt.heartbeat", 2, { node_id: "n1" } as never),
      );
      assert.deepEqual(next.staleByRunId, {});
      assert.equal(next.staleRunsCount, 0);
    });

    it("a heartbeat for another run leaves this run's stale record alone", () => {
      let next = applyWorkshopStreamEvent(state, makeEnvelope("run.stale", 1, stalePayload));
      next = applyWorkshopStreamEvent(
        next,
        makeEnvelope("attempt.heartbeat", 2, { node_id: "n1" } as never, {
          run_id: "run-2",
          attempt_id: "att-2",
        }),
      );
      assert.deepEqual(Object.keys(next.staleByRunId), ["run-1"]);
      assert.equal(next.staleRunsCount, 1);
    });

    it("a snapshot reporting no stale runs clears every stale record", () => {
      let next = applyWorkshopStreamEvent(state, makeEnvelope("run.stale", 1, stalePayload));
      next = applyWorkshopStreamEvent(next, snapshotWith(2, "running", 0));
      assert.deepEqual(next.staleByRunId, {});
      assert.equal(next.staleRunsCount, 0);
    });

    it("a snapshot that shows the run finished drops its stale record", () => {
      for (const status of ["completed", "failed", "cancelled", "timed_out"]) {
        let next = applyWorkshopStreamEvent(state, makeEnvelope("run.stale", 1, stalePayload));
        next = applyWorkshopStreamEvent(next, snapshotWith(2, status, 1, ["run-1", "run-2"]));
        assert.deepEqual(next.staleByRunId, {}, status);
      }
    });

    it("a snapshot without the run drops its stale record", () => {
      let next = applyWorkshopStreamEvent(state, makeEnvelope("run.stale", 1, stalePayload));
      next = applyWorkshopStreamEvent(next, snapshotWith(2, "running", 1, ["run-2"]));
      assert.deepEqual(next.staleByRunId, {});
    });

    it("a snapshot that still shows the run unfinished and stale keeps its record", () => {
      let next = applyWorkshopStreamEvent(state, makeEnvelope("run.stale", 1, stalePayload));
      next = applyWorkshopStreamEvent(next, snapshotWith(2, "running", 1));
      assert.equal(next.staleByRunId["run-1"].telemetry_state, "lease_expired");
      assert.equal(next.staleRunsCount, 1);
    });
  });

  it("preserves UNKNOWN cost strictly and never coerces missing cost to $0", () => {
    assert.equal(normalizeCostUsd(UNKNOWN_COST), UNKNOWN_COST);
    assert.equal(normalizeCostUsd(null), UNKNOWN_COST);
    assert.equal(normalizeCostUsd(undefined), UNKNOWN_COST);
    assert.equal(normalizeCostUsd(Number.NaN), UNKNOWN_COST);
    assert.equal(normalizeCostUsd(-1), UNKNOWN_COST);
    assert.equal(normalizeCostUsd(0), 0);
    assert.equal(normalizeCostUsd(1.25), 1.25);

    assert.equal(formatCostUsd(UNKNOWN_COST), UNKNOWN_COST);
    assert.equal(formatCostUsd(null), UNKNOWN_COST);
    assert.equal(formatCostUsd(undefined), UNKNOWN_COST);
    assert.equal(formatCostUsd(0), "$0.00");
    assert.equal(formatCostUsd(0.0034), "$0.0034");
    assert.equal(formatCostUsd(2.5), "$2.50");
  });

  it("parseWorkshopStreamEvent fails closed on unknown event types and malformed envelopes", () => {
    assert.equal(parseWorkshopStreamEvent(null), null);
    assert.equal(parseWorkshopStreamEvent({ event_type: "evil.event", seq: 1 }), null);
    assert.equal(
      parseWorkshopStreamEvent({
        event_type: "snapshot",
        seq: "bad",
        workspace_id: "ws-1",
        timestamp: "2026-12-16T18:00:00Z",
        payload: {},
      }),
      null,
    );

    const valid = parseWorkshopStreamEvent(
      makeEnvelope("run.stale", 12, {
        run_id: "run-9",
        telemetry_state: "missing",
        heartbeat_age_s: null,
        threshold_s: 300,
        attention_class: "blocking",
        reason: "Missing heartbeat telemetry",
      }),
    );
    assert.ok(valid !== null);
    assert.equal(valid.event_type, "run.stale");
    assert.equal(valid.seq, 12);
  });
});

describe("workshopStream — subscription, reconnect, cleanup & single shared connection", () => {
  it("subscribes, reconnects with backoff on error, and cleans up timers on unsubscribe", () => {
    const created: FakeEventSource[] = [];
    const timers: Array<{ fn: () => void; ms: number; cancelled: boolean }> = [];
    const received: WorkshopStreamEvent[] = [];
    const errors: string[] = [];
    let opens = 0;

    assert.equal(
      workshopStreamUrl("ws/1", { once: true, pollIntervalMs: 500 }),
      "/v1/workspaces/ws%2F1/stream?once=true&poll_interval_ms=500",
    );

    const unsubscribe = subscribeWorkshopRuns(
      "ws-1",
      {
        onOpen: () => {
          opens += 1;
        },
        onEvent: (ev) => {
          received.push(ev);
        },
        onError: (msg) => {
          errors.push(msg);
        },
      },
      {
        initialReconnectDelayMs: 200,
        maxReconnectDelayMs: 800,
        eventSourceFactory: (url, init) => {
          const src = new FakeEventSource(url, init);
          created.push(src);
          return src;
        },
        scheduleTimer: (fn, ms) => {
          const rec = { fn, ms, cancelled: false };
          timers.push(rec);
          return rec;
        },
        cancelTimer: (handle) => {
          (handle as { cancelled: boolean }).cancelled = true;
        },
      },
    );

    assert.equal(created.length, 1);
    assert.equal(created[0].url, "/v1/workspaces/ws-1/stream");
    assert.equal(created[0].init?.withCredentials, true);

    created[0].emitOpen();
    assert.equal(opens, 1);

    created[0].emit(
      "run.stale",
      makeEnvelope("run.stale", 4, {
        run_id: "run-1",
        telemetry_state: "stale",
        heartbeat_age_s: 360,
        threshold_s: 300,
        attention_class: "blocking",
        reason: "Heartbeat stale",
      }),
    );
    assert.equal(received.length, 1);

    // Drop connection -> closes first source and schedules reconnect at 200ms
    created[0].emitError();
    assert.equal(created[0].closed, true);
    assert.equal(errors.length, 1);
    assert.equal(timers.length, 1);
    assert.equal(timers[0].ms, 200);

    // Fire reconnect -> creates second source; dropping again doubles backoff to 400ms
    timers[0].fn();
    assert.equal(created.length, 2);
    created[1].emitError();
    assert.equal(timers.length, 2);
    assert.equal(timers[1].ms, 400);

    // Unsubscribe cancels pending timer and leaves zero live EventSources
    unsubscribe();
    assert.equal(timers[1].cancelled, true);
    assert.equal(created[1].closed, true);
  });

  it("WorkshopStreamRegistry shares exactly ONE EventSource across 5 simultaneous modules", () => {
    const created: FakeEventSource[] = [];
    const registry = new WorkshopStreamRegistry({
      reconnect: false,
      eventSourceFactory: (url, init) => {
        const src = new FakeEventSource(url, init);
        created.push(src);
        return src;
      },
    });

    const notifications = [0, 0, 0, 0, 0];
    const unsubs = notifications.map((_, idx) =>
      registry.subscribe("ws-shared", () => {
        notifications[idx] += 1;
      }),
    );

    // 5 modules mounted -> strictly 1 EventSource opened
    assert.equal(created.length, 1);
    assert.equal(registry.subscriberCount("ws-shared"), 5);
    assert.equal(registry.activeChannelCount(), 1);

    created[0].emit(
      "snapshot",
      makeEnvelope(
        "snapshot",
        1,
        {
          runs: [
            {
              run_id: "run-shared",
              dag_id: "eng-dag",
              status: "running",
              started_at: "2026-12-16T18:00:00Z",
              finished_at: null,
              node_states: {},
              cost_usd: UNKNOWN_COST,
            },
          ],
          attention_summary: {},
          pending_gates_count: 0,
          stale_runs_count: 0,
        },
        { workspace_id: "ws-shared", run_id: null, node_run_id: null, attempt_id: null },
      ),
    );

    // Every mounted module received the update and sees the exact same snapshot
    assert.deepEqual(notifications, [1, 1, 1, 1, 1]);
    assert.equal(registry.getSnapshot("ws-shared").runsById["run-shared"].cost_usd, UNKNOWN_COST);

    // Unsubscribing 4 modules keeps the single connection alive
    for (let i = 0; i < 4; i++) unsubs[i]();
    assert.equal(created[0].closed, false);
    assert.equal(registry.subscriberCount("ws-shared"), 1);

    // Unsubscribing the 5th and final module tears down the connection cleanly
    unsubs[4]();
    assert.equal(created[0].closed, true);
    assert.equal(registry.activeChannelCount(), 0);

    // Null workspace opens zero connections
    const noop = registry.subscribe(null, () => {});
    assert.equal(created.length, 1);
    noop();
  });
});

describe("workshopStream — evidence export & canonical gate settlement helpers", () => {
  it("fetchRunEvidence preserves UNKNOWN cost and downloadRunEvidence emits JSON + Markdown", async () => {
    const capturedPaths: string[] = [];
    const bundle = await fetchRunEvidence("run/42", async <T>(path: string): Promise<T> => {
      capturedPaths.push(path);
      return {
        run_id: "run/42",
        workspace_id: "ws-1",
        project_id: "proj-1",
        status: "completed",
        graph_id: "g-1",
        graph_content_hash: "sha256-deadbeef",
        node_run_count: 2,
        attempt_count: 2,
        complete: true,
        missing: [],
        total_cost_usd: "UNKNOWN",
        cost_records: [
          {
            attempt_id: "att-1",
            node_run_id: "nr-1",
            cost_usd: "UNKNOWN",
            input_tokens: "UNKNOWN",
            output_tokens: "UNKNOWN",
            total_tokens: "UNKNOWN",
            model: null,
          },
        ],
        verification_reports: [],
        attempt_retros: [],
        eval_scores: [],
        rubric_bindings: [],
        node_runs: [],
        summary_md: "# Run Evidence Bundle: run/42\n- **Total Cost (USD):** `UNKNOWN`",
      } as T;
    });

    assert.deepEqual(capturedPaths, ["/v1/dag-runs/run%2F42/evidence"]);
    assert.equal(bundle.total_cost_usd, UNKNOWN_COST);
    assert.equal(bundle.cost_records[0].cost_usd, UNKNOWN_COST);

    const downloaded: DownloadArtifact[] = [];
    const { artifacts } = downloadRunEvidence(bundle as RunEvidenceBundle, {
      triggerDownload: (art) => downloaded.push(art),
    });
    assert.equal(artifacts.length, 2);
    assert.equal(downloaded.length, 2);
    assert.equal(downloaded[0].filename, "run-evidence-run_42.json");
    assert.equal(downloaded[1].filename, "run-evidence-run_42.md");
    assert.ok(downloaded[0].content.includes('"total_cost_usd": "UNKNOWN"'));
    assert.ok(downloaded[1].content.includes("`UNKNOWN`"));
  });

  it("settleWorkshopGate routes strictly through canonical HITL or cancel doors and refuses arbitrary hrefs", async () => {
    const hitlCalls: Array<{ runId: string; nodeId: string; body: Record<string, unknown> }> = [];
    await settleWorkshopGate(
      "/v1/hitl/run-7/review_node/answer",
      { verdict: "approved" },
      {
        submitHitl: async (runId, nodeId, body) => {
          hitlCalls.push({ runId, nodeId, body });
          return { ok: true };
        },
      },
    );
    assert.deepEqual(hitlCalls, [
      { runId: "run-7", nodeId: "review_node", body: { verdict: "approved" } },
    ]);

    const cancelCalls: string[] = [];
    await settleWorkshopGate(
      null,
      {},
      {
        cancelHref: "/v1/dag-runs/run-7/cancel",
        action: "cancel",
        postCancel: async <T>(path: string): Promise<T> => {
          cancelCalls.push(path);
          return { cancelled: true } as T;
        },
      },
    );
    assert.deepEqual(cancelCalls, ["/v1/dag-runs/run-7/cancel"]);

    await assert.rejects(
      () => settleWorkshopGate("https://evil.example/steal", { verdict: "approved" }),
      /no canonical HITL answer_href or cancel_href/,
    );
  });
});
