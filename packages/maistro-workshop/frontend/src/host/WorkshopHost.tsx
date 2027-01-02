import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { AgentBar } from "../chrome/AgentBar";
import { ContextLinks } from "../chrome/ContextLinks";
import { ToolShell } from "../chrome/ToolShell";
import { capabilityStatus, type PrimitiveKind } from "../primitives";
import type { BarAction, BarMessage, ToolLayout, UndoEntry } from "../state/types";
import { requireTemplate } from "../templates/store";
import type {
  ContextLink,
  ContextMark,
  MaterializedInstance,
  WidgetDefinition,
} from "../templates/types";
import { WIDGET_ID_RE } from "../templates/types";
import { getWidget, requireWidget, WIDGET_CATALOG } from "../widgets/catalog";
import { projectFromTemplate } from "../templates/tutorialProject";
import { WidgetFace } from "../widgets/WidgetFace";
import { pageHasReusableFill } from "../widgets/toolContent";
import { applyUserFill, reusablePageText } from "./fillProject";
import { exactTitleMatch, suggestWidgets } from "./findWidgets";
import { canvasHeightFor, clampLayout, clearRoomAround, expandedLayout, fitLayout, layoutUnpinned, needsTempLayout, placeKeepingRoom, relatedWidgetIds, roomForGrowth, shrunkLayout, tempLayoutFor, zoomedLayout } from "./layout";
import { goToTemplate } from "./navigate";
import { loadStarterTabs, saveStarterTabs, type StarterTab } from "./starterTabs";
import { materializeTemplate } from "./materialize";
import {
  loadPageMemory,
  noteIgnoredVisit,
  savePageMemory,
  type PendingSuggestion,
} from "./pageMemory";

type Props = {
  readonly templateId: string;
};

type Interview =
  | { readonly kind: "idle" }
  | { readonly kind: "find" }
  | { readonly kind: "fill"; readonly instanceId: string }
  | {
      readonly kind: "create";
      readonly step: "name" | "shows" | "data" | "actions";
      readonly name: string;
      readonly shows: string;
      readonly data: string;
    }
  | {
      readonly kind: "configure";
      readonly instanceId: string;
      readonly primitiveId: string;
    }
  | { readonly kind: "rename-tab"; readonly tabId: string };

type Suggestion = PendingSuggestion;

const ZOOM_MS = 400;
const IGNORE_VISITS_TO_ACCEPT = 5;

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

function layoutsMoved(
  before: readonly MaterializedInstance[],
  after: readonly MaterializedInstance[],
): boolean {
  return before.some((row) => {
    const next = after.find((item) => item.id === row.id);
    if (!next) return false;
    return (
      next.layout.x !== row.layout.x ||
      next.layout.y !== row.layout.y ||
      next.layout.w !== row.layout.w ||
      next.layout.h !== row.layout.h
    );
  });
}

type DragState = {
  readonly id: string;
  readonly mode: "move" | "resize";
  readonly startX: number;
  readonly startY: number;
  readonly origin: ToolLayout;
};

type SavedPage = {
  readonly id: string;
  readonly name: string;
  readonly instances: readonly MaterializedInstance[];
};

function slugId(name: string): string {
  const slug = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 48);
  const id = slug && /^[a-z]/.test(slug) ? slug : `custom-${slug || "widget"}`;
  return WIDGET_ID_RE.test(id) ? id : `custom-widget`;
}

function nextInstanceId(templateId: string, widgetId: string, count: number): string {
  return `wi-${templateId}-${widgetId}-${count}`;
}

const EDIT_ACTIONS: readonly BarAction[] = [
  { id: "add-prim:item_list", label: "Add item list" },
  { id: "add-prim:long_text", label: "Add long text" },
  { id: "add-prim:image_preview", label: "Add image preview" },
  { id: "done-edit", label: "Done" },
];

function editBar(widgetId: string, text: string): BarMessage {
  return {
    id: `edit-${widgetId}`,
    actor: "Agent",
    text,
    actions: [...EDIT_ACTIONS],
  };
}

/**
 * One Workshop screen. It reads template data (which widgets, size, where)
 * and draws those widgets on the canvas.
 */
