import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

// Minimal browser storage & document shim for deterministic Node unit testing.
/** A fresh page. Pass an earlier page's `store` to model a reload: what was
 * saved is still there, what was stamped on <html> is not. */
function installBrowserShim(store = new Map<string, string>()) {
  const styleProps = new Map<string, string>();
  const dataset: Record<string, string | undefined> = {};

  const localStorageShim = {
    getItem(key: string) {
      return store.has(key) ? (store.get(key) ?? null) : null;
    },
    setItem(key: string, value: string) {
      store.set(key, String(value));
    },
    removeItem(key: string) {
      store.delete(key);
    },
    clear() {
      store.clear();
    },
  };

  const documentShim = {
    documentElement: {
      dataset,
      style: {
        setProperty(k: string, v: string) {
          styleProps.set(k, v);
        },
        getPropertyValue(k: string) {
          return styleProps.get(k) ?? "";
        },
        removeProperty(k: string) {
          styleProps.delete(k);
        },
      },
    },
  };

  Object.defineProperty(globalThis, "localStorage", {
    value: localStorageShim,
    configurable: true,
    writable: true,
  });
  Object.defineProperty(globalThis, "document", {
    value: documentShim,
    configurable: true,
    writable: true,
  });
  Object.defineProperty(globalThis, "window", {
    value: {
      matchMedia: () => ({ matches: false }),
    },
    configurable: true,
    writable: true,
  });

  return { store, styleProps, dataset };
}

let env = installBrowserShim();

import { applyAppearance } from "../src/lib/appearance.ts";

import {
  ALLOWED_LOOK_TOKEN_KEYS,
  BUILTIN_LOOK_PACKS,
  applyLook,
  getAllLookPacks,
  registerLookPack,
  resetLook,
  resetLookRegistryCacheForTest,
  getActiveLook,
  getLookSnapshot,
  removeCustomLookPack,
  setLook,
  validateLookPack,
} from "../src/lib/looks.ts";
import {
  DEFAULT_FRAME_ID,
  resetFrame,
  resetFrameCacheForTest,
  resolveFrame,
  setFrame,
} from "../src/lib/frames.ts";
import {
  applyAssist,
  assistText,
  getAssistPreferences,
  requiresStepConfirmation,
  resetAssist,
  resetAssistCacheForTest,
  setAssistPreferences,
  toggleAssist,
} from "../src/lib/assist.ts";
import {
  BUILTIN_VIEW_TEMPLATES,
  derivePolicyGateTier,
  formatWaitAge,
  getSelectableTemplatesForSpaceKind,
  partitionTimelineItems,
  resolveFrontPageSlots,
  validateBoardColumns,
  validateViewTemplate,
} from "../src/lib/viewTemplates.ts";
import {
  CONNECTOR_ADDONS,
  TEMPLATE_PACKS,
  addHomeSpace,
  deleteHomeSpace,
  dismissFrontPageSuggestion,
  getEnabledConnectorIds,
  getFrontPageSlotState,
  getHomeSpaces,
  getInitialSpacesForScope,
  getInstalledPackIds,
  getOverviewMode,
  installTemplatePack,
  pinFrontPageItem,
  renameHomeSpace,
  reorderHomeSpace,
  resetHomeSpaces,
  resetHomeSpacesCacheForTest,
  setHomeSpaceView,
  setOverviewMode,
  toggleConnector,
  uninstallTemplatePack,
  unpinFrontPageItem,
} from "../src/lib/homeSpaces.ts";

beforeEach(() => {
  env = installBrowserShim();
  resetLookRegistryCacheForTest();
  resetFrameCacheForTest();
  resetAssistCacheForTest();
  resetHomeSpacesCacheForTest();
});

