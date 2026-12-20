/** Layer 1 — Colour-only Look registry (WS-D1 / ADR-091626-ba4f §3).
 *
 * Owner ruling Q2 (`look_colour_only`):
 * A Look pack may ONLY declare the five colour tokens (`--bg`, `--surface`,
 * `--bloom`, `--accent`, `--accent-on`) plus its `scheme` (`light` | `dark`).
 * Font sizes, type families, spacing, density, radii, touch targets, and the
 * four canonical actor colours (`--actor-human`, `--actor-agent`,
 * `--actor-gate`, `--actor-system`) are NEVER overridable by a Look pack.
 *
 * Subtle borders and muted surfaces derive cleanly in CSS (`src/styles/looks.css`)
 * via `color-mix()` from these five tokens and `data-scheme`.
 */

import { setAppearance } from "./appearance.ts";

export const LOOK_STORAGE_KEY = "hive_workshop_look";
export const CUSTOM_LOOKS_STORAGE_KEY = "hive_workshop_custom_looks";

export const ALLOWED_LOOK_TOKEN_KEYS = [
  "--bg",
  "--surface",
  "--bloom",
  "--accent",
  "--accent-on",
] as const;

export type AllowedLookTokenKey = (typeof ALLOWED_LOOK_TOKEN_KEYS)[number];
export type LookColorScheme = "light" | "dark";

export type LookColorTokens = Record<AllowedLookTokenKey, string>;

export type LookPack = {
  id: string;
  name: string;
  description: string;
  scheme: LookColorScheme;
  tokens: LookColorTokens;
  builtin?: boolean;
};

export type LookValidationResult =
  | { ok: true; pack: LookPack }
  | { ok: false; errors: string[] };

export const DEFAULT_LOOK_ID = "calm-daylight";

/** Four built-in calm editorial Looks — zero neon AI glass. */
export const BUILTIN_LOOK_PACKS: readonly LookPack[] = [
  {
    id: "calm-daylight",
    name: "Calm Daylight",
    description: "Warm editorial paper with botanical green focus.",
    scheme: "light",
    builtin: true,
    tokens: {
      "--bg": "#f5f2ea",
      "--surface": "#fdfcf8",
      "--bloom": "linear-gradient(180deg, #f8f5ee 0%, #f5f2ea 55%, #efeae0 100%)",
      "--accent": "#2d6a45",
      "--accent-on": "#ffffff",
    },
  },
  {
    id: "studio-paper",
    name: "Studio Paper",
    description: "Crisp high-contrast daylight sheet with cobalt ink.",
    scheme: "light",
    builtin: true,
    tokens: {
      "--bg": "#f3f4f6",
      "--surface": "#ffffff",
      "--bloom": "linear-gradient(180deg, #f8f9fb 0%, #f3f4f6 60%, #eceef2 100%)",
      "--accent": "#1d4ed8",
      "--accent-on": "#ffffff",
    },
  },
  {
    id: "calm-slate",
    name: "Calm Slate",
    description: "Quiet matte dark slate editorial — zero glow or neon glass.",
    scheme: "dark",
    builtin: true,
    tokens: {
      "--bg": "#151921",
      "--surface": "#1d232e",
      "--bloom": "linear-gradient(180deg, #171c25 0%, #151921 60%, #12161d 100%)",
      "--accent": "#8bb4ff",
      "--accent-on": "#0e1420",
    },
  },
  {
    id: "warm-sand",
    name: "Warm Sand",
    description: "Low-glare oat parchment with terracotta earth accent.",
    scheme: "light",
    builtin: true,
    tokens: {
      "--bg": "#f1e9dc",
      "--surface": "#faf5ec",
      "--bloom": "linear-gradient(180deg, #f5eee2 0%, #f1e9dc 55%, #eae0cf 100%)",
      "--accent": "#9a3f1e",
      "--accent-on": "#ffffff",
    },
  },
];

