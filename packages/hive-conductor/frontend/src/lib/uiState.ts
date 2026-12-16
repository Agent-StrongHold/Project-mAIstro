/** Per-account UI state kept in this browser (#1418, #1433).
 *
 * Owned localStorage keys remember conveniences between sessions. None is
 * secret and none is the record; they used to outlive a sign-out and
 * carry over to whoever signed in next on the same browser profile, so a
 * second account opened on the first account's last workspace tab. The
 * keys are now owned: the signed-in user id is stamped beside them, a
 * different user signing in clears them first, and signing out clears them
 * outright. The Profile page lists them, with their values, and can clear
 * them on request. `hive_last_surface` feeds recent-return restore (#1050).
 */

import type { LandingNavPattern, RecentSurface } from "./landing";
import { DEFAULT_LANDING_PATH, normalizeRestorePath, resolveLandingPath } from "./landing";

export const UI_STATE_KEYS = [
  { key: "hive_active_workspace_id", what: "The workspace tab you last had open" },
  { key: "hive_appearance", what: "Light or dark, when you chose one over the system setting" },
  { key: "hive_onboarded", what: "That the welcome tour has been dismissed" },
  {
    key: "hive_last_surface",
    what: "The last Workspace surface for recent-return restore (#1050/#1822)",
  },
  {
    key: "hive_landing_nav_pattern",
    what: "Immediate Home→surface hop streak for learned-landing proposals (#1050)",
  },
  {
    key: "hive_landing_suggestion_suppressed",
    what: "Landing surfaces whose learned proposal was dismissed (#1050)",
  },
] as const;

/** localStorage key for the recent-return surface blob (JSON RecentSurface). */
export const LAST_SURFACE_KEY = "hive_last_surface";

/** Immediate-hop streak for learned landing proposals (#1050). */
export const LANDING_NAV_PATTERN_KEY = "hive_landing_nav_pattern";

/** JSON string[] of paths whose landing suggestion was dismissed. */
export const LANDING_SUGGESTION_SUPPRESSED_KEY = "hive_landing_suggestion_suppressed";

/** Same-tab event dispatched when landing nav pattern or suppression state changes. */
export const LANDING_PATTERN_CHANGED_EVENT = "hive:landing-pattern-changed";

const OWNER_KEY = "hive_ui_state_owner";

// The Simple/Power toggle never gated anything observable and is gone
// (#1409, #1411); a browser that stored it before this shipped still gets
// it swept on the next clear, same as any other owned key, without a row
// on the Profile page for a control that no longer exists.
const _LEGACY_KEYS = ["hive_ui_mode"] as const;

function emitLandingPatternChanged(): void {
  if (typeof window === "undefined" || typeof window.dispatchEvent !== "function") return;
  try {
    window.dispatchEvent(new CustomEvent(LANDING_PATTERN_CHANGED_EVENT));
  } catch {
    // Non-browser or restricted environment — ignore.
  }
}

function read(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** Every owned key with its current value, for the Profile page. */
export function storedUiState(): { key: string; what: string; value: string | null }[] {
  return UI_STATE_KEYS.map(({ key, what }) => ({ key, what, value: read(key) }));
}

/** Forget every owned key and the owner stamp. Called on sign-out. */
export function clearUiState(): void {
  try {
    for (const { key } of UI_STATE_KEYS) localStorage.removeItem(key);
    for (const key of _LEGACY_KEYS) localStorage.removeItem(key);
    localStorage.removeItem(OWNER_KEY);
    emitLandingPatternChanged();
  } catch {
    // Storage unavailable (private window, blocked): nothing was kept.
  }
}

/** Stamp the signed-in user as the owner of the stored state, clearing it
 * first when it belonged to someone else. Returns true when it was cleared.
 * A missing stamp (state written before this existed) is left alone: it is
 * as likely this user's as anyone's, and sign-out clears it from now on. */
export function claimUiState(userId: string): boolean {
  const owner = read(OWNER_KEY);
  if (owner === userId) return false;
  const cleared = owner !== null;
  if (cleared) clearUiState();
  try {
    localStorage.setItem(OWNER_KEY, userId);
  } catch {
    // Same as above.
  }
  return cleared;
}

/** Read the recent-return surface, or null when missing/corrupt/ineligible. */
export function readLastSurface(): RecentSurface | null {
  const raw = read(LAST_SURFACE_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<RecentSurface>;
    const path = normalizeRestorePath(parsed.path);
    if (!path) return null;
    const leftAtMs = Number(parsed.leftAtMs);
    const sessionStartedAtMs = Number(parsed.sessionStartedAtMs);
    if (!Number.isFinite(leftAtMs) || !Number.isFinite(sessionStartedAtMs)) return null;
    return { path, leftAtMs, sessionStartedAtMs };
  } catch {
    return null;
  }
}

/** True when a signed-in owner stamp is present (false after clearUiState). */
export function hasUiStateOwner(): boolean {
  return read(OWNER_KEY) !== null;
}

/** Persist the surface the user is about to leave (or just left). */
export function writeLastSurface(surface: RecentSurface): void {
  const path = normalizeRestorePath(surface.path);
  if (!path) return;
  // After sign-out clears UI state, pagehide must not recreate last-surface
  // without an owner stamp — the next account's claimUiState would inherit it.
  if (!hasUiStateOwner()) return;
  try {
    localStorage.setItem(
      LAST_SURFACE_KEY,
      JSON.stringify({
        path,
        leftAtMs: surface.leftAtMs,
        sessionStartedAtMs: surface.sessionStartedAtMs,
      }),
    );
  } catch {
    // Storage unavailable — restore simply will not fire.
  }
}

/** Read the immediate Home→surface hop streak, or null. */
export function readLandingNavPattern(): LandingNavPattern | null {
  const raw = read(LANDING_NAV_PATTERN_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<LandingNavPattern>;
    const path = resolveLandingPath(parsed.path);
    if (path === DEFAULT_LANDING_PATH) return null;
    const streak = Number(parsed.streak);
    const lastAtMs = Number(parsed.lastAtMs);
    if (!Number.isFinite(streak) || streak < 1 || !Number.isFinite(lastAtMs)) return null;
    return { path, streak: Math.floor(streak), lastAtMs };
  } catch {
    return null;
  }
}

export function writeLandingNavPattern(pattern: LandingNavPattern): void {
  const path = resolveLandingPath(pattern.path);
  if (path === DEFAULT_LANDING_PATH) return;
  try {
    localStorage.setItem(
      LANDING_NAV_PATTERN_KEY,
      JSON.stringify({ path, streak: pattern.streak, lastAtMs: pattern.lastAtMs }),
    );
    emitLandingPatternChanged();
  } catch {
    // Storage unavailable — no learned proposal.
  }
}

export function clearLandingNavPattern(): void {
  try {
    localStorage.removeItem(LANDING_NAV_PATTERN_KEY);
    emitLandingPatternChanged();
  } catch {
    // Storage unavailable — ignore.
  }
}

export function readSuppressedLandingSuggestions(): Set<string> {
  const raw = read(LANDING_SUGGESTION_SUPPRESSED_KEY);
  if (!raw) return new Set();
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return new Set();
    return new Set(
      parsed
        .filter((p): p is string => typeof p === "string")
        .map((p) => resolveLandingPath(p))
        .filter((p) => p !== DEFAULT_LANDING_PATH),
    );
  } catch {
    return new Set();
  }
}

