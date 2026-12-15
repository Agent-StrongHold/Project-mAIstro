// Project nested worksurface tabs & fixed/adaptive composition host (#2806, #2554).
//
// Design delta to ADR-120326-b51e: a Project is the canonical resource context;
// each worksurface tab is a named, ordered, revision-checked presentation
// within that context. Personal by default, with an explicit authorized action
// to publish a sanitized shared baseline. Uses the shared `CompositionRenderer`
// (never copied Home state) and one durable backend store (`home_layouts`).

import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Blocks, FileText, Plus } from "lucide-react";
import { ApiError, apiDelete, apiGet, apiPost } from "../lib/api";
import { openAddonLibrary } from "../lib/addonLibrary";
import { STARTER_TAB_TEMPLATES } from "../lib/starterTemplates";
import type { StarterTabTemplate } from "../lib/starterTemplates";
import type { HomeLayout, HomeRegion } from "../lib/home";
import type {
  CompositionScope,
  WorksurfaceBaselineDiff,
  WorksurfaceConflictState,
  WorksurfaceViewDetail,
  WorksurfaceViewMeta,
  WorksurfaceViewsListing,
  WorksurfaceWorkingState,
} from "../lib/composition";
import {
  ADDABLE_MODULES,
  addRegionPath,
  mintIdempotencyKey,
  moduleForRegion,
  projectBaselinePath,
  projectPreferencesPath,
  projectViewActionPath,
  projectViewAdaptivePath,
  projectViewPath,
  projectViewsPath,
  regionControlPath,
  regionTitle,
  removeRegionPath,
} from "../lib/composition";
import { readProjectActiveView, writeProjectActiveView } from "../lib/uiState";
import { useWorksurfaceContext, type WorksurfaceActiveContext } from "../lib/worksurfaceState";
import { useAuthorization } from "../context/AuthorizationContext";
import { Card, Modal, useToast } from "./shared";
import { useAuthorizedAction } from "./Elevation";
import { CompositionRenderer } from "./CompositionRenderer";
import { WorksurfaceComposer } from "./WorksurfaceComposer";

function viewScope(workspaceId: string, projectId: string, viewId: string): CompositionScope {
  return { host: "project", workspaceId, projectId, viewId };
}

function extractConflict(err: unknown): { revision: number; regions: HomeRegion[] } | null {
  if (!(err instanceof ApiError) || err.status !== 409) return null;
  const raw = (err as ApiError & { detail?: unknown }).detail;
  if (raw && typeof raw === "object") {
    const obj = raw as Record<string, unknown>;
    if (typeof obj.revision === "number") {
      const regions = Array.isArray(obj.regions) ? (obj.regions as HomeRegion[]) : [];
      return { revision: obj.revision, regions };
    }
  }
  return null;
}

