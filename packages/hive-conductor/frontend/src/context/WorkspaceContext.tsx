import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { apiDelete, apiGet, apiPatch, apiPost } from "../lib/api";
import { applyAppearance } from "../lib/appearance";
import { applyLook } from "../lib/looks";

export type WorkspaceRole = "owner" | "editor" | "viewer";

export type WorkspaceMember = {
  user_id: string;
  role: WorkspaceRole;
};

export type AgentToolBinding = {
  agent_id: string;
  tools: string[];
  prompt_fragment: string;
};

export type Workspace = {
  id: string;
  persona_template_id: string;
  name: string;
  theme_id: string;
  voice_tone_override: string | null;
  members: WorkspaceMember[];
  tool_bindings: AgentToolBinding[];
  active: boolean;
};

type CreateWorkspaceInput = {
  name: string;
  persona_template_id: string;
};

/** The named read behind the workspace tab strip (#1421). `loading` is the
 * request in flight, `ready` a settled answer — populated or genuinely
 * empty — and `error` a failed or refused read, so the tab bar can tell
 * "this account has no workspaces" from "we never got an answer" instead
 * of showing the empty state for both. */
export type WorkspaceLoadStatus = "loading" | "ready" | "error";

type WorkspaceCtxValue = {
  workspaces: Workspace[];
  activeWorkspaceId: string | null;
  activeWorkspace: Workspace | null;
  ready: boolean;
  status: WorkspaceLoadStatus;
  selectWorkspace: (id: string) => void;
  createWorkspace: (input: CreateWorkspaceInput) => Promise<Workspace>;
  archiveWorkspace: (id: string, active: boolean) => Promise<void>;
  deleteWorkspace: (id: string) => Promise<void>;
  refresh: () => Promise<void>;
};

const noop = () => {};

const WorkspaceCtx = createContext<WorkspaceCtxValue>({
  workspaces: [],
  activeWorkspaceId: null,
  activeWorkspace: null,
  ready: false,
  status: "loading",
  selectWorkspace: noop,
  createWorkspace: () => Promise.reject(new Error("WorkspaceProvider not mounted")),
  archiveWorkspace: () => Promise.reject(new Error("WorkspaceProvider not mounted")),
  deleteWorkspace: () => Promise.reject(new Error("WorkspaceProvider not mounted")),
  refresh: () => Promise.resolve(),
});

/** Persona template (`data-theme`) for a stored workspace theme id. The
 * templates are the Workspace design system's (greenhouse, slate, studio);
 * "default" and the retired "dark" are greenhouse, and the retired "fantasia"
 * is slate, the cool template closest to it. */
export function personaTemplateFor(themeId: string | undefined | null): string | null {
  switch (themeId) {
    case "slate":
    case "fantasia":
      return "slate";
    case "studio":
      return "studio";
    default:
      return null;
  }
}

const ACTIVE_WORKSPACE_KEY = "hive_active_workspace_id";

/** Keep the current selection if it's still present and not archived;
 * otherwise fall back to the first non-archived workspace. Archiving the
 * currently-active workspace must not leave the tab bar pointing at a tab
 * that no longer renders. */
function nextActiveId(current: string | null, list: Workspace[]): string | null {
  if (current && list.some((w) => w.id === current && w.active !== false)) {
    return current;
  }
  return list.find((w) => w.active !== false)?.id ?? null;
}

/** A user's live Workspace tabs (Persona/Workspace system). Mount this only
 * once authenticated -- GET /v1/workspaces requires a session. */
