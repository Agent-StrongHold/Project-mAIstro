/** App-level light/dark scheme, distinct from per-workspace persona themes.
 *
 * The Workspace tokens (themes/workspace-tokens.css) split the two axes the
 * old stylesheet conflated: `data-scheme` on <html> is light or dark and is
 * the user's choice (or the OS preference when nothing is stored);
 * `data-theme` is the workspace's persona template (greenhouse, slate,
 * studio) and is set by WorkspaceContext. Every persona has both schemes, so
 * neither axis ever needs to know about the other.
 */

const STORAGE_KEY = "hive_appearance";

export type Appearance = "light" | "dark";

/** The scheme a chosen Look brings with it, while one is chosen. */
let schemeOverride: Appearance | null = null;

export function getStoredAppearance(): Appearance | null {
  const raw = localStorage.getItem(STORAGE_KEY);
  return raw === "light" || raw === "dark" ? raw : null;
}

/** The person's own light/dark choice, or the OS preference when they have
 * made none. A chosen Look does not change this answer; see `applyAppearance`. */
export function resolveAppearance(): Appearance {
  const stored = getStoredAppearance();
  if (stored) return stored;
  const prefersDark =
    typeof window !== "undefined" && window.matchMedia?.("(prefers-color-scheme: dark)").matches;
  return prefersDark ? "dark" : "light";
}

/** Stamp the scheme onto <html>. Light is the tokens' `:root`, so it is the
 * absence of the attribute rather than a value of its own.
 *
 * This is the only writer of `data-scheme`. A Look's colours are drawn for one
 * scheme, so while a Look is chosen its scheme is the one stamped and the
 * person's own choice waits, unchanged, for the Look to be switched off. */
export function applyAppearance(): void {
  if ((schemeOverride ?? resolveAppearance()) === "dark") {
    document.documentElement.dataset.scheme = "dark";
  } else {
    delete document.documentElement.dataset.scheme;
  }
}

/** Called by the Look layer: `null` hands the scheme back to the person's choice. */
export function setSchemeOverride(value: Appearance | null): void {
  schemeOverride = value;
  applyAppearance();
}

export function setAppearance(value: Appearance): void {
  localStorage.setItem(STORAGE_KEY, value);
  applyAppearance();
}
