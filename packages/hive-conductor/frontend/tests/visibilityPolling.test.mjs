import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { after, before, describe, it } from "node:test";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_ROOT = path.resolve(__dirname, "..");

/** Deterministic fake timer harness for interval and timeout tests. */
function createFakeTimers() {
  let now = 0;
  let nextId = 1;
  /** @type {Map<number, { fn: () => void, intervalMs: number | null, nextRunAt: number }>} */
  const timers = new Map();

  const setIntervalFn = (fn, ms = 0) => {
    const id = nextId++;
    timers.set(id, { fn, intervalMs: Math.max(0, Number(ms) || 0), nextRunAt: now + Math.max(0, Number(ms) || 0) });
    return id;
  };

  const clearIntervalFn = (id) => {
    timers.delete(id);
  };

  const setTimeoutFn = (fn, ms = 0) => {
    const id = nextId++;
    timers.set(id, { fn, intervalMs: null, nextRunAt: now + Math.max(0, Number(ms) || 0) });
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
        if (entry.nextRunAt <= target && entry.nextRunAt < earliestAt) {
          earliestAt = entry.nextRunAt;
          earliestId = id;
        }
      }
      if (earliestId === null) break;
      const entry = timers.get(earliestId);
      if (!entry) continue;
      now = entry.nextRunAt;
      if (entry.intervalMs === null) {
        timers.delete(earliestId);
      } else {
        entry.nextRunAt = now + entry.intervalMs;
      }
      entry.fn();
    }
    now = target;
  };

  return {
    setIntervalFn,
    clearIntervalFn,
    setTimeoutFn,
    clearTimeoutFn,
    advance,
    activeCount: () => timers.size,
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
    dispatchVisibilityChange() {
      for (const listener of [...listeners]) {
        listener();
      }
    },
    listenerCount() {
      return listeners.size;
    },
  };
}

/** Minimal mock window + localStorage for `uiState` and banner trigger tests. */
function createMockBrowserEnv(timers) {
  const storage = new Map();
  /** @type {Map<string, Set<(ev: unknown) => void>>} */
  const listeners = new Map();

  const localStorageMock = {
    getItem(key) {
      return storage.has(key) ? storage.get(key) : null;
    },
    setItem(key, value) {
      storage.set(key, String(value));
    },
    removeItem(key) {
      storage.delete(key);
    },
    clear() {
      storage.clear();
    },
  };

  const windowMock = {
    addEventListener(type, listener) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(listener);
    },
    removeEventListener(type, listener) {
      listeners.get(type)?.delete(listener);
    },
    dispatchEvent(event) {
      const set = listeners.get(event.type);
      if (!set) return true;
      for (const listener of [...set]) {
        listener(event);
      }
      return true;
    },
    setTimeout: timers.setTimeoutFn,
    clearTimeout: timers.clearTimeoutFn,
    setInterval() {
      throw new Error("setInterval must not be called by LandingSuggestionBanner triggers");
    },
    clearInterval() {},
    listenerCount(type) {
      return listeners.get(type)?.size ?? 0;
    },
  };

  return { localStorageMock, windowMock };
}

/** @type {import("vite").ViteDevServer} */
let viteServer;
let visibilityMod;
let uiStateMod;

before(async () => {
  viteServer = await createServer({
    root: FRONTEND_ROOT,
    configFile: false,
    optimizeDeps: { noDiscovery: true },
    server: { middlewareMode: true, hmr: false },
    appType: "custom",
    logLevel: "error",
  });
  visibilityMod = await viteServer.ssrLoadModule("/src/hooks/useVisibilityInterval.ts");
  uiStateMod = await viteServer.ssrLoadModule("/src/lib/uiState.ts");
});

after(async () => {
  if (viteServer) {
    await viteServer.close();
  }
});

