/** Application chrome, painted before the setup/whoami round trip resolves
 * (#1408): the same sidebar-plus-content grid the real shell uses, standing
 * in for what is about to render rather than a sentence on a blank screen.
 * Nothing here is interactive -- it carries no nav labels or real counts,
 * so it never claims to be data the fetch hasn't answered yet.
 *
 * Extracted from App.tsx for the #2862 shell split: the package-mount gate
 * and the route-level Suspense fallback render the same skeleton, so a
 * package surface loading never looks different from the shell loading. */
export function AppShellSkeleton() {
  return (
    <div className="app-shell" aria-busy="true" aria-label="Loading mAIstro's Workshop">
      <div className="icon-sidebar">
        {Array.from({ length: 6 }, (_, i) => (
          <div key={i} className="skeleton-nav-icon" />
        ))}
      </div>
      <main className="main-content">
        <div className="skeleton-block" style={{ width: "40%", height: 22, marginBottom: 18 }} />
        <div className="skeleton-block" style={{ width: "100%", height: 120, marginBottom: 12 }} />
        <div className="skeleton-block" style={{ width: "70%", height: 16 }} />
      </main>
    </div>
  );
}
