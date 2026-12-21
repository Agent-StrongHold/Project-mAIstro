/** RSI (Recursive Self-Improvement) wire shapes, resilient poll client, and
 * run operations (services/rsi*.py). Under `lib/` for typed-client: the
 * page imports these instead of declaring them locally or fetching inline. */

const API = "/v1/rsi";

export type RsiStatus = { available: boolean; active_runs: number; total_runs: number };
export type ModelOption = { id: string; label: string; tier: string };
// A test command the SERVER holds, as its argument vector (#305). The page
// shows the argv so an operator can see exactly what a profile runs; it
// sends only the name, and the backend never accepts a command.
export type TestProfile = { name: string; argv: string[] };

export type Run = {
  run_id: string;
  mode: string;
  status: string;
  started_at: string;
  ended_at: string | null;
  cycles: number;
  promotions: number;
  last_error: string | null;
  summary: string | null;
  config: Record<string, unknown>;
  report_dir: string | null;
};

export type Review = {
  sha: string;
  target: string;
  kind: string;
  predicted_p: number;
  theta: number;
  note: string;
  features: Record<string, number>;
  resolved: boolean;
  decision: string | null;
  diff?: string;
  diff_lines?: number;
};

/** Why a poll cycle failed, ranked by how the UI presents it. */
export type FailureKind = "unauthorized" | "server-error" | "unreachable";
export type PollHealth = "loading" | "ok" | FailureKind;

const FAILURE_RANK: Record<FailureKind, number> = {
  unauthorized: 3,
  "server-error": 2,
  unreachable: 1,
};

/** An HTTP status a poll can name. Transport failures carry no status, so
 * they stay unclassified and classify as "unreachable". */
export class PollHttpError extends Error {
  constructor(
    readonly kind: FailureKind,
    readonly status: number,
    readonly path: string,
  ) {
    super(`${path} answered ${status}`);
    this.name = "PollHttpError";
  }
}

export function classifyFailure(err: unknown): FailureKind {
  if (err instanceof PollHttpError) return err.kind;
  // fetch()'s TypeError (offline, refused, CORS) and an abort (unmount or
  // the timeout above) carry no HTTP answer: the service is unreachable,
  // which is its own state — never "server error", never "not installed".
  return "unreachable";
}

export function worstFailure(a: FailureKind | null, b: FailureKind | null): FailureKind | null {
  if (!a || !b) return a ?? b;
  return FAILURE_RANK[a] >= FAILURE_RANK[b] ? a : b;
}

/** Poll requests get a tighter ceiling than the shared client's 30s (#1423):
 * a stalled endpoint must delay the loop, not hang it. Fires the same abort
 * path as an unmount, so a hung request classifies as unreachable and the
 * loop keeps going under backoff. */
const POLL_TIMEOUT_MS = 15_000;

/** One GET for JSON, with the caller's lifecycle signal composed with the
 * poll timeout: whichever aborts first wins, and the composition is wired by
 * hand (no AbortSignal.any) to stay inside the build's browser baseline. */
export async function fetchJson<T>(path: string, signal: AbortSignal): Promise<T> {
  const controller = new AbortController();
  const stop = () => controller.abort();
  const timeout = window.setTimeout(stop, POLL_TIMEOUT_MS);
  signal.addEventListener("abort", stop, { once: true });
  try {
    const res = await fetch(path, { credentials: "same-origin", signal: controller.signal });
    // 401/403 mean the SESSION cannot see RSI — a different problem, and a
    // different message, than the service being down or broken (#359).
    if (res.status === 401 || res.status === 403) throw new PollHttpError("unauthorized", res.status, path);
    if (!res.ok) throw new PollHttpError("server-error", res.status, path);
    return (await res.json()) as T;
  } finally {
    window.clearTimeout(timeout);
    signal.removeEventListener("abort", stop);
  }
}

/** Apply a settled endpoint result to its setter, or surface its failure.
 * Callers aggregate endpoints with Promise.allSettled so one dead endpoint
 * degrades the page instead of erasing it (the Topology lesson, per-endpoint). */
export function outcome<T>(settled: PromiseSettledResult<T>, apply: (value: T) => void): FailureKind | null {
  if (settled.status === "fulfilled") {
    apply(settled.value);
    return null;
  }
  return classifyFailure(settled.reason);
}