export function WorkshopHost({ templateId }: Props) {
  const template = requireTemplate(templateId);
  const surface = template.worksurfaces[0];
  const restored = useMemo(() => loadPageMemory(template.templateId), [template.templateId]);
  const [project, setProject] = useState(
    () => restored?.project ?? projectFromTemplate(template),
  );
  const [customWidgets, setCustomWidgets] = useState<WidgetDefinition[]>(
    () => [...(restored?.customWidgets ?? [])],
  );
  const bootAccept =
    restored?.suggestion != null && restored.ignoredVisits >= IGNORE_VISITS_TO_ACCEPT
      ? restored.suggestion
      : null;
  const [instances, setInstances] = useState<MaterializedInstance[]>(() => {
    const base = restored?.instances
      ? [...restored.instances]
      : materializeTemplate(template, project.id);
    if (!bootAccept) return base;
    const def =
      [...WIDGET_CATALOG, ...(restored?.customWidgets ?? [])].find(
        (row) => row.widgetId === bootAccept.widgetId,
      ) ?? requireWidget(bootAccept.widgetId);
    const count = base.filter((row) => row.widgetId === def.widgetId).length + 1;
    const next: MaterializedInstance = {
      id: nextInstanceId(template.templateId, def.widgetId, base.length + count),
      widgetId: def.widgetId,
      pinned: false,
      moving: false,
      layout: {
        x: 12,
        y: 12,
        w: def.widgetId === "canvas-compositor" ? 640 : 240,
        h: 180,
      },
      role: "support",
      mark: null,
      primitives: def.primitives.map((p) => ({
        id: p.id,
        kind: p.kind,
        label: p.label,
        binding: { projectId: project.id, path: p.path },
      })),
    };
    let arranged = placeKeepingRoom([...base, next]);
    const placed = arranged.find((row) => row.id === next.id);
    const overlapsExisting =
      placed != null &&
      arranged.some(
        (row) =>
          row.id !== placed.id &&
          placed.layout.x < row.layout.x + row.layout.w &&
          placed.layout.x + placed.layout.w > row.layout.x &&
          placed.layout.y < row.layout.y + row.layout.h &&
          placed.layout.y + placed.layout.h > row.layout.y,
      );
    if (overlapsExisting) arranged = layoutUnpinned(arranged);
    return arranged;
  });
  const initialEdit = useMemo(() => {
    if (typeof window === "undefined") return null;
    const raw = new URLSearchParams(window.location.search).get("edit");
    return raw && instances.some((i) => i.widgetId === raw) ? raw : null;
  }, [instances]);
  const [editingId, setEditingId] = useState<string | null>(initialEdit);
  const [zoomedId, setZoomedId] = useState<string | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [tempLayouts, setTempLayouts] = useState<Record<string, ToolLayout> | null>(
    null,
  );
  const tempHoldRef = useRef(false);
  const pendingTempRef = useRef<{
    readonly id: string;
    readonly needed: { w: number; h: number } | null;
  } | null>(null);
  const [linkEditing, setLinkEditing] = useState(false);
  const [links, setLinks] = useState<ContextLink[]>(() => [...(restored?.links ?? [])]);
  const [linkFrom, setLinkFrom] = useState<string | null>(null);
  const [interview, setInterview] = useState<Interview>(() =>
    template.layoutDefaults.length === 0 && (restored?.instances.length ?? 0) === 0
      ? { kind: "find" }
      : { kind: "idle" },
  );
  const [suggestion, setSuggestion] = useState<Suggestion | null>(() =>
    bootAccept ? null : (restored?.suggestion ?? null),
  );
  const [ignoredVisits, setIgnoredVisits] = useState(() =>
    bootAccept ? 0 : (restored?.ignoredVisits ?? 0),
  );
  const [savedPages, setSavedPages] = useState<SavedPage[]>(() => [
    ...(restored?.savedPages ?? []),
  ]);
  const [openSavedId, setOpenSavedId] = useState<string | null>(null);
  const [zoomMotion, setZoomMotion] = useState<"in" | "out" | null>(null);
  const [dragging, setDragging] = useState(false);
  const [starterTabs, setStarterTabs] = useState<StarterTab[]>(() => loadStarterTabs());
  const zoomTimer = useRef<number | null>(null);
  const [bar, setBar] = useState<BarMessage | null>(() =>
    bootAccept
      ? {
          id: "auto-accept",
          actor: "System",
          text: `Accepted earlier suggestion after 5 visits: place ${bootAccept.title}. You can Undo.`,
        }
      : initialEdit
        ? {
            id: `edit-${initialEdit}`,
            actor: "Agent",
            text: `Editing ${requireWidget(initialEdit).title}. Primitives show on the tool — tell me what to add or change.`,
            actions: [...EDIT_ACTIONS],
          }
        : restored?.suggestion
          ? {
              id: "suggest-exact",
              actor: "Agent",
              text: `${restored.suggestion.title} — ${restored.suggestion.purpose}. Pin it, or Not this.`,
              actions: [
                { id: "pin-suggestion", label: "Pin" },
                { id: "not-this", label: "Not this" },
              ],
            }
          : template.layoutDefaults.length === 0 && (restored?.instances.length ?? 0) === 0
            ? {
                id: "empty-page",
                actor: "Agent",
                text: template.welcome,
                actions: [
                  { id: "add-widget", label: "Find a widget" },
                  { id: "create-widget", label: "Create a new widget" },
                ],
              }
            : {
                id: "welcome",
                actor: "Agent",
                text: template.welcome,
              },
  );
  const [undo, setUndo] = useState<UndoEntry | null>(() =>
    bootAccept
      ? {
          label: `Placed ${bootAccept.title}`,
          restore: () =>
            setInstances(restored?.instances ? [...restored.instances] : []),
        }
      : null,
  );
  const dragRef = useRef<DragState | null>(null);
  const instancesRef = useRef(instances);
  instancesRef.current = instances;
  const suggestionRef = useRef(suggestion);
  suggestionRef.current = suggestion;

  useEffect(() => {
    savePageMemory(template.templateId, {
      project,
      instances,
      customWidgets,
      links,
      savedPages,
      suggestion,
      ignoredVisits: suggestion ? ignoredVisits : 0,
    });
  }, [
    customWidgets,
    ignoredVisits,
    instances,
    links,
    project,
    savedPages,
    suggestion,
    template.templateId,
  ]);

  useEffect(() => {
    const onHide = () => {
      if (!suggestionRef.current) return;
      noteIgnoredVisit(template.templateId);
    };
    window.addEventListener("pagehide", onHide);
    return () => window.removeEventListener("pagehide", onHide);
  }, [template.templateId]);

  const clearZoomTimer = () => {
    if (zoomTimer.current != null) {
      window.clearTimeout(zoomTimer.current);
      zoomTimer.current = null;
    }
  };

  const closeSavedPage = useCallback(() => {
    if (!openSavedId && zoomMotion !== "in") return;
    clearZoomTimer();
    if (prefersReducedMotion()) {
      setZoomMotion(null);
      setOpenSavedId(null);
      return;
    }
    setZoomMotion("out");
    zoomTimer.current = window.setTimeout(() => {
      setOpenSavedId(null);
      setZoomMotion(null);
      zoomTimer.current = null;
    }, ZOOM_MS);
  }, [openSavedId, zoomMotion]);

  const openSavedPage = useCallback((pageId: string) => {
    clearZoomTimer();
    window.history.pushState({ workshopSaved: pageId }, "");
    if (prefersReducedMotion()) {
      setZoomMotion(null);
      setOpenSavedId(pageId);
      return;
    }
    setZoomMotion("in");
    zoomTimer.current = window.setTimeout(() => {
      setOpenSavedId(pageId);
      setZoomMotion(null);
      zoomTimer.current = null;
    }, ZOOM_MS);
  }, []);

  const catalog = useMemo(
    () => [...WIDGET_CATALOG, ...customWidgets],
    [customWidgets],
  );

  const lookup = useCallback(
    (widgetId: string): WidgetDefinition => {
      const found = catalog.find((row) => row.widgetId === widgetId) ?? getWidget(widgetId);
      if (!found) throw new Error(`Unknown widget ${widgetId}`);
      return found;
    },
    [catalog],
  );

  const pushUndo = useCallback((entry: UndoEntry) => {
    setUndo(entry);
  }, []);

  const resizeWidget = useCallback(
    (instanceId: string, mode: "shrink" | "grow", actor: "Agent" | "System") => {
      const inst = instances.find((row) => row.id === instanceId);
      if (!inst) return;
      const title = lookup(inst.widgetId).title;
      if (inst.pinned) {
        setBar({
          id: `size-pinned-${inst.id}`,
          actor: "System",
          text: `${title} is pinned and stays the same size.`,
        });
        return;
      }
      if (mode === "shrink" && inst.shrunk) return;
      const prev = instances;
      setInstances((list) => {
        const resized = list.map((row) => {
          if (row.id !== inst.id) return row;
          if (mode === "shrink") {
            return {
              ...row,
              shrunk: true,
              restoreLayout: row.layout,
              layout: shrunkLayout(row.layout),
            };
          }
          if (row.shrunk && row.restoreLayout) {
            return {
              ...row,
              shrunk: false,
              layout: row.restoreLayout,
              restoreLayout: null,
            };
          }
          return {
            ...row,
            shrunk: false,
            restoreLayout: row.layout,
            layout: expandedLayout(),
          };
        });
        const restored = Boolean(inst.shrunk && inst.restoreLayout);
        return mode === "grow" && restored
          ? clearRoomAround(resized, inst.id)
          : resized;
      });
      pushUndo({
        label: mode === "shrink" ? `Shrank ${title}` : `Grew ${title}`,
        restore: () => setInstances(prev),
      });
      setBar({
        id: `size-${mode}-${inst.id}`,
        actor,
        text: `${title} ${mode === "shrink" ? "shrunk" : "grew"} · Undo`,
      });
    },
    [instances, lookup, pushUndo],
  );

  const measureNeeded = (instanceId: string): { w: number; h: number } | null => {
    const shell = document.querySelector(`article[data-instance-id="${instanceId}"]`);
    const body = shell?.querySelector(".tool-bd");
    const head = shell?.querySelector(".tool-hd");
    if (!(body instanceof HTMLElement) || !(head instanceof HTMLElement)) return null;
    if (body.scrollHeight === 0 && body.clientHeight === 0) return null;
    return {
      w: body.scrollWidth + 16,
      h: head.offsetHeight + body.scrollHeight + 8,
    };
  };

  const openTempLayout = useCallback(
    (instanceId: string, needed?: { w: number; h: number } | null) => {
      const ids = relatedWidgetIds(instanceId, instances, links);
      const rows = instances
        .filter((row) => ids.includes(row.id))
        .map((row) => {
          const measured = row.id === instanceId ? needed ?? measureNeeded(row.id) : measureNeeded(row.id);
          const base = row.shrunk && row.restoreLayout ? row.restoreLayout : row.layout;
          return {
            id: row.id,
            layout: base,
            neededW: row.pinned ? base.w : Math.max(base.w, measured?.w ?? base.w),
            neededH: row.pinned ? base.h : Math.max(base.h, measured?.h ?? base.h),
          };
        });
      setTempLayouts(tempLayoutFor(rows, instanceId));
      const names = rows.map((row) => lookup(instances.find((item) => item.id === row.id)!.widgetId).title);
      setBar({
        id: "temp-layout",
        actor: "Agent",
        text: `Temporary layout: ${names.join(", ")}. Escape goes back.`,
      });
      clearZoomTimer();
      window.history.pushState({ workshopTemp: true }, "");
      if (prefersReducedMotion()) {
        setZoomMotion(null);
        return;
      }
      setZoomMotion("in");
      zoomTimer.current = window.setTimeout(() => {
        setZoomMotion(null);
        zoomTimer.current = null;
      }, ZOOM_MS);
    },
    [instances, links, lookup],
  );

  const closeTempLayout = useCallback(() => {
    if (!tempLayouts && !pendingTempRef.current) return;
    tempHoldRef.current = true;
    pendingTempRef.current = null;
    clearZoomTimer();
    setTempLayouts(null);
    setZoomMotion(null);
    setBar((current) =>
      current?.id === "temp-layout" || current?.id === "temp-layout-ask" ? null : current,
    );
  }, [tempLayouts]);

  const requestTempLayout = useCallback(
    (instanceId: string, needed?: { w: number; h: number } | null) => {
      const ids = relatedWidgetIds(instanceId, instances, links);
      if (ids.length > 1) {
        pendingTempRef.current = null;
        openTempLayout(instanceId, needed);
        return;
      }
      const inst = instances.find((row) => row.id === instanceId);
      if (!inst) return;
      pendingTempRef.current = { id: instanceId, needed: needed ?? null };
      tempHoldRef.current = true;
      setBar({
        id: "temp-layout-ask",
        actor: "Agent",
        text: `${lookup(inst.widgetId).title} needs more room than this page can give. Open a temporary layout?`,
        actions: [
          { id: "temp-layout-open", label: "Open temporary layout" },
          { id: "temp-layout-stay", label: "Stay on this page" },
        ],
      });
    },
    [instances, links, lookup, openTempLayout],
  );

  const selectWidget = useCallback(
    (instanceId: string) => {
      tempHoldRef.current = false;
      setActiveId(instanceId);
      if (tempLayouts) return;
      const inst = instances.find((row) => row.id === instanceId);
      if (!inst) return;
      const ids = relatedWidgetIds(instanceId, instances, links);
      const needed = inst.shrunk && inst.restoreLayout
        ? { w: inst.restoreLayout.w, h: inst.restoreLayout.h }
        : measureNeeded(instanceId);
      const base = inst.shrunk && inst.restoreLayout ? inst.restoreLayout : inst.layout;
      const neededW = Math.max(base.w, needed?.w ?? base.w);
      const neededH = Math.max(base.h, needed?.h ?? base.h);
      if (needsTempLayout(instanceId, ids, instances, neededW, neededH)) {
        requestTempLayout(instanceId, { w: neededW, h: neededH });
        return;
      }
      if (inst.pinned) return;
      if (inst.shrunk) resizeWidget(instanceId, "grow", "System");
    },
    [instances, links, requestTempLayout, resizeWidget, tempLayouts],
  );

  useLayoutEffect(() => {
    if (!activeId || tempLayouts || tempHoldRef.current) return;
    const inst = instances.find((row) => row.id === activeId);
    if (!inst || inst.pinned || inst.shrunk) return;
    const needed = measureNeeded(inst.id);
    if (!needed) return;
    const neededH = needed.h;
    const neededW = Math.max(inst.layout.w, needed.w);
    if (neededH <= inst.layout.h && neededW <= inst.layout.w) return;
    if (!roomForGrowth(inst.layout, neededW, neededH, instances, inst.id)) {
      requestTempLayout(inst.id, { w: neededW, h: neededH });
      return;
    }
    const next = fitLayout(inst.layout, neededW, neededH);
    if (
      next.w === inst.layout.w &&
      next.h === inst.layout.h &&
      next.x === inst.layout.x &&
      next.y === inst.layout.y
    ) {
      return;
    }
    setInstances((list) =>
      clearRoomAround(
        list.map((row) => (row.id === inst.id ? { ...row, layout: next } : row)),
        inst.id,
      ),
    );
  }, [activeId, instances, requestTempLayout, tempLayouts]);

  const startFind = useCallback(() => {
    setInterview({ kind: "find" });
    setSuggestion(null);
    setBar({
      id: "find",
      actor: "Agent",
      text: "What do you need? I’ll suggest widgets and say what each one does.",
      actions: [{ id: "create-widget", label: "Create a new widget" }],
    });
  }, []);

  const startCreate = useCallback(() => {
    setInterview({
      kind: "create",
      step: "name",
      name: "",
      shows: "",
      data: "",
    });
    setSuggestion(null);
    setBar({
      id: "create-name",
      actor: "Agent",
      text: "What should this widget be called?",
    });
  }, []);

  const placeWidget = useCallback(
    (widgetId: string, pinned: boolean) => {
      const def = lookup(widgetId);
      const prev = instances;
      const count = instances.filter((row) => row.widgetId === widgetId).length + 1;
      const next: MaterializedInstance = {
        id: nextInstanceId(template.templateId, widgetId, instances.length + count),
        widgetId,
        pinned,
        moving: false,
        layout: { x: 12, y: 12, w: def.widgetId === "canvas-compositor" ? 640 : 240, h: 180 },
        role: "support",
        mark: null,
        primitives: def.primitives.map((p) => ({
          id: p.id,
          kind: p.kind,
          label: p.label,
          binding: { projectId: project.id, path: p.path },
        })),
      };
      let arranged = placeKeepingRoom([...instances, next]);
      const placed = arranged.find((row) => row.id === next.id);
      const overlapsExisting =
        placed != null &&
        arranged.some(
          (row) =>
            row.id !== placed.id &&
            placed.layout.x < row.layout.x + row.layout.w &&
            placed.layout.x + placed.layout.w > row.layout.x &&
            placed.layout.y < row.layout.y + row.layout.h &&
            placed.layout.y + placed.layout.h > row.layout.y,
        );
      if (overlapsExisting) arranged = layoutUnpinned(arranged);
      setInstances(arranged);
      setSuggestion(null);
      setIgnoredVisits(0);
      setInterview({ kind: "idle" });
      pushUndo({
        label: `Placed ${def.title}`,
        restore: () => setInstances(prev),
      });
      const rearranged = layoutsMoved(prev, arranged);
      setBar({
        id: "placed",
        actor: "System",
        text: rearranged
          ? "Rearranged unpinned tools · Undo"
          : `${def.title} placed · Undo`,
      });
    },
    [instances, lookup, project.id, pushUndo, template.templateId],
  );

  const askFill = useCallback(
    (instanceId: string) => {
      const inst = instances.find((row) => row.id === instanceId);
      if (!inst) return;
      const def = lookup(inst.widgetId);
      setInterview({ kind: "fill", instanceId });
      const generatorActions =
        def.generator != null
          ? [
              {
                id: `try-gen:${def.generator}`,
                label:
                  def.generator === "song_gen"
                    ? "Generate song"
                    : def.generator === "clip_gen"
                      ? "Generate clip"
                      : def.generator === "lip_sync"
                        ? "Run lip-sync"
                        : def.generator === "render_export"
                          ? "Start render"
                          : "Run generator",
                kind: "primary" as const,
              },
            ]
          : [];
      const uploadAction = def.acceptsUpload
        ? [{ id: "try-upload", label: "Upload into project", kind: "primary" as const }]
        : [];
      const sendHint =
        inst.widgetId !== template.primaryWidgetId && template.assetFlowHint
          ? template.assetFlowHint
          : "";
      if (pageHasReusableFill(project)) {
        setBar({
          id: `fill-${inst.widgetId}`,
          actor: "Agent",
          text: `Filling ${def.title}.${sendHint} I can reuse what’s already on this page, or you can describe it.`,
          actions: [
            ...generatorActions,
            ...uploadAction,
            { id: "from-page", label: "Pull from this page" },
            { id: "describe", label: "I’ll describe it" },
            { id: "cancel", label: "Cancel" },
          ],
        });
        return;
      }
      setBar({
        id: `fill-${inst.widgetId}`,
        actor: "Agent",
        text: `Filling ${def.title}.${sendHint} What should go in ${def.title}?`,
        actions: [...generatorActions, ...uploadAction, { id: "cancel", label: "Cancel" }],
      });
    },
    [instances, lookup, project, template.assetFlowHint, template.primaryWidgetId],
  );

  const applyFillText = useCallback(
    (text: string) => {
      if (interview.kind !== "fill") return;
      const inst = instances.find((row) => row.id === interview.instanceId);
      if (!inst) return;
      const prev = project;
      setProject(applyUserFill(project, inst.widgetId, text));
      pushUndo({
        label: `Filled ${lookup(inst.widgetId).title}`,
        restore: () => setProject(prev),
      });
      setInterview({ kind: "idle" });
      setBar({
        id: "filled",
        actor: "You",
        text: `${text} · Undo`,
      });
    },
    [instances, interview, lookup, project, pushUndo],
  );

  const onSend = useCallback(
    (text: string) => {
      if (interview.kind === "idle") {
        const sized = /^(shrink|grow)\s+(.+)$/i.exec(text.trim());
        if (sized) {
          const want = sized[2]!.trim().toLowerCase();
          const inst = instances.find(
            (row) => lookup(row.widgetId).title.toLowerCase() === want,
          );
          if (!inst) {
            setBar({
              id: "size-missing",
              actor: "Agent",
              text: "I can’t find that widget on this page.",
            });
            return;
          }
          resizeWidget(inst.id, sized[1]!.toLowerCase() === "shrink" ? "shrink" : "grow", "Agent");
          return;
        }
      }
      if (interview.kind === "find" || (interview.kind === "idle" && instances.length === 0)) {
        const exact = exactTitleMatch(text, catalog);
        if (exact) {
          setSuggestion({
            widgetId: exact.widgetId,
            title: exact.title,
            purpose: exact.purpose,
            layout: { x: 24, y: 24, w: 280, h: 180 },
          });
          setIgnoredVisits(0);
          setInterview({ kind: "find" });
          setBar({
            id: "suggest-exact",
            actor: "Agent",
            text: `${exact.title} — ${exact.purpose}. Pin it, or Not this.`,
            actions: [
              { id: "pin-suggestion", label: "Pin" },
              { id: "not-this", label: "Not this" },
            ],
          });
          return;
        }
        const hits = suggestWidgets(text, catalog);
        if (hits.length === 0) {
          setBar({
            id: "find-none",
            actor: "Agent",
            text: "I don’t have a widget that matches that. Create a new one, or say the need another way.",
            actions: [{ id: "create-widget", label: "Create a new widget" }],
          });
          return;
        }
        setBar({
          id: "find-hits",
          actor: "Agent",
          text: hits
            .slice(0, 4)
            .map((hit) => `${hit.title}: ${hit.purpose}`)
            .join(" · "),
          actions: [
            ...hits.slice(0, 4).map((hit) => ({
              id: `place:${hit.widgetId}`,
              label: `Place ${hit.title}`,
            })),
            { id: "create-widget", label: "Create a new widget" },
          ],
        });
        return;
      }
      if (interview.kind === "fill") {
        applyFillText(text);
        return;
      }
      if (interview.kind === "create") {
        if (interview.step === "name") {
          setInterview({ ...interview, step: "shows", name: text });
          setBar({
            id: "create-shows",
            actor: "Agent",
            text: "What should it show?",
          });
          return;
        }
        if (interview.step === "shows") {
          setInterview({ ...interview, step: "data", shows: text });
          setBar({
            id: "create-data",
            actor: "Agent",
            text: "Which project data should it use? Say none if it has none yet.",
          });
          return;
        }
        if (interview.step === "data") {
          setInterview({ ...interview, step: "actions", data: text });
          setBar({
            id: "create-actions",
            actor: "Agent",
            text: "What actions should it have? Say none if it has none yet.",
          });
          return;
        }
        const widgetId = slugId(interview.name);
        const dataBacked =
          interview.data.trim().toLowerCase() !== "none" &&
          interview.data.trim().length > 0;
        const actionsBacked =
          text.trim().toLowerCase() !== "none" && text.trim().length > 0;
        const def: WidgetDefinition = {
          widgetId,
          title: interview.name,
          purpose: interview.shows,
          version: "0.1.0",
          host: "project",
          primitives: [
            {
              id: `${widgetId}-text`,
              kind: "long_text",
              label: interview.shows,
              path: dataBacked ? interview.data.trim() : "",
            },
          ],
          publishes: [],
        };
        setCustomWidgets((list) => [...list, def]);
        const prevCustom = customWidgets;
        const prevInstances = instances;
        const next: MaterializedInstance = {
          id: nextInstanceId(template.templateId, widgetId, instances.length + 1),
          widgetId,
          pinned: false,
          moving: false,
          layout: { x: 12, y: 12, w: 280, h: 180 },
          role: "support",
          mark: null,
          primitives: [
            {
              id: `${widgetId}-text-1`,
              kind: "long_text",
              label: interview.shows,
              binding: {
                projectId: project.id,
                path: dataBacked ? interview.data.trim() : "",
              },
            },
          ],
        };
        let arranged = placeKeepingRoom([...instances, next]);
        const placed = arranged.find((row) => row.id === next.id);
        const overlapsExisting =
          placed != null &&
          arranged.some(
            (row) =>
              row.id !== placed.id &&
              placed.layout.x < row.layout.x + row.layout.w &&
              placed.layout.x + placed.layout.w > row.layout.x &&
              placed.layout.y < row.layout.y + row.layout.h &&
              placed.layout.y + placed.layout.h > row.layout.y,
          );
        if (overlapsExisting) arranged = layoutUnpinned(arranged);
        setInstances(arranged);
        setInterview({ kind: "idle" });
        pushUndo({
          label: `Created ${interview.name}`,
          restore: () => {
            setCustomWidgets(prevCustom);
            setInstances(prevInstances);
          },
        });
        const cant: string[] = [];
        if (!dataBacked) cant.push("project data");
        if (!actionsBacked) cant.push("actions");
        setBar({
          id: "created",
          actor: "System",
          text:
            cant.length > 0
              ? `${interview.name} is on the page. Can't back ${cant.join(" or ")} yet — those lines stay empty. · Undo`
              : `${interview.name} is on the page · Undo`,
        });
        return;
      }
      if (interview.kind === "rename-tab") {
        const name = text.trim();
        if (!name) return;
        const next = starterTabs.map((tab) =>
          tab.id === interview.tabId ? { ...tab, name } : tab,
        );
        setStarterTabs(next);
        saveStarterTabs(next);
        setInterview({ kind: "idle" });
        setBar({
          id: "renamed-tab",
          actor: "System",
          text: `Tab renamed to ${name}.`,
        });
        return;
      }
      if (interview.kind === "configure") {
        const inst = instances.find((row) => row.id === interview.instanceId);
        if (!inst) return;
        const prev = instances;
        setInstances((list) =>
          list.map((row) =>
            row.id === inst.id
              ? {
                  ...row,
                  primitives: row.primitives.map((p) =>
                    p.id === interview.primitiveId
                      ? { ...p, binding: { ...p.binding, path: text } }
                      : p,
                  ),
                }
              : row,
          ),
        );
        pushUndo({
          label: "Configured primitive",
          restore: () => setInstances(prev),
        });
        setInterview({ kind: "idle" });
        setBar({
          id: "configured",
          actor: "System",
          text: `Bound to ${text} · Undo`,
          actions: editingId ? [...EDIT_ACTIONS] : undefined,
        });
      }
    },
    [
      applyFillText,
      catalog,
      customWidgets,
      editingId,
      instances,
      interview,
      project.id,
      pushUndo,
      resizeWidget,
      starterTabs,
      template.templateId,
    ],
  );

  const onBarAction = useCallback(
    (action: BarAction) => {
      if (action.id === "temp-layout-open" && pendingTempRef.current) {
        const pending = pendingTempRef.current;
        pendingTempRef.current = null;
        tempHoldRef.current = false;
        openTempLayout(pending.id, pending.needed);
        return;
      }
      if (action.id === "temp-layout-stay") {
        pendingTempRef.current = null;
        tempHoldRef.current = true;
        setBar(null);
        return;
      }
      if (action.id === "add-widget") {
        startFind();
        return;
      }
      if (action.id === "create-widget") {
        startCreate();
        return;
      }
      if (action.id === "pin-suggestion" && suggestion) {
        placeWidget(suggestion.widgetId, true);
        return;
      }
      if (action.id === "not-this") {
        setSuggestion(null);
        setIgnoredVisits(0);
        setInterview({ kind: "find" });
        setBar({
          id: "find-again",
          actor: "Agent",
          text: "What do you need? I’ll suggest widgets and say what each one does.",
          actions: [{ id: "create-widget", label: "Create a new widget" }],
        });
        return;
      }
      if (action.id.startsWith("place:")) {
        placeWidget(action.id.slice("place:".length), false);
        return;
      }
      if (action.id === "done-edit") {
        setEditingId(null);
        setInterview({ kind: "idle" });
        setBar(null);
        return;
      }
      if (
        action.id === "ack" ||
        action.id === "cancel" ||
        action.id === "keep" ||
        action.id === "done"
      ) {
        setInterview({ kind: "idle" });
        if (editingId) {
          setBar(
            editBar(
              editingId,
              `Editing ${lookup(editingId).title}. Primitives show on the tool — tell me what to add or change.`,
            ),
          );
        } else {
          setBar(null);
        }
        return;
      }
      if (action.id === "try-upload") {
        setBar({
          id: "upload-unavailable",
          actor: "System",
          text: "Can't run this yet — upload into the project isn’t wired.",
          actions: [{ id: "ack", label: "OK" }],
        });
        return;
      }
      if (action.id.startsWith("try-gen:")) {
        const cap = action.id.slice("try-gen:".length) as
          | "song_gen"
          | "clip_gen"
          | "image_gen"
          | "lip_sync"
          | "render_export";
        const status = capabilityStatus(cap);
        setBar({
          id: `cap-${cap}`,
          actor: "System",
          text:
            status.state === "unavailable"
              ? status.reason
              : "Generator is ready.",
          actions: [{ id: "ack", label: "OK" }],
        });
        return;
      }
      if (action.id === "describe") {
        setBar({
          id: "fill-describe",
          actor: "Agent",
          text: "What should go in it? I’ll take one answer at a time. Nothing is invented on the page.",
        });
        return;
      }
      if (action.id === "from-page") {
        const reuse = reusablePageText(project);
        if (!reuse) {
          setBar({
            id: "from-page-empty",
            actor: "System",
            text: "This page has nothing to reuse yet. Describe what should go in it.",
            actions: [{ id: "ack", label: "OK" }],
          });
          return;
        }
        applyFillText(reuse);
        return;
      }
      if (action.id.startsWith("add-prim:")) {
        const kind = action.id.slice("add-prim:".length);
        if (!editingId) return;
        const prev = instances;
        setInstances((list) =>
          list.map((inst) =>
            inst.widgetId === editingId
              ? {
                  ...inst,
                  primitives: [
                    ...inst.primitives,
                    {
                      id: `${editingId}-${kind}-${inst.primitives.length + 1}`,
                      kind: kind as PrimitiveKind,
                      label: kind.replace(/_/g, " "),
                      binding: { projectId: project.id, path: "" },
                    },
                  ],
                }
              : inst,
          ),
        );
        pushUndo({
          label: `Added ${kind.replace(/_/g, " ")} primitive`,
          restore: () => setInstances(prev),
        });
        setBar({
          id: "prim-added",
          actor: "System",
          text: `Added ${kind.replace(/_/g, " ")} · Undo`,
          actions: [...EDIT_ACTIONS],
        });
      }
    },
    [
      applyFillText,
      editingId,
      instances,
      lookup,
      placeWidget,
      project,
      pushUndo,
      startCreate,
      openTempLayout,
      startFind,
      suggestion,
    ],
  );

  const onUndo = useCallback(() => {
    if (!undo) return;
    undo.restore();
    setUndo(null);
    setBar({
      id: "undone",
      actor: "System",
      text: "Last change undone.",
    });
  }, [undo]);

  const sendAssetToStage = useCallback(
    (assetId: string) => {
      const prev = project;
      const asset = project.assets.find((a) => a.id === assetId);
      if (!asset) return;
      setProject({
        ...project,
        composition: [
          ...project.composition,
          {
            id: `place-${assetId}-${project.composition.length + 1}`,
            assetId,
            track: 0,
            startMs: 0,
            endMs: 4000,
          },
        ],
      });
      pushUndo({
        label: `Sent ${asset.label} to stage`,
        restore: () => setProject(prev),
      });
      setBar({
        id: "sent-stage",
        actor: "System",
        text: `${asset.label} on the stage · Undo`,
      });
    },
    [project, pushUndo],
  );

  useEffect(() => {
    const applyDrag = (clientX: number, clientY: number) => {
      const drag = dragRef.current;
      if (!drag) return;
      if (!Number.isFinite(clientX) || !Number.isFinite(clientY)) return;
      const dx = clientX - drag.startX;
      const dy = clientY - drag.startY;
      setInstances((list) =>
        list.map((row) => {
          if (row.id !== drag.id) return row;
          if (drag.mode === "move") {
            return {
              ...row,
              layout: clampLayout({
                ...drag.origin,
                x: drag.origin.x + dx,
                y: drag.origin.y + dy,
              }),
            };
          }
          return {
            ...row,
            layout: clampLayout({
              ...drag.origin,
              w: drag.origin.w + dx,
              h: drag.origin.h + dy,
            }),
          };
        }),
      );
    };
    const finishDrag = () => {
      const drag = dragRef.current;
      if (!drag) return;
      dragRef.current = null;
      setDragging(false);
      const current = instancesRef.current.find((row) => row.id === drag.id);
      const changed =
        current != null &&
        (current.layout.x !== drag.origin.x ||
          current.layout.y !== drag.origin.y ||
          current.layout.w !== drag.origin.w ||
          current.layout.h !== drag.origin.h);
      if (!changed) return;
      const prev = instancesRef.current.map((row) =>
        row.id === drag.id ? { ...row, layout: drag.origin, moving: true, pinned: row.pinned } : row,
      );
      setInstances((list) =>
        list.map((row) =>
          row.id === drag.id
            ? { ...row, pinned: true, moving: false }
            : { ...row, moving: false },
        ),
      );
      pushUndo({
        label: drag.mode === "resize" ? "Resized tool" : "Moved tool",
        restore: () => setInstances(prev),
      });
      setBar({
        id: "placed-user",
        actor: "System",
        text:
          drag.mode === "resize"
            ? "Size set — this tool is pinned · Undo"
            : "Position set — this tool is pinned · Undo",
      });
    };
    const onPointerMove = (event: PointerEvent) => applyDrag(event.clientX, event.clientY);
    const onMouseMove = (event: MouseEvent) => applyDrag(event.clientX, event.clientY);
    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", finishDrag);
    window.addEventListener("mousemove", onMouseMove);
    window.addEventListener("mouseup", finishDrag);
    return () => {
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", finishDrag);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseup", finishDrag);
    };
  }, [pushUndo]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setZoomedId(null);
        closeTempLayout();
        closeSavedPage();
      }
    };
    const onPop = () => {
      closeTempLayout();
      closeSavedPage();
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("popstate", onPop);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("popstate", onPop);
    };
  }, [closeSavedPage, closeTempLayout]);

  const startDrag = (
    event: ReactPointerEvent<HTMLElement> | ReactMouseEvent<HTMLElement>,
    id: string,
    mode: "move" | "resize",
  ) => {
    if ((event.target as HTMLElement).closest("button") && mode === "move") {
      return;
    }
    if (tempLayouts) return;
    const inst = instances.find((row) => row.id === id);
    if (!inst) return;
    event.preventDefault();
    dragRef.current = {
      id,
      mode,
      startX: event.clientX,
      startY: event.clientY,
      origin: inst.layout,
    };
    setDragging(true);
  };

  const pathLabel = zoomedId
    ? `${template.name} / ${lookup(instances.find((row) => row.id === zoomedId)?.widgetId ?? template.primaryWidgetId ?? "lyrics").title}`
    : `${template.name} / ${surface?.title ?? "Page"}`;

  const openSaved = savedPages.find((page) => page.id === openSavedId) ?? null;
  const pageInstances = openSaved ? [...openSaved.instances] : instances;
  const visible = tempLayouts
    ? instances.filter((row) => tempLayouts[row.id])
    : zoomedId
      ? pageInstances.filter((row) => row.id === zoomedId)
      : pageInstances;

  return (
    <div className="workshop-page">
      <header className="chrome">
        <div className="top">
          <div className="mark" aria-hidden>
            M
          </div>
          <nav className="tabs">
            <button
              type="button"
              className={`tab${template.templateId === "home" ? " on" : ""}`}
              onClick={() => goToTemplate("home")}
            >
              Home
            </button>
            {starterTabs.map((tab) => (
              <span key={tab.id} className="tab-wrap">
                <button
                  type="button"
                  className={`tab${template.templateId === tab.id ? " on" : ""}`}
                  onClick={() => goToTemplate(tab.id)}
                  onDoubleClick={() => {
                    setInterview({ kind: "rename-tab", tabId: tab.id });
                    setBar({
                      id: `rename-${tab.id}`,
                      actor: "Agent",
                      text: `What should the ${tab.name} tab be called?`,
                    });
                  }}
                >
                  {tab.name}
                </button>
                <button
                  type="button"
                  className="tab-delete"
                  aria-label={`Delete ${tab.name} tab`}
                  onClick={() => {
                    const next = starterTabs.filter((row) => row.id !== tab.id);
                    setStarterTabs(next);
                    saveStarterTabs(next);
                    if (template.templateId === tab.id) goToTemplate("home");
                  }}
                >
                  ×
                </button>
              </span>
            ))}
            {!template.starter && template.templateId !== "home" && template.templateId !== "blank" ? (
              <button type="button" className="tab on">
                {template.name}
              </button>
            ) : null}
            {template.templateId === "blank" ? (
              <button type="button" className="tab on">
                {template.name}
              </button>
            ) : null}
            <button
              type="button"
              className="tab"
              onClick={() => goToTemplate("blank")}
            >
              +
            </button>
          </nav>
          <div className="who">Agent ready · You</div>
        </div>
        <div className="inside">
          <div className="crumb">{pathLabel}</div>
          <nav className="subs">
            <button type="button" className="sub">
              Project home
            </button>
            <button
              type="button"
              className={`sub${zoomedId || tempLayouts ? "" : " on"}`}
              onClick={() => {
                setZoomedId(null);
                closeTempLayout();
              }}
            >
              {surface?.title ?? "Page"}
            </button>
            {tempLayouts ? (
              <button type="button" className="sub on">
                Temporary layout
              </button>
            ) : null}
            {zoomedId ? (
              <button type="button" className="sub on">
                {lookup(instances.find((row) => row.id === zoomedId)!.widgetId).title}
              </button>
            ) : null}
          </nav>
        </div>
      </header>

      <main className="wrap">
        <div className="head">
          <div>
            <div className="kicker">{template.kicker}</div>
            <h1>{surface?.title ?? "Page"}</h1>
          </div>
          <div className="head-acts">
            <button
              type="button"
              className="btn"
              onClick={() => {
                const name = `${template.name} / ${surface?.title ?? "Page"}`;
                setSavedPages((list) => [
                  ...list,
                  {
                    id: `saved-${list.length + 1}`,
                    name,
                    instances,
                  },
                ]);
                setBar({
                  id: "saved-page",
                  actor: "System",
                  text: `${name} saved as a viewport page.`,
                });
              }}
            >
              Save this page
            </button>
            <button
              type="button"
              className={`btn${linkEditing ? " edit" : ""}`}
              onClick={() => {
                setLinkEditing((on) => !on);
                setLinkFrom(null);
              }}
            >
              Edit Context Links
            </button>
            <button type="button" className="btn pri" onClick={startFind}>
              Add widget
            </button>
          </div>
        </div>
        {project.notes.tutorial ? (
          <div className="tutorial-note">
            <span className="tutorial-mark">Tutorial</span>
            <textarea
              aria-label="Tutorial note"
              value={project.notes.tutorial}
              rows={2}
              onChange={(event) =>
                setProject((current) => ({
                  ...current,
                  notes: { ...current.notes, tutorial: event.target.value },
                }))
              }
            />
            <button
              type="button"
              className="btn"
              onClick={() =>
                setProject((current) => {
                  const notes = { ...current.notes };
                  delete notes.tutorial;
                  return {
                    ...current,
                    notes,
                    tutorialNoteKeys: current.tutorialNoteKeys.filter((key) => key !== "tutorial"),
                  };
                })
              }
            >
              Dismiss tutorial
            </button>
          </div>
        ) : null}
        <div className={`zoomlink-row${template.starter ? " library" : ""}`}>
          {(template.zoomLinks ?? []).map((link) => (
            <button
              key={link.templateId}
              type="button"
              className="zoomlink"
              onClick={() => goToTemplate(link.templateId)}
            >
              <span className="zoomlink-glass">{link.label}</span>
              Open {link.label}
            </button>
          ))}
          {savedPages.map((page) => (
            <button
              key={page.id}
              type="button"
              className="zoomlink"
              onClick={() => openSavedPage(page.id)}
            >
              <span className="zoomlink-glass">{page.name}</span>
              Open {page.name}
            </button>
          ))}
        </div>
        <div className={`canvas-stack${tempLayouts ? " temp-open" : ""}`}>
        {tempLayouts ? (
          <div
            className="canvas canvas-underlay"
            aria-hidden="true"
            data-testid="page-underlay"
            style={{ height: canvasHeightFor(instances) }}
          >
            {instances.map((inst) => (
              <div
                key={inst.id}
                className="tool-shell underlay-shell"
                style={{
                  left: inst.layout.x,
                  top: inst.layout.y,
                  width: inst.layout.w,
                  height: inst.layout.h,
                }}
              >
                <b>{lookup(inst.widgetId).title}</b>
              </div>
            ))}
          </div>
        ) : null}
        <div
          className={`canvas${openSaved ? " saved-page" : ""}${tempLayouts ? " temp-layout" : ""}${template.starter && instances.length === 0 ? " starter-library" : ""}${zoomMotion === "in" ? " zoom-in" : ""}${zoomMotion === "out" ? " zoom-out" : ""}`}
          data-testid="workshop-canvas"
          style={{
            height: tempLayouts
              ? Math.max(
                  320,
                  ...instances
                    .filter((row) => tempLayouts[row.id])
                    .map((row) => tempLayouts[row.id]!.y + tempLayouts[row.id]!.h + 12),
                )
              : template.starter && instances.length === 0
                ? 160
                : canvasHeightFor(instances),
          }}
        >
          <ContextLinks
            links={
              tempLayouts
                ? links.filter((link) => tempLayouts[link.fromId] && tempLayouts[link.toId])
                : links
            }
            instances={
              tempLayouts
                ? instances
                    .filter((row) => tempLayouts[row.id])
                    .map((row) => ({ ...row, layout: tempLayouts[row.id]! }))
                : instances
            }
            onToggleArrow={(linkId, end) => {
              setLinks((list) =>
                list.map((link) =>
                  link.id === linkId
                    ? end === "from"
                      ? { ...link, fromArrow: !link.fromArrow }
                      : { ...link, toArrow: !link.toArrow }
                    : link,
                ),
              );
            }}
          />
          {visible.map((inst) => {
            const def = lookup(inst.widgetId);
            const layout = tempLayouts?.[inst.id]
              ? tempLayouts[inst.id]!
              : zoomedId === inst.id
                ? zoomedLayout()
                : inst.layout;
            return (
              <ToolShell
                key={inst.id}
                name={def.title}
                purpose={def.purpose}
                pinned={inst.pinned}
                editing={editingId === inst.widgetId}
                moving={inst.moving}
                dragging={dragging}
                zoomed={zoomedId === inst.id}
                minimal={Boolean(inst.shrunk) && zoomedId !== inst.id}
                instanceId={inst.id}
                active={activeId === inst.id}
                suggestion={false}
                mark={inst.mark}
                linkEditing={linkEditing}
                layout={layout}
                primitives={inst.primitives}
                onPinToggle={() => {
                  const prev = instances;
                  const nextPinned = !inst.pinned;
                  const toggled = instances.map((row) =>
                    row.id === inst.id ? { ...row, pinned: nextPinned } : row,
                  );
                  setInstances(nextPinned ? toggled : layoutUnpinned(toggled));
                  pushUndo({
                    label: inst.pinned ? "Unpinned tool" : "Pinned tool",
                    restore: () => setInstances(prev),
                  });
                  if (inst.pinned) {
                    setBar({
                      id: "unpinned",
                      actor: "System",
                      text: "Position and size handed back to the Agent · Undo",
                    });
                  }
                }}
                onMove={() => {
                  setInstances((list) =>
                    list.map((row) =>
                      row.id === inst.id
                        ? { ...row, moving: !row.moving }
                        : { ...row, moving: false },
                    ),
                  );
                  setBar({
                    id: "move",
                    actor: "System",
                    text: inst.moving
                      ? "Move locked again."
                      : "Move unlocked — drag the header to move, drag the corner to resize.",
                  });
                }}
                onEdit={() => {
                  setEditingId((cur) =>
                    cur === inst.widgetId ? null : inst.widgetId,
                  );
                  if (editingId !== inst.widgetId) {
                    setBar(
                      editBar(
                        inst.widgetId,
                        `Editing ${def.title}. Primitives show on the tool — tell me what to add or change.`,
                      ),
                    );
                  } else {
                    setBar(null);
                  }
                }}
                onDismiss={() => {
                  if (inst.role === "primary") {
                    setBar({
                      id: "no-dismiss-primary",
                      actor: "System",
                      text: template.primaryKeepMessage,
                      actions: [{ id: "ack", label: "OK" }],
                    });
                    return;
                  }
                  const prev = instances;
                  setInstances((list) => list.filter((row) => row.id !== inst.id));
                  if (editingId === inst.widgetId) setEditingId(null);
                  if (zoomedId === inst.id) setZoomedId(null);
                  pushUndo({
                    label: `${def.title} removed`,
                    restore: () => setInstances(prev),
                  });
                  setBar({
                    id: `dismiss-${inst.widgetId}`,
                    actor: "System",
                    text: `${def.title} removed · Undo`,
                  });
                }}
                onConfigurePrimitive={(id) => {
                  setInterview({
                    kind: "configure",
                    instanceId: inst.id,
                    primitiveId: id,
                  });
                  setBar({
                    id: `cfg-${id}`,
                    actor: "Agent",
                    text: "Which project data should this primitive use?",
                  });
                }}
                onRemovePrimitive={(id) => {
                  const prev = instances;
                  setInstances((list) =>
                    list.map((row) =>
                      row.id === inst.id
                        ? {
                            ...row,
                            primitives: row.primitives.filter((p) => p.id !== id),
                          }
                        : row,
                    ),
                  );
                  pushUndo({
                    label: "Removed primitive",
                    restore: () => setInstances(prev),
                  });
                  setBar({
                    id: "rm-prim",
                    actor: "System",
                    text: "Primitive removed · Undo",
                    actions: [...EDIT_ACTIONS],
                  });
                }}
                onAddPrimitive={() => {
                  setBar({
                    id: "add-prim",
                    actor: "Agent",
                    text: "Add a primitive?",
                    actions: [
                      { id: "add-prim:item_list", label: "Item list" },
                      { id: "add-prim:prompt_field", label: "Prompt field" },
                      { id: "add-prim:timeline", label: "Timeline" },
                      { id: "cancel", label: "Cancel" },
                    ],
                  });
                }}
                onZoom={() => setZoomedId(inst.id)}
                onSelect={() => selectWidget(inst.id)}
                onShrink={() => resizeWidget(inst.id, "shrink", "System")}
                onExpand={() => resizeWidget(inst.id, "grow", "System")}
                onHeaderPointerDown={(event) => startDrag(event, inst.id, "move")}
                onResizePointerDown={(event) => {
                  event.stopPropagation();
                  startDrag(event, inst.id, "resize");
                }}
                onLinkPick={() => {
                  if (!linkFrom) {
                    setLinkFrom(inst.id);
                    return;
                  }
                  if (linkFrom === inst.id) {
                    setLinkFrom(null);
                    return;
                  }
                  setLinks((list) => [
                    ...list,
                    {
                      id: `link-${linkFrom}-${inst.id}-${list.length + 1}`,
                      fromId: linkFrom,
                      toId: inst.id,
                      fromArrow: false,
                      toArrow: false,
                    },
                  ]);
                  setLinkFrom(null);
                }}
                onMark={(mark: ContextMark) => {
                  setInstances((list) =>
                    list.map((row) =>
                      row.id === inst.id ? { ...row, mark } : row,
                    ),
                  );
                }}
              >
                <WidgetFace
                  widgetId={inst.widgetId}
                  primitives={inst.primitives}
                  project={project}
                  onAskFill={() => askFill(inst.id)}
                  onSendToStage={sendAssetToStage}
                  onProject={setProject}
                  onTextChange={(path, value) => {
                    setProject((current) => {
                      if (path === "lyrics" || path.startsWith("lyrics")) {
                        return { ...current, lyrics: value };
                      }
                      if (path === "script" || path.startsWith("script")) {
                        return {
                          ...current,
                          script: value,
                          tutorialNoteKeys: current.tutorialNoteKeys.filter((key) => key !== "script"),
                        };
                      }
                      if (path === "songPrompt") {
                        return { ...current, songPrompt: value };
                      }
                      return {
                        ...current,
                        notes: { ...current.notes, [path]: value },
                        tutorialNoteKeys: current.tutorialNoteKeys.filter((key) => key !== path),
                      };
                    });
                  }}
                  onUnavailable={(reason) => {
                    setBar({
                      id: "cannot-run",
                      actor: "System",
                      text: reason,
                      actions: [{ id: "ack", label: "OK" }],
                    });
                  }}
                />
              </ToolShell>
            );
          })}
          {suggestion ? (
            <div
              className="tool-shell suggestion"
              style={{
                left: suggestion.layout.x,
                top: suggestion.layout.y,
                width: suggestion.layout.w,
                height: suggestion.layout.h,
              }}
            >
              <header className="tool-hd">
                <b>{suggestion.title}</b>
                <div className="acts">
                  <button
                    type="button"
                    className="btn pri"
                    onClick={() => placeWidget(suggestion.widgetId, true)}
                  >
                    Pin
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      setSuggestion(null);
                      setIgnoredVisits(0);
                      startFind();
                    }}
                  >
                    Not this
                  </button>
                </div>
                <div className="kicker">Suggested · {suggestion.purpose}</div>
              </header>
              <div className="tool-bd">
                <p className="hint">{suggestion.purpose}</p>
              </div>
            </div>
          ) : null}
        </div>
        </div>
      </main>

      <AgentBar
        message={bar}
        undoLabel={undo?.label ?? null}
        onAction={onBarAction}
        onUndo={onUndo}
        onSend={onSend}
        contextPct={38}
        pathLabel={pathLabel}
      />
    </div>
  );
}
