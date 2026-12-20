// core.shell ↔ package-UI contract (issue #2862).
//
// The Workshop shell owns only what nearly every user needs: workspace list,
// worksurface tabs, the composition runtime, the Workshop Agent composer,
// pattern picker, import/export and the widget registry. Everything a mounted
// *package* contributes — pages, editors, widgets — lives under
// `src/packages/<id>/` and reaches the shell exclusively through this file:
//
//   * App.tsx renders package routes from `contributions`, each as its own
//     lazy chunk, so a page no deployment needs is never compiled into the
//     shell bundle ("no page compiled in that fails the test 'nearly every
//     user needs this'").
//   * When the host reports one of the contribution's `requires_routers`
//     unmounted (the /health optional-router report — the same authority
//     DegradedBanner consumes), the shell renders the honest
//     RequiresPackage state instead of the page. The shell invents no
//     package-mount authority of its own.
//   * Every other shell file is forbidden from importing `src/packages/**`:
//     enforced by scripts/check-shell-boundary.mjs (wired into `npm run
//     build`) and the no-restricted-imports rule in eslint.config.js. A
//     violation is a build error, per the issue DoD.
//
// This is the only file allowed to import package UI. Dynamic imports here
// keep package code out of the shell's eager graph; the loaders are literal
// so Vite can name the chunks.
import { lazy, type ComponentType, type LazyExoticComponent } from "react";
import manifest from "./packages/manifest.json";

/** A backend optional router this contribution needs mounted. */
export type RouterRequirement = string;

export type PackageRoute = {
  /** Shell route path, relative to the shell outlet. */
  path: string;
  /** Lazy component loader — own chunk, fetched only when visited. */
  load: () => Promise<{ default: ComponentType }>;
  /** Resolved once at module scope; never re-created per render. */
  component: LazyExoticComponent<ComponentType>;
};

export type PackageNavEntry = {
  to: string;
  icon: string;
  label: string;
};

export type PackageContribution = {
  /** Stable package id; matches manifest.packages[].id. */
  id: string;
  /** Human label used by the honest unmounted state ("requires package X"). */
  label: string;
  /** Host optional routers (backend main.py module names) that must be mounted. */
  requires_routers: RouterRequirement[];
  /** Nav destinations the package contributes to the shell sidebar. */
  nav: PackageNavEntry[];
  /** Routes the package contributes. */
  routes: PackageRoute[];
};

type ManifestRoute = { path: string; load: string };

// Literal loader table — one entry per manifest route. A manifest route
// without a loader here is a startup-time error, not a silently dead route.
const LOADERS: Record<string, () => Promise<{ default: ComponentType }>> = {
  "canvas/DesignStudio": () => import("./packages/canvas/DesignStudio"),
  "canvas/DeckBuilder": () => import("./packages/canvas/DeckBuilder"),
};

function resolveRoutes(id: string, routes: ManifestRoute[]): PackageRoute[] {
  return routes.map((route) => {
    const load = LOADERS[route.load];
    if (!load) {
      throw new Error(
        `package manifest route "${id}/${route.path}" names loader "${route.load}" with no entry in packageRegistry.ts LOADERS`,
      );
    }
    return { path: route.path, load, component: lazy(load) };
  });
}

export const contributions: PackageContribution[] = manifest.packages.map(
  (pkg) => ({
    id: pkg.id,
    label: pkg.label,
    requires_routers: pkg.requires_routers,
    nav: pkg.nav,
    routes: resolveRoutes(pkg.id, pkg.routes),
  }),
);