// ─── poll loop (#359) ────────────────────────────────────────────────────
// One self-rescheduling poll loop, extracted from the RSI page's React hook
// so its contract is unit-testable outside a renderer. The contract (kept
// verbatim from the hook that #359 introduced):
//   - failures are caught into a health state and NEVER clear the last
//     known data (the poll callback owns the data setters);
//   - failure delays grow exponentially (interval * 2^failures), are capped,
//     and carry jitter; any success resets the cadence;
//   - the loop pauses while the tab is hidden or the browser is offline and
//     re-kicks on visibilitychange / online;
//   - at most one poll is in flight, and the next is scheduled only after it
//     settles — overlap is impossible by construction;
//   - stop() aborts the in-flight request (no request outlives the page).

/** Ceiling for one poll's exponential backoff. Lives beside the loop so the
 * delay arithmetic and the cap cannot drift apart. */
export const MAX_BACKOFF_MS = 60_000;

/** The browser bindings the loop runs against. Tests inject a fake host
 * (fake timers, hidden/offline toggles, deterministic jitter) instead of
 * reaching into globals, so outage/recovery/slow-reply behavior is asserted
 * against the real scheduling logic, not a re-implementation of it. */
export type PollLoopHost = {
  scheduleTimeout(fn: () => void, delayMs: number): unknown;
  cancelTimeout(handle: unknown): void;
  isHidden(): boolean;
  isOnline(): boolean;
  addVisibilityListener(cb: () => void): void;
  removeVisibilityListener(cb: () => void): void;
  addOnlineListener(cb: () => void): void;
  removeOnlineListener(cb: () => void): void;
  random(): number;
};

export function browserPollLoopHost(): PollLoopHost {
  return {
    scheduleTimeout: (fn, delayMs) => window.setTimeout(fn, delayMs),
    cancelTimeout: (handle) => window.clearTimeout(handle as number),
    isHidden: () => document.hidden,
    isOnline: () => navigator.onLine,
    addVisibilityListener: (cb) => document.addEventListener("visibilitychange", cb),
    removeVisibilityListener: (cb) => document.removeEventListener("visibilitychange", cb),
    addOnlineListener: (cb) => window.addEventListener("online", cb),
    removeOnlineListener: (cb) => window.removeEventListener("online", cb),
    random: () => Math.random(),
  };
}

export type PollLoop = {
  /** Fire one poll now. A manual poll is an explicit act: it runs even while
   * hidden or offline, and supersedes any armed backoff timer. */
  manual(): void;
  /** Stop the loop: no further scheduling, listeners detached, in-flight
   * request aborted. */
  stop(): void;
};

/** Start one resilient poll loop. The first poll fires immediately; `onHealth`
 * receives the resulting state ("ok", a FailureKind, or never fires while a
 * poll is unanswered). Returns the loop's controls. */