const ALLOWED_KEY_SET: ReadonlySet<string> = new Set(ALLOWED_LOOK_TOKEN_KEYS);
const UNSAFE_CSS_VALUE = /(?:url\s*\(|expression\s*\(|@import|[;{}<>\\])/i;
const VALID_ID_RE = /^[a-z0-9][a-z0-9-]{1,48}$/;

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
    // Storage unavailable (private mode or test environment without storage)
  }
}

function safeRemoveStorage(key: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

/** Validate a LookPack strictly against ADR-091626-ba4f §3 (colour-only). */
export function validateLookPack(candidate: unknown): LookValidationResult {
  const errors: string[] = [];
  if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) {
    return { ok: false, errors: ["Look pack must be a JSON object."] };
  }
  const obj = candidate as Record<string, unknown>;

  // Reject top-level typography / density / spacing properties explicitly.
  const forbiddenTopLevel = ["font", "fonts", "fontSize", "typography", "density", "spacing", "radius", "actors"];
  for (const key of Object.keys(obj)) {
    if (forbiddenTopLevel.includes(key)) {
      errors.push(
        `Look packs are colour-only (ADR-091626-ba4f §3); top-level "${key}" override is rejected.`,
      );
    }
  }

  const id = typeof obj.id === "string" ? obj.id.trim().toLowerCase() : "";
  if (!VALID_ID_RE.test(id)) {
    errors.push('Look pack "id" must be 2–49 lowercase letters, digits, or hyphens.');
  }

  const name = typeof obj.name === "string" ? obj.name.trim() : "";
  if (!name || name.length > 60) {
    errors.push('Look pack "name" must be a non-empty string (up to 60 characters).');
  }

  const description = typeof obj.description === "string" ? obj.description.trim() : "";

  const scheme = obj.scheme;
  if (scheme !== "light" && scheme !== "dark") {
    errors.push('Look pack "scheme" must be either "light" or "dark".');
  }

  const rawTokens = obj.tokens;
  if (!rawTokens || typeof rawTokens !== "object" || Array.isArray(rawTokens)) {
    errors.push('Look pack "tokens" must be an object with the five allowed colour tokens.');
    return { ok: false, errors };
  }

  const tokenRecord = rawTokens as Record<string, unknown>;
  for (const key of Object.keys(tokenRecord)) {
    if (!ALLOWED_KEY_SET.has(key)) {
      errors.push(
        `Disallowed token "${key}": Look packs may only set ${ALLOWED_LOOK_TOKEN_KEYS.join(", ")} (ADR-091626-ba4f §3).`,
      );
    }
  }

  const cleanedTokens = {} as LookColorTokens;
  for (const requiredKey of ALLOWED_LOOK_TOKEN_KEYS) {
    const val = tokenRecord[requiredKey];
    if (typeof val !== "string" || !val.trim()) {
      errors.push(`Missing required colour token "${requiredKey}".`);
      continue;
    }
    const trimmed = val.trim();
    if (trimmed.length > 300 || UNSAFE_CSS_VALUE.test(trimmed)) {
      errors.push(`Token "${requiredKey}" contains a disallowed CSS expression or character.`);
      continue;
    }
    cleanedTokens[requiredKey] = trimmed;
  }

  if (errors.length > 0) {
    return { ok: false, errors };
  }

  return {
    ok: true,
    pack: {
      id,
      name,
      description: description || "Custom colour-only look pack.",
      scheme: scheme as LookColorScheme,
      tokens: cleanedTokens,
      builtin: false,
    },
  };
}

let customPacksCache: LookPack[] | null = null;
const listeners = new Set<() => void>();

export type LookSnapshot = {
  activeId: string;
  active: LookPack;
  packs: readonly LookPack[];
};

let cachedSnapshot: LookSnapshot | null = null;

function readCustomPacksFromStorage(): LookPack[] {
  const raw = safeReadStorage(CUSTOM_LOOKS_STORAGE_KEY);
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    const valid: LookPack[] = [];
    for (const item of parsed) {
      const check = validateLookPack(item);
      if (check.ok && !BUILTIN_LOOK_PACKS.some((b) => b.id === check.pack.id)) {
        valid.push(check.pack);
      }
    }
    return valid;
  } catch {
    return [];
  }
}

