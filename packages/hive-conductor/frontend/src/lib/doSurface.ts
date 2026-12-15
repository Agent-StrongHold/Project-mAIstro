/** Layout and presentation helpers for the combined Do page (Goals | To-do |
 * Decide). Pure functions and the one owned localStorage key; the page holds
 * no data of its own — every row is a projection of a canonical read. */

export type DoPane = "goals" | "todo" | "decide";

export const DO_PANES: readonly DoPane[] = ["goals", "todo", "decide"];

export const DO_PANE_LABELS: Record<DoPane, string> = {
  goals: "Goals",
  todo: "To-do",
  decide: "Decide",
};

/** One stored fraction per divider. `cols:<a>|<b>` is the share of the row
 * the left pane takes when those two sit side by side; `rows` is the share
 * of the height the top row takes when all three are open. */
export type DoSplits = Record<string, number>;

export const DO_SPLITS_KEY = "hive_do_pane_sizes";

export const SPLIT_MIN = 0.2;
export const SPLIT_MAX = 0.8;
export const SPLIT_STEP = 0.05;

export function defaultSplit(key: string): number {
  return key === "rows" ? 0.55 : 0.5;
}

export function clampSplit(value: number): number {
  if (!Number.isFinite(value)) return 0.5;
  return Math.min(SPLIT_MAX, Math.max(SPLIT_MIN, value));
}

export function colsKey(left: DoPane, right: DoPane): string {
  return `cols:${left}|${right}`;
}

/** Remembered divider positions. A convenience only: a missing, blocked or
 * malformed value simply means the defaults. */
export function readSplits(): DoSplits {
  try {
    const raw = localStorage.getItem(DO_SPLITS_KEY);
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return {};
    const out: DoSplits = {};
    for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof value === "number" && Number.isFinite(value)) out[key] = clampSplit(value);
    }
    return out;
  } catch {
    return {};
  }
}

export function writeSplits(splits: DoSplits): void {
  try {
    localStorage.setItem(DO_SPLITS_KEY, JSON.stringify(splits));
  } catch {
    // Storage unavailable: the sizes last for this visit only.
  }
}

/** Wait-age text for a timestamp the canonical record reported. Returns null
 * for an unparseable value so the caller says "age not reported" rather
 * than showing a made-up number. */
export function waitAge(iso: string, now: number): { text: string; stale: boolean } | null {
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return null;
  const ms = Math.max(0, now - at);
  const mins = Math.floor(ms / 60_000);
  let text: string;
  if (mins < 1) text = "under a minute";
  else if (mins < 60) text = `${mins}m`;
  else if (mins < 60 * 24) text = `${Math.floor(mins / 60)}h`;
  else text = `${Math.floor(mins / (60 * 24))}d`;
  // Matches --age-stale-after in workspace-tokens.css (eight hours).
  return { text, stale: ms >= 8 * 60 * 60 * 1000 };
}
