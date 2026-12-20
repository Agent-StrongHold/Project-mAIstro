/** Shared worksurface composer & context state shapes (#2809).
 *
 * Kept under `lib/` so components and pages consume shared types without
 * declaring local types/interfaces (typed-client ratchet) and without
 * tripping react-refresh/only-export-components on context providers.
 */

import { createContext, useContext } from "react";
import type {
  AdaptivePlacementProvenance,
  AdaptiveReplaceableSlot,
  AdaptiveUndoReceipt,
  CompositionModuleInfo,
} from "./composition";
import type { HomeLayout, HomeRegion } from "./home";

export type WorksurfaceComposerPhase =
  | "idle"
  | "capturing"
  | "admitting"
  | "streaming"
  | "placing";

export type WorksurfaceActiveContext = {
  workspaceId: string;
  projectId: string;
  projectName: string;
  viewId: string;
  viewTitle: string;
  layoutRevision: number;
  regions: HomeRegion[];
  selectedInstanceIds: string[];
  dirtyRegionIds: string[];
  availableModules: CompositionModuleInfo[];
  onClearSelection: () => void;
};

export type WorksurfaceComposerCallbacks = {
  onClearSelection: () => void;
  onLayoutUpdated: (next: HomeLayout) => void;
  onFocusRegion: (regionId: string) => void;
  onRefreshLayout: () => Promise<void>;
  onCreateNewView: (suggestedTitle?: string) => Promise<void>;
};

export type WorksurfaceContextValue = {
  active: WorksurfaceActiveContext | null;
  setActive: (next: WorksurfaceActiveContext | null) => void;
};

export const WorksurfaceCtx = createContext<WorksurfaceContextValue>({
  active: null,
  setActive: () => {},
});

export function useWorksurfaceContext(): WorksurfaceContextValue {
  return useContext(WorksurfaceCtx);
}

export type ComposerOutcomeBanner = {
  kind: "info" | "ok" | "warn" | "error";
  text: string;
  reason?: string;
  provenance?: AdaptivePlacementProvenance;
  undo?: AdaptiveUndoReceipt | null;
  originKey?: string;
  runId?: string | null;
  turnId?: string | null;
  canCheckStatus?: boolean;
  canRetry?: boolean;
  retryPrompt?: string;
  canRefreshLayout?: boolean;
  slotsFull?: {
    module: string;
    reason?: string;
    replaceable: AdaptiveReplaceableSlot[];
    lockedCount: number;
    dirtyBlocked: string[];
  };
};