describe("subscribeVisibilityInterval", () => {
  it("ticks while visible, pauses completely while hidden, and catches up once on visibility return", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(false);
    let calls = 0;

    const stop = visibilityMod.subscribeVisibilityInterval(
      () => {
        calls += 1;
      },
      3_000,
      {
        doc,
        setIntervalFn: timers.setIntervalFn,
        clearIntervalFn: timers.clearIntervalFn,
      },
    );

    // No spurious immediate call on mount while visible.
    assert.equal(calls, 0);
    assert.equal(timers.activeCount(), 1);

    // Visible ticks fire on cadence.
    timers.advance(9_000);
    assert.equal(calls, 3);

    // Hide the tab: timer is torn down and zero polls fire across 30s.
    doc.setHidden(true);
    assert.equal(timers.activeCount(), 0);
    timers.advance(30_000);
    assert.equal(calls, 3);

    // Return to visible: immediate catch-up call + timer re-armed.
    doc.setHidden(false);
    assert.equal(calls, 4);
    assert.equal(timers.activeCount(), 1);

    // Normal cadence resumes after visibility return.
    timers.advance(6_000);
    assert.equal(calls, 6);

    // Cleanup stops timers and removes visibilitychange listener.
    stop();
    assert.equal(timers.activeCount(), 0);
    assert.equal(doc.listenerCount(), 0);
    doc.setHidden(true);
    doc.setHidden(false);
    timers.advance(30_000);
    assert.equal(calls, 6);
  });

  it("does not double-fire on spurious visibilitychange while already visible", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(false);
    let calls = 0;

    const stop = visibilityMod.subscribeVisibilityInterval(
      () => {
        calls += 1;
      },
      10_000,
      {
        doc,
        setIntervalFn: timers.setIntervalFn,
        clearIntervalFn: timers.clearIntervalFn,
      },
    );

    doc.dispatchVisibilityChange();
    assert.equal(calls, 0);

    stop();
  });

  it("starts paused when mounted while hidden and catches up on first show", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(true);
    let calls = 0;

    const stop = visibilityMod.subscribeVisibilityInterval(
      () => {
        calls += 1;
      },
      5_000,
      {
        doc,
        setIntervalFn: timers.setIntervalFn,
        clearIntervalFn: timers.clearIntervalFn,
      },
    );

    assert.equal(timers.activeCount(), 0);
    timers.advance(25_000);
    assert.equal(calls, 0);

    doc.setHidden(false);
    assert.equal(calls, 1);
    assert.equal(timers.activeCount(), 1);

    timers.advance(5_000);
    assert.equal(calls, 2);

    stop();
  });

  it("returns a no-op cleanup for non-positive or non-finite intervals", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(false);
    let calls = 0;

    const stopZero = visibilityMod.subscribeVisibilityInterval(() => {
      calls += 1;
    }, 0, { doc, setIntervalFn: timers.setIntervalFn, clearIntervalFn: timers.clearIntervalFn });
    const stopNaN = visibilityMod.subscribeVisibilityInterval(() => {
      calls += 1;
    }, Number.NaN, { doc, setIntervalFn: timers.setIntervalFn, clearIntervalFn: timers.clearIntervalFn });

    assert.equal(timers.activeCount(), 0);
    assert.equal(doc.listenerCount(), 0);
    stopZero();
    stopNaN();
    assert.equal(calls, 0);
  });

  it("skips a racing tick if document.hidden flipped true before visibilitychange fired", () => {
    const timers = createFakeTimers();
    let hidden = false;
    const listeners = new Set();
    const doc = {
      get hidden() {
        return hidden;
      },
      addEventListener(type, listener) {
        if (type === "visibilitychange") listeners.add(listener);
      },
      removeEventListener(type, listener) {
        if (type === "visibilitychange") listeners.delete(listener);
      },
    };
    let calls = 0;

    const stop = visibilityMod.subscribeVisibilityInterval(() => {
      calls += 1;
    }, 2_000, { doc, setIntervalFn: timers.setIntervalFn, clearIntervalFn: timers.clearIntervalFn });

    // Flip hidden without firing visibilitychange yet.
    hidden = true;
    timers.advance(2_000);
    assert.equal(calls, 0);
    assert.equal(timers.activeCount(), 0);

    // Returning to visible triggers catch-up because the hidden tick marked wasHidden.
    hidden = false;
    for (const listener of [...listeners]) listener();
    assert.equal(calls, 1);
    assert.equal(timers.activeCount(), 1);

    stop();
  });
});

function withMockBrowserGlobals(windowMock, localStorageMock, fn) {
  const prevWindowDesc = Object.getOwnPropertyDescriptor(globalThis, "window");
  const prevStorageDesc = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "window", { value: windowMock, configurable: true, writable: true });
  Object.defineProperty(globalThis, "localStorage", { value: localStorageMock, configurable: true, writable: true });
  try {
    return fn();
  } finally {
    if (prevWindowDesc) Object.defineProperty(globalThis, "window", prevWindowDesc);
    else delete globalThis.window;
    if (prevStorageDesc) Object.defineProperty(globalThis, "localStorage", prevStorageDesc);
    else delete globalThis.localStorage;
  }
}

