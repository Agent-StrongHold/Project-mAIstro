/** Layer 4 — Assist overlay (per-person accessibility & clarity layer, WS-D1).
 *
 * Layers cleanly on top of ANY Look + Frame + View without altering Look
 * tokens or creating a feature tier:
 *   - Enlarged comfortable reading scale & generous touch spacing (`data-assist="on"`)
 *   - Plain-language labels (`plainLanguage`)
 *   - Inline guided walkthrough tips (`showWalkthroughTips`)
 *   - Explicit UI confirmation step before mutating actions (`confirmEveryStep`)
 *     — note: UI confirmation is a reading safety step only and never replaces
 *     or sets the Policy Gate's approval tier.
 */

export const ASSIST_STORAGE_KEY = "hive_workshop_assist";

export type AssistPreferences = {
  enabled: boolean;
  plainLanguage: boolean;
  showWalkthroughTips: boolean;
  confirmEveryStep: boolean;
};

export const DEFAULT_ASSIST_PREFERENCES: AssistPreferences = {
  enabled: false,
  plainLanguage: true,
  showWalkthroughTips: true,
  confirmEveryStep: true,
};

function safeReadStorage(key: string): string | null {
  try {
    return typeof localStorage !== "undefined" ? localStorage.getItem(key) : null;
  } catch {
    return null;
  }
}

function safeWriteStorage(key: string, value: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(key, value);
  } catch {
    // ignore
  }
}

function safeRemoveStorage(key: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

const listeners = new Set<() => void>();
let cachedPrefs: AssistPreferences | null = null;

function notify(): void {
  cachedPrefs = null;
  for (const fn of listeners) fn();
}

export function getAssistPreferences(): AssistPreferences {
  const raw = safeReadStorage(ASSIST_STORAGE_KEY);
  if (!raw) return { ...DEFAULT_ASSIST_PREFERENCES };
  try {
    const parsed = JSON.parse(raw) as Partial<AssistPreferences>;
    return {
      enabled: Boolean(parsed.enabled),
      plainLanguage: parsed.plainLanguage !== undefined ? Boolean(parsed.plainLanguage) : true,
      showWalkthroughTips:
        parsed.showWalkthroughTips !== undefined ? Boolean(parsed.showWalkthroughTips) : true,
      confirmEveryStep:
        parsed.confirmEveryStep !== undefined ? Boolean(parsed.confirmEveryStep) : true,
    };
  } catch {
    return { ...DEFAULT_ASSIST_PREFERENCES };
  }
}

export function applyAssist(prefs?: AssistPreferences): AssistPreferences {
  const current = prefs ?? getAssistPreferences();
  if (typeof document !== "undefined") {
    const root = document.documentElement;
    if (current.enabled) {
      root.dataset.assist = "on";
      if (current.plainLanguage) {
        root.dataset.assistPlain = "on";
      } else {
        delete root.dataset.assistPlain;
      }
    } else {
      delete root.dataset.assist;
      delete root.dataset.assistPlain;
    }
  }
  return current;
}

export function setAssistPreferences(patch: Partial<AssistPreferences>): AssistPreferences {
  const next: AssistPreferences = {
    ...getAssistPreferences(),
    ...patch,
  };
  safeWriteStorage(ASSIST_STORAGE_KEY, JSON.stringify(next));
  applyAssist(next);
  notify();
  return next;
}

export function toggleAssist(enabled?: boolean): AssistPreferences {
  const current = getAssistPreferences();
  return setAssistPreferences({ enabled: enabled ?? !current.enabled });
}

export function resetAssist(): AssistPreferences {
  safeRemoveStorage(ASSIST_STORAGE_KEY);
  const resolved = applyAssist({ ...DEFAULT_ASSIST_PREFERENCES });
  notify();
  return resolved;
}

export function resetAssistCacheForTest(): void {
  cachedPrefs = null;
}

export function subscribeAssist(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getAssistSnapshot(): AssistPreferences {
  if (!cachedPrefs) {
    cachedPrefs = getAssistPreferences();
  }
  return cachedPrefs;
}

/** Pick plain-language wording when Assist + plainLanguage are active. */
export function assistText(
  standard: string,
  plain: string,
  prefs: AssistPreferences,
): string {
  return prefs.enabled && prefs.plainLanguage ? plain : standard;
}

/** True when mutating UI actions should prompt an inline confirmation step. */
export function requiresStepConfirmation(prefs: AssistPreferences): boolean {
  return prefs.enabled && prefs.confirmEveryStep;
}
