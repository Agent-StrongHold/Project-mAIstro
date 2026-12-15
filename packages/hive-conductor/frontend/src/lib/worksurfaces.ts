/** Named worksurface views (#2806 AC1) with personal layouts (D1). Mirrors the
 * JSON returned by `routes/worksurfaces.py` / `services.worksurfaces`. Kept
 * under `lib/` so the page and the host component share one contract
 * (typed-client ratchet, same reason as `lib/home.ts`). */

import type { HomeRegion } from "./home";
import type { CompositionScope } from "./composition";
import { compositionPath } from "./composition";

export type WorksurfaceView = {
  id: string;
  title: string;
  order: number;
  preset: string | null;
  /** The view backed by the host's main (legacy flat) layout. Not deletable. */
  isDefault: boolean;
  revision: number;
  /** Where this view's regions come from for the caller. */
  layer: "baseline" | "personal";
  /** Only the caller has this view. */
  personalOnly: boolean;
  /** The caller changed this shared view (title, order or widgets). */
  personalized: boolean;
  regions: HomeRegion[];
};

export type WorksurfaceSnapshot = {
  ok?: boolean;
  /** The caller's personal-layer revision (list operations check it). */
  revision: number;
  /** The shared baseline's revision (publish checks it). */
  baselineRevision: number;
  views: WorksurfaceView[];
  hiddenViewIds: string[];
  view?: WorksurfaceView | null;
};

/** The permission the publish door requires (see services/permission_policy). */
export const PUBLISH_PERMISSION = "workspaces.write";

export function viewsPath(scope: CompositionScope): string {
  return `${compositionPath(scope)}/views`;
}

export function viewPath(scope: CompositionScope, viewId: string, action: string): string {
  return `${viewsPath(scope)}/${encodeURIComponent(viewId)}/${action}`;
}

export function viewRegionControlPath(
  scope: CompositionScope,
  viewId: string,
  regionId: string,
  control: string,
): string {
  return `${viewPath(scope, viewId, "regions")}/${encodeURIComponent(regionId)}/${control}`;
}
