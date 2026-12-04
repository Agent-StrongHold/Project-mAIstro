import { useRef, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { isProjectPath, projectPath, splitProjectPath } from "../lib/projects";
import { useProjects } from "../context/ProjectContext";
import { useAuthorization } from "../context/AuthorizationContext";
import { useToast } from "./shared";
import { useAuthorizedAction } from "./Elevation";

/** The canonical Project tab strip (#2553).

 * Every tab is a real Project from the canonical scope tree of the active
 * Workspace — the Root anchor plus its direct children — never a URL
 * invention or a persona artefact. Selecting a tab navigates that
 * Project's deep link; a Project id arriving by URL that the canonical
 * tree does not know activates no tab at all, instead of pretending.
 *
 * Workspace selection stays a separate axis (WorkspaceTabs); Home remains
 * the Workspace-level surface. This strip is only Projects.
 */
export function ProjectTabs() {
  const toast = useToast();
  const authorizedAction = useAuthorizedAction();
  const authorization = useAuthorization();
  const navigate = useNavigate();
  const location = useLocation();
  const { root, children, status, refresh, createProject } = useProjects();
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const createInputRef = useRef<HTMLInputElement>(null);

  // The id a deep link carried, only meaningful while it names a Project in
  // the active Workspace's canonical tree: tabs reflect canonical identity,
  // not whatever the URL says.
  const urlPath = location.pathname;
  const urlProject = isProjectPath(urlPath) ? splitProjectPath(urlPath) : null;
  const activeProjectId = urlProject
    ? [root, ...children].find((p) => p?.project_id === urlProject.projectId)?.project_id ?? null
    : null;

  // Structural mutation is an owner-level act gated by the same
  // workspaces.write permission the API enforces; a session that can only
  // read sees tabs it can use and none it cannot.
  const canManage =
    authorization.can("workspaces.write") || authorization.canElevate("workspaces.write");

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || busy || !root) return;
    setBusy(true);
    setError(null);
    try {
      // Tab creation is an owner act like any other structural mutation, so
      // it rides the canonical elevation affordance (#336): a fresh session
      // gets one explicit confirmation instead of a guaranteed 403.
      const created = await authorizedAction("workspaces.write", () =>
        createProject(trimmed, root.project_id),
      );
      setName("");
      setCreating(false);
      toast(`Created project "${created.name}"`, "ok");
      navigate(projectPath(created.workspace_id, created.project_id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create project");
    } finally {
      setBusy(false);
    }
  }

  if (status === "idle") {
    // No active Workspace yet: the Workspace strip owns that state's
    // messaging; a Project strip would only duplicate it.
    return null;
  }

  if (status === "loading") {
    return (
      <div className="workspace-tabs-wrap">
        <div
          data-testid="project-tabs-skeleton"
          role="status"
          aria-busy="true"
          aria-label="Loading projects"
          className="workspace-tabs"
        >
          {[0, 1].map((i) => (
            <div key={i} aria-hidden="true" className="skeleton workspace-tab-skeleton" />
          ))}
        </div>
      </div>
    );
  }

  if (status === "error") {
    return (
      <div className="workspace-tabs-wrap">
        <span role="alert" className="workspace-tab-error">
          Couldn&#39;t load this workspace&#39;s projects. Check your access and try again.
          <button type="button" onClick={() => void refresh()}>
            Retry
          </button>
        </span>
      </div>
    );
  }

  if (!root) {
    // A settled read with no Root Project: the canonical store always mints
    // one per Workspace (#37), so this names a backend contract breach —
    // say so instead of drawing an empty strip that reads as "no projects".
    return (
      <div className="workspace-tabs-wrap">
        <span role="alert" className="workspace-tab-error">
          This workspace has no Root Project, which should never happen. Reload to retry.
        </span>
      </div>
    );
  }

  const createForm = (
    <form onSubmit={(e) => void handleCreate(e)} className="workspace-tab-new-form">
      <input
        ref={createInputRef}
        value={name}
        disabled={busy}
        onChange={(e) => setName(e.target.value)}
        placeholder="Project name"
        aria-label="New project name"
      />
      <div className="workspace-tab-new-actions">
        <button type="submit" disabled={busy || !name.trim()}>
          Create
        </button>
        <button
          type="button"
          onClick={() => {
            setCreating(false);
            setName("");
          }}
          aria-label="Cancel"
        >
          &#x2715;
        </button>
      </div>
    </form>
  );

  return (
    <div className="workspace-tabs-wrap">
      {/* One row, sideways scroll on overflow — the Workspace strip's rules
          apply verbatim (#1424): a long name truncates with its full text in
          the tooltip and never stacks into a column on a phone. */}
      <div className="workspace-tabs" role="tablist" aria-label="Projects">
        <button
          type="button"
          role="tab"
          aria-selected={activeProjectId === root.project_id}
          className={`workspace-tab${activeProjectId === root.project_id ? " active" : ""}`}
          onClick={() => navigate(projectPath(root.workspace_id, root.project_id))}
          title={`${root.name} — workspace root`}
        >
          {root.name}
        </button>
        {children.map((p) => (
          <button
            key={p.project_id}
            type="button"
            role="tab"
            aria-selected={activeProjectId === p.project_id}
            className={`workspace-tab${activeProjectId === p.project_id ? " active" : ""}`}
            onClick={() => navigate(projectPath(p.workspace_id, p.project_id))}
            title={p.name}
          >
            {p.name}
          </button>
        ))}
        {canManage && (
          <span className="workspace-tab-new">
            <button
              type="button"
              className="workspace-tab workspace-tab-add"
              onClick={() => {
                setCreating((v) => {
                  // Focus follows the form, from the user gesture that
                  // opened it (jsx-a11y/no-autofocus: no focus steal on
                  // mount, just the click the user just made).
                  if (!v) {
                    window.setTimeout(() => createInputRef.current?.focus(), 0);
                  }
                  return !v;
                });
              }}
              aria-label="New project"
              aria-expanded={creating}
              title="New project"
            >
              +
            </button>
            {creating && createForm}
          </span>
        )}
      </div>
      {error && (
        <span role="alert" className="workspace-tab-error">
          {error}
        </span>
      )}
    </div>
  );
}
