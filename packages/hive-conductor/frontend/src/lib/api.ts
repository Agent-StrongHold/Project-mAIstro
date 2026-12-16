/** Relative API base (Vite proxies /v1 and /health in dev). */
import { debugApi } from "./debug";
import { rumApiRequest } from "./rum";
import { sanitizeRequestId } from "./rumSchema";

export const API_BASE = "";

/** Thrown by a failed request. `message` is human copy safe to show a user
 * (#1436); `status`/`path` carry the raw transport detail for developer
 * diagnostics (also already logged to the console by `debugApi`) without
 * putting it in front of someone who can't act on a route string. `detail`
 * is the backend's structured error payload, when it sent one (FastAPI's
 * `HTTPException.detail`), for callers that branch on a machine-readable
 * error code rather than prose (#292). */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly path: string,
    readonly detail?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function fallbackMessage(status: number): string {
  if (status === 401) return "You're not signed in, or your session expired. Sign in again to continue.";
  if (status === 403) return "You don't have permission to do that.";
  if (status === 404) return "That couldn't be found. It may have been moved or removed.";
  if (status === 429) return "Too many requests right now. Wait a moment and try again.";
  if (status >= 500) return "Something went wrong on the server. Try again in a moment.";
  return "The request couldn't be completed. Try again.";
}

/** FastAPI validation arrays and structured `detail` → one human-readable string. */
export function formatApiDetail(detail: unknown): string | undefined {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const parts: string[] = [];
    for (const item of detail) {
      if (!item || typeof item !== "object") {
        parts.push(String(item));
        continue;
      }
      const record = item as { msg?: unknown; loc?: unknown[] };
      const text =
        typeof record.msg === "string"
          ? record.msg.replace(/^Value error, /, "")
          : String(item);
      const loc = Array.isArray(record.loc)
        ? record.loc.filter((p) => p !== "body").join(".")
        : "";
      parts.push(loc ? `${loc}: ${text}` : text);
    }
    return parts.join(" ");
  }
  if (detail && typeof detail === "object") {
    const code =
      (detail as { message?: unknown }).message ?? (detail as { error?: unknown }).error;
    if (typeof code === "string") return code;
  }
  return undefined;
}

// A hung request used to leave spinners and empty states up forever: nothing
// in the shared client ever gave up on one (#1423). CRUD calls through this
// client complete in well under this; the two genuinely long-running
// operations (chat streaming, the dashboard assistant) go through their own
// fetch() with their own longer budgets, not this client.
const DEFAULT_TIMEOUT_MS = 30_000;

const inFlightGets = new Map<string, Promise<unknown>>();

async function request<T>(
  path: string,
  init: RequestInit,
): Promise<{ data: T; status: number }> {
  const started = performance.now();
  const method = init.method ?? "GET";
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), DEFAULT_TIMEOUT_MS); // DevSkim: ignore DS172411 until 2027-12-31 — fixed client abort budget, not attacker-controlled delay
  let r: Response;
  let text: string;
  try {
    r = await fetch(`${API_BASE}${path}`, {
      credentials: "same-origin",
      ...init,
      signal: controller.signal,
    });
    // The timer has to stay armed through reading the body, not just until
    // headers arrive: a server that sends headers promptly and then stalls
    // mid-body leaves fetch() resolved but r.text() still hanging, which
    // the timeout is exactly meant to catch.
    text = await r.text();
  } catch (err) {
    // Anything this try throws (the timeout abort, a dropped connection,
    // offline, CORS) is a transport failure with no HTTP response to read a
    // `detail` from -- so it gets the same human treatment as a bad status
    // (#1436), not a raw `TypeError: Failed to fetch` or `AbortError`.
    const timedOut = err instanceof DOMException && err.name === "AbortError";
    const failedMs = performance.now() - started;
    debugApi(method, path, 0, failedMs, timedOut ? "timed out" : err);
    // #1420: a transport failure is its own outcome and carries NO request
    // id -- there was no response, so none is fabricated.
    rumApiRequest({
      method,
      path,
      status: 0,
      outcome: timedOut ? "timeout" : "network_error",
      durationMs: failedMs,
      rawRequestId: null,
    });
    throw new ApiError(
      timedOut
        ? "This took too long and was cancelled. Try again."
        : "Couldn't reach the server. Check your connection and try again.",
      0,
      path,
    );
  } finally {
    clearTimeout(timeout);
  }
  const ms = performance.now() - started;
  // #1420: the correlation id the response already carries -- the same one
  // RequestIDMiddleware stamps on every backend response and log line.
  // Validated against the middleware's own charset before it can go anywhere.
  const requestId = sanitizeRequestId(r.headers.get("X-Request-ID"));
  rumApiRequest({
    method,
    path,
    status: r.status,
    outcome: r.ok ? "ok" : "http_error",
    durationMs: ms,
    rawRequestId: requestId,
  });
  let parsed: unknown;
  if (text && r.status !== 204) {
    try {
      parsed = JSON.parse(text) as T;
    } catch {
      parsed = text;
    }
  }
  debugApi(method, path, r.status, ms, r.ok ? undefined : parsed);
  if (!r.ok) {
    const detailObj =
      parsed && typeof parsed === "object" && "detail" in parsed
        ? (parsed as { detail: unknown }).detail
        : undefined;
    // Human copy: a string detail verbatim, a structured detail's message/error
    // code, otherwise the status fallback — never "[object Object]".
    const detail = formatApiDetail(detailObj);
    throw new ApiError(detail || fallbackMessage(r.status), r.status, path, detailObj);
  }
  return { data: parsed as T, status: r.status };
}

export async function apiGet<T>(path: string): Promise<T> {
  const existing = inFlightGets.get(path);
  if (existing) {
    return (await existing) as T;
  }
  const pending = (async () => {
    const { data } = await request<T>(path, { method: "GET" });
    return data;
  })();
  inFlightGets.set(path, pending);
  try {
    return await pending;
  } finally {
    if (inFlightGets.get(path) === pending) {
      inFlightGets.delete(path);
    }
  }
}

export async function apiPost<T>(path: string, body?: unknown): Promise<T> {
  const { data, status } = await request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (status === 204) return undefined as T;
  return data;
}

export async function apiPut<T>(path: string, body?: unknown): Promise<T> {
  const { data, status } = await request<T>(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (status === 204) return undefined as T;
  return data;
}

export async function apiPatch<T>(path: string, body?: unknown): Promise<T> {
  const { data, status } = await request<T>(path, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (status === 204) return undefined as T;
  return data;
}

export async function apiDelete<T>(path: string): Promise<T> {
  const { data, status } = await request<T>(path, { method: "DELETE" });
  if (status === 204) return undefined as T;
  return data;
}

export async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const { data } = await request<T>(path, init ?? {});
  return data;
}
