import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { after, before, describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = path.resolve(__dirname, "..");

/** Deterministic fake timer harness for timeout tests. */
function createFakeTimers() {
  let now = 0;
  let nextId = 1;
  /** @type {Map<number, { fn: () => void, runAt: number }>} */
  const timers = new Map();

  const setTimeoutFn = (fn, ms = 0) => {
    const id = nextId++;
    timers.set(id, { fn, runAt: now + Math.max(0, Number(ms) || 0) });
    return id;
  };

  const clearTimeoutFn = (id) => {
    timers.delete(id);
  };

  const advance = (ms) => {
    const target = now + ms;
    while (true) {
      let earliestId = null;
      let earliestAt = Infinity;
      for (const [id, entry] of timers.entries()) {
        if (entry.runAt <= target && entry.runAt < earliestAt) {
          earliestAt = entry.runAt;
          earliestId = id;
        }
      }
      if (earliestId === null) break;
      const entry = timers.get(earliestId);
      timers.delete(earliestId);
      if (!entry) continue;
      now = entry.runAt;
      entry.fn();
    }
    now = target;
  };

  return {
    setTimeoutFn,
    clearTimeoutFn,
    advance,
    activeCount: () => timers.size,
    nextDelayMs: () => {
      let min = Infinity;
      for (const entry of timers.values()) {
        if (entry.runAt - now < min) min = entry.runAt - now;
      }
      return min;
    },
  };
}

/** Minimal mock document supporting `hidden` and `visibilitychange`. */
function createMockDocument(initialHidden = false) {
  let hidden = initialHidden;
  const listeners = new Set();
  return {
    get hidden() {
      return hidden;
    },
    addEventListener(type, listener) {
      if (type === "visibilitychange") listeners.add(listener);
    },
    removeEventListener(type, listener) {
      if (type === "visibilitychange") listeners.delete(listener);
    },
    setHidden(nextHidden) {
      hidden = nextHidden;
      for (const listener of [...listeners]) {
        listener();
      }
    },
    listenerCount() {
      return listeners.size;
    },
  };
}

/** Fake EventSource factory tracking every opened connection and frame. */
function createMockEventSourceFactory() {
  /** @type {Array<{ url: string, init: { withCredentials: boolean }, closed: boolean, emit: (type: string, data: string) => void, open: () => void, fail: () => void }>} */
  const instances = [];

  const createEventSource = (url, init) => {
    /** @type {Map<string, Set<(ev: { data: string }) => void>>} */
    const listeners = new Map();
    const record = {
      url,
      init,
      closed: false,
      onopen: null,
      onerror: null,
      addEventListener(type, listener) {
        if (!listeners.has(type)) listeners.set(type, new Set());
        listeners.get(type).add(listener);
      },
      removeEventListener(type, listener) {
        listeners.get(type)?.delete(listener);
      },
      close() {
        record.closed = true;
      },
      emit(type, data) {
        for (const listener of [...(listeners.get(type) ?? [])]) {
          listener({ data });
        }
      },
      open() {
        record.onopen?.({});
      },
      fail() {
        record.onerror?.({});
      },
    };
    instances.push(record);
    return record;
  };

  return { instances, createEventSource };
}

/** @type {import("vite").ViteDevServer} */
let viteServer;
let eventStreamMod;

before(async () => {
  viteServer = await createServer({
    root: FRONTEND_ROOT,
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
    logLevel: "error",
  });
  eventStreamMod = await viteServer.ssrLoadModule("/src/context/EventStreamContext.tsx");
});

after(async () => {
  if (viteServer) {
    await viteServer.close();
  }
});

describe("computeReconnectBackoffMs", () => {
  it("grows exponentially from 1s and caps at 30s", () => {
    assert.equal(eventStreamMod.computeReconnectBackoffMs(0), 1_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(1), 2_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(2), 4_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(3), 8_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(4), 16_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(5), 30_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(12), 30_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(-3), 1_000);
    assert.equal(eventStreamMod.computeReconnectBackoffMs(Number.NaN), 1_000);
  });
});

describe("createEventStreamController", () => {
  it("opens at most one shared EventSource per tab and routes events to matching subscribers", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(false);
    const factory = createMockEventSourceFactory();

    const controller = eventStreamMod.createEventStreamController({
      createEventSource: factory.createEventSource,
      doc,
      setTimeoutFn: timers.setTimeoutFn,
      clearTimeoutFn: timers.clearTimeoutFn,
    });

    const profileEvents = [];
    const permEvents = [];
    const sessionEvents = [];

    const unsub1 = controller.subscribe("profile.updated", (ev) => profileEvents.push(ev));
    const unsub2 = controller.subscribe("profile.updated", () => {
      throw new Error("subscriber failure must be isolated");
    });
    const unsub3 = controller.subscribe("permissions.changed", (ev) => permEvents.push(ev));
    const unsub4 = controller.subscribe("session.invalidated", (ev) => sessionEvents.push(ev));

    controller.start();
    // Repeated start() is idempotent — never opens a duplicate EventSource.
    controller.start();

    assert.equal(factory.instances.length, 1);
    assert.equal(factory.instances[0].url, "/v1/events/stream");
    assert.deepEqual(factory.instances[0].init, { withCredentials: true });
    assert.equal(controller.isConnected(), true);
    assert.equal(controller.subscriberCount(), 4);
    assert.equal(controller.subscriberCount("profile.updated"), 2);

    factory.instances[0].open();
    factory.instances[0].emit(
      "profile.updated",
      JSON.stringify({ event_type: "profile.updated", version: "7", ts: 123.4, detail: { op: "patch" } }),
    );
    factory.instances[0].emit(
      "permissions.changed",
      JSON.stringify({ event_type: "permissions.changed", version: "2", ts: 124.0 }),
    );
    factory.instances[0].emit("session.invalidated", "not-valid-json");

    assert.equal(profileEvents.length, 1);
    assert.equal(profileEvents[0].version, "7");
    assert.deepEqual(profileEvents[0].detail, { op: "patch" });
    assert.equal(permEvents.length, 1);
    assert.equal(permEvents[0].version, "2");
    assert.equal(sessionEvents.length, 1);
    assert.equal(sessionEvents[0].event_type, "session.invalidated");
    assert.equal(sessionEvents[0].version, "");

    unsub1();
    unsub2();
    unsub3();
    unsub4();
    assert.equal(controller.subscriberCount(), 0);

    controller.stop();
    assert.equal(factory.instances[0].closed, true);
    assert.equal(controller.isConnected(), false);
    assert.equal(doc.listenerCount(), 0);
  });

  it("applies capped exponential backoff on error and resets backoff after onopen", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(false);
    const factory = createMockEventSourceFactory();

    const controller = eventStreamMod.createEventStreamController({
      createEventSource: factory.createEventSource,
      doc,
      setTimeoutFn: timers.setTimeoutFn,
      clearTimeoutFn: timers.clearTimeoutFn,
    });

    controller.start();
    assert.equal(factory.instances.length, 1);

    const expectedDelays = [1_000, 2_000, 4_000, 8_000, 16_000, 30_000, 30_000];
    for (const expectedMs of expectedDelays) {
      const current = factory.instances[factory.instances.length - 1];
      current.fail();
      assert.equal(current.closed, true);
      assert.equal(timers.activeCount(), 1);
      assert.equal(timers.nextDelayMs(), expectedMs);
      timers.advance(expectedMs - 1);
      assert.equal(factory.instances[factory.instances.length - 1], current);
      timers.advance(1);
      assert.notEqual(factory.instances[factory.instances.length - 1], current);
    }

    // Successful open resets backoff back to 1s.
    const healthy = factory.instances[factory.instances.length - 1];
    healthy.open();
    healthy.fail();
    assert.equal(timers.nextDelayMs(), 1_000);

    controller.stop();
    assert.equal(timers.activeCount(), 0);
  });

  it("pauses reconnect loops while document.hidden is true and reconnects immediately on visibilitychange", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(false);
    const factory = createMockEventSourceFactory();

    const controller = eventStreamMod.createEventStreamController({
      createEventSource: factory.createEventSource,
      doc,
      setTimeoutFn: timers.setTimeoutFn,
      clearTimeoutFn: timers.clearTimeoutFn,
    });

    controller.start();
    assert.equal(factory.instances.length, 1);

    // Hide tab, then connection errors: zero timers scheduled while hidden.
    doc.setHidden(true);
    factory.instances[0].fail();
    assert.equal(factory.instances[0].closed, true);
    assert.equal(timers.activeCount(), 0);
    timers.advance(60_000);
    assert.equal(factory.instances.length, 1);

    // Return to visible: reconnects immediately without waiting for backoff.
    doc.setHidden(false);
    assert.equal(factory.instances.length, 2);
    assert.equal(controller.isConnected(), true);

    // Error while visible schedules backoff timer, then hiding cancels that timer.
    factory.instances[1].fail();
    assert.equal(timers.activeCount(), 1);
    doc.setHidden(true);
    assert.equal(timers.activeCount(), 0);
    timers.advance(60_000);
    assert.equal(factory.instances.length, 2);

    // Showing tab again reconnects immediately.
    doc.setHidden(false);
    assert.equal(factory.instances.length, 3);

    controller.stop();
    assert.equal(factory.instances[2].closed, true);
    assert.equal(timers.activeCount(), 0);
    assert.equal(doc.listenerCount(), 0);
  });
});

