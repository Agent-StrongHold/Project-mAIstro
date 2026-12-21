import assert from "node:assert/strict";
import { test } from "node:test";
import {
  outcome, PollHttpError, startPollLoop, worstFailure,
  type PollHealth, type PollLoopHost, type FailureKind,
} from "../src/lib/rsi.ts";

function hostFixture() {
  let next = 0;
  const timers = new Map<number, { fn: () => void; delay: number }>();
  const visibility = new Set<() => void>();
  const online = new Set<() => void>();
  const state = { hidden: false, online: true, random: 0.5 };
  const host: PollLoopHost = {
    scheduleTimeout(fn, delay) { const id = ++next; timers.set(id, { fn, delay }); return id; },
    cancelTimeout(id) { timers.delete(id as number); },
    isHidden: () => state.hidden,
    isOnline: () => state.online,
    addVisibilityListener: (cb) => { visibility.add(cb); },
    removeVisibilityListener: (cb) => { visibility.delete(cb); },
    addOnlineListener: (cb) => { online.add(cb); },
    removeOnlineListener: (cb) => { online.delete(cb); },
    random: () => state.random,
  };
  return {
    host, state, timers, visibility, online,
    tick() {
      assert.equal(timers.size, 1, "exactly one next poll");
      const [id, timer] = [...timers][0];
      timers.delete(id);
      timer.fn();
      return timer.delay;
    },
    delay() { assert.equal(timers.size, 1); return [...timers.values()][0].delay; },
  };
}
const settle = async () => { await Promise.resolve(); await Promise.resolve(); };

// These drive the same scheduler RSI.tsx binds to, with no wall-clock bounds.
test("outage retains last data, classifies failures, caps jitter and recovers cadence", async () => {
  const f = hostFixture();
  const health: PollHealth[] = [];
  let data = ["run-1"];
  const replies: PromiseSettledResult<string[]>[] = [
    { status: "rejected", reason: new TypeError("offline") },
    { status: "rejected", reason: new PollHttpError("server-error", 503, "/runs") },
    { status: "rejected", reason: new PollHttpError("unauthorized", 403, "/runs") },
    { status: "fulfilled", value: [] },
  ];
  const loop = startPollLoop({ host: f.host, intervalMs: 100, maxBackoffMs: 400,
    poll: async () => outcome(replies.shift()!, (value) => { data = value; }),
    onHealth: (value) => health.push(value),
  });
  await settle();
  assert.deepEqual(data, ["run-1"]);
  assert.equal(f.delay(), 150); // 200 * .75
  f.tick(); await settle();
  assert.deepEqual(data, ["run-1"]);
  assert.equal(f.delay(), 300); // cap 400 * .75
  f.tick(); await settle();
  assert.equal(f.delay(), 300);
  f.tick(); await settle();
  assert.deepEqual(data, []); // real empty success, not an outage
  assert.equal(f.delay(), 75);
  assert.deepEqual(health, ["unreachable", "server-error", "unauthorized", "ok"]);
  loop.stop();
});

test("slow reply cannot overlap and repeated refreshes coalesce into one rerun", async () => {
  const f = hostFixture();
  const pending: ((value: FailureKind | null) => void)[] = [];
  let calls = 0;
  const loop = startPollLoop({ host: f.host, intervalMs: 100,
    poll: () => { calls++; return new Promise((resolve) => pending.push(resolve)); },
    onHealth: () => {},
  });
  loop.manual(); loop.manual();
  for (const cb of f.online) cb();
  assert.equal(calls, 1);
  assert.equal(f.timers.size, 0);
  pending.shift()!(null); await settle();
  assert.equal(f.delay(), 0);
  f.tick();
  assert.equal(calls, 2);
  pending.shift()!(null); await settle();
  assert.equal(f.delay(), 75);
  loop.stop();
});

test("manual refresh replaces an armed timer instead of adding a second cadence", async () => {
  const f = hostFixture();
  let calls = 0;
  const loop = startPollLoop({ host: f.host, intervalMs: 100,
    poll: async () => { calls++; return "unreachable"; }, onHealth: () => {},
  });
  await settle();
  loop.manual(); await settle();
  assert.equal(calls, 2);
  assert.equal(f.timers.size, 1);
  assert.equal(f.delay(), 300);
  loop.stop();
});

test("hidden and offline pause automatic work and resume immediately", async () => {
  const f = hostFixture();
  f.state.hidden = true;
  let calls = 0;
  const loop = startPollLoop({ host: f.host, intervalMs: 100,
    poll: async () => { calls++; return null; }, onHealth: () => {},
  });
  assert.equal(calls, 0);
  assert.equal(f.timers.size, 0);
  f.state.hidden = false; f.state.online = false;
  for (const cb of f.visibility) cb();
  assert.equal(calls, 0);
  f.state.online = true;
  for (const cb of f.online) cb();
  await settle();
  assert.equal(calls, 1);
  f.state.online = false;
  f.tick(); await settle();
  assert.equal(calls, 1);
  assert.equal(f.timers.size, 0);
  f.state.online = true;
  for (const cb of f.online) cb();
  await settle();
  assert.equal(calls, 2);
  loop.stop();
});

test("stop aborts slow request, removes listeners and ignores a late reply", async () => {
  const f = hostFixture();
  const health: PollHealth[] = [];
  let signal: AbortSignal | undefined;
  let resolve!: (value: null) => void;
  const loop = startPollLoop({ host: f.host, intervalMs: 100,
    poll: (s) => { signal = s; return new Promise((r) => { resolve = r; }); },
    onHealth: (value) => health.push(value),
  });
  loop.manual(); // pending refresh must also die
  loop.stop(); loop.stop();
  assert.equal(signal?.aborted, true);
  assert.equal(f.visibility.size, 0);
  assert.equal(f.online.size, 0);
  resolve(null); await settle();
  loop.manual();
  assert.deepEqual(health, []);
  assert.equal(f.timers.size, 0);
});

test("stop cancels an armed timer", async () => {
  const f = hostFixture();
  const loop = startPollLoop({ host: f.host, intervalMs: 100,
    poll: async () => null, onHealth: () => {},
  });
  await settle();
  assert.equal(f.timers.size, 1);
  loop.stop();
  assert.equal(f.timers.size, 0);
});

test("thrown callback errors are caught and enter backoff", async () => {
  const f = hostFixture();
  const health: PollHealth[] = [];
  const loop = startPollLoop({ host: f.host, intervalMs: 100,
    poll: () => { throw new Error("broken reply"); }, onHealth: (value) => health.push(value),
  });
  await settle();
  assert.deepEqual(health, ["unreachable"]);
  assert.equal(f.delay(), 150);
  loop.stop();
});

test("partial endpoint success applies data without concealing authorization failure", () => {
  let data = "old";
  const failed = outcome<string>({ status: "rejected", reason: new PollHttpError("unauthorized", 401, "/status") }, () => assert.fail());
  const success = outcome({ status: "fulfilled", value: "new" }, (value) => { data = value; });
  assert.equal(data, "new");
  assert.equal(worstFailure(failed, success), "unauthorized");
  assert.equal(worstFailure("server-error", "unauthorized"), "unauthorized");
  assert.equal(worstFailure("unreachable", "server-error"), "server-error");
});
