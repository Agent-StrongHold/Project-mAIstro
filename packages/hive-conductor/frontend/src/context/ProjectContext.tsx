import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  type Project,
  createProject as apiCreateProject,
  deleteProject as apiDeleteProject,
  getProjectChildren,
  getRootProject,
  renameProject as apiRenameProject,
} from "../lib/projects";
import { useWorkspaces } from "./WorkspaceContext";

/** Status of the canonical Project tree read for the active Workspace.
 * `idle` — no Workspace is selected yet; `loading` — the read is in flight
 * and nothing has answered yet; `ready` — a settled answer (anchor + tabs,
 * or genuinely none); `error` — a failed or refused read. The tab strip
 * must be able to tell "no Projects" from "we never got an answer". */
export type ProjectTreeStatus = "idle" | "loading" | "ready" | "error";

type ProjectCtxValue = {
  /** The Workspace's canonical Root Project — the tab strip's anchor. */
  root: Project | null;
  /** Direct children of the Root Project: the selectable Project tabs. */
  children: Project[];
  status: ProjectTreeStatus;
  /** Bumped on every context identity change: a Workspace switch, or a
   * reload whose answer differs from the tree already on screen. Anything
   * that caches per-Project state — module queries, drafts, SSE streams —
   * drops its cache when this moves, so a stale context can never be read
   * as the current one (#2553). */
  contextEpoch: number;
  refresh: () => Promise<void>;
  /** Create a generic Project (no mandatory type) under `parentId`,
   * defaulting to the Root anchor. */
  createProject: (name: string, parentId?: string) => Promise<Project>;
  /** Rename a Project in place; its id — and every tab, link and restored
   * path — survives untouched. */
  renameProject: (projectId: string, name: string) => Promise<Project>;
  /** Delete an empty non-root Project; the canonical tree rules refuse
   * anything else, and that refusal surfaces verbatim. */
  deleteProject: (projectId: string) => Promise<void>;
};

const ProjectCtx = createContext<ProjectCtxValue>({
  root: null,
  children: [],
  status: "idle",
  contextEpoch: 0,
  refresh: () => Promise.resolve(),
  createProject: () => Promise.reject(new Error("ProjectProvider not mounted")),
  renameProject: () => Promise.reject(new Error("ProjectProvider not mounted")),
  deleteProject: () => Promise.reject(new Error("ProjectProvider not mounted")),
});

/** A stable summary of the tree currently on screen; two different trees
 * must not compare equal, or a reload that changed the tabs would not
 * bump the context epoch and a stale cache could survive the change. */
function treeSignature(root: Project | null, kids: Project[]): string {
  const childIds = kids.map((c) => `${c.project_id}:${c.name}`).join(",");
  return `${root ? `${root.project_id}:${root.name}:${root.updated_at}` : "none"}|${childIds}`;
}

/** Canonical Project tabs context (#2553).

 * Mounted once, authenticated, under the Workspace context: the Project
 * tree belongs to the *active* Workspace, and Workspace selection remains a
 * separate axis from Project selection — this provider never selects a
 * Project, it only publishes what the canonical store says exists.
 *
 * Every read is sequence-guarded: only the newest request may commit, so a
 * slow answer for a Workspace the user already left cannot replace the
 * tabs of the one they are in (rapid-switch isolation).
 */
