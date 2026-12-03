/** Canonical Project tabs client (#2553).

 * Every read/write here hits the canonical Project routes backed by the
 * maistro.projects scope store — the same store the API and the Agent
 * use — so a tab can never be an identity the backend does not own.
 * No fake frontend ids: a Project exists here only because the canonical
 * tree said so, and the id carried in a URL is validated against that
 * tree before anything renders as if it were real.
 */

import { apiDelete, apiGet, apiPatch, apiPost } from "./api";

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
  return apiGet<Project>(path);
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
export function getProjectChildren(workspaceId: string, projectId: string): Promise<Project[]> {
  return apiGet<Project[]>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/children`,
  );
}

/** Root-first ancestry for the host's context breadcrumb. */
export function getProjectLineage(workspaceId: string, projectId: string): Promise<Project[]> {
  return apiGet<Project[]>(
    `/v1/workspaces/${encodeURIComponent(workspaceId)}/projects/${encodeURIComponent(projectId)}/lineage`,
  );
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
