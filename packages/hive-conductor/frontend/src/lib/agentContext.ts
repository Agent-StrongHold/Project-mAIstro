/** Typed client context for the Workspace Agent dock (agent bar).
 *
 * Projects what is on screen into the strict `ChatClientContext` the chat
 * route validates (backend models/schemas.py). It reads the route and the
 * DOM at send time and infers nothing else: a panel counts as visible only
 * when an element marked `data-agent-panel` intersects the viewport. Values
 * are clamped to the server's bounds so a long path or many panels never
 * turns a turn into a 422. */

import type { ChatClientContext, ChatSelectionRef } from "./chatSessions";

const SLUG_MAX = 48;
const ROUTE_MAX = 256;
const PANELS_MAX = 12;

/** Human labels for the views the shell routes to; the chip reads these. */
const VIEW_LABELS: Record<string, string> = {
  home: "Home",
  chat: "Chat",
  goals: "Goals",
  attention: "Attention",
  approvals: "Approvals",
  "design-studio": "Design Studio",
  dags: "DAG Builder",
  "dag-runs": "DAG Runs",
  schedules: "Schedules",
  missions: "Missions",
  backlog: "Backlog",
  capabilities: "Capabilities",
  quotas: "Quotas",
  knowledge: "Inner Temple",
  rsi: "RSI",
  containers: "Containers",
  cli: "CLI",
  credentials: "Credentials",
  audit: "Audit",
  settings: "Settings",
  project: "Project",
};

const PROJECT_ROUTE = /^\/w\/([^/]+)\/p\/([^/]+)/;

/** Lowercase `[a-z0-9_-]` slug of at most 48 chars, or "" if nothing is left. */
export function toContextSlug(raw: string): string {
  return raw
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^[-_]+/, "")
    .slice(0, SLUG_MAX);
}

export function viewLabel(view: string): string {
  if (VIEW_LABELS[view]) return VIEW_LABELS[view];
  const words = view.replace(/[-_]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : view;
}

function safeDecode(s: string): string {
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

/** The Workspace and Project named by a `/w/:ws/p/:pid` path, if any. */
export function projectFromPath(pathname: string): { workspaceId: string; projectId: string } | null {
  const m = PROJECT_ROUTE.exec(pathname);
  if (!m) return null;
  return { workspaceId: safeDecode(m[1]), projectId: safeDecode(m[2]) };
}

export function viewFromPath(pathname: string): string {
  if (projectFromPath(pathname)) return "project";
  const first = pathname.split("/").filter(Boolean)[0] ?? "home";
  return toContextSlug(first) || "other";
}

function routeFromPath(pathname: string): string {
  const clean = pathname.replace(/[\s?#]/g, "");
  const rooted = clean.startsWith("/") ? clean : `/${clean}`;
  return rooted.slice(0, ROUTE_MAX);
}

/** Panels marked `data-agent-panel` that currently intersect the viewport,
 * outside the dock itself. De-duplicated, slugged, capped at 12. */
export function visiblePanels(root: ParentNode = document): string[] {
  const out: string[] = [];
  const vh = window.innerHeight || document.documentElement.clientHeight;
  const vw = window.innerWidth || document.documentElement.clientWidth;
  for (const el of Array.from(root.querySelectorAll<HTMLElement>("[data-agent-panel]"))) {
    if (out.length >= PANELS_MAX) break;
    if (el.closest(".agent-dock")) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.bottom <= 0 || r.right <= 0 || r.top >= vh || r.left >= vw) continue;
    const slug = toContextSlug(el.dataset.agentPanel ?? "");
    if (/^[a-z0-9]/.test(slug) && !out.includes(slug)) out.push(slug);
  }
  return out;
}

export function buildClientContext(
  pathname: string,
  selection?: ChatSelectionRef | null,
): ChatClientContext {
  return {
    view: viewFromPath(pathname),
    route: routeFromPath(pathname),
    visible_panels: visiblePanels(),
    ...(selection ? { selection } : {}),
  };
}
