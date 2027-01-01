import { useCallback, useMemo, useState } from "react";
import { AgentBar } from "../chrome/AgentBar";
import { ToolShell } from "../chrome/ToolShell";
import { capabilityStatus, type PrimitiveSpec } from "../primitives";
import type { BarAction, BarMessage, UndoEntry } from "../state/types";
import { requireTemplate } from "../templates/store";
import type { MaterializedInstance } from "../templates/types";
import { requireWidget } from "../widgets/catalog";
import { emptyMusicVideoProject } from "../widgets/musicVideoProject";
import { WidgetFace } from "../widgets/WidgetFace";
import { materializeTemplate } from "./materialize";

type Props = {
  readonly templateId: string;
};

/**
 * One Workshop host. Templates are data; this page renders layout defaults.
 */
export function WorkshopHost({ templateId }: Props) {
  const template = requireTemplate(templateId);
  const surface = template.worksurfaces[0];
  const [project, setProject] = useState(() =>
    emptyMusicVideoProject(template.templateId, template.name),
  );
  const [instances, setInstances] = useState<MaterializedInstance[]>(() =>
    materializeTemplate(template, project.id),
  );
  const initialEdit = useMemo(() => {
    if (typeof window === "undefined") return null;
    const raw = new URLSearchParams(window.location.search).get("edit");
    return raw && instances.some((i) => i.widgetId === raw) ? raw : null;
  }, [instances]);
  const [editingId, setEditingId] = useState<string | null>(initialEdit);
  const [pendingFillId, setPendingFillId] = useState<string | null>(null);
  const [bar, setBar] = useState<BarMessage | null>(() =>
    initialEdit
      ? {
          id: `edit-${initialEdit}`,
          actor: "Agent",
          text: `Editing ${requireWidget(initialEdit).title}. Primitives show on the tool — tell me what to add or change.`,
          actions: [
            { id: "add-prim:item_list", label: "Add item list" },
            { id: "add-prim:long_text", label: "Add long text" },
            { id: "cancel", label: "Done" },
          ],
        }
      : {
          id: "welcome",
          actor: "Agent",
          text: "Canvas compositor is the main stage. Supporting tools create assets for its shelf — ask me to fill one.",
        },
  );
  const [undo, setUndo] = useState<UndoEntry | null>(null);

  const pushUndo = useCallback((entry: UndoEntry) => {
    setUndo(entry);
  }, []);

  const askFill = useCallback((widgetId: string) => {
    const def = requireWidget(widgetId);
    setPendingFillId(widgetId);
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
      widgetId !== template.primaryWidgetId
        ? " Assets you create land on the compositor’s shelf."
        : "";
    setBar({
      id: `fill-${widgetId}`,
      actor: "Agent",
      text: `Filling ${def.title}.${sendHint} What should go in it?`,
      actions: [
        ...generatorActions,
        ...uploadAction,
        { id: "from-page", label: "Pull from this page" },
        { id: "describe", label: "I’ll describe it" },
        { id: "cancel", label: "Cancel" },
      ],
    });
  }, [template.primaryWidgetId]);

  const onBarAction = useCallback(
    (action: BarAction) => {
      if (
        action.id === "ack" ||
        action.id === "cancel" ||
        action.id === "keep" ||
        action.id === "done"
      ) {
        setPendingFillId(null);
        setBar(null);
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
      if (action.id === "from-page" || action.id === "describe") {
        void pendingFillId;
        setBar({
          id: "fill-followup",
          actor: "Agent",
          text: "Got it — I’ll interview one question at a time. Nothing was invented on the page.",
          actions: [{ id: "ack", label: "OK" }],
        });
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
                      kind: kind as PrimitiveSpec["kind"],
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
        });
      }
    },
    [editingId, instances, project.id, pushUndo, pendingFillId],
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

  const pathLabel = `${template.name} / ${surface?.title ?? "Cut"}`;

  return (
    <div className="workshop-page">
      <header className="chrome">
        <div className="top">
          <div className="mark" aria-hidden>
            M
          </div>
          <nav className="tabs">
            <button type="button" className="tab">
              Home
            </button>
            <button type="button" className="tab on">
              {template.name}
            </button>
            <button type="button" className="tab">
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
            <button type="button" className="sub on">
              {surface?.title ?? "Cut"}
            </button>
          </nav>
        </div>
      </header>

      <main className="wrap">
        <div className="head">
          <div>
            <div className="kicker">
              Template · {template.name} — compositor is the main stage
            </div>
            <h1>{surface?.title ?? "Cut"}</h1>
          </div>
          <button type="button" className="btn pri">
            Add widget
          </button>
        </div>
        <div className="canvas" data-testid="workshop-canvas">
          {instances.map((inst) => {
            const def = requireWidget(inst.widgetId);
            return (
              <ToolShell
                key={inst.id}
                name={def.title}
                purpose={def.purpose}
                pinned={inst.pinned}
                editing={editingId === inst.widgetId}
                moving={inst.moving}
                layout={inst.layout}
                primitives={inst.primitives}
                onPinToggle={() => {
                  const prev = instances;
                  setInstances((list) =>
                    list.map((row) =>
                      row.id === inst.id ? { ...row, pinned: !row.pinned } : row,
                    ),
                  );
                  pushUndo({
                    label: inst.pinned ? "Unpinned tool" : "Pinned tool",
                    restore: () => setInstances(prev),
                  });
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
                      : "Move unlocked — drag when drag handles land; for now toggle only.",
                  });
                }}
                onEdit={() => {
                  setEditingId((cur) =>
                    cur === inst.widgetId ? null : inst.widgetId,
                  );
                  if (editingId !== inst.widgetId) {
                    setBar({
                      id: `edit-${inst.widgetId}`,
                      actor: "Agent",
                      text: `Editing ${def.title}. Primitives show on the tool — tell me what to add or change.`,
                      actions: [
                        { id: "add-prim:item_list", label: "Add item list" },
                        { id: "add-prim:long_text", label: "Add long text" },
                        {
                          id: "add-prim:image_preview",
                          label: "Add image preview",
                        },
                        { id: "cancel", label: "Done" },
                      ],
                    });
                  } else {
                    setBar(null);
                  }
                }}
                onDismiss={() => {
                  if (inst.role === "primary") {
                    setBar({
                      id: "no-dismiss-primary",
                      actor: "System",
                      text: "Canvas compositor is the main stage — keep it on the page.",
                      actions: [{ id: "ack", label: "OK" }],
                    });
                    return;
                  }
                  const prev = instances;
                  setInstances((list) => list.filter((row) => row.id !== inst.id));
                  if (editingId === inst.widgetId) setEditingId(null);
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
                  setBar({
                    id: `cfg-${id}`,
                    actor: "Agent",
                    text: `Configure primitive ${id} — bindings will interview one field at a time.`,
                    actions: [{ id: "ack", label: "OK" }],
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
              >
                <WidgetFace
                  widgetId={inst.widgetId}
                  project={project}
                  onAskFill={() => askFill(inst.widgetId)}
                  onSendToStage={sendAssetToStage}
                />
              </ToolShell>
            );
          })}
        </div>
      </main>

      <AgentBar
        message={bar}
        undoLabel={undo?.label ?? null}
        onAction={onBarAction}
        onUndo={onUndo}
        contextPct={38}
        pathLabel={pathLabel}
      />
    </div>
  );
}
