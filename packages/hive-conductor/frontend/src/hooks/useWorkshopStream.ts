/** Shared single-connection Workshop SSE stream hook (`subscribe_runs`).
 *
 * Uses `useSyncExternalStore` over `WorkshopStreamRegistry` so any number of
 * mounted Workshop modules (`fleet-board`, `lane-panel`, `diff-review`,
 * `gate-queue`, `attention-inbox`) in the same Workspace share ONE `EventSource`
 * and ONE normalized client store. Closing the last subscriber tears down the
 * underlying SSE connection immediately.
 */

import { useCallback, useSyncExternalStore } from "react";
import {
  defaultWorkshopStreamRegistry,
  EMPTY_WORKSHOP_STREAM_STATE,
  type SubscribeWorkshopRunsOptions,
  type WorkshopStreamRegistry,
  type WorkshopStreamState,
} from "../lib/workshopStream";

export function useWorkshopStream(
  workspaceId: string | null,
  options?: SubscribeWorkshopRunsOptions,
  registry: WorkshopStreamRegistry = defaultWorkshopStreamRegistry,
): WorkshopStreamState {
  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      if (!workspaceId) return () => {};
      return registry.subscribe(workspaceId, onStoreChange, options);
    },
    [workspaceId, registry, options],
  );

  const getSnapshot = useCallback(
    () => (workspaceId ? registry.getSnapshot(workspaceId) : EMPTY_WORKSHOP_STREAM_STATE),
    [workspaceId, registry],
  );

  return useSyncExternalStore(subscribe, getSnapshot, () => EMPTY_WORKSHOP_STREAM_STATE);
}