export function ProjectComposition({
  workspaceId,
  projectId,
  projectName = "Project",
}: {
  workspaceId: string;
  projectId: string;
  projectName?: string;
}) {
  const toast = useToast();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const authorization = useAuthorization();
  const authorizedAction = useAuthorizedAction();
  const { setActive: setWorksurfaceActive } = useWorksurfaceContext();

  const [listing, setListing] = useState<WorksurfaceViewsListing | null>(null);
  const [activeViewId, setActiveViewId] = useState<string | null>(null);
  const [missingViewId, setMissingViewId] = useState<string | null>(null);
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [loadingViews, setLoadingViews] = useState(true);
  const [loadingLayout, setLoadingLayout] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [hasUnsavedDraft, setHasUnsavedDraft] = useState(false);
  const [pendingSwitchViewId, setPendingSwitchViewId] = useState<string | null>(null);
  const [addModule, setAddModule] = useState<string>("note");
  const [addSlotRole, setAddSlotRole] = useState<"fixed" | "adaptive">("fixed");

  // Nested tab strip controls
  const [creatingView, setCreatingView] = useState(false);
  const [newViewTitle, setNewViewTitle] = useState("");
  const [addWidgetMenuOpen, setAddWidgetMenuOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [renamingView, setRenamingView] = useState(false);
  const addViewWrapRef = useRef<HTMLDivElement>(null);
  const addWidgetWrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!creatingView && !addWidgetMenuOpen) return;
    const onDocClick = (event: MouseEvent) => {
      if (addViewWrapRef.current && !addViewWrapRef.current.contains(event.target as Node)) {
        setCreatingView(false);
      }
      if (addWidgetWrapRef.current && !addWidgetWrapRef.current.contains(event.target as Node)) {
        setAddWidgetMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setCreatingView(false);
        setAddWidgetMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [creatingView, addWidgetMenuOpen]);
  const [renameDraft, setRenameDraft] = useState("");
  const [confirmDeleteOpen, setConfirmDeleteOpen] = useState(false);
  const [focusedTabIdx, setFocusedTabIdx] = useState(0);

  // Baseline publish/diff dialog (AC2)
  const [baselineOpen, setBaselineOpen] = useState(false);
  const [baselineDiff, setBaselineDiff] = useState<WorksurfaceBaselineDiff | null>(null);
  const [baselineBusy, setBaselineBusy] = useState(false);

  // Stale revision conflict comparison modal (AC4)
  const [conflict, setConflict] = useState<WorksurfaceConflictState | null>(null);

  // Responsive ephemeral state (never written to durable layout on resize!)
  const [mobileActivePane, setMobileActivePane] = useState<"fixed" | "adaptive">("fixed");
  const [agentDrawerOpen, setAgentDrawerOpen] = useState(false);

  // Per-view client working state preservation across view switches (AC5)
  const workingStatesRef = useRef<Map<string, WorksurfaceWorkingState>>(new Map());
  const [selectedInstanceId, setSelectedInstanceId] = useState<string | null>(null);

  // Sequence guards to prevent stale cross-view responses from flashing (AC4)
  const viewsSeqRef = useRef(0);
  const layoutSeqRef = useRef(0);
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const newViewInputRef = useRef<HTMLInputElement>(null);
  const renameInputRef = useRef<HTMLInputElement>(null);

  const canDeleteView =
    authorization.can("workspaces.write") || authorization.canElevate("workspaces.write");

  const visibleViews = useMemo(
    () => (listing?.views ?? []).filter((v) => !v.hidden),
    [listing],
  );
  const hiddenViews = useMemo(
    () => (listing?.views ?? []).filter((v) => v.hidden),
    [listing],
  );
  const activeView: WorksurfaceViewMeta | null = useMemo(
    () => (listing?.views ?? []).find((v) => v.view_id === activeViewId) ?? null,
    [listing, activeViewId],
  );

  const scope = useMemo(
    () => (activeViewId ? viewScope(workspaceId, projectId, activeViewId) : null),
    [workspaceId, projectId, activeViewId],
  );

  const loadViewLayout = useCallback(
    async (viewId: string) => {
      const seq = ++layoutSeqRef.current;
      setLoadingLayout(true);
      try {
        const detail = await apiGet<WorksurfaceViewDetail>(
          projectViewPath(workspaceId, projectId, viewId),
        );
        if (seq !== layoutSeqRef.current) return;
        setLayout({
          revision: detail.revision,
          updatedAt: detail.updatedAt,
          regions: detail.regions,
        });
        setMissingViewId(null);
        setError(null);
        // Restore working position for this view (AC5)
        const saved = workingStatesRef.current.get(viewId);
        setSelectedInstanceId(saved?.selectedInstanceId ?? null);
        if (saved && typeof window !== "undefined") {
          window.requestAnimationFrame(() => window.scrollTo({ top: saved.scrollY }));
        }
      } catch (e) {
        if (seq !== layoutSeqRef.current) return;
        if (e instanceof ApiError && e.status === 404) {
          setMissingViewId(viewId);
          setLayout(null);
        } else {
          setError(e instanceof ApiError ? e.message : "Couldn't load this worksurface view.");
        }
      } finally {
        if (seq === layoutSeqRef.current) setLoadingLayout(false);
      }
    },
    [workspaceId, projectId],
  );

  const loadViews = useCallback(
    async (preferredViewId?: string | null) => {
      const seq = ++viewsSeqRef.current;
      setLoadingViews(true);
      try {
        const next = await apiGet<WorksurfaceViewsListing>(
          projectViewsPath(workspaceId, projectId),
        );
        if (seq !== viewsSeqRef.current) return;
        setListing(next);
        setError(null);

        const urlView = searchParams.get("view");
        const remembered = readProjectActiveView(workspaceId, projectId);
        const requested = preferredViewId ?? urlView ?? remembered;
        const allViews = next.views;
        const firstVisible = allViews.find((v) => !v.hidden) ?? allViews[0] ?? null;

        if (requested && allViews.some((v) => v.view_id === requested)) {
          setMissingViewId(null);
          setActiveViewId(requested);
          writeProjectActiveView(workspaceId, projectId, requested);
        } else if (urlView && !preferredViewId) {
          // Deep link named a view that does not exist in this Project: explicit
          // recovery panel, never silently jump to another Project (#2806 AC1).
          setMissingViewId(urlView);
          setActiveViewId(null);
          setLayout(null);
        } else if (firstVisible) {
          setMissingViewId(null);
          setActiveViewId(firstVisible.view_id);
          writeProjectActiveView(workspaceId, projectId, firstVisible.view_id);
        } else {
          setActiveViewId(null);
          setLayout(null);
        }
      } catch (e) {
        if (seq !== viewsSeqRef.current) return;
        setError(e instanceof ApiError ? e.message : "Couldn't load this project's views.");
      } finally {
        if (seq === viewsSeqRef.current) setLoadingViews(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [workspaceId, projectId],
  );

  useEffect(() => {
    const first = setTimeout(() => void loadViews(), 0);
    return () => clearTimeout(first);
  }, [loadViews]);

  useEffect(() => {
    if (!activeViewId) return;
    const t = setTimeout(() => void loadViewLayout(activeViewId), 0);
    return () => clearTimeout(t);
  }, [activeViewId, loadViewLayout]);

  const commitSwitchView = useCallback(
    (nextViewId: string) => {
      if (activeViewId) {
        workingStatesRef.current.set(activeViewId, {
          scrollY: typeof window !== "undefined" ? window.scrollY : 0,
          selectedInstanceId,
        });
      }
      setHasUnsavedDraft(false);
      setConfiguringId(null);
      setPendingSwitchViewId(null);
      setMenuOpen(false);
      setRenamingView(false);
      setMissingViewId(null);
      setActiveViewId(nextViewId);
      writeProjectActiveView(workspaceId, projectId, nextViewId);
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          next.set("view", nextViewId);
          return next;
        },
        { replace: true },
      );
    },
    [activeViewId, selectedInstanceId, workspaceId, projectId, setSearchParams],
  );

  const requestSwitchView = useCallback(
    (nextViewId: string) => {
      if (nextViewId === activeViewId) return;
      if (hasUnsavedDraft) {
        setPendingSwitchViewId(nextViewId);
        return;
      }
      commitSwitchView(nextViewId);
    },
    [activeViewId, hasUnsavedDraft, commitSwitchView],
  );

  const regions = useMemo(() => {
    const list = layout?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [layout]);

  const lockedAdaptiveCount = useMemo(
    () => regions.filter((r) => r.slot_role === "adaptive" && r.pinned).length,
    [regions],
  );

  /** Revision-checked, idempotency-keyed layout write with explicit 409 conflict recovery (AC4). */
  const runLayoutWrite = useCallback(
    async (
      label: string,
      proposedSummary: string,
      regionId: string,
      send: (expectedRevision: number, idempotencyKey: string) => Promise<HomeLayout & { ok?: boolean }>,
    ) => {
      if (layout == null || !activeViewId) return;
      const expected = layout.revision;
      const idemKey = mintIdempotencyKey("ws");
      setBusyId(regionId);
      try {
        const result = await send(expected, idemKey);
        setLayout({
          revision: result.revision,
          updatedAt: result.updatedAt,
          regions: result.regions,
        });
        setConflict(null);
      } catch (e) {
        const parsed = extractConflict(e);
        if (parsed) {
          setConflict({
            label,
            expectedRevision: expected,
            serverRevision: parsed.revision,
            serverRegions: parsed.regions,
            proposedSummary,
            reapply: async (nextRevision: number) => {
              const retryKey = mintIdempotencyKey("ws-reapply");
              const res = await send(nextRevision, retryKey);
              setLayout({
                revision: res.revision,
                updatedAt: res.updatedAt,
                regions: res.regions,
              });
              setConflict(null);
              toast(`Reapplied ${label} on revision ${res.revision}`, "ok");
            },
          });
        } else {
          toast(e instanceof ApiError ? e.message : `Couldn't ${label}.`, "error");
          await loadViewLayout(activeViewId);
        }
      } finally {
        setBusyId(null);
      }
    },
    [layout, activeViewId, toast, loadViewLayout],
  );

  const onTogglePin = (region: HomeRegion) => {
    if (!scope || layout == null) return;
    const nextPinned = !region.pinned;
    const actionLabel = nextPinned ? `lock ${regionTitle(region)}` : `unlock ${regionTitle(region)}`;
    void runLayoutWrite(actionLabel, actionLabel, region.id, (expectedRevision, idempotencyKey) =>
      apiPost<HomeLayout & { ok?: boolean }>(regionControlPath(scope, region.id, "pin"), {
        pinned: nextPinned,
        expectedRevision,
        idempotencyKey,
      }),
    );
  };

  const onAdd = (overrideRole?: "fixed" | "adaptive", adaptiveSlot?: number) => {
    if (!scope || layout == null) return;
    const role = overrideRole ?? addSlotRole;
    const label = role === "adaptive" ? `place ${addModule} in Agent rail` : `add ${addModule}`;
    void runLayoutWrite(label, label, "new", (expectedRevision, idempotencyKey) =>
      apiPost<HomeLayout & { ok: boolean }>(addRegionPath(scope), {
        module: addModule,
        slotRole: role,
        adaptiveSlot: role === "adaptive" ? adaptiveSlot : undefined,
        temporary: role === "adaptive",
        expectedRevision,
        idempotencyKey,
      }),
    );
  };

  const onClearUnlockedAdaptive = () => {
    if (!activeViewId || layout == null) return;
    void runLayoutWrite(
      "clear unlocked adaptive slots",
      "Remove unlocked temporary panels from the Agent rail",
      "adaptive-clear",
      (expectedRevision, idempotencyKey) =>
        apiPost<HomeLayout & { ok: boolean }>(
          projectViewAdaptivePath(workspaceId, projectId, activeViewId, "clear"),
          { expectedRevision, idempotencyKey },
        ),
    );
  };

  const handleCreateView = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = newViewTitle.trim();
    if (!trimmed || !listing) return;
    setBusyId("view-create");
    try {
      const res = await apiPost<WorksurfaceViewsListing>(projectViewsPath(workspaceId, projectId), {
        title: trimmed,
        expectedRevision: listing.revision,
        idempotencyKey: mintIdempotencyKey("view-create"),
      });
      setListing(res);
      setNewViewTitle("");
      setCreatingView(false);
      if (res.view_id) commitSwitchView(res.view_id);
      toast(`Created view "${trimmed}"`, "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't create view.", "error");
      await loadViews(activeViewId);
    } finally {
      setBusyId(null);
    }
  };

  const handleCreateStarterView = async (template: StarterTabTemplate) => {
    if (!listing || busyId !== null) return;
    setCreatingView(false);
    setBusyId(`template:${template.id}`);
    try {
      const res = await apiPost<WorksurfaceViewsListing>(projectViewsPath(workspaceId, projectId), {
        title: template.title,
        expectedRevision: listing.revision,
        idempotencyKey: mintIdempotencyKey(`view-tpl-${template.id}`),
      });
      setListing(res);
      const createdId = res.view_id;
      if (createdId) {
        const createdScope = viewScope(workspaceId, projectId, createdId);
        let detail = await apiGet<WorksurfaceViewDetail>(
          projectViewPath(workspaceId, projectId, createdId),
        );
        let rev = detail.revision;
        for (const moduleId of template.modules) {
          const added = await apiPost<HomeLayout & { ok: boolean }>(addRegionPath(createdScope), {
            module: moduleId,
            slotRole: "fixed",
            expectedRevision: rev,
            idempotencyKey: mintIdempotencyKey(`tpl-add-${moduleId}`),
          });
          rev = added.revision;
          detail = { ...detail, revision: added.revision, regions: added.regions };
        }
        commitSwitchView(createdId);
        setLayout({
          revision: detail.revision,
          updatedAt: detail.updatedAt,
          regions: detail.regions,
        });
      }
      toast(`Created "${template.title}" starter tab`, "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : `Couldn't create "${template.title}" tab.`, "error");
      await loadViews(activeViewId);
    } finally {
      setBusyId(null);
    }
  };

  const handleRenameView = async (e: FormEvent) => {
    e.preventDefault();
    const trimmed = renameDraft.trim();
    if (!trimmed || !listing || !activeViewId) return;
    setBusyId("view-rename");
    try {
      const res = await apiPost<WorksurfaceViewsListing>(
        projectViewActionPath(workspaceId, projectId, activeViewId, "rename"),
        {
          title: trimmed,
          expectedRevision: listing.revision,
          idempotencyKey: mintIdempotencyKey("view-rename"),
        },
      );
      setListing(res);
      setRenamingView(false);
      toast(`Renamed view to "${trimmed}"`, "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't rename view.", "error");
      await loadViews(activeViewId);
    } finally {
      setBusyId(null);
    }
  };

  const handleDuplicateView = async () => {
    if (!listing || !activeViewId) return;
    setMenuOpen(false);
    setBusyId("view-dup");
    try {
      const res = await apiPost<WorksurfaceViewsListing>(
        projectViewActionPath(workspaceId, projectId, activeViewId, "duplicate"),
        {
          expectedRevision: listing.revision,
          idempotencyKey: mintIdempotencyKey("view-dup"),
        },
      );
      setListing(res);
      if (res.view_id) commitSwitchView(res.view_id);
      toast("Duplicated view layout (canonical assets untouched)", "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't duplicate view.", "error");
      await loadViews(activeViewId);
    } finally {
      setBusyId(null);
    }
  };

  const handleReorderView = async (targetOrder: number) => {
    if (!listing || !activeViewId) return;
    setMenuOpen(false);
    setBusyId("view-reorder");
    try {
      const res = await apiPost<WorksurfaceViewsListing>(
        projectViewActionPath(workspaceId, projectId, activeViewId, "reorder"),
        {
          order: targetOrder,
          expectedRevision: listing.revision,
          idempotencyKey: mintIdempotencyKey("view-reorder"),
        },
      );
      setListing(res);
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't reorder view.", "error");
      await loadViews(activeViewId);
    } finally {
      setBusyId(null);
    }
  };

  const handleSetViewHidden = async (viewId: string, hidden: boolean) => {
    if (!listing) return;
    setMenuOpen(false);
    setBusyId("view-close");
    try {
      const res = await apiPost<WorksurfaceViewsListing>(
        projectViewActionPath(workspaceId, projectId, viewId, "close"),
        {
          hidden,
          expectedRevision: listing.revision,
          idempotencyKey: mintIdempotencyKey("view-close"),
        },
      );
      setListing(res);
      if (hidden && viewId === activeViewId) {
        const nextVisible = res.views.find((v) => !v.hidden);
        if (nextVisible) commitSwitchView(nextVisible.view_id);
      } else if (!hidden) {
        commitSwitchView(viewId);
      }
      toast(hidden ? "View closed (hidden — reopen anytime from ⋯)" : "View reopened", "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't update view visibility.", "error");
      await loadViews(activeViewId);
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteView = async () => {
    if (!listing || !activeViewId) return;
    setConfirmDeleteOpen(false);
    setBusyId("view-delete");
    try {
      const res = await authorizedAction("workspaces.write", () =>
        apiDelete<WorksurfaceViewsListing>(
          `${projectViewPath(workspaceId, projectId, activeViewId)}?expectedRevision=${listing.revision}&idempotencyKey=${encodeURIComponent(mintIdempotencyKey("view-del"))}`,
        ),
      );
      setListing(res);
      const nextVisible = res.views.find((v) => !v.hidden) ?? res.views[0];
      if (nextVisible) commitSwitchView(nextVisible.view_id);
      toast("Deleted presentation view (project assets untouched)", "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't delete view.", "error");
      await loadViews(activeViewId);
    } finally {
      setBusyId(null);
    }
  };

  const openBaselineModal = async () => {
    setMenuOpen(false);
    setBaselineOpen(true);
    setBaselineBusy(true);
    try {
      const diff = await apiGet<WorksurfaceBaselineDiff>(
        projectBaselinePath(workspaceId, projectId, "diff"),
      );
      setBaselineDiff(diff);
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't load baseline diff.", "error");
    } finally {
      setBaselineBusy(false);
    }
  };

  const handlePublishBaseline = async () => {
    if (!baselineDiff) return;
    setBaselineBusy(true);
    try {
      await apiPost(projectBaselinePath(workspaceId, projectId, "publish"), {
        expectedBaselineRevision: baselineDiff.baselineRevision,
        idempotencyKey: mintIdempotencyKey("baseline-pub"),
      });
      toast("Published shared Project baseline (no personal views overwritten)", "ok");
      setBaselineOpen(false);
      await loadViews(activeViewId);
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't publish baseline.", "error");
    } finally {
      setBaselineBusy(false);
    }
  };

  const handleAdoptBaseline = async () => {
    if (!listing) return;
    setBaselineBusy(true);
    try {
      const res = await apiPost<WorksurfaceViewsListing>(
        projectBaselinePath(workspaceId, projectId, "adopt"),
        { expectedRevision: listing.revision },
      );
      setListing(res);
      setBaselineOpen(false);
      const next = res.views.find((v) => !v.hidden) ?? res.views[0];
      if (next) {
        commitSwitchView(next.view_id);
        await loadViewLayout(next.view_id);
      }
      toast("Adopted published Project baseline", "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Couldn't adopt baseline.", "error");
    } finally {
      setBaselineBusy(false);
    }
  };

  const onOpen = (href: string) => {
    if (href.startsWith("/")) navigate(href);
    else window.location.assign(href);
  };

  const handleCreateSuggestedView = useCallback(
    async (suggestedTitle?: string) => {
      if (!listing) return;
      const title = (suggestedTitle?.trim() || "New view").slice(0, 80);
      setBusyId("view-create");
      try {
        const res = await apiPost<WorksurfaceViewsListing>(
          projectViewsPath(workspaceId, projectId),
          {
            title,
            expectedRevision: listing.revision,
            idempotencyKey: mintIdempotencyKey("view-create"),
          },
        );
        setListing(res);
        if (res.view_id) commitSwitchView(res.view_id);
        toast(`Created view "${title}"`, "ok");
      } catch (err) {
        toast(err instanceof ApiError ? err.message : "Couldn't create view.", "error");
        await loadViews(activeViewId);
      } finally {
        setBusyId(null);
      }
    },
    [listing, workspaceId, projectId, commitSwitchView, toast, loadViews, activeViewId],
  );

  // Publish live worksurface context to BOTH the sticky composer and AppShell's
  // WorkspaceAgentDock (#2809) — pure data snapshot, cleared cleanly on unmount.
  const composerContext: WorksurfaceActiveContext | null = useMemo(() => {
    if (!activeView || !layout || missingViewId) return null;
    return {
      workspaceId,
      projectId,
      projectName,
      viewId: activeView.view_id,
      viewTitle: activeView.title,
      layoutRevision: layout.revision,
      regions,
      selectedInstanceIds: selectedInstanceId ? [selectedInstanceId] : [],
      dirtyRegionIds: configuringId && hasUnsavedDraft ? [configuringId] : [],
      availableModules: listing?.modules ?? [],
      onClearSelection: () => setSelectedInstanceId(null),
    };
  }, [
    activeView,
    layout,
    missingViewId,
    workspaceId,
    projectId,
    projectName,
    regions,
    selectedInstanceId,
    configuringId,
    hasUnsavedDraft,
    listing?.modules,
  ]);

  useEffect(() => {
    setWorksurfaceActive(composerContext);
    return () => setWorksurfaceActive(null);
  }, [composerContext, setWorksurfaceActive]);

  const activeVisibleIndex = visibleViews.findIndex((v) => v.view_id === activeViewId);
  const activeAllIndex = (listing?.views ?? []).findIndex((v) => v.view_id === activeViewId);

  return (
    <section
      aria-label="Project worksurface"
      className="project-composition worksurface-shell"
      data-testid="project-composition"
    >
      {/* Secondary nested worksurface tab strip (44px rhythm, roving tabindex) */}
      <div className="worksurface-view-strip" data-testid="worksurface-view-strip">
        <div
          role="tablist"
          aria-label="Project worksurface views"
          className="worksurface-tablist"
        >
          {visibleViews.map((view, idx) => {
            const isActive = view.view_id === activeViewId;
            const isTabStop = isActive || (activeVisibleIndex < 0 && idx === 0) || focusedTabIdx === idx;
            return (
              <button
                key={view.view_id}
                ref={(el) => {
                  tabRefs.current[idx] = el;
                }}
                type="button"
                role="tab"
                aria-selected={isActive}
                tabIndex={isTabStop ? 0 : -1}
                className={`worksurface-view-tab${isActive ? " active" : ""}`}
                data-testid={`worksurface-tab-${view.view_id}`}
                onClick={() => {
                  setFocusedTabIdx(idx);
                  requestSwitchView(view.view_id);
                }}
                onKeyDown={(e) => {
                  if (visibleViews.length === 0) return;
                  let nextIdx: number | null = null;
                  if (e.key === "ArrowRight") nextIdx = (idx + 1) % visibleViews.length;
                  else if (e.key === "ArrowLeft")
                    nextIdx = (idx - 1 + visibleViews.length) % visibleViews.length;
                  else if (e.key === "Home") nextIdx = 0;
                  else if (e.key === "End") nextIdx = visibleViews.length - 1;
                  else if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    requestSwitchView(view.view_id);
                    return;
                  }
                  if (nextIdx !== null) {
                    e.preventDefault();
                    setFocusedTabIdx(nextIdx);
                    tabRefs.current[nextIdx]?.focus();
                  }
                }}
              >
                {view.title}
              </button>
            );
          })}

          <div className="project-popover-wrap" ref={addViewWrapRef}>
            <button
              type="button"
              className="worksurface-view-add"
              data-testid="worksurface-add-view"
              aria-label="Add worksurface view"
              aria-haspopup="menu"
              aria-expanded={creatingView}
              onClick={() => {
                setCreatingView((open) => {
                  if (!open) window.setTimeout(() => newViewInputRef.current?.focus(), 0);
                  return !open;
                });
              }}
            >
              + View
            </button>
            {creatingView && (
              <div
                className="starter-template-menu worksurface-new-view-popover"
                role="region"
                aria-label="Create custom or starter tab"
                data-testid="worksurface-new-view-form"
              >
                <form
                  onSubmit={(e) => void handleCreateView(e)}
                  className="worksurface-custom-tab-form"
                >
                  <label htmlFor="worksurface-new-view-input" className="chrome-popover-label">
                    <span>Blank custom tab</span>
                    <input
                      id="worksurface-new-view-input"
                      ref={newViewInputRef}
                      value={newViewTitle}
                      onChange={(e) => setNewViewTitle(e.target.value)}
                      placeholder="Tab name…"
                      aria-label="New worksurface view name"
                      maxLength={80}
                    />
                  </label>
                  <div className="workspace-tab-new-actions">
                    <button type="submit" disabled={!newViewTitle.trim() || busyId !== null}>
                      Create
                    </button>
                    <button
                      type="button"
                      aria-label="Cancel new view"
                      onClick={() => {
                        setCreatingView(false);
                        setNewViewTitle("");
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                </form>
                <div className="chrome-menu-sep" role="separator" />
                <div className="starter-template-menu-note">
                  Or start from an editable, deletable template
                </div>
                {STARTER_TAB_TEMPLATES.map((tpl) => (
                  <button
                    key={tpl.id}
                    type="button"
                    className="starter-template-item"
                    disabled={busyId !== null}
                    data-testid={`starter-template-${tpl.id}`}
                    onClick={() => void handleCreateStarterView(tpl)}
                  >
                    <span className="starter-template-name">{tpl.title}</span>
                    <span className="starter-template-desc">{tpl.tagline}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Right-side view actions: Share layout + Overflow menu (⋯) */}
        <div className="worksurface-strip-actions">
          <button
            type="button"
            className="worksurface-ctrl-btn"
            data-testid="worksurface-share-baseline"
            onClick={() => void openBaselineModal()}
          >
            Share layout
          </button>
          <div className="worksurface-overflow-wrap">
            <button
              type="button"
              className="worksurface-ctrl-btn"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label="View options"
              data-testid="worksurface-view-overflow"
              onClick={() => setMenuOpen((v) => !v)}
            >
              &#8943;
            </button>
            {menuOpen && activeView && (
              <div
                role="menu"
                aria-label="Worksurface view actions"
                className="worksurface-overflow-menu"
                data-testid="worksurface-overflow-menu"
              >
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    setRenameDraft(activeView.title);
                    setRenamingView(true);
                    window.setTimeout(() => renameInputRef.current?.focus(), 0);
                  }}
                >
                  Rename view
                </button>
                <button type="button" role="menuitem" onClick={() => void handleDuplicateView()}>
                  Duplicate layout
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={activeAllIndex <= 0}
                  onClick={() => void handleReorderView(activeAllIndex - 1)}
                >
                  Move tab left
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={activeAllIndex < 0 || activeAllIndex >= (listing?.views.length ?? 1) - 1}
                  onClick={() => void handleReorderView(activeAllIndex + 1)}
                >
                  Move tab right
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={visibleViews.length <= 1}
                  onClick={() => void handleSetViewHidden(activeView.view_id, true)}
                >
                  Close view (hide)
                </button>
                {canDeleteView && (
                  <button
                    type="button"
                    role="menuitem"
                    disabled={(listing?.views.length ?? 0) <= 1}
                    onClick={() => {
                      setMenuOpen(false);
                      setConfirmDeleteOpen(true);
                    }}
                  >
                    Delete view&#8230;
                  </button>
                )}
                {hiddenViews.length > 0 && (
                  <>
                    <div className="worksurface-menu-divider" role="separator" />
                    <span className="worksurface-menu-heading">Hidden views</span>
                    {hiddenViews.map((hv) => (
                      <button
                        key={hv.view_id}
                        type="button"
                        role="menuitem"
                        onClick={() => void handleSetViewHidden(hv.view_id, false)}
                      >
                        Reopen &#8220;{hv.title}&#8221;
                      </button>
                    ))}
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Inline rename bar when Rename view is invoked */}
      {renamingView && activeView && (
        <form
          onSubmit={(e) => void handleRenameView(e)}
          className="worksurface-rename-banner"
          data-testid="worksurface-rename-form"
        >
          <label htmlFor="worksurface-rename-input" style={{ fontSize: 13, display: "inline-flex", alignItems: "center", gap: 8 }}>
            Rename view:
            <input
              id="worksurface-rename-input"
              aria-label="Rename worksurface view"
              ref={renameInputRef}
              value={renameDraft}
              onChange={(e) => setRenameDraft(e.target.value)}
              maxLength={80}
            />
          </label>
          <button type="submit" disabled={!renameDraft.trim() || busyId !== null}>
            Save
          </button>
          <button type="button" onClick={() => setRenamingView(false)}>
            Cancel
          </button>
        </form>
      )}

      {/* Unsaved edits guard before leaving current view */}
      {pendingSwitchViewId && (
        <div
          role="alert"
          className="worksurface-guard-banner"
          data-testid="worksurface-unsaved-guard"
        >
          <span>You have unsaved widget configuration edits in this view.</span>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              className="worksurface-ctrl-btn"
              onClick={() => setPendingSwitchViewId(null)}
            >
              Keep editing
            </button>
            <button
              type="button"
              className="worksurface-primary-btn"
              onClick={() => commitSwitchView(pendingSwitchViewId)}
            >
              Discard &amp; switch
            </button>
          </div>
        </div>
      )}

      {/* Newer published baseline notification — never silently overwrites personal views (AC2) */}
      {listing?.baseline.hasNewerBaseline && (
        <div
          role="status"
          className="worksurface-baseline-banner"
          data-testid="worksurface-baseline-available"
        >
          <span>
            A newer Project baseline (rev {listing.baseline.revision}) was published. Your personal
            views were not overwritten.
          </span>
          <button
            type="button"
            className="worksurface-ctrl-btn"
            onClick={() => void openBaselineModal()}
          >
            Inspect &amp; adopt
          </button>
        </div>
      )}

      {/* Toolbar: widget placement + responsive tablet/mobile shelf switcher */}
      <div className="worksurface-toolbar">
        <div className="worksurface-responsive-switchers">
          <button
            type="button"
            className={`worksurface-ctrl-btn worksurface-tablet-drawer-toggle${agentDrawerOpen ? " active" : ""}`}
            aria-expanded={agentDrawerOpen}
            onClick={() => setAgentDrawerOpen((v) => !v)}
          >
            {agentDrawerOpen ? "Hide Agent shelf" : `Agent shelf (${lockedAdaptiveCount}/2 locked)`}
          </button>
          <div
            className="worksurface-mobile-pane-tabs"
            role="tablist"
            aria-label="Worksurface panes"
          >
            <button
              type="button"
              role="tab"
              aria-selected={mobileActivePane === "fixed"}
              className={`worksurface-ctrl-btn${mobileActivePane === "fixed" ? " active" : ""}`}
              onClick={() => setMobileActivePane("fixed")}
            >
              Fixed panels
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mobileActivePane === "adaptive"}
              className={`worksurface-ctrl-btn${mobileActivePane === "adaptive" ? " active" : ""}`}
              onClick={() => setMobileActivePane("adaptive")}
            >
              Agent shelf ({lockedAdaptiveCount}/2)
            </button>
          </div>
        </div>

        <div className="project-popover-wrap" ref={addWidgetWrapRef}>
          <button
            type="button"
            className="project-primary-btn"
            aria-haspopup="menu"
            aria-expanded={addWidgetMenuOpen}
            disabled={busyId !== null || !scope || layout == null}
            data-testid="project-add-widget"
            aria-label="Add widget"
            onClick={() => setAddWidgetMenuOpen((open) => !open)}
          >
            <Plus size={14} strokeWidth={2} aria-hidden="true" />
            <span>Add widget</span>
          </button>
          {addWidgetMenuOpen && (
            <div className="home-add-widget-menu" role="menu" aria-label="Add widget to worksurface">
              <div className="starter-template-menu-note">
                Add to {addSlotRole === "fixed" ? "fixed area" : "Agent space"}
              </div>
              {ADDABLE_MODULES.map((m) => (
                <button
                  key={m.module_id}
                  type="button"
                  role="menuitem"
                  className="chrome-menu-item"
                  onClick={() => {
                    setAddModule(m.module_id);
                    setAddWidgetMenuOpen(false);
                    if (!scope || layout == null) return;
                    void runLayoutWrite(
                      "add the widget",
                      `Add ${m.label} into ${addSlotRole}`,
                      "new",
                      (expectedRevision, idempotencyKey) =>
                        apiPost<HomeLayout & { ok: boolean }>(addRegionPath(scope), {
                          module: m.module_id,
                          slotRole: addSlotRole,
                          expectedRevision,
                          idempotencyKey,
                        }),
                    );
                  }}
                >
                  {m.label}
                </button>
              ))}
              <div className="chrome-menu-sep" role="separator" />
              <button
                type="button"
                role="menuitem"
                className="chrome-menu-item"
                onClick={() =>
                  setAddSlotRole((cur) => (cur === "fixed" ? "adaptive" : "fixed"))
                }
              >
                Target: {addSlotRole === "fixed" ? "Fixed area (switch to Agent)" : "Agent space (switch to Fixed)"}
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Explicit missing-view recovery panel (AC1) — never silently redirects to another Project */}
      {missingViewId ? (
        <Card>
          <div role="alert" data-testid="worksurface-missing-view-recovery">
            <h2 style={{ margin: "0 0 8px", fontSize: 16 }}>Worksurface view not found</h2>
            <p style={{ margin: "0 0 12px", fontSize: 13 }}>
              View <code>{missingViewId}</code> does not exist in this Project. Choose an available
              view below or create a new one.
            </p>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {visibleViews.map((v) => (
                <button
                  key={v.view_id}
                  type="button"
                  className="worksurface-primary-btn"
                  onClick={() => commitSwitchView(v.view_id)}
                >
                  Open &#8220;{v.title}&#8221;
                </button>
              ))}
              <button
                type="button"
                className="worksurface-ctrl-btn"
                onClick={() => {
                  setCreatingView(true);
                  window.setTimeout(() => newViewInputRef.current?.focus(), 0);
                }}
              >
                + Create new view
              </button>
            </div>
          </div>
        </Card>
      ) : loadingViews || loadingLayout ? (
        <p className="muted" data-testid="project-composition-loading" aria-busy="true">
          Loading this project&#39;s worksurface&#8230;
        </p>
      ) : error ? (
        <Card>
          <p style={{ margin: 0, color: "var(--danger)" }} data-testid="project-composition-error">
            {error}
          </p>
          <button
            type="button"
            className="worksurface-ctrl-btn"
            onClick={() => void loadViews(activeViewId)}
            style={{ marginTop: 8 }}
          >
            Retry
          </button>
        </Card>
      ) : scope ? (
        <CompositionRenderer
          scope={scope}
          regions={regions}
          sections={[]}
          busyId={busyId}
          configuringId={configuringId}
          layoutMode="worksurface"
          selectedInstanceId={selectedInstanceId}
          onSelectInstance={setSelectedInstanceId}
          mobileActivePane={mobileActivePane}
          agentDrawerOpen={agentDrawerOpen}
          onDraftChange={setHasUnsavedDraft}
          onTogglePin={onTogglePin}
          onAddAdaptiveSlot={(slotIdx) => onAdd("adaptive", slotIdx)}
          onClearUnlockedAdaptive={onClearUnlockedAdaptive}
          onConfigure={(region) => setConfiguringId(region.id)}
          onConfigureSave={(region, config) => {
            setConfiguringId(null);
            setHasUnsavedDraft(false);
            void runLayoutWrite(
              `configure ${regionTitle(region)}`,
              `Update configuration on ${regionTitle(region)}`,
              region.id,
              (expectedRevision, idempotencyKey) =>
                apiPost<HomeLayout & { ok: boolean }>(
                  regionControlPath(scope, region.id, "configure"),
                  { config, expectedRevision, idempotencyKey },
                ),
            );
          }}
          onConfigureCancel={() => {
            setConfiguringId(null);
            setHasUnsavedDraft(false);
          }}
          onMove={(region, position) => {
            void runLayoutWrite(
              `move ${regionTitle(region)}`,
              `Move ${regionTitle(region)} to slot ${position + 1}`,
              region.id,
              (expectedRevision, idempotencyKey) =>
                apiPost<HomeLayout & { ok: boolean }>(
                  regionControlPath(scope, region.id, "move"),
                  { position, expectedRevision, idempotencyKey },
                ),
            );
          }}
          onResize={(region, size) => {
            void runLayoutWrite(
              `resize ${regionTitle(region)}`,
              `Resize ${regionTitle(region)} to size ${size}`,
              region.id,
              (expectedRevision, idempotencyKey) =>
                apiPost<HomeLayout & { ok: boolean }>(
                  regionControlPath(scope, region.id, "resize"),
                  { size, expectedRevision, idempotencyKey },
                ),
            );
          }}
          onResizeColumns={(region, colSpan) => {
            void runLayoutWrite(
              `resize ${regionTitle(region)}`,
              `Resize ${regionTitle(region)} to ${colSpan}/9 columns`,
              region.id,
              (expectedRevision, idempotencyKey) =>
                apiPost<HomeLayout & { ok: boolean }>(
                  regionControlPath(scope, region.id, "resize"),
                  { colSpan, expectedRevision, idempotencyKey },
                ),
            );
          }}
          onRemove={(region) => {
            void runLayoutWrite(
              `remove ${regionTitle(region)}`,
              `Remove ${regionTitle(region)} from this view`,
              region.id,
              (expectedRevision, idempotencyKey) =>
                authorizedAction("workspaces.write", () =>
                  apiDelete<HomeLayout & { ok: boolean }>(
                    `${removeRegionPath(scope, region.id)}?expectedRevision=${expectedRevision}&idempotencyKey=${encodeURIComponent(idempotencyKey)}`,
                  ),
                ),
            );
          }}
          onDismiss={(region) => {
            if (layout == null || region.pinned) return;
            void runLayoutWrite(
              `dismiss ${regionTitle(region)}`,
              `Dismiss adaptive ${regionTitle(region)} from this view`,
              region.id,
              async (expectedRevision, idempotencyKey) => {
                try {
                  await apiPost(projectPreferencesPath(workspaceId, projectId), {
                    module: moduleForRegion(region),
                    preference: "dismiss",
                    reason: "user_not_this",
                  });
                } catch {
                  // Best-effort preference recording; still remove the unpinned slot below.
                }
                if (region.slot_role === "adaptive" && activeViewId) {
                  return apiPost<HomeLayout & { ok: boolean }>(
                    projectViewAdaptivePath(workspaceId, projectId, activeViewId, "clear"),
                    { expectedRevision, idempotencyKey },
                  );
                }
                return authorizedAction("workspaces.write", () =>
                  apiDelete<HomeLayout & { ok: boolean }>(
                    `${removeRegionPath(scope, region.id)}?expectedRevision=${expectedRevision}&idempotencyKey=${encodeURIComponent(idempotencyKey)}`,
                  ),
                );
              },
            );
          }}
          onOpen={onOpen}
          emptyFixedContent={
            <div className="worksurface-empty-canvas" data-testid="project-composition-empty">
              <h2 className="worksurface-empty-title">A blank worksurface</h2>
              <p className="worksurface-empty-subtitle">
                Start with a note, open a starter activity tab, or browse optional addons.
              </p>
              <div className="worksurface-empty-chips">
                <button
                  type="button"
                  className="home-chip"
                  disabled={busyId !== null || !scope || layout == null}
                  onClick={() => {
                    if (!scope || layout == null) return;
                    void runLayoutWrite(
                      "add Note",
                      "Add Note into fixed area",
                      "new",
                      (expectedRevision, idempotencyKey) =>
                        apiPost<HomeLayout & { ok: boolean }>(addRegionPath(scope), {
                          module: "note",
                          slotRole: "fixed",
                          expectedRevision,
                          idempotencyKey,
                        }),
                    );
                  }}
                >
                  <FileText size={14} strokeWidth={1.7} aria-hidden="true" />
                  <span>Add Note</span>
                </button>
                {STARTER_TAB_TEMPLATES.map((tpl) => (
                  <button
                    key={tpl.id}
                    type="button"
                    className="home-chip"
                    disabled={busyId !== null}
                    onClick={() => void handleCreateStarterView(tpl)}
                    title={tpl.tagline}
                  >
                    <span>{tpl.title}</span>
                  </button>
                ))}
                <button
                  type="button"
                  className="home-chip"
                  onClick={() => openAddonLibrary()}
                >
                  <Blocks size={14} strokeWidth={1.7} aria-hidden="true" />
                  <span>Browse Addon Library</span>
                </button>
              </div>
            </div>
          }
        />
      ) : null}

      {/* #2809: Sticky worksurface-context-aware composer bound to the active
          Project & view, sharing AppShell's canonical Workspace Agent session. */}
      {composerContext && (
        <WorksurfaceComposer
          key={workspaceId}
          context={composerContext}
          onLayoutUpdated={(next) => setLayout(next)}
          onFocusRegion={(regionId) => setSelectedInstanceId(regionId)}
          onRefreshLayout={async () => {
            if (activeView) await loadViewLayout(activeView.view_id);
          }}
          onCreateNewView={handleCreateSuggestedView}
        />
      )}

      {/* Presentation-only Delete View confirmation modal */}
      <Modal
        open={confirmDeleteOpen}
        onClose={() => setConfirmDeleteOpen(false)}
        title={activeView ? `Delete view "${activeView.title}"?` : "Delete view?"}
        description="This deletes the presentation view only. Your canonical Project resources, goals, runs, and artifacts are never deleted."
      >
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", marginTop: 12 }}>
          <button
            type="button"
            className="worksurface-ctrl-btn"
            onClick={() => setConfirmDeleteOpen(false)}
          >
            Cancel
          </button>
          <button
            type="button"
            className="worksurface-danger-btn"
            data-testid="confirm-delete-view"
            onClick={() => void handleDeleteView()}
          >
            Delete presentation view
          </button>
        </div>
      </Modal>

      {/* Share / Publish Project Baseline diff modal (AC2) */}
      <Modal
        open={baselineOpen}
        onClose={() => setBaselineOpen(false)}
        title="Share Project baseline layout"
        description="Personal views are private by default. Publishing updates the shared baseline without overwriting any member's personal views."
        wide
      >
        {baselineBusy && !baselineDiff ? (
          <p className="muted">Computing sanitized baseline diff&#8230;</p>
        ) : baselineDiff ? (
          <div style={{ display: "grid", gap: 12 }}>
            <p style={{ margin: 0, fontSize: 13 }}>
              Current baseline revision: <strong>{baselineDiff.baselineRevision}</strong> · Excluded
              from baseline: temporary adaptive panels, private drafts, selection, chat, and grants.
            </p>
            {baselineDiff.hasChanges ? (
              <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13, display: "grid", gap: 4 }}>
                {baselineDiff.addedViews.map((v) => (
                  <li key={`add-${v.view_id}`}>
                    Add view <strong>{v.title}</strong> ({v.region_count} panel(s))
                  </li>
                ))}
                {baselineDiff.changedViews.map((v) => (
                  <li key={`chg-${v.view_id}`}>
                    Update view <strong>{v.title}</strong>: {v.changes.join(", ")}
                  </li>
                ))}
                {baselineDiff.removedViews.map((v) => (
                  <li key={`rem-${v.view_id}`}>
                    Remove view <strong>{v.title}</strong> from baseline
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted" style={{ margin: 0 }}>
                Your personal views already match the published baseline.
              </p>
            )}
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end", flexWrap: "wrap" }}>
              {baselineDiff.baselineRevision > 0 && (
                <button
                  type="button"
                  className="worksurface-ctrl-btn"
                  disabled={baselineBusy}
                  data-testid="adopt-baseline-btn"
                  onClick={() => void handleAdoptBaseline()}
                >
                  Adopt baseline into my views
                </button>
              )}
              <button
                type="button"
                className="worksurface-ctrl-btn"
                onClick={() => setBaselineOpen(false)}
              >
                Close
              </button>
              <button
                type="button"
                className="worksurface-primary-btn"
                disabled={baselineBusy}
                data-testid="publish-baseline-btn"
                onClick={() => void handlePublishBaseline()}
              >
                Publish baseline
              </button>
            </div>
          </div>
        ) : null}
      </Modal>

      {/* Stale Revision Conflict modal (AC4) */}
      <Modal
        open={conflict !== null}
        onClose={() => setConflict(null)}
        title="Layout changed while you were editing"
        description="Another session saved a newer revision. Your local edit was preserved — compare and choose how to proceed."
        wide
      >
        {conflict && (
          <div style={{ display: "grid", gap: 12 }} data-testid="worksurface-conflict-modal">
            <div className="worksurface-conflict-compare">
              <div className="worksurface-conflict-col">
                <h3 style={{ margin: "0 0 6px", fontSize: 14 }}>
                  Current server layout (rev {conflict.serverRevision})
                </h3>
                <p style={{ margin: 0, fontSize: 13 }}>
                  {conflict.serverRegions.length} panel(s):{" "}
                  {conflict.serverRegions.map((r) => regionTitle(r)).join(", ") || "empty"}
                </p>
              </div>
              <div className="worksurface-conflict-col">
                <h3 style={{ margin: "0 0 6px", fontSize: 14 }}>
                  Your proposed edit (from rev {conflict.expectedRevision})
                </h3>
                <p style={{ margin: 0, fontSize: 13 }}>{conflict.proposedSummary}</p>
              </div>
            </div>
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button
                type="button"
                className="worksurface-ctrl-btn"
                onClick={() => {
                  const current = conflict;
                  setConflict(null);
                  setLayout((prev) =>
                    prev
                      ? { ...prev, revision: current.serverRevision, regions: current.serverRegions }
                      : prev,
                  );
                }}
              >
                Adopt current layout
              </button>
              <button
                type="button"
                className="worksurface-primary-btn"
                data-testid="conflict-reapply-btn"
                onClick={() => void conflict.reapply(conflict.serverRevision)}
              >
                Reapply my edit on rev {conflict.serverRevision}
              </button>
            </div>
          </div>
        )}
      </Modal>
    </section>
  );
}
