/** Application chrome skeleton painted before setup/whoami resolves (#1408).
 * Mirrors the single Chrome-style top tab strip + full-width canvas without
 * any left sidebar. */
export function AppShellSkeleton() {
  return (
    <div className="app-shell" aria-busy="true" aria-label="Loading mAIstro's Workshop">
      <div className="chrome-tab-bar" aria-hidden="true">
        <div className="chrome-bar-left">
          <div className="skeleton" style={{ width: 28, height: 28, borderRadius: 8 }} />
          <div className="skeleton" style={{ width: 132, height: 28, borderRadius: 999 }} />
        </div>
        <div className="chrome-tab-strip">
          <div className="skeleton" style={{ width: 82, height: 30, borderRadius: "10px 10px 0 0" }} />
          <div className="skeleton" style={{ width: 108, height: 30, borderRadius: "10px 10px 0 0" }} />
        </div>
        <div className="chrome-utilities">
          <div className="skeleton" style={{ width: 72, height: 28, borderRadius: 999 }} />
          <div className="skeleton" style={{ width: 96, height: 28, borderRadius: 999 }} />
        </div>
      </div>
      <main className="main-content">
        <div className="skeleton-block" style={{ width: "36%", height: 24, marginBottom: 18 }} />
        <div className="skeleton-block" style={{ width: "100%", height: 110, marginBottom: 14 }} />
        <div className="skeleton-block" style={{ width: "68%", height: 16 }} />
      </main>
    </div>
  );
}
