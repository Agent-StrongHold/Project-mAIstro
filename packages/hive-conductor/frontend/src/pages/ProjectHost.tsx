import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ApiError } from "../lib/api";
// One line on purpose: the typed-client ratchet reads line starts, so a
// multi-line import would put bare `type <Name>,` specifiers at line starts
// and count them as hand-typed page-local declarations.
import { type HostRefusal, type Project, type ResolvedHost, getProjectById, getProjectChildren, getProjectLineage, isProjectPath, splitProjectPath } from "../lib/projects";
import { useProjects } from "../context/ProjectContext";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useAuthorization } from "../context/AuthorizationContext";
import { useToast } from "../components/shared";
import { useAuthorizedAction } from "../components/Elevation";
import { ProjectComposition } from "../components/ProjectComposition";
import { ProjectCompositionSurface } from "../components/ProjectCompositionSurface";

/** Canonical Project host (#2553).

 * A deep link (/w/:workspaceId/p/:projectId) resolves against the canonical
 * store before anything renders as if it were real: the host shows either
 * the Project's canonical identity (name, Root-first lineage, children) or
 * an honest refusal — never a fabricated page for an id the backend does
 * not own. The URL's Workspace is adopted as the active Workspace, so a
 * shared link lands in the Workspace it was minted in; Workspace selection
 * and Project selection stay separate axes.
 *
 * Working context: the host's own requests are sequence-guarded, and the
 * whole resolved subtree is keyed by (workspace, project, context epoch) —
 * switching Projects or reloading a changed tree remounts this state, so
 * drafts and in-flight reads of one Project cannot leak into another. The
 * Project context provider bumps its epoch on every tree change; module
 * queries added later must gate on the same resolution this page performs
 * and drop their state when the epoch moves.
 */