describe("frontend SSE wiring contracts", () => {
  it("wraps the authenticated tree in App.tsx with EventStreamProvider", () => {
    const source = readFileSync(path.join(FRONTEND_ROOT, "src/App.tsx"), "utf8");
    assert.match(source, /import\s*\{\s*EventStreamProvider\s*\}\s*from\s*["']\.\/context\/EventStreamContext["']/);
    assert.match(source, /<EventStreamProvider\s+enabled=\{Boolean\(user\)\}>/);
    const providerIdx = source.indexOf("<EventStreamProvider");
    const authIdx = source.indexOf("<AuthorizationProvider>");
    assert.ok(providerIdx > 0 && authIdx > providerIdx, "EventStreamProvider must wrap AuthorizationProvider");
  });

  it("wires LandingSuggestionBanner to refresh on profile.updated SSE events", () => {
    const source = readFileSync(
      path.join(FRONTEND_ROOT, "src/components/LandingSuggestionBanner.tsx"),
      "utf8",
    );
    assert.match(source, /useEventStreamSubscription\s*\(\s*["']profile\.updated["']/);
  });

  it("wires AuthorizationContext to refresh on permissions.changed and session.invalidated SSE events", () => {
    const source = readFileSync(
      path.join(FRONTEND_ROOT, "src/context/AuthorizationContext.tsx"),
      "utf8",
    );
    assert.match(source, /useEventStreamSubscription\s*\(\s*["']permissions\.changed["']/);
    assert.match(source, /useEventStreamSubscription\s*\(\s*["']session\.invalidated["']/);
  });
});