describe("uiState landing events and LandingSuggestionBanner triggers", () => {
  it("dispatches LANDING_PATTERN_CHANGED_EVENT on write, suppress, clear, clearUiState, and account switch", () => {
    const timers = createFakeTimers();
    const { localStorageMock, windowMock } = createMockBrowserEnv(timers);

    withMockBrowserGlobals(windowMock, localStorageMock, () => {
      let events = 0;
      windowMock.addEventListener(uiStateMod.LANDING_PATTERN_CHANGED_EVENT, () => {
        events += 1;
      });

      assert.equal(uiStateMod.LANDING_PATTERN_CHANGED_EVENT, "hive:landing-pattern-changed");

      // Default landing path (/home) is ignored and must not dispatch.
      uiStateMod.writeLandingNavPattern({ path: "/home", streak: 3, lastAtMs: 1_000 });
      assert.equal(events, 0);

      // Valid pattern write dispatches once.
      uiStateMod.writeLandingNavPattern({ path: "/goals", streak: 3, lastAtMs: 2_000 });
      assert.equal(events, 1);

      // Suppression dispatches once.
      uiStateMod.suppressLandingSuggestion("/goals");
      assert.equal(events, 2);

      // Explicit pattern clear dispatches once.
      uiStateMod.clearLandingNavPattern();
      assert.equal(events, 3);

      // Full UI state clear dispatches once.
      uiStateMod.clearUiState();
      assert.equal(events, 4);

      // Switching account owner clears previous owner's state and dispatches once.
      uiStateMod.claimUiState("user-a");
      assert.equal(events, 4);
      uiStateMod.claimUiState("user-b");
      assert.equal(events, 5);
    });
  });

  it("refreshes on mount, same-tab custom event, cross-tab storage event, and visibility return with ZERO 2s polling", () => {
    const timers = createFakeTimers();
    const doc = createMockDocument(false);
    const { localStorageMock, windowMock } = createMockBrowserEnv(timers);

    withMockBrowserGlobals(windowMock, localStorageMock, () => {
      let refreshes = 0;
      const stop = uiStateMod.subscribeLandingSuggestionTriggers(
        () => {
          refreshes += 1;
        },
        { win: windowMock, doc },
      );

      // Deferred mount read runs on next tick (0ms).
      assert.equal(refreshes, 0);
      timers.advance(0);
      assert.equal(refreshes, 1);

      // Advancing 60 seconds fires ZERO polling refreshes (2s polling storm is gone).
      timers.advance(60_000);
      assert.equal(refreshes, 1);

      // Same-tab writes trigger immediate refresh via LANDING_PATTERN_CHANGED_EVENT.
      uiStateMod.writeLandingNavPattern({ path: "/goals", streak: 3, lastAtMs: 5_000 });
      assert.equal(refreshes, 2);

      uiStateMod.suppressLandingSuggestion("/goals");
      assert.equal(refreshes, 3);

      // Cross-tab storage events refresh for relevant keys or storage clear (key === null).
      windowMock.dispatchEvent({ type: "storage", key: uiStateMod.LANDING_NAV_PATTERN_KEY });
      assert.equal(refreshes, 4);

      windowMock.dispatchEvent({ type: "storage", key: uiStateMod.LANDING_SUGGESTION_SUPPRESSED_KEY });
      assert.equal(refreshes, 5);

      windowMock.dispatchEvent({ type: "storage", key: null });
      assert.equal(refreshes, 6);

      // Unrelated storage keys must NOT trigger a refresh.
      windowMock.dispatchEvent({ type: "storage", key: "hive_appearance" });
      assert.equal(refreshes, 6);

      // Visibility: spurious visible event and hide do not refresh; hidden -> visible does.
      doc.dispatchVisibilityChange();
      assert.equal(refreshes, 6);
      doc.setHidden(true);
      assert.equal(refreshes, 6);
      doc.setHidden(false);
      assert.equal(refreshes, 7);

      // Cleanup detaches every listener.
      stop();
      assert.equal(windowMock.listenerCount("storage"), 0);
      assert.equal(windowMock.listenerCount(uiStateMod.LANDING_PATTERN_CHANGED_EVENT), 0);
      assert.equal(doc.listenerCount(), 0);
      uiStateMod.writeLandingNavPattern({ path: "/chat", streak: 4, lastAtMs: 6_000 });
      doc.setHidden(true);
      doc.setHidden(false);
      assert.equal(refreshes, 7);
    });
  });
});

describe("frontend poller wiring contracts", () => {
  const migratedFiles = [
    "src/components/LandingSuggestionBanner.tsx",
    "src/pages/Missions.tsx",
    "src/pages/Goals.tsx",
    "src/pages/DagRuns.tsx",
    "src/pages/Evolution.tsx",
    "src/context/AuthorizationContext.tsx",
    "src/components/SetupChecklist.tsx",
  ];

  it("removes bare setInterval calls from LandingSuggestionBanner and all 6 migrated pollers", () => {
    for (const relPath of migratedFiles) {
      const source = readFileSync(path.join(FRONTEND_ROOT, relPath), "utf8");
      const codeLines = source
        .split("\n")
        .filter((line) => !line.trim().startsWith("//") && !line.trim().startsWith("*"));
      const hasRawSetInterval = codeLines.some((line) => /\bsetInterval\s*\(/.test(line));
      assert.equal(hasRawSetInterval, false, `${relPath} must not contain bare setInterval() calls`);
    }
  });

  it("wires useVisibilityInterval / subscribeVisibilityInterval into all 6 pollers", () => {
    for (const relPath of migratedFiles.slice(1)) {
      const source = readFileSync(path.join(FRONTEND_ROOT, relPath), "utf8");
      assert.match(
        source,
        /\b(useVisibilityInterval|subscribeVisibilityInterval)\s*\(/,
        `${relPath} must use visibility-aware interval helper`,
      );
    }
  });
});