export default function ProjectHost() {
  const { workspaceId, projectId } = useParams<{ workspaceId: string; projectId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const toast = useToast();
  const authorizedAction = useAuthorizedAction();
  const authorization = useAuthorization();
  const { activeWorkspaceId, selectWorkspace } = useWorkspaces();
  const { contextEpoch, createProject, renameProject, deleteProject } = useProjects();

  const [resolved, setResolved] = useState<ResolvedHost | null>(null);
  const [refusal, setRefusal] = useState<HostRefusal | null>(null);
  const [loading, setLoading] = useState(true);
  const [compositionEpoch, setCompositionEpoch] = useState(0);
  // Rapid-switch and revocation isolation: only the newest resolve may
  // commit, and a stale answer never clears a newer one's refusal.
  const resolveSeq = useRef(0);

  const canManage =
    authorization.can("workspaces.write") || authorization.canElevate("workspaces.write");

  // A project path is the only way this page is reachable; anything else is
  // a routing bug and refuses rather than guessing.
  const pathProject = isProjectPath(location.pathname) ? splitProjectPath(location.pathname) : null;

  // Deep links adopt their Workspace: a link into another Workspace lands
  // there, and the tab strips re-read both axes from canonical stores.
  // Adoption is scoped to route changes, not to activeWorkspaceId: while
  // this host is mounted, an explicit switch (a WorkspaceTabs click, or a
  // create/archive that re-picks the selection) moves the active Workspace
  // while the URL still names the old one, and re-asserting the route here
  // on every render would silently undo it. The route wins only when the
  // route itself changes; explicit switches leave the Project instead
  // (WorkspaceTabs navigates to Home), keeping both axes consistent.
  const routeWorkspaceRef = useRef<string | null>(null);
  useEffect(() => {
    if (!workspaceId || routeWorkspaceRef.current === workspaceId) return;
    routeWorkspaceRef.current = workspaceId;
    if (activeWorkspaceId !== workspaceId) {
      selectWorkspace(workspaceId);
    }
  }, [workspaceId, activeWorkspaceId, selectWorkspace]);

  const resolve = useCallback(async () => {
    if (!workspaceId || !projectId) {
      setRefusal({ kind: "error", message: "This link does not name a project." });
      setLoading(false);
      return;
    }
    const seq = ++resolveSeq.current;
    setLoading(true);
    setRefusal(null);
    try {
      // Canonical identity first: the host establishes context before any
      // module query could run. These three reads answer together or the
      // host refuses together — no half-real pages.
      const project = await getProjectById(workspaceId, projectId);
      const [lineage, kids] = await Promise.all([
        getProjectLineage(workspaceId, projectId),
        getProjectChildren(workspaceId, projectId),
      ]);
      if (seq !== resolveSeq.current) return;
      setResolved({ project, lineage, childProjects: kids });
      setLoading(false);
    } catch (err) {
      if (seq !== resolveSeq.current) return;
      setResolved(null);
      if (err instanceof ApiError && (err.status === 404 || err.status === 403)) {
        setRefusal({
          kind: "unauthorized",
          status: err.status,
          message:
            "This project doesn't exist, or you no longer have access to it. Ask a workspace owner if you think that's wrong.",
        });
      } else {
        setRefusal({
          kind: "error",
          message: err instanceof Error ? err.message : "Couldn't load this project.",
        });
      }
      setLoading(false);
    }
  }, [workspaceId, projectId]);

  // Re-resolve when the link changes or the context epoch moves (a rename,
  // a create, a delete anywhere in the tree): the host never keeps showing
  // state a tree change has already made stale.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (cancelled) return;
      await resolve();
    })();
    return () => {
      cancelled = true;
    };
  }, [resolve, contextEpoch]);

  if (!pathProject || !workspaceId || !projectId) {
    return <ProjectHostRefusal refusal={{ kind: "error", message: "This link does not name a project." }} />;
  }

  if (loading) {
    // Context resolution gates everything: no module query can run inside a
    // host that has not established which Project — and whether — it hosts.
    return (
      <div data-testid="project-host-loading" role="status" aria-busy="true" className="page">
        <h1>Resolving project&#8230;</h1>
        <p className="muted">Checking this project against the workspace&#39;s canonical projects.</p>
      </div>
    );
  }

  if (refusal) {
    return <ProjectHostRefusal refusal={refusal} />;
  }

  if (!resolved) {
    return <ProjectHostRefusal refusal={{ kind: "error", message: "Couldn't load this project." }} />;
  }

  const { project, lineage } = resolved;

  async function handleRename(e: FormEvent, nextName: string) {
    e.preventDefault();
    const trimmed = nextName.trim();
    if (!trimmed) return;
    try {
      const updated = await authorizedAction("workspaces.write", () =>
        renameProject(project.project_id, trimmed),
      );
      // A nested rename may not move the context epoch (the provider's tree
      // signature spans only the root and its direct children), so re-resolve
      // here: heading, lineage, and children must show the saved name.
      void resolve();
      toast(`Renamed to "${updated.name}"`, "ok");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Rename failed", "error");
    }
  }

  return (
    <div className="page" data-testid="project-host" data-project-id={project.project_id}>
      <nav aria-label="Project lineage" className="project-lineage">
        {lineage.map((node, i) => (
          <span key={node.project_id}>
            {i > 0 && <span aria-hidden="true" className="project-lineage-sep">/</span>}
            {i === lineage.length - 1 ? (
              <span aria-current="page" className="project-lineage-current">{node.name}</span>
            ) : (
              <Link to={`/w/${encodeURIComponent(node.workspace_id)}/p/${encodeURIComponent(node.project_id)}`}>
                {node.name}
              </Link>
            )}
          </span>
        ))}
      </nav>
      <ProjectHeader project={project} canManage={canManage} onRename={handleRename} onDelete={async () => {
        if (!canManage) return;
        try {
          await authorizedAction("workspaces.write", () => deleteProject(project.project_id));
          toast(`Deleted "${project.name}"`, "ok");
          navigate("/home");
        } catch (err) {
          toast(err instanceof Error ? err.message : "Delete failed", "error");
        }
      }} />
      {/* #2862: the composition runtime is the Project host's working
          surface — the contextual entry through which module capabilities
          (goals, runs, backlog, attention, chat, design, notes) are reached
          inside this Project (ADR-120326-b51e decision 1). Keyed by the
          resolved context: a tree change that remounts the host's resolved
          state remounts the composition with it, so a stale draft from the
          old (workspace, project, epoch) cannot survive into the new one. */}
      <ProjectComposition
        key={`${workspaceId}:${projectId}:${contextEpoch}:${compositionEpoch}`}
        workspaceId={workspaceId}
        projectId={projectId}
      />
      <ProjectBody
        workspaceId={workspaceId}
        project={project}
        childProjects={resolved.childProjects}
        canManage={canManage}
        onChildCreated={() => void resolve()}
        onCompositionUpdated={() => setCompositionEpoch((n) => n + 1)}
        onCreateChild={async (name: string, parentId: string) => {
          const created = await authorizedAction("workspaces.write", () =>
            createProject(name, parentId),
          );
          toast(`Created project "${created.name}"`, "ok");
        }}
        onOpenChild={(childId: string) => {
          navigate(`/w/${encodeURIComponent(workspaceId)}/p/${encodeURIComponent(childId)}`);
        }}
      />
    </div>
  );
}

