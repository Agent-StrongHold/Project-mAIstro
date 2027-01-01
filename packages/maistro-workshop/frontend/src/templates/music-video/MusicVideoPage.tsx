import { useCallback, useMemo, useState } from "react";
import { AgentBar } from "../../chrome/AgentBar";
import { ToolShell } from "../../chrome/ToolShell";
import {
  EmptyAsk,
  ImageGrid,
  ItemList,
  LongText,
  MediaTransport,
  SpendTable,
  Timeline,
  capabilityStatus,
  type PrimitiveSpec,
} from "../../primitives";
import type { BarAction, BarMessage, UndoEntry } from "../../state/types";
import { CompositorFace } from "./CompositorFace";
import { emptyMusicVideoProject } from "./projectModel";
import { toolHasContent } from "./toolContent";
import {
  musicVideoTools,
  type MusicVideoToolDef,
  type MusicVideoToolId,
} from "./tools";

type ToolRuntime = {
  readonly def: MusicVideoToolDef;
  readonly pinned: boolean;
  readonly moving: boolean;
  readonly primitives: PrimitiveSpec[];
  readonly layout: MusicVideoToolDef["layout"];
};

function initialRuntime(projectId: string): ToolRuntime[] {
  return musicVideoTools(projectId).map((def) => ({
    def,
    pinned: false,
    moving: false,
    primitives: [...def.primitives],
    layout: def.layout,
  }));
}

