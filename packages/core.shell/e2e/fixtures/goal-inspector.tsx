// Browser-only host fixture. Vite serves it in dev; it is not an SPA route or
// part of the production src/ bundle. Inspector-only hosts have no Router;
// a separate page-integration host exercises the shipped navigation callback.
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import Goals from "../../src/pages/Goals";
import { GoalRunInspector } from "../../src/components/goals/GoalInspector";
import type { GoalView } from "../../src/lib/goalInspection";

export type OpenedRun = { goalId: string; runId: string };

declare global {
  interface Window {
    renderInspectors: (views: GoalView[]) => void;
    renderGoalsPage: (workspaceId: string, goalId: string) => void;
    openedRuns: OpenedRun[];
  }
}

const root = createRoot(document.getElementById("root")!);
window.openedRuns = [];
window.renderInspectors = (views) => {
  root.render(
    <div>
      {views.map((view) => (
        <section key={view.goal_id} aria-label={view.goal_id}>
          <GoalRunInspector
            view={view}
            onOpenRun={(runId) => window.openedRuns.push({ goalId: view.goal_id, runId })}
          />
        </section>
      ))}
    </div>,
  );
};

export function RunDestination() {
  const location = useLocation();
  return <output aria-label="Run destination">{location.pathname}{location.search}</output>;
}

window.renderGoalsPage = (workspaceId, goalId) => {
  root.render(
    <MemoryRouter initialEntries={[`/goals?ws=${encodeURIComponent(workspaceId)}&goal=${encodeURIComponent(goalId)}`]}>
      <Routes>
        <Route path="/goals" element={<Goals />} />
        <Route path="/dag-runs" element={<RunDestination />} />
      </Routes>
    </MemoryRouter>,
  );
};