export function ProjectProvider({ children: kids }: { children: ReactNode }) {
  const { activeWorkspaceId } = useWorkspaces();
  const [root, setRoot] = useState<Project | null>(null);
  const [projectChildren, setProjectChildren] = useState<Project[]>([]);
  const [status, setStatus] = useState<ProjectTreeStatus>("idle");
  const [contextEpoch, setContextEpoch] = useState(0);
  const signatureRef = useRef<string>("");
  // Each in-flight tree read carries a sequence number; only the newest one
  // may commit — the same rule the Workspace tab strip already applies.
  const loadSeq = useRef(0);
  // Which Workspace the tree currently on screen belongs to. A switch must
  // clear the previous Workspace's tabs immediately: tabs the user could
  // still click from a Workspace they just left are a stale context offered
  // as the current one (#2553 working-context isolation).
  const loadedForRef = useRef<string | null>(null);

  const commit = useCallback(
    (seq: number, anchor: Project, kidsList: Project[]) => {
      if (seq !== loadSeq.current) return;
      setRoot(anchor);
      setProjectChildren(kidsList);
      setStatus("ready");
      // The epoch moves only when the context genuinely changed: a rename
      // lands here too, and a rename is a context change — the old name is
      // stale the moment the answer commits.
      const signature = treeSignature(anchor, kidsList);
      if (signature !== signatureRef.current) {
        signatureRef.current = signature;
        setContextEpoch((e) => e + 1);
      }
    },
    [],
  );

  /** One sequence-guarded read of the active Workspace's Project tree. */
  const loadTree = useCallback(
    async (workspaceId: string | null): Promise<void> => {
      const seq = ++loadSeq.current;
      if (!workspaceId) {
        setRoot(null);
        setProjectChildren([]);
        setStatus("idle");
        return;
      }
      setStatus((current) => (current === "ready" && loadedForRef.current === workspaceId ? current : "loading"));
      try {
        const anchor = await getRootProject(workspaceId);
        const kidsList = await getProjectChildren(workspaceId, anchor.project_id);
        commit(seq, anchor, kidsList);
      } catch {
        // A superseded read never writes; a refused or failed newest read
        // must not read as "no Projects yet" — the strip renders the error
        // state with a retry, never an empty strip (#1421's rule).
        if (seq !== loadSeq.current) return;
        setStatus((current) => (current === "loading" ? "error" : current));
      }
    },
    [commit],
  );

  useEffect(() => {
    // Inline IIFE with a cancelled flag, the established shape for async
    // work in an effect here; the sequence guard above does the rest.
    let cancelled = false;
    const workspaceId = activeWorkspaceId;
    if (loadedForRef.current !== workspaceId) {
      loadedForRef.current = workspaceId;
      setRoot(null);
      setProjectChildren([]);
      setStatus(workspaceId ? "loading" : "idle");
    }
    (async () => {
      if (cancelled) return;
      await loadTree(workspaceId);
    })();
    return () => {
      cancelled = true;
    };
  }, [activeWorkspaceId, loadTree]);

  const refresh = useCallback(async () => {
    await loadTree(activeWorkspaceId);
  }, [activeWorkspaceId, loadTree]);

  const createProject = useCallback(
    async (name: string, parentId?: string) => {
      if (!activeWorkspaceId) throw new Error("No active Workspace");
      const parent = parentId ?? root?.project_id;
      if (!parent) throw new Error("The Workspace's Root Project is not loaded yet");
      const created = await apiCreateProject(activeWorkspaceId, {
        parent_project_id: parent,
        name,
      });
      await loadTree(activeWorkspaceId);
      return created;
    },
    [activeWorkspaceId, root?.project_id, loadTree],
  );

  const renameProject = useCallback(
    async (projectId: string, name: string) => {
      if (!activeWorkspaceId) throw new Error("No active Workspace");
      const updated = await apiRenameProject(activeWorkspaceId, projectId, name);
      await loadTree(activeWorkspaceId);
      return updated;
    },
    [activeWorkspaceId, loadTree],
  );

  const deleteProject = useCallback(
    async (projectId: string) => {
      if (!activeWorkspaceId) throw new Error("No active Workspace");
      await apiDeleteProject(activeWorkspaceId, projectId);
      await loadTree(activeWorkspaceId);
    },
    [activeWorkspaceId, loadTree],
  );

  const value = useMemo<ProjectCtxValue>(
    () => ({
      root,
      children: projectChildren,
      status,
      contextEpoch,
      refresh,
      createProject,
      renameProject,
      deleteProject,
    }),
    [
      root,
      projectChildren,
      status,
      contextEpoch,
      refresh,
      createProject,
      renameProject,
      deleteProject,
    ],
  );

  return <ProjectCtx.Provider value={value}>{kids}</ProjectCtx.Provider>;
}

// Provider and hook in one file, the established shape for this app's contexts.
// eslint-disable-next-line react-refresh/only-export-components
export function useProjects(): ProjectCtxValue {
  return useContext(ProjectCtx);
}
