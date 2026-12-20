import { useCallback, useMemo, useState, type ReactNode } from "react";
import { WorksurfaceCtx, type WorksurfaceActiveContext } from "../lib/worksurfaceState";

/** Bridges the active Project worksurface (`ProjectComposition`) with both
 * the sticky worksurface composer and AppShell's `WorkspaceAgentDock` (#2809).
 * One canonical context — no second bot or parallel store. */
export function WorksurfaceProvider({ children }: { children: ReactNode }) {
  const [active, setActiveState] = useState<WorksurfaceActiveContext | null>(null);

  const setActive = useCallback((next: WorksurfaceActiveContext | null) => {
    setActiveState(next);
  }, []);

  const value = useMemo(() => ({ active, setActive }), [active, setActive]);
  return <WorksurfaceCtx.Provider value={value}>{children}</WorksurfaceCtx.Provider>;
}