describe("Layer 1 — Colour-only Look registry (ADR-091626-ba4f §3 / Q2)", () => {
  it("validates all 4 built-in editorial Look packs with strictly 5 colour tokens", () => {
    assert.equal(BUILTIN_LOOK_PACKS.length, 4);
    for (const pack of BUILTIN_LOOK_PACKS) {
      const res = validateLookPack(pack);
      assert.equal(res.ok, true, `Built-in look ${pack.id} must validate`);
      assert.deepEqual(Object.keys(pack.tokens).sort(), [...ALLOWED_LOOK_TOKEN_KEYS].sort());
    }
  });

  it("rejects font, density, spacing, touch-target, and actor-colour overrides", () => {
    const withFontToken = {
      id: "bad-font-look",
      name: "Bad Font Look",
      description: "Attempts to override font and density",
      scheme: "light",
      tokens: {
        "--bg": "#ffffff",
        "--surface": "#f9f9f9",
        "--bloom": "linear-gradient(180deg, #fff, #f4f4f4)",
        "--accent": "#1d4ed8",
        "--accent-on": "#ffffff",
        "--font-body": "Comic Sans MS",
        "--a11y-target": "24px",
        "--actor-human": "#ff00ff",
      },
    };
    const res1 = validateLookPack(withFontToken);
    assert.equal(res1.ok, false);
    if (!res1.ok) {
      assert.ok(res1.errors.some((e) => e.includes("--font-body")));
      assert.ok(res1.errors.some((e) => e.includes("--a11y-target")));
      assert.ok(res1.errors.some((e) => e.includes("--actor-human")));
    }

    const withTopLevelDensity = {
      id: "bad-density",
      name: "Bad Density",
      description: "Top-level density key",
      scheme: "light",
      density: "compact",
      fontSize: "12px",
      tokens: {
        "--bg": "#ffffff",
        "--surface": "#f9f9f9",
        "--bloom": "#ffffff",
        "--accent": "#1d4ed8",
        "--accent-on": "#ffffff",
      },
    };
    const res2 = validateLookPack(withTopLevelDensity);
    assert.equal(res2.ok, false);
    if (!res2.ok) {
      assert.ok(res2.errors.some((e) => e.includes('"density"')));
      assert.ok(res2.errors.some((e) => e.includes('"fontSize"')));
    }

    const withUnsafeCss = {
      id: "unsafe-css",
      name: "Unsafe CSS",
      description: "Injects url()",
      scheme: "light",
      tokens: {
        "--bg": "url(https://evil.example/track.png)",
        "--surface": "#ffffff",
        "--bloom": "#ffffff",
        "--accent": "#1d4ed8",
        "--accent-on": "#ffffff",
      },
    };
    assert.equal(validateLookPack(withUnsafeCss).ok, false);
  });

  it("registers a valid custom colour-only Look and applies only the 5 colour tokens", () => {
    const validCustom = {
      id: "custom-moss",
      name: "Custom Moss",
      description: "Editorial moss palette",
      scheme: "dark",
      tokens: {
        "--bg": "#141a16",
        "--surface": "#1c251f",
        "--bloom": "linear-gradient(180deg, #17201a, #141a16)",
        "--accent": "#87d3a0",
        "--accent-on": "#0e1912",
      },
    };
    const registered = registerLookPack(validCustom);
    assert.equal(registered.ok, true);
    assert.ok(getAllLookPacks().some((p) => p.id === "custom-moss"));

    setLook("custom-moss");
    assert.equal(getActiveLook()?.id, "custom-moss");
    assert.equal(env.dataset.look, "custom-moss");
    assert.equal(env.dataset.scheme, "dark");
    assert.deepEqual([...env.styleProps.keys()].sort(), [...ALLOWED_LOOK_TOKEN_KEYS].sort());
    assert.equal(env.styleProps.get("--accent"), "#87d3a0");

    resetLook();
    assert.equal(getActiveLook(), null);
    assert.equal(env.dataset.look, undefined);
    assert.equal(env.styleProps.size, 0);
    assert.equal(env.dataset.scheme, undefined);
  });

  it("applyLook stamps a named look cleanly", () => {
    const applied = applyLook("calm-slate");
    assert.equal(applied?.id, "calm-slate");
    assert.equal(env.dataset.scheme, "dark");
  });

  it("touches nothing until a Look is chosen: the persona theme and dark mode stay", () => {
    localStorage.setItem("hive_appearance", "dark");
    applyAppearance();

    assert.equal(applyLook(), null);

    assert.equal(env.dataset.look, undefined);
    assert.equal(env.styleProps.size, 0);
    assert.equal(env.dataset.scheme, "dark");
    assert.equal(getLookSnapshot().activeId, null);
    assert.equal(getLookSnapshot().active, null);
  });

  it("a Look brings its own scheme and hands the person's choice back when switched off", () => {
    localStorage.setItem("hive_appearance", "dark");
    applyAppearance();

    setLook("calm-daylight");
    assert.equal(env.dataset.scheme, undefined, "a light Look shows light");
    assert.equal(localStorage.getItem("hive_appearance"), "dark", "the choice itself is kept");
    assert.equal(getLookSnapshot().activeId, "calm-daylight");

    // Anything else that re-stamps the scheme (a Workspace switch does) must
    // not put a dark scheme under a light Look's colours.
    applyAppearance();
    assert.equal(env.dataset.scheme, undefined);

    resetLook();
    assert.equal(env.dataset.scheme, "dark", "back to the person's own dark mode");
    assert.equal(env.styleProps.size, 0);
  });

  it("the chosen Look is put back on the next page load", () => {
    setLook("calm-slate");
    env = installBrowserShim(env.store);
    resetLookRegistryCacheForTest();

    assert.equal(applyLook()?.id, "calm-slate");
    assert.equal(env.dataset.look, "calm-slate");
    assert.equal(env.dataset.scheme, "dark");
    assert.equal(env.styleProps.size, ALLOWED_LOOK_TOKEN_KEYS.length);
  });

  it("removing the custom Look that is showing switches it off", () => {
    registerLookPack({
      id: "custom-ink",
      name: "Custom Ink",
      description: "Ink on paper",
      scheme: "light",
      tokens: {
        "--bg": "#ffffff",
        "--surface": "#fafafa",
        "--bloom": "#ffffff",
        "--accent": "#111111",
        "--accent-on": "#ffffff",
      },
    });
    setLook("custom-ink");

    removeCustomLookPack("custom-ink");

    assert.equal(getActiveLook(), null);
    assert.equal(env.dataset.look, undefined);
    assert.equal(env.styleProps.size, 0);
  });
});