export function startPollLoop(options: {
  poll: (signal: AbortSignal) => Promise<FailureKind | null>;
  intervalMs: number;
  onHealth: (health: PollHealth) => void;
  /** Backoff cap; the browser default is MAX_BACKOFF_MS. */
  maxBackoffMs?: number;
  host?: PollLoopHost;
}): PollLoop {
  const { poll, intervalMs, onHealth } = options;
  const host = options.host ?? browserPollLoopHost();
  const maxBackoffMs = options.maxBackoffMs ?? MAX_BACKOFF_MS;
  let cancelled = false;
  let inFlight = false;
  let rerunPending = false;
  let failures = 0;
  let timer: unknown = null;
  let controller: AbortController | null = null;

  // Bounded exponential backoff: interval * 2^failures capped at
  // maxBackoffMs, taken with 50–100% jitter so a fleet of clients never
  // re-syncs against a recovering backend. `failures` resets to 0 on any
  // success, restoring the base cadence.
  const backoffDelayMs = () => {
    const base = Math.min(intervalMs * 2 ** failures, maxBackoffMs);
    return base / 2 + host.random() * (base / 2);
  };

  const run = async (manual: boolean) => {
    if (cancelled) return;
    if (inFlight) {
      // A trigger landing mid-flight (manual refresh, resume, or the
      // post-create refresh in startRun) must not be silently dropped: the
      // response about to settle can predate a just-created run and then
      // rearm the backoff cadence. Record the demand and let this
      // request's finally re-kick the loop the moment it settles — the
      // no-overlap guarantee is untouched.
      rerunPending = true;
      return;
    }
    // Hidden or offline pauses the loop: return WITHOUT rescheduling. The
    // resume listener re-kicks it when the tab comes back or the network
    // does. A manual refresh is an explicit act, so it runs regardless.
    if (!manual && (host.isHidden() || !host.isOnline())) return;
    // A manual refresh supersedes any armed backoff timer: this run's own
    // finally rearms the loop from the fresh result, and a leftover timer
    // would fire an extra poll at the stale (possibly backoff-inflated)
    // delay on top of that schedule.
    if (timer !== null) {
      host.cancelTimeout(timer);
      timer = null;
    }
    inFlight = true;
    controller = new AbortController();
    try {
      const failure = await poll(controller.signal);
      if (!cancelled) {
        failures = failure ? failures + 1 : 0;
        onHealth(failure ?? "ok");
      }
    } catch (err) {
      if (!cancelled) {
        failures += 1;
        onHealth(classifyFailure(err));
      }
    } finally {
      inFlight = false;
      controller = null;
      // The next poll exists only after this one settled — overlap is
      // impossible by construction. A recorded rerun fires immediately so
      // the fresh result decides the cadence; otherwise the delay carries
      // the backoff.
      if (!cancelled) {
        if (rerunPending) {
          rerunPending = false;
          timer = host.scheduleTimeout(() => void run(false), 0);
        } else {
          timer = host.scheduleTimeout(() => void run(false), backoffDelayMs());
        }
      }
    }
  };

  const resume = () => {
    if (cancelled || host.isHidden() || !host.isOnline()) return;
    // Poll now instead of waiting out a possibly backoff-inflated timer.
    // If a poll is in flight run() records a pending rerun and the settled
    // request's finally re-kicks the loop immediately.
    if (timer !== null) host.cancelTimeout(timer);
    timer = null;
    void run(false);
  };
  const onVisibilityChange = () => {
    if (!host.isHidden()) resume();
  };
  host.addVisibilityListener(onVisibilityChange);
  host.addOnlineListener(resume);

  void run(false);

  return {
    manual: () => void run(true),
    stop: () => {
      cancelled = true;
      host.removeVisibilityListener(onVisibilityChange);
      host.removeOnlineListener(resume);
      if (timer !== null) host.cancelTimeout(timer);
      // No request outlives the page: an in-flight poll dies here.
      controller?.abort();
    },
  };
}

/** Body of POST /v1/rsi/runs: the server holds the test command (#305), so
 * the client names only the profile. */
export type RsiRunRequest = {
  mode: string;
  repo_path: string;
  test_profile: string;
  cycles: number;
  agent_turns: number;
  model: string;
  fitness: boolean;
  genome_models?: string;
  roster_size: number;
  scout: boolean;
};

export type RsiStartOutcome =
  | { ok: true; runId: string }
  | { ok: false; detail: string };

/** Start a cleanup run. A refusal carries the backend's verbatim `detail`
 * when it sent one, so the operator sees why the run was refused (#305). */
export async function startRsiRun(request: RsiRunRequest): Promise<RsiStartOutcome> {
  const resp = await fetch(`${API}/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  });
  if (resp.ok) {
    const run = (await resp.json()) as { run_id: string };
    return { ok: true, runId: run.run_id };
  }
  const body = (await resp.json().catch(() => ({}))) as { detail?: string };
  return { ok: false, detail: body.detail || `start refused (${resp.status})` };
}

/** What POST /runs/{id}/reviews/{sha} answers for an accepted decision. */
export type RsiReviewResult = {
  weight_delta?: {
    theta: { before: number; after: number };
    weights: Record<string, { before: number; after: number }>;
    prediction_explanation?: { contribution: number; feature?: string }[];
  };
};

/** Record an approve/deny training decision on one reviewed patch. */
export async function decideRsiReview(
  runId: string,
  sha: string,
  decision: "approve" | "deny",
  repoPath: string,
  reason?: string,
): Promise<RsiReviewResult | null> {
  const resp = await fetch(`${API}/runs/${runId}/reviews/${sha}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision, reason, repo_path: repoPath }),
  });
  if (!resp.ok) return null;
  return (await resp.json()) as RsiReviewResult;
}

/** Fire-and-forget stop, exactly as the page's stop button always issued it. */
export function stopRsiRun(runId: string): void {
  void fetch(`${API}/runs/${runId}/stop`, { method: "POST" });
}