export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(() =>
    localStorage.getItem(ACTIVE_WORKSPACE_KEY),
  );
  const [ready, setReady] = useState(false);
  const [status, setStatus] = useState<WorkspaceLoadStatus>("loading");
  // Each in-flight list read carries a sequence number; only the newest one
  // may commit (#1421). A late answer from a superseded refresh — a retry
  // that raced the first request, or two panels refreshing at once — used to
  // be applied unconditionally, so a stale list could replace the selection
  // the user just moved to.
  const refreshSeq = useRef(0);

  async function refresh() {
    const seq = ++refreshSeq.current;
    try {
      const list = await apiGet<Workspace[]>("/v1/workspaces");
      if (seq !== refreshSeq.current) return;
      setWorkspaces(list);
      setActiveWorkspaceId((current) => nextActiveId(current, list));
      setStatus("ready");
    } catch {
      if (seq !== refreshSeq.current) return;
      // A failed background refresh keeps whatever is already on screen
      // rather than blanking it; only a first load that never succeeded
      // ends in the error state, where the tab bar offers a retry.
      setStatus((current) => (current === "loading" ? "error" : current));
    }
  }

  useEffect(() => {
    // Inline IIFE: async work in an effect, cancelled on unmount.
    // rather than calling the named `refresh` function directly, which
    // avoids react-hooks/set-state-in-effect flagging a top-level effect
    // call that eventually setStates.
    let cancelled = false;
    const seq = ++refreshSeq.current;
    (async () => {
      try {
        const list = await apiGet<Workspace[]>("/v1/workspaces");
        if (cancelled || seq !== refreshSeq.current) return;
        setWorkspaces(list);
        setActiveWorkspaceId((current) => nextActiveId(current, list));
        setStatus("ready");
      } catch {
        if (cancelled) return;
        // A refused or failed read must not read as "no workspaces yet"
        // (#1421): the tab bar renders the error state with a retry.
        setStatus("error");
      } finally {
        if (!cancelled) setReady(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (activeWorkspaceId) {
      localStorage.setItem(ACTIVE_WORKSPACE_KEY, activeWorkspaceId);
    } else {
      localStorage.removeItem(ACTIVE_WORKSPACE_KEY);
    }
  }, [activeWorkspaceId]);

  const activeWorkspace = workspaces.find((w) => w.id === activeWorkspaceId) ?? null;

  useEffect(() => {
    // The workspace's persona template rides `data-theme`; light/dark is the
    // separate `data-scheme` axis (lib/appearance.ts), so a theme never
    // forces a scheme and clearing one never touches the other. Greenhouse is
    // the tokens' `:root`, so it is the absence of the attribute. The two
    // retired ids (#1490 replaced the hand-written dark and fantasia
    // stylesheets) resolve to the nearest template so stored workspaces keep
    // a look without a migration.
    const template = personaTemplateFor(activeWorkspace?.theme_id);
    if (template) {
      document.documentElement.dataset.theme = template;
    } else {
      delete document.documentElement.dataset.theme;
    }
    applyAppearance();
    applyLook();
  }, [activeWorkspace?.theme_id]);

  async function createWorkspace(input: CreateWorkspaceInput): Promise<Workspace> {
    const created = await apiPost<Workspace>("/v1/workspaces", input);
    setWorkspaces((prev) => [...prev, created]);
    setActiveWorkspaceId(created.id);
    return created;
  }

  function selectWorkspace(id: string) {
    setActiveWorkspaceId(id);
  }

  // One mutation, one request (#1434, #1422): the response is the changed
  // record, so it is patched into local state rather than followed by a
  // refetch of the whole list. The active tab is re-picked from the patched
  // list, so archiving the active workspace moves the selection off it and
  // restoring one leaves the selection where it was.
  async function archiveWorkspace(id: string, active: boolean): Promise<void> {
    const updated = await apiPatch<Workspace>(`/v1/workspaces/${id}`, { active });
    setWorkspaces((prev) => {
      const next = prev.map((w) => (w.id === id ? updated : w));
      setActiveWorkspaceId((current) => nextActiveId(current, next));
      return next;
    });
  }

  async function deleteWorkspace(id: string): Promise<void> {
    await apiDelete(`/v1/workspaces/${id}`);
    setWorkspaces((prev) => {
      const next = prev.filter((w) => w.id !== id);
      setActiveWorkspaceId((current) => nextActiveId(current, next));
      return next;
    });
  }

  return (
    <WorkspaceCtx.Provider
      value={{
        workspaces,
        activeWorkspaceId,
        activeWorkspace,
        ready,
        status,
        selectWorkspace,
        createWorkspace,
        archiveWorkspace,
        deleteWorkspace,
        refresh,
      }}
    >
      {children}
    </WorkspaceCtx.Provider>
  );
}

// Provider and hook in one file, the established shape for this app's contexts.
// eslint-disable-next-line react-refresh/only-export-components
export function useWorkspaces(): WorkspaceCtxValue {
  return useContext(WorkspaceCtx);
}
