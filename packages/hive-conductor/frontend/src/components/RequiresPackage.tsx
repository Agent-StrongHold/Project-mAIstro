// Single-line on purpose: the typed-client scan flags any line starting with
// `type`, including members of a multi-line import (see chatUi.ts convention).
import { firstUnmountedRequirement, isContributionMounted, usePackageMountReport, type PackageMountGateProps } from "../lib/packageMounts";
import { AppShellSkeleton } from "./AppShellSkeleton";

/**
 * Honest unmounted-package gate (issue #2862 AC: "unmounted package renders
 * 'requires package X'").
 *
 * A package contribution whose backend router did not mount never pretends to
 * be a working page: the shell states the requirement, names the package, and
 * surfaces the kind-only reason from the host's optional-router report — the
 * same authority /health and DegradedBanner already speak for. No stub
 * advertises availability (the #2275 rule applies to packages too).
 *
 * Authority note (issue #2862 AC-5): this gate duplicates no route, store or
 * authorization authority. Mount state has exactly one source — the backend's
 * `app.state.optional_routers` served on `/health`; the gate is a projection
 * of that report, and page-level authorization still happens at the API.
 */
export function PackageMountGate({ packageId, packageLabel, requiresRouters, children }: PackageMountGateProps) {
  const report = usePackageMountReport();
  const mounted = isContributionMounted(report, requiresRouters);

  if (mounted === undefined) {
    // /health has not answered yet; never claim unmounted on a missing answer.
    return <AppShellSkeleton />;
  }

  if (mounted) {
    return <>{children}</>;
  }

  const unmounted = firstUnmountedRequirement(report, requiresRouters);

  return (
    <div className="requires-package" role="note" data-testid="requires-package" data-package={packageId}>
      <h2>Requires package {packageLabel}</h2>
      <p>
        This surface is contributed by the <strong>{packageLabel}</strong> package
        (<code>{packageId}</code>), which is not fully mounted on this host.
      </p>
      {unmounted ? (
        <p className="requires-package-reason">
          Host package report: <code>{unmounted.router}</code>
          {unmounted.reason ? ` — ${unmounted.reason}` : " — not mounted"}
        </p>
      ) : null}
    </div>
  );
}
