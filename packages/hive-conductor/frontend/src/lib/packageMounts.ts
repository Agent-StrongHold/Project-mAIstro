import { useEffect, useState, type ReactNode } from "react";
import { apiGet } from "./api";

/** Props of the shell's PackageMountGate component (components/RequiresPackage.tsx).
 * Declared here with the rest of the mount-projection contract — and under
 * `lib/` for the typed-client ratchet (the chatUi.ts convention) — because
 * every field is the package-contribution contract the manifest and registry
 * already own, not an API response shape. */
export type PackageMountGateProps = {
  packageId: string;
  packageLabel: string;
  requiresRouters: string[];
  children: ReactNode;
};

/**
 * The host's mounted-package report, read by the shell (issue #2862 AC:
 * "Mounted-package report reaches the shell").
 *
 * This is a projection, not a second authority. The single authority for
 * whether an optional router mounted is the backend's
 * `app.state.optional_routers`, already served publicly on `/health` next to
 * `degraded_services` (the same payload DegradedBanner consumes). The shell
 * maps contribution `requires_routers` entries onto those recorded outcomes
 * and never answers the question from local state.
 *
 * Shape: `{ [routerModuleName]: errorString | null }` — `null` means mounted,
 * a string is the kind-only public error text (backend #97 contract). While
 * the fetch is in flight the report is `undefined`: callers must render the
 * loading state, not assume unmounted, so a slow `/health` never flips a
 * healthy package to "requires package X".
 */
export type PackageMountReport = Record<string, string | null> | undefined;

export function isContributionMounted(
  report: PackageMountReport,
  requiresRouters: string[],
): boolean | undefined {
  if (report === undefined) return undefined;
  return requiresRouters.every((name) => name in report && report[name] === null);
}

/** First unmounted requirement's name and its host-reported reason, if any. */
export function firstUnmountedRequirement(
  report: PackageMountReport,
  requiresRouters: string[],
): { router: string; reason: string | null } | undefined {
  if (report === undefined) return undefined;
  for (const router of requiresRouters) {
    if (!(router in report) || report[router] !== null) {
      return { router, reason: report[router] ?? null };
    }
  }
  return undefined;
}

export function usePackageMountReport(): PackageMountReport {
  const [report, setReport] = useState<PackageMountReport>(undefined);

  useEffect(() => {
    let cancelled = false;
    // Silent on failure like DegradedBanner: a fetch error must not invent
    // mount state. undefined keeps callers on the loading path.
    apiGet<{ optional_routers?: unknown }>("/health")
      .then((h) => {
        if (cancelled) return;
        const routers = h?.optional_routers;
        if (routers && typeof routers === "object" && !Array.isArray(routers)) {
          setReport(routers as Record<string, string | null>);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  return report;
}
