/** Dev-only console logging for API debugging. */

/**
 * The Vite-injected env, read defensively — the same contract rum.ts documents
 * for its own env access: Vite statically replaces these in a real build, but
 * the e2e harnesses bundle shipped pages with plain esbuild (no Vite), where
 * `import.meta.env` is undefined. A module-scope `import.meta.env.DEV` access
 * throws there and takes down every page that transitively imports this file
 * (DeckBuilder's slide assistant hit exactly that via lib/api). Debug logging
 * must simply stay off in such bundles.
 */
const IMPORT_META_ENV: Record<string, string | boolean | undefined> =
  (import.meta as { env?: Record<string, string | boolean | undefined> }).env ?? {};

const ENABLED =
  (IMPORT_META_ENV.DEV === true || IMPORT_META_ENV.DEV === "true") &&
  IMPORT_META_ENV.VITE_DEBUG_API !== "false";

export function debugApi(
  method: string,
  path: string,
  status: number,
  ms: number,
  extra?: unknown,
): void {
  if (!ENABLED) return;
  const tag = status >= 400 ? "error" : "debug";
  const msg = `[maistro] ${method} ${path} → ${status} (${ms.toFixed(0)}ms)`;
  if (extra !== undefined) {
    console[tag](msg, extra);
  } else {
    console[tag](msg);
  }
}

export function debugLog(scope: string, message: string, detail?: unknown): void {
  if (!ENABLED) return;
  if (detail !== undefined) {
    console.debug(`[maistro:${scope}] ${message}`, detail);
  } else {
    console.debug(`[maistro:${scope}] ${message}`);
  }
}