function getCustomPacks(): LookPack[] {
  if (customPacksCache === null) {
    customPacksCache = readCustomPacksFromStorage();
  }
  return customPacksCache;
}

function persistCustomPacks(packs: LookPack[]): void {
  customPacksCache = packs;
  safeWriteStorage(CUSTOM_LOOKS_STORAGE_KEY, JSON.stringify(packs));
}

function invalidateSnapshot(): void {
  cachedSnapshot = null;
  for (const fn of listeners) fn();
}

export function getAllLookPacks(): readonly LookPack[] {
  return [...BUILTIN_LOOK_PACKS, ...getCustomPacks()];
}

export function getLookPack(id: string | null | undefined): LookPack | null {
  if (!id) return null;
  return getAllLookPacks().find((p) => p.id === id) ?? null;
}

export function getStoredLookId(): string | null {
  const raw = safeReadStorage(LOOK_STORAGE_KEY);
  return raw && getLookPack(raw) ? raw : null;
}

export function resolveLook(): LookPack {
  const stored = getStoredLookId();
  if (stored) {
    const pack = getLookPack(stored);
    if (pack) return pack;
  }
  return BUILTIN_LOOK_PACKS[0];
}

/** Apply ONLY the 5 colour tokens + scheme attribute onto <html>. */
export function applyLook(lookId?: string): LookPack {
  const pack = (lookId ? getLookPack(lookId) : null) ?? resolveLook();
  if (typeof document !== "undefined") {
    const root = document.documentElement;
    root.dataset.look = pack.id;
    if (pack.scheme === "dark") {
      root.dataset.scheme = "dark";
    } else {
      delete root.dataset.scheme;
    }
    for (const key of ALLOWED_LOOK_TOKEN_KEYS) {
      root.style.setProperty(key, pack.tokens[key]);
    }
  }
  return pack;
}

export function setLook(lookId: string): LookPack {
  const pack = getLookPack(lookId);
  if (!pack) {
    throw new Error(`Unknown Look pack "${lookId}".`);
  }
  safeWriteStorage(LOOK_STORAGE_KEY, pack.id);
  setAppearance(pack.scheme);
  applyLook(pack.id);
  invalidateSnapshot();
  return pack;
}

export function registerLookPack(candidate: unknown): LookValidationResult {
  const result = validateLookPack(candidate);
  if (!result.ok) return result;
  if (BUILTIN_LOOK_PACKS.some((b) => b.id === result.pack.id)) {
    return {
      ok: false,
      errors: [`Look id "${result.pack.id}" is reserved by a built-in look pack.`],
    };
  }
  const existing = getCustomPacks().filter((p) => p.id !== result.pack.id);
  persistCustomPacks([...existing, result.pack]);
  invalidateSnapshot();
  return result;
}

export function removeCustomLookPack(lookId: string): void {
  const next = getCustomPacks().filter((p) => p.id !== lookId);
  persistCustomPacks(next);
  if (getStoredLookId() === lookId) {
    safeRemoveStorage(LOOK_STORAGE_KEY);
    applyLook(DEFAULT_LOOK_ID);
  }
  invalidateSnapshot();
}

export function resetLook(): LookPack {
  safeRemoveStorage(LOOK_STORAGE_KEY);
  setAppearance("light");
  const pack = applyLook(DEFAULT_LOOK_ID);
  invalidateSnapshot();
  return pack;
}

/** Reset in-memory cache (helpful for tests swapping localStorage). */
export function resetLookRegistryCacheForTest(): void {
  customPacksCache = null;
  cachedSnapshot = null;
}

export function subscribeLooks(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getLookSnapshot(): LookSnapshot {
  if (!cachedSnapshot) {
    const packs = getAllLookPacks();
    const active = resolveLook();
    cachedSnapshot = { activeId: active.id, active, packs };
  }
  return cachedSnapshot;
}