describe("Layer 2 — Frame registry", () => {
  it("defaults to chrome-tabs and persists sidebar / bottom-tabs preferences", () => {
    assert.equal(resolveFrame(), DEFAULT_FRAME_ID);
    assert.equal(resolveFrame(), "chrome-tabs");

    setFrame("calm-sidebar");
    assert.equal(resolveFrame(), "calm-sidebar");
    assert.equal(env.dataset.frame, "calm-sidebar");

    setFrame("bottom-tabs");
    assert.equal(resolveFrame(), "bottom-tabs");
    assert.equal(env.dataset.frame, "bottom-tabs");

    resetFrame();
    assert.equal(resolveFrame(), "chrome-tabs");
  });
});

describe("Layer 3 — Home starter spaces CRUD & Q1 home_only_seeded", () => {
  it("seeds Home/Know/Do/Make inside Home only and NEVER forces starter spaces on Projects", () => {
    const homeSeed = getInitialSpacesForScope("home");
    assert.deepEqual(
      homeSeed.map((s) => [s.id, s.viewTemplateId]),
      [
        ["home", "front-page"],
        ["know", "knowledge-grid"],
        ["do", "stage-board"],
        ["make", "focused-editor"],
      ],
    );

    // Owner ruling Q1: Projects MUST start empty (no forced starter bundle)
    const projectSeed = getInitialSpacesForScope("project");
    assert.deepEqual(projectSeed, []);
  });

  it("supports rename, reorder, add custom, delete starter spaces, and reset", () => {
    assert.equal(getHomeSpaces().length, 4);

    renameHomeSpace("do", "Tasks");
    assert.equal(getHomeSpaces().find((s) => s.id === "do")?.name, "Tasks");

    reorderHomeSpace("make", "left");
    assert.deepEqual(
      getHomeSpaces().map((s) => s.id),
      ["home", "know", "make", "do"],
    );

    const added = addHomeSpace({ name: "Write", kind: "write", viewTemplateId: "focused-editor" });
    assert.equal(added.name, "Write");
    assert.equal(getHomeSpaces().length, 5);

    deleteHomeSpace("know");
    assert.equal(getHomeSpaces().some((s) => s.id === "know"), false);

    resetHomeSpaces();
    assert.deepEqual(
      getHomeSpaces().map((s) => s.id),
      ["home", "know", "do", "make"],
    );
  });

  it("keeps Template Packs & Connectors OFF by default and supports clean opt-in install/uninstall", () => {
    assert.ok(TEMPLATE_PACKS.length >= 5);
    assert.ok(CONNECTOR_ADDONS.length >= 4);
    assert.deepEqual(getInstalledPackIds(), []);
    assert.deepEqual(getEnabledConnectorIds(), []);

    installTemplatePack("engineering");
    assert.deepEqual(getInstalledPackIds(), ["engineering"]);
    assert.ok(getHomeSpaces().some((s) => s.packId === "engineering"));

    uninstallTemplatePack("engineering");
    assert.deepEqual(getInstalledPackIds(), []);
    assert.equal(getHomeSpaces().some((s) => s.packId === "engineering"), false);
    // Starter spaces remain intact
    assert.equal(getHomeSpaces().length, 4);

    toggleConnector("github");
    assert.deepEqual(getEnabledConnectorIds(), ["github"]);
    toggleConnector("github");
    assert.deepEqual(getEnabledConnectorIds(), []);
  });

  it("persists Overview mode (Tabs default vs Canvas map)", () => {
    assert.equal(getOverviewMode(), "tabs");
    setOverviewMode("canvas");
    assert.equal(getOverviewMode(), "canvas");
    setOverviewMode("tabs");
    assert.equal(getOverviewMode(), "tabs");
  });
});