export function MusicVideoPage() {
  const [project, setProject] = useState(() => emptyMusicVideoProject());
  const [tools, setTools] = useState<ToolRuntime[]>(() =>
    initialRuntime(project.id),
  );
  const initialEdit = useMemo(() => {
    if (typeof window === "undefined") return null;
    const raw = new URLSearchParams(window.location.search).get("edit");
    const ids = musicVideoTools("x").map((t) => t.id);
    return raw && (ids as string[]).includes(raw)
      ? (raw as MusicVideoToolId)
      : null;
  }, []);
  const [editingId, setEditingId] = useState<MusicVideoToolId | null>(initialEdit);
  const [pendingFillId, setPendingFillId] = useState<MusicVideoToolId | null>(null);
  const [bar, setBar] = useState<BarMessage | null>(() =>
    initialEdit
      ? {
          id: `edit-${initialEdit}`,
          actor: "Agent",
          text: `Editing ${initialEdit.replace(/_/g, " ")}. Primitives show on the tool — tell me what to add or change.`,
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

  const setBarMessage = useCallback((msg: BarMessage | null) => {
    setBar(msg);
  }, []);

  /** R33/R34: fill interview in the bar. Unavailable backends only after the user tries. */
  const askFill = useCallback(
    (tool: MusicVideoToolDef) => {
      setPendingFillId(tool.id);
      const generatorActions =
        tool.generator != null
          ? [
              {
                id: `try-gen:${tool.generator}`,
                label:
                  tool.generator === "song_gen"
                    ? "Generate song"
                    : tool.generator === "clip_gen"
                      ? "Generate clip"
                      : tool.generator === "lip_sync"
                        ? "Run lip-sync"
                        : tool.generator === "render_export"
                          ? "Start render"
                          : "Run generator",
                kind: "primary" as const,
              },
            ]
          : [];
      const uploadAction =
        tool.id === "inspiration"
          ? [{ id: "try-upload", label: "Upload into project", kind: "primary" as const }]
          : [];
      const sendHint =
        tool.role === "support"
          ? " Assets you create land on the compositor’s shelf."
          : "";
      setBarMessage({
        id: `fill-${tool.id}`,
        actor: "Agent",
        text: `Filling ${tool.name}.${sendHint} What should go in it?`,
        actions: [
          ...generatorActions,
          ...uploadAction,
          { id: "from-page", label: "Pull from this page" },
          { id: "describe", label: "I’ll describe it" },
          { id: "cancel", label: "Cancel" },
        ],
      });
    },
    [setBarMessage],
  );

  const onBarAction = useCallback(
    (action: BarAction) => {
      if (
        action.id === "ack" ||
        action.id === "cancel" ||
        action.id === "keep" ||
        action.id === "done"
      ) {
        setPendingFillId(null);
        setBarMessage(null);
        return;
      }
      if (action.id === "try-upload") {
        setBarMessage({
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
        setBarMessage({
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
        setBarMessage({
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
        const prev = tools;
        setTools((list) =>
          list.map((t) =>
            t.def.id === editingId
              ? {
                  ...t,
                  primitives: [
                    ...t.primitives,
                    {
                      id: `${editingId}-${kind}-${t.primitives.length + 1}`,
                      kind: kind as PrimitiveSpec["kind"],
                      label: kind.replace(/_/g, " "),
                      binding: { projectId: project.id, path: "" },
                    },
                  ],
                }
              : t,
          ),
        );
        pushUndo({
          label: `Added ${kind.replace(/_/g, " ")} primitive`,
          restore: () => setTools(prev),
        });
        setBarMessage({
          id: "prim-added",
          actor: "System",
          text: `Added ${kind.replace(/_/g, " ")} · Undo`,
        });
      }
    },
    [editingId, tools, project.id, pushUndo, setBarMessage, pendingFillId],
  );

  const onUndo = useCallback(() => {
    if (!undo) return;
    undo.restore();
    setUndo(null);
    setBarMessage({
      id: "undone",
      actor: "System",
      text: "Last change undone.",
    });
  }, [undo, setBarMessage]);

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
      setBarMessage({
        id: "sent-stage",
        actor: "System",
        text: `${asset.label} on the stage · Undo`,
      });
    },
    [project, pushUndo, setBarMessage],
  );

  const visibleTools = useMemo(() => tools, [tools]);

  /** Faces show real content only; empty → one Ask (R32). Failures stay in the bar (R35). */
  function renderBody(tool: ToolRuntime) {
    const { def } = tool;
    const ask = () => askFill(def);

    if (def.id === "compositor") {
      return (
        <CompositorFace
          project={project}
          onAskFill={ask}
          onSendToStage={sendAssetToStage}
        />
      );
    }

    if (!toolHasContent(def.id, project)) {
      return <EmptyAsk onAsk={ask} />;
    }

    switch (def.id) {
      case "inspiration":
        return (
          <ImageGrid
            urls={project.assets
              .filter((a) => a.kind === "still" && a.url)
              .map((a) => a.url!)}
            onAskFill={ask}
          />
        );
      case "script":
        return <LongText value={project.script} onAskFill={ask} />;
      case "lyrics":
        return (
          <div className="stack">
            {project.lyrics.trim() ? (
              <LongText value={project.lyrics} onAskFill={ask} />
            ) : null}
            {project.sections.length > 0 ? (
              <ItemList
                rows={project.sections.map((s) => ({
                  id: s.id,
                  label: s.label,
                  detail: s.kind,
                }))}
                onAskFill={ask}
              />
            ) : null}
          </div>
        );
      case "song_gen":
        return <MediaTransport label="Song on shelf" />;
      case "shot_list":
        return (
          <ItemList
            rows={project.shots.map((s) => ({ id: s.id, label: s.label }))}
            onAskFill={ask}
          />
        );
      case "clip_gen":
        return <MediaTransport label="Clip on shelf" />;
      case "storyboard":
        return (
          <ImageGrid
            urls={project.assets
              .filter(
                (a) =>
                  a.kind === "still" &&
                  a.sourceToolId === "storyboard" &&
                  a.url,
              )
              .map((a) => a.url!)}
            onAskFill={ask}
          />
        );
      case "look_board":
        return (
          <ImageGrid
            urls={project.assets
              .filter((a) => a.kind === "look" && a.url)
              .map((a) => a.url!)}
            onAskFill={ask}
          />
        );
      case "lip_sync":
        return <MediaTransport label="Aligned clip on shelf" />;
      case "beat_markers":
        return (
          <Timeline
            markers={project.sections.map((s) => ({
              id: s.id,
              label: s.label,
              startMs: s.startMs,
              endMs: s.endMs,
            }))}
            onAskFill={ask}
          />
        );
      case "render_queue":
        return <EmptyAsk onAsk={ask} />;
      case "cost_tracker":
        return <SpendTable rows={project.spend} onAskFill={ask} />;
      default:
        return <EmptyAsk onAsk={ask} />;
    }
  }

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
              Music video
            </button>
            <button type="button" className="tab">
              +
            </button>
          </nav>
          <div className="who">Agent ready · You</div>
        </div>
        <div className="inside">
          <div className="crumb">Music video / Cut</div>
          <nav className="subs">
            <button type="button" className="sub">
              Project home
            </button>
            <button type="button" className="sub on">
              Cut
            </button>
          </nav>
        </div>
      </header>

      <main className="wrap">
        <div className="head">
          <div>
            <div className="kicker">
              Template · Music video — compositor is the main stage
            </div>
            <h1>Cut</h1>
          </div>
          <button type="button" className="btn pri">
            Add widget
          </button>
        </div>
        <div className="canvas" data-testid="music-video-canvas">
          {visibleTools.map((tool) => (
            <ToolShell
              key={tool.def.id}
              name={tool.def.name}
              purpose={tool.def.purpose}
              pinned={tool.pinned}
              editing={editingId === tool.def.id}
              moving={tool.moving}
              layout={tool.layout}
              primitives={tool.primitives}
              onPinToggle={() => {
                const prev = tools;
                setTools((list) =>
                  list.map((t) =>
                    t.def.id === tool.def.id ? { ...t, pinned: !t.pinned } : t,
                  ),
                );
                pushUndo({
                  label: tool.pinned ? "Unpinned tool" : "Pinned tool",
                  restore: () => setTools(prev),
                });
              }}
              onMove={() => {
                setTools((list) =>
                  list.map((t) =>
                    t.def.id === tool.def.id
                      ? { ...t, moving: !t.moving }
                      : { ...t, moving: false },
                  ),
                );
                setBarMessage({
                  id: "move",
                  actor: "System",
                  text: tool.moving
                    ? "Move locked again."
                    : "Move unlocked — drag when drag handles land; for now toggle only.",
                });
              }}
              onEdit={() => {
                setEditingId((cur) =>
                  cur === tool.def.id ? null : tool.def.id,
                );
                if (editingId !== tool.def.id) {
                  setBarMessage({
                    id: `edit-${tool.def.id}`,
                    actor: "Agent",
                    text: `Editing ${tool.def.name}. Primitives show on the tool — tell me what to add or change.`,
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
                  setBarMessage(null);
                }
              }}
              onDismiss={() => {
                if (tool.def.role === "primary") {
                  setBarMessage({
                    id: "no-dismiss-primary",
                    actor: "System",
                    text: "Canvas compositor is the main stage — keep it on the page.",
                    actions: [{ id: "ack", label: "OK" }],
                  });
                  return;
                }
                const prev = tools;
                setTools((list) =>
                  list.filter((t) => t.def.id !== tool.def.id),
                );
                if (editingId === tool.def.id) setEditingId(null);
                pushUndo({
                  label: `${tool.def.name} removed`,
                  restore: () => setTools(prev),
                });
                setBarMessage({
                  id: `dismiss-${tool.def.id}`,
                  actor: "System",
                  text: `${tool.def.name} removed · Undo`,
                });
              }}
              onConfigurePrimitive={(id) => {
                setBarMessage({
                  id: `cfg-${id}`,
                  actor: "Agent",
                  text: `Configure primitive ${id} — bindings will interview one field at a time.`,
                  actions: [{ id: "ack", label: "OK" }],
                });
              }}
              onRemovePrimitive={(id) => {
                const prev = tools;
                setTools((list) =>
                  list.map((t) =>
                    t.def.id === tool.def.id
                      ? {
                          ...t,
                          primitives: t.primitives.filter((p) => p.id !== id),
                        }
                      : t,
                  ),
                );
                pushUndo({
                  label: "Removed primitive",
                  restore: () => setTools(prev),
                });
                setBarMessage({
                  id: `rm-${id}`,
                  actor: "System",
                  text: "Primitive removed · Undo",
                });
              }}
              onAddPrimitive={() => {
                setBarMessage({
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
              {renderBody(tool)}
            </ToolShell>
          ))}
        </div>
      </main>

      <AgentBar
        message={bar}
        undoLabel={undo?.label ?? null}
        onAction={onBarAction}
        onUndo={onUndo}
        contextPct={38}
        pathLabel="Music video / Cut"
      />
    </div>
  );
}
