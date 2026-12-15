/** Canonical Project tabs client (#2553).

 * Every read/write here hits the canonical Project routes backed by the
 * maistro.projects scope store — the same store the API and the Agent
 * use — so a tab can never be an identity the backend does not own.
 * No fake frontend ids: a Project exists here only because the canonical
 * tree said so, and the id carried in a URL is validated against that
 * tree before anything renders as if it were real.
 */

import { ApiError, apiDelete, apiGet, apiPatch, apiPost } from "./api";

export type Project = {
  project_id: string;
  workspace_id: string;
  name: string;
  parent_project_id: string | null;
  is_root: boolean;
  defaults: Record<string, unknown>;
  metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
};

/** Honest refusal states for a deep-linked Project host page.
 *
 * `unauthorized` — the canonical store refused the read. A foreign id, a
 * revoked membership, and an unknown id all land here indistinguishably:
 * the route's one-404 rule (#1150) is preserved in the UI, not undone by it.
 * `gone` — the Project existed in the tree this session loaded and has
 * since been deleted or revoked.
 */
export type HostRefusal = {
  kind: "unauthorized" | "gone" | "error";
  status?: number;
  message: string;
};

/** A fully resolved Project host context: the canonical Project, its
 * Root-first lineage, and its direct children — every member a shape the
 * canonical store disclosed, never a client-invented id. */
export type ResolvedHost = {
  project: Project;
  lineage: Project[];
  childProjects: Project[];
};

/** Resolve the deep-link route shape once. Keeps ids URL-safe (letters,
 * digits, dash, underscore) and bounded, so a crafted path cannot smuggle
 * a traversal or an empty segment into a restore or a tab key. */
const ID_SEGMENT = "[A-Za-z0-9_-]{1,64}";
export const PROJECT_PATH_PATTERN = new RegExp(
  `^/w/${ID_SEGMENT}/p/${ID_SEGMENT}$`,
);

export function isProjectPath(path: string): boolean {
  return PROJECT_PATH_PATTERN.test(path);
}

/** Split a validated project deep-link path into its canonical ids. */
export function splitProjectPath(
  path: string,
): { workspaceId: string; projectId: string } | null {
  if (!isProjectPath(path)) return null;
  const parts = path.split("/");
  // /^\/w\/X\/p\/Y$/ splits to ["", "w", X, "p", Y].
  const workspaceId = parts[2] ?? "";
  const projectId = parts[4] ?? "";
  if (!workspaceId || !projectId) return null;
  return { workspaceId, projectId };
}

export function projectPath(workspaceId: string, projectId: string): string {
  return `/w/${encodeURIComponent(workspaceId)}/p/${encodeURIComponent(projectId)}`;
}

async function getProject(path: string): Promise<Project> {
  const data = await apiGet<unknown>(path);
  return asProject(data);
}

/** Runtime shape guards: a Project exists here only in the canonical shape.
 * A malformed answer (a proxy SPA-fallback, a stub answering `{}`) must
 * surface as a failed read — the strip's error state, the host's refusal —
 * never as a tab or a page rendered from a shape nobody produced (#2553:
 * no fake frontend ids, and no crash taking the shell down with it). */
function isProjectShape(value: unknown): value is Project {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as Project).project_id === "string" &&
    typeof (value as Project).workspace_id === "string" &&
    typeof (value as Project).name === "string"
  );
}

function asProject(value: unknown): Project {
  if (!isProjectShape(value)) {
    throw new ApiError("Project store returned a malformed project", 502, "projects");
  }
  return value;
}

function asProjectArray(value: unknown): Project[] {
  if (!Array.isArray(value)) {
    throw new ApiError("Project store returned a malformed project list", 502, "projects");
  }
  return value.map(asProject);
}

/** The Workspace's canonical Root Project — the tab strip's anchor. */
export function getRootProject(workspaceId: string): Promise<Project> {
  return getProject(`/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/root`);
}

/** One Project, only when the id exists in this Workspace and this
 * principal may see it. A foreign or revoked id is the caller's 404 —
 * render that honestly instead of guessing. */
export function getProjectById(workspaceId: string, projectId: string): Promise<Project> {
  return getProject(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}`,
  );
}

/** Direct children of one Project — the tabs beneath the Root anchor. */
export async function getProjectChildren(
  workspaceId: string,
  projectId: string,
): Promise<Project[]> {
  const data = await apiGet<unknown>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/children`,
  );
  return asProjectArray(data);
}

/** Root-first ancestry for the host's context breadcrumb. */
export async function getProjectLineage(
  workspaceId: string,
  projectId: string,
): Promise<Project[]> {
  const data = await apiGet<unknown>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/lineage`,
  );
  return asProjectArray(data);
}

/** Create a generic Project — a named scope under an existing parent.
 * Deliberately no type field: a Project is domain-neutral (#2553). */
export function createProject(
  workspaceId: string,
  body: { parent_project_id: string; name: string },
): Promise<Project> {
  return apiPost<Project>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects`,
    body,
  );
}

/** Rename a Project in place. The id (and therefore every tab, link and
 * restored path) survives the rename untouched. */
export function renameProject(
  workspaceId: string,
  projectId: string,
  name: string,
): Promise<Project> {
  return apiPatch<Project>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}`,
    { name },
  );
}

/** Delete an empty non-root Project. The backend refuses anything else
 * with a 409 and the reason. */
export function deleteProject(workspaceId: string, projectId: string): Promise<void> {
  return apiDelete(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}`,
  );
}