describe("Layer 3 — View templates, Timeline real dates, Stage Board, and Pin-and-Agent-fills-gaps", () => {
  it("validates every built-in View template and rejects non-canonical board columns", () => {
    for (const tpl of BUILTIN_VIEW_TEMPLATES) {
      assert.equal(validateViewTemplate(tpl).ok, true, `Template ${tpl.id} must validate`);
    }

    assert.equal(
      validateBoardColumns([
        { status: "todo", label: "Backlog" },
        { status: "in_progress", label: "In Progress" },
        { status: "blocked", label: "Waiting" },
        { status: "done", label: "Done" },
      ]).ok,
      true,
    );

    const badCols = validateBoardColumns([
      { status: "todo", label: "Backlog" },
      { status: "vibes_triage", label: "Triage" },
    ]);
    assert.equal(badCols.ok, false);
    if (!badCols.ok) {
      assert.deepEqual(badCols.invalidStatuses, ["vibes_triage"]);
    }
  });

  it("forbids stage-board on Know spaces while allowing per-space view switching on Do/Home", () => {
    const knowViews = getSelectableTemplatesForSpaceKind("know").map((v) => v.id);
    assert.equal(knowViews.includes("stage-board"), false);

    setHomeSpaceView("know", "stage-board");
    assert.equal(getHomeSpaces().find((s) => s.id === "know")?.viewTemplateId, "knowledge-grid");

    setHomeSpaceView("home", "today-list");
    assert.equal(getHomeSpaces().find((s) => s.id === "home")?.viewTemplateId, "today-list");
  });

  it("Timeline River plots real due/completion dates only and routes undated items to Undated siding", () => {
    const { dated, undatedSiding } = partitionTimelineItems([
      { id: "a", dueAt: "2026-12-20T12:00:00Z", completedAt: null },
      { id: "b", dueAt: null, completedAt: null },
      { id: "c", dueAt: "2026-12-17T09:00:00Z", completedAt: null },
      { id: "d", dueAt: null, completedAt: "2026-12-14T15:00:00Z" },
      { id: "e", dueAt: "not-a-real-date", completedAt: null },
    ]);

    assert.deepEqual(
      dated.map((i) => [i.id, i.axisDateKind]),
      [
        ["d", "completed"],
        ["c", "due"],
        ["a", "due"],
      ],
    );
    assert.deepEqual(
      undatedSiding.map((i) => i.id),
      ["b", "e"],
    );
  });

  it("Pin locks cards immovably and Not this dismisses only open Agent-picked slots", () => {
    const items = [
      { id: "item-1", title: "Pinned Priority" },
      { id: "item-2", title: "Agent Pick A" },
      { id: "item-3", title: "Agent Pick B" },
      { id: "item-4", title: "Agent Pick C" },
      { id: "item-5", title: "Missing Reason Candidate" },
    ];

    // Pin item-1 into slot 0
    pinFrontPageItem(0, "item-1");
    assert.equal(getFrontPageSlotState().pinnedBySlot[0], "item-1");

    const buildSlots = () =>
      resolveFrontPageSlots({
        slotCount: 3,
        pinned: Object.entries(getFrontPageSlotState().pinnedBySlot).map(([slotIdx, id]) => ({
          slotIndex: Number(slotIdx),
          item: items.find((i) => i.id === id)!,
        })),
        agentCandidates: [
          { item: items[1], reason: "Waiting 6h in Attention." },
          { item: items[2], reason: "In Progress backlog item." },
          { item: items[3], reason: "Recently updated Goal." },
          { item: items[4], reason: "   " }, // blank reason must be skipped!
        ],
        dismissedIds: new Set(getFrontPageSlotState().dismissedIds),
      });

    const firstPass = buildSlots();
    assert.equal(firstPass[0].kind, "pinned");
    if (firstPass[0].kind === "pinned") assert.equal(firstPass[0].item.id, "item-1");
    assert.equal(firstPass[1].kind, "agent-picked");
    if (firstPass[1].kind === "agent-picked") {
      assert.equal(firstPass[1].item.id, "item-2");
      assert.equal(firstPass[1].reason, "Waiting 6h in Attention.");
    }
    assert.equal(firstPass[2].kind, "agent-picked");
    if (firstPass[2].kind === "agent-picked") assert.equal(firstPass[2].item.id, "item-3");

    // Click "Not this" on item-2: item-1 stays locked at slot 0, slot 1 fills with next eligible candidate
    dismissFrontPageSuggestion("item-2");
    const afterDismiss = buildSlots();
    assert.equal(afterDismiss[0].kind, "pinned");
    if (afterDismiss[0].kind === "pinned") assert.equal(afterDismiss[0].item.id, "item-1");
    assert.equal(afterDismiss[1].kind, "agent-picked");
    if (afterDismiss[1].kind === "agent-picked") assert.equal(afterDismiss[1].item.id, "item-3");
    assert.equal(afterDismiss[2].kind, "agent-picked");
    if (afterDismiss[2].kind === "agent-picked") assert.equal(afterDismiss[2].item.id, "item-4");

    // Attempting to dismiss a pinned item must NOT remove it
    dismissFrontPageSuggestion("item-1");
    assert.equal(getFrontPageSlotState().pinnedBySlot[0], "item-1");

    // Explicit unpin releases slot 0
    unpinFrontPageItem("item-1");
    assert.equal(getFrontPageSlotState().pinnedBySlot[0], undefined);
  });

  it("formats honest wait ages and Policy Gate approval tiers", () => {
    const now = Date.parse("2026-12-15T20:00:00Z");
    const fresh = formatWaitAge("2026-12-15T18:30:00Z", now);
    assert.equal(fresh.label, "Waiting 1h 30m");
    assert.equal(fresh.stale, false);

    const stale = formatWaitAge("2026-12-15T08:00:00Z", now);
    assert.equal(stale.label, "Waiting 12h");
    assert.equal(stale.stale, true);

    const unknown = formatWaitAge(null, now);
    assert.equal(unknown.label, "Wait time unknown");
    assert.equal(unknown.unknown, true);

    const urgent = derivePolicyGateTier({ deadlineAt: "2026-12-16T10:00:00Z", nowMs: now });
    assert.equal(urgent.tier, "urgent");
    assert.ok(urgent.authorityNote.includes("Policy Gate"));

    const approval = derivePolicyGateTier({ autonomyMode: "human-review-required", nowMs: now });
    assert.equal(approval.tier, "needs_approval");
    assert.ok(approval.authorityNote.includes("Policy Gate"));
  });
});