function ProjectHeader({
  project,
  canManage,
  onRename,
  onDelete,
}: {
  project: Project;
  canManage: boolean;
  onRename: (e: FormEvent, name: string) => void | Promise<void>;
  onDelete: () => void | Promise<void>;
}) {
  // null = closed. The draft is captured from the canonical name at the
  // click that opens the form — never synced by an effect — so an edit in
  // progress survives an unrelated reload and a rename from elsewhere only
  // lands when the user saves or reopens.
  const [draft, setDraft] = useState<string | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const renameInputRef = useRef<HTMLInputElement>(null);

  function openRename() {
    setDraft(project.name);
    window.setTimeout(() => renameInputRef.current?.focus(), 0);
  }

  return (
    <header className="project-host-header">
      {draft !== null ? (
        <form
          className="project-host-rename-form"
          onSubmit={(e) => {
            void onRename(e, draft);
            setDraft(null);
          }}
        >
          <input
            ref={renameInputRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            aria-label="Project name"
          />
          <button type="submit" disabled={!draft.trim()}>Save</button>
          <button type="button" onClick={() => setDraft(null)} aria-label="Cancel rename">
            &#x2715;
          </button>
        </form>
      ) : (
        <h1 className="project-host-title">{project.name}</h1>
      )}
      {canManage && (
        <span className="project-host-actions">
          <button
            type="button"
            onClick={openRename}
            aria-label={`Rename ${project.name}`}
          >
            Rename
          </button>
          {!project.is_root && (
            confirmingDelete ? (
              <span className="project-host-confirm">
                <span>Delete this empty project?</span>
                <button type="button" onClick={() => void onDelete()}>Delete</button>
                <button type="button" onClick={() => setConfirmingDelete(false)} aria-label="Cancel delete">
                  Keep
                </button>
              </span>
            ) : (
              <button
                type="button"
                onClick={() => setConfirmingDelete(true)}
                aria-label={`Delete ${project.name}`}
              >
                Delete
              </button>
            )
          )}
        </span>
      )}
    </header>
  );
}

function ProjectBody({
  workspaceId,
  project,
  childProjects,
  canManage,
  onOpenChild,
  onCreateChild,
  onChildCreated,
  onCompositionUpdated,
}: {
  workspaceId: string;
  project: Project;
  childProjects: Project[];
  canManage: boolean;
  onOpenChild: (childId: string) => void;
  onCreateChild: (name: string, parentId: string) => Promise<void>;
  onChildCreated: () => void;
  onCompositionUpdated: () => void;
}) {
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const childInputRef = useRef<HTMLInputElement>(null);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || busy) return;
    setBusy(true);
    setError(null);
    try {
      await onCreateChild(trimmed, project.project_id);
      setName("");
      setCreating(false);
      onChildCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create project");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="project-host-body">
      <section aria-label="Project details" className="project-host-details">
        <dl>
          <dt>Workspace</dt>
          <dd>{workspaceId}</dd>
          <dt>Project id</dt>
          <dd data-testid="project-host-id">{project.project_id}</dd>
          {!project.is_root && (
            <>
              <dt>Created</dt>
              <dd>{new Date(project.created_at).toLocaleString()}</dd>
            </>
          )}
        </dl>
      </section>
      <section aria-label="Nested projects" className="project-host-children">
        <h2>Nested projects</h2>
        {childProjects.length === 0 && !creating && (
          <p className="muted">No nested projects yet.</p>
        )}
        {childProjects.length > 0 && (
          <ul className="project-host-child-list">
            {childProjects.map((child) => (
              <li key={child.project_id}>
                <button type="button" onClick={() => onOpenChild(child.project_id)}>
                  {child.name}
                </button>
              </li>
            ))}
          </ul>
        )}
        {canManage && (
          <span className="workspace-tab-new">
            <button
              type="button"
              className="workspace-tab workspace-tab-add"
              onClick={() => {
                setCreating((v) => {
                  if (!v) {
                    window.setTimeout(() => childInputRef.current?.focus(), 0);
                  }
                  return !v;
                });
              }}
              aria-label="New nested project"
              aria-expanded={creating}
              title="New nested project"
            >
              +
            </button>
            {creating && (
              <form onSubmit={(e) => void handleCreate(e)} className="workspace-tab-new-form">
                <input
                  ref={childInputRef}
                  value={name}
                  disabled={busy}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Project name"
                  aria-label="New nested project name"
                />
                <div className="workspace-tab-new-actions">
                  <button type="submit" disabled={busy || !name.trim()}>Create</button>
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
            )}
          </span>
        )}
        {error && (
          <span role="alert" className="workspace-tab-error">
            {error}
          </span>
        )}
      </section>
      <ProjectCompositionSurface
        workspaceId={workspaceId}
        projectId={project.project_id}
        canManage={canManage}
        onCompositionUpdated={onCompositionUpdated}
      />
    </div>
  );
}

function ProjectHostRefusal({ refusal }: { refusal: HostRefusal }) {
  const { workspaces, status } = useWorkspaces();
  const fallback = workspaces.length > 0 ? "home" : null;
  return (
    <div className="page" data-testid="project-host-refusal" data-refusal-kind={refusal.kind} role="alert">
      <h1>Project unavailable</h1>
      <p>{refusal.message}</p>
      {refusal.kind === "error" && (
        <p className="muted">This is usually a connection problem — try again in a moment.</p>
      )}
      {/* Not a member of any workspace (or the list read failed): the honest
          answer is the same, minus a link that cannot resolve. */}
      {refusal.kind === "unauthorized" && status === "ready" && workspaces.length === 0 && (
        <p className="muted">You aren&#39;t a member of any workspace yet.</p>
      )}
      {fallback && (
        <p>
          <Link to="/home">Back to Home</Link>
        </p>
      )}
    </div>
  );
}