export function suppressLandingSuggestion(path: string): void {
  const target = resolveLandingPath(path);
  if (target === DEFAULT_LANDING_PATH) return;
  const next = readSuppressedLandingSuggestions();
  next.add(target);
  try {
    localStorage.setItem(LANDING_SUGGESTION_SUPPRESSED_KEY, JSON.stringify([...next]));
    emitLandingPatternChanged();
  } catch {
    // ignore
  }
}

export interface LandingBannerTriggerWindow {
  addEventListener(type: string, listener: EventListener): void;
  removeEventListener(type: string, listener: EventListener): void;
  setTimeout: typeof globalThis.setTimeout;
  clearTimeout: typeof globalThis.clearTimeout;
}

export interface LandingBannerTriggerDocument {
  readonly hidden: boolean;
  addEventListener(type: "visibilitychange", listener: () => void): void;
  removeEventListener(type: "visibilitychange", listener: () => void): void;
}

export function isLandingStorageKey(key: string | null): boolean {
  return (
    key === null ||
    key === LANDING_NAV_PATTERN_KEY ||
    key === LANDING_SUGGESTION_SUPPRESSED_KEY
  );
}

/**
 * Subscribe to the events that should refresh `LandingSuggestionBanner`:
 * deferred initial read, same-tab `LANDING_PATTERN_CHANGED_EVENT`, cross-tab
 * `storage` events for landing keys (or storage clear), and `hidden -> visible`
 * transitions via `visibilitychange`. Never installs a polling interval.
 */
export function subscribeLandingSuggestionTriggers(
  onRefresh: () => void,
  env?: {
    win?: LandingBannerTriggerWindow;
    doc?: LandingBannerTriggerDocument;
  },
): () => void {
  const win: LandingBannerTriggerWindow | undefined =
    env?.win ?? (typeof window !== "undefined" ? window : undefined);
  const doc: LandingBannerTriggerDocument | undefined =
    env?.doc ?? (typeof document !== "undefined" ? document : undefined);

  if (!win) return () => {};

  let wasHidden = doc ? doc.hidden : false;
  const boot = win.setTimeout(() => onRefresh(), 0);
  const onStorage: EventListener = (event) => {
    const key = (event as StorageEvent).key ?? null;
    if (isLandingStorageKey(key)) {
      onRefresh();
    }
  };
  const onPatternChanged: EventListener = () => {
    onRefresh();
  };
  const onVisibilityChange = () => {
    if (!doc) return;
    if (doc.hidden) {
      wasHidden = true;
      return;
    }
    if (wasHidden) {
      wasHidden = false;
      onRefresh();
    }
  };

  win.addEventListener("storage", onStorage);
  win.addEventListener(LANDING_PATTERN_CHANGED_EVENT, onPatternChanged);
  doc?.addEventListener("visibilitychange", onVisibilityChange);

  return () => {
    win.clearTimeout(boot);
    win.removeEventListener("storage", onStorage);
    win.removeEventListener(LANDING_PATTERN_CHANGED_EVENT, onPatternChanged);
    doc?.removeEventListener("visibilitychange", onVisibilityChange);
  };
}