describe("Layer 4 — Assist overlay persistence & confirmation behavior", () => {
  it("persists Assist toggles, stamps DOM attributes, and gates plain wording + step confirmation", () => {
    const initial = getAssistPreferences();
    assert.equal(initial.enabled, false);
    assert.equal(assistText("Stage Board", "Work Columns", initial), "Stage Board");
    assert.equal(requiresStepConfirmation(initial), false);

    const enabled = toggleAssist(true);
    assert.equal(enabled.enabled, true);
    assert.equal(env.dataset.assist, "on");
    assert.equal(env.dataset.assistPlain, "on");
    assert.equal(assistText("Stage Board", "Work Columns", enabled), "Work Columns");
    assert.equal(requiresStepConfirmation(enabled), true);

    const noConfirm = setAssistPreferences({ confirmEveryStep: false, plainLanguage: false });
    assert.equal(requiresStepConfirmation(noConfirm), false);
    assert.equal(assistText("Stage Board", "Work Columns", noConfirm), "Stage Board");
    assert.equal(env.dataset.assistPlain, undefined);

    applyAssist();
    assert.equal(env.dataset.assist, "on");

    const afterReset = resetAssist();
    assert.equal(afterReset.enabled, false);
    assert.equal(env.dataset.assist, undefined);
  });
});
