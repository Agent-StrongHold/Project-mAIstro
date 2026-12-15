/**
 * Wait-age grammar for Decide rows: "waiting 2h", "due in 20m", "missed".
 *
 * Presentation only. Every input is a canonical timestamp the server
 * returned (a pause's `paused_at`, a deadline the source persisted); nothing
 * here invents a start time or a status. An absent or unparseable stamp
 * renders nothing rather than a guess. Pure functions — `now` is passed in —
 * so the logic is testable without a clock.
 */

/** Fallback for `--age-stale-after` (workspace-tokens.css): eight hours. */
export const DEFAULT_STALE_AFTER_MS = 8 * 60 * 60 * 1000;

/** How often visible ages re-render. Labels change at minute granularity. */
export const AGE_TICK_MS = 30_000;

/** Epoch ms for an ISO-8601 stamp, or null when absent / unparseable. */
export function parseStamp(value: unknown): number | null {
  if (typeof value !== "string" || !value.trim()) return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

/** Compact duration: "<1m", "45m", "2h", "2h 5m" (under 10h), "3d". */
export function formatDuration(ms: number): string {
  const totalMinutes = Math.floor(Math.max(0, ms) / 60_000);
  if (totalMinutes < 1) return "<1m";
  if (totalMinutes < 60) return `${totalMinutes}m`;
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours < 10) return minutes ? `${hours}h ${minutes}m` : `${hours}h`;
  if (hours < 48) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

/**
 * Parse a CSS time token ("28800s", "500ms") into milliseconds. Falls back to
 * the eight-hour default so a missing token never makes every wait stale.
 */
export function parseCssTime(value: string | null | undefined): number {
  const raw = (value ?? "").trim();
  const match = /^(\d+(?:\.\d+)?)(ms|s)$/.exec(raw);
  if (!match) return DEFAULT_STALE_AFTER_MS;
  const n = Number(match[1]);
  if (!Number.isFinite(n) || n <= 0) return DEFAULT_STALE_AFTER_MS;
  return match[2] === "ms" ? n : n * 1000;
}

/** The stale threshold from the `--age-stale-after` design token. */
export function staleAfterMsFromTokens(): number {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return DEFAULT_STALE_AFTER_MS;
  }
  return parseCssTime(
    window.getComputedStyle(document.documentElement).getPropertyValue("--age-stale-after"),
  );
}

export type WaitAge = {
  /** "waiting 2h" */
  label: string;
  /** True once the wait is older than the stale threshold. */
  stale: boolean;
  /** The canonical stamp, for a title/tooltip. */
  since: string;
};

/** How long an item has waited, or null when the source has no stamp. */
export function waitAgeOf(
  since: unknown,
  now: number,
  staleAfterMs: number = DEFAULT_STALE_AFTER_MS,
): WaitAge | null {
  const start = parseStamp(since);
  if (start === null) return null;
  const elapsed = Math.max(0, now - start);
  return {
    label: `waiting ${formatDuration(elapsed)}`,
    stale: elapsed >= staleAfterMs,
    since: since as string,
  };
}

export type DueState = {
  /** "due in 20m" | "missed" (or "expires in 3d" | "expired"). */
  label: string;
  missed: boolean;
  /** The canonical stamp, for a title/tooltip. */
  at: string;
};

/**
 * Time left before a canonical deadline. `kind` picks the verb: an answer
 * deadline is "due"/"missed"; a source expiry (e.g. a discovery's
 * `expires_at`) is "expires"/"expired".
 */
export function dueStateOf(
  deadline: unknown,
  now: number,
  kind: "due" | "expires" = "due",
): DueState | null {
  const at = parseStamp(deadline);
  if (at === null) return null;
  const left = at - now;
  if (left <= 0) {
    return { label: kind === "due" ? "missed" : "expired", missed: true, at: deadline as string };
  }
  const verb = kind === "due" ? "due in" : "expires in";
  return { label: `${verb} ${formatDuration(left)}`, missed: false, at: deadline as string };
}
