/** Layer 2 — Frame registry (per-device shell layout preference, WS-D1).
 *
 * Three built-in Frames — never a second router:
 *   - `chrome-tabs` (default): clean Chrome-style top tab strip with Home,
 *     open space/project tabs, and `+` button. NO global left nav bar.
 *   - `calm-sidebar`: optional desktop collapsible sidebar (`06`).
 *   - `bottom-tabs`: mobile thumb bar on narrow viewports (`09`).
 */

export const FRAME_STORAGE_KEY = "hive_workshop_frame";

export type FrameId = "chrome-tabs" | "calm-sidebar" | "bottom-tabs";

export type FrameDefinition = {
  id: FrameId;
  name: string;
  shortName: string;
  description: string;
  bestFor: string;
};

export const DEFAULT_FRAME_ID: FrameId = "chrome-tabs";

export const BUILTIN_FRAMES: readonly FrameDefinition[] = [
  {
    id: "chrome-tabs",
    name: "Chrome Tabs",
    shortName: "Tabs",
    description: "Clean top tab strip with Home, spaces, and open projects — no global left rail.",
    bestFor: "Default across desktop and tablet",
  },
  {
    id: "calm-sidebar",
    name: "Calm Sidebar",
    shortName: "Sidebar",
    description: "Collapsible editorial left rail grouping spaces, projects, and utilities.",
    bestFor: "Wide desktop monitors",
  },
  {
    id: "bottom-tabs",
    name: "Bottom Tabs",
    shortName: "Bottom",
    description: "Thumb-reachable bottom tab bar with compact top bar.",
    bestFor: "Phones and one-handed touch use",
  },
];

const VALID_FRAME_IDS: ReadonlySet<string> = new Set(BUILTIN_FRAMES.map((f) => f.id));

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
let cachedFrame: FrameId | null = null;

function notify(): void {
  cachedFrame = null;
  for (const fn of listeners) fn();
}

export function isFrameId(value: unknown): value is FrameId {
  return typeof value === "string" && VALID_FRAME_IDS.has(value);
}

export function getStoredFrameId(): FrameId | null {
  const raw = safeReadStorage(FRAME_STORAGE_KEY);
  return isFrameId(raw) ? raw : null;
}

export function resolveFrame(): FrameId {
  return getStoredFrameId() ?? DEFAULT_FRAME_ID;
}

export function applyFrame(frameId?: FrameId): FrameId {
  const resolved = frameId ?? resolveFrame();
  if (typeof document !== "undefined") {
    document.documentElement.dataset.frame = resolved;
  }
  return resolved;
}

export function setFrame(frameId: FrameId): FrameId {
  if (!isFrameId(frameId)) {
    throw new Error(`Unknown Frame "${String(frameId)}".`);
  }
  safeWriteStorage(FRAME_STORAGE_KEY, frameId);
  applyFrame(frameId);
  notify();
  return frameId;
}

export function resetFrame(): FrameId {
  safeRemoveStorage(FRAME_STORAGE_KEY);
  const resolved = applyFrame(DEFAULT_FRAME_ID);
  notify();
  return resolved;
}

export function resetFrameCacheForTest(): void {
  cachedFrame = null;
}

export function subscribeFrame(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function getFrameSnapshot(): FrameId {
  if (cachedFrame === null) {
    cachedFrame = resolveFrame();
  }
  return cachedFrame;
}
