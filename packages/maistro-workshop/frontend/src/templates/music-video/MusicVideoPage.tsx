import { useCallback, useMemo, useState } from "react";
import { AgentBar } from "../../chrome/AgentBar";
import { ToolShell } from "../../chrome/ToolShell";
import {
  AttributeForm,
  EmptyAsk,
  ImageGrid,
  ImagePreview,
  ItemList,
  LongText,
  MediaTransport,
  PromptField,
  SpendTable,
  Timeline,
  Upload,
  capabilityStatus,
  type PrimitiveSpec,
} from "../../primitives";
import type { BarAction, BarMessage, UndoEntry } from "../../state/types";
import { emptyMusicVideoProject } from "./projectModel";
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
};

function initialRuntime(projectId: string): ToolRuntime[] {
  return musicVideoTools(projectId).map((def) => ({
    def,
    pinned: false,
    moving: false,
    primitives: [...def.primitives],
  }));
}

export function MusicVideoPage() {
  const [project] = useState(() => emptyMusicVideoProject());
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
          text: "Music video page is ready. Tools start empty — ask me to fill one, or press Edit to change a tool’s primitives.",
        },
  );
  const [undo, setUndo] = useState<UndoEntry | null>(null);
  const [songPromptDraft, setSongPromptDraft] = useState("");
  const [clipPromptDraft, setClipPromptDraft] = useState("");

  const pushUndo = useCallback((entry: UndoEntry) => {
    setUndo(entry);
  }, []);

  const setBarMessage = useCallback((msg: BarMessage | null) => {
    setBar(msg);
  }, []);

  const askFill = useCallback(
    (tool: MusicVideoToolDef) => {
      if (tool.generator) {
        const status = capabilityStatus(tool.generator);
        if (status.state === "unavailable") {
          setBarMessage({
            id: `cap-${tool.id}`,
            actor: "System",
            text: status.reason,
            actions: [{ id: "ack", label: "OK" }],
          });
          return;
        }
      }
      setBarMessage({
        id: `fill-${tool.id}`,
        actor: "Agent",
        text: `Filling ${tool.name}. What should go in it?`,
        actions: [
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
      if (action.id === "ack" || action.id === "cancel" || action.id === "keep") {
        setBarMessage(null);
        return;
      }
      if (action.id === "from-page" || action.id === "describe") {
        setBarMessage({
          id: "fill-followup",
          actor: "Agent",
          text: "Got it — I’ll interview one question at a time once project data bindings are wired. Nothing was invented on the page.",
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
    [editingId, tools, project.id, pushUndo, setBarMessage],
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

  const visibleTools = useMemo(() => tools, [tools]);

  function renderBody(tool: ToolRuntime) {
    const { def } = tool;
    const ask = () => askFill(def);
    switch (def.id) {
      case "inspiration":
        return (
          <div className="stack">
            <ImageGrid urls={project.refs.filter((r) => r.url).map((r) => r.url!)} onAskFill={ask} />
            <Upload disabledReason="Upload into project isn’t wired yet." />
          </div>
        );
      case "script":
        return <LongText value={project.script} onAskFill={ask} />;
      case "lyrics":
        return (
          <div className="stack">
            <LongText value={project.lyrics} onAskFill={ask} />
            <ItemList
              rows={project.sections.map((s) => ({
                id: s.id,
                label: s.label,
                detail: s.kind,
              }))}
              onAskFill={ask}
            />
          </div>
        );
      case "song_gen": {
        const status = capabilityStatus("song_gen");
        const reason =
          status.state === "unavailable" ? status.reason : undefined;
        return (
          <div className="stack">
            <PromptField
              value={songPromptDraft}
              onChange={setSongPromptDraft}
              onSubmit={() => askFill(def)}
              submitLabel="Generate song"
              disabledReason={reason}
            />
            <AttributeForm fields={[]} onAskFill={ask} />
            <MediaTransport disabledReason={reason} />
          </div>
        );
      }
      case "shot_list":
        return (
          <div className="stack">
            <ItemList
              rows={project.shots.map((s) => ({ id: s.id, label: s.label }))}
              onAskFill={ask}
            />
            <ImagePreview src={null} onAskFill={ask} />
          </div>
        );
      case "clip_gen": {
        const status = capabilityStatus("clip_gen");
        const reason =
          status.state === "unavailable" ? status.reason : undefined;
        return (
          <div className="stack">
            <PromptField
              value={clipPromptDraft}
              onChange={setClipPromptDraft}
              onSubmit={() => askFill(def)}
              submitLabel="Generate clip"
              disabledReason={reason}
            />
            <MediaTransport disabledReason={reason} />
          </div>
        );
      }
      case "compositor":
        return (
          <div className="stack">
            <ImagePreview src={null} onAskFill={ask} />
            <Timeline markers={[]} onAskFill={ask} />
          </div>
        );
      case "storyboard":
        return <ImageGrid urls={[]} onAskFill={ask} />;
      case "look_board":
        return (
          <div className="stack">
            <ImageGrid urls={[]} onAskFill={ask} />
            <AttributeForm fields={[]} onAskFill={ask} />
          </div>
        );
      case "lip_sync": {
        const status = capabilityStatus("lip_sync");
        const reason =
          status.state === "unavailable" ? status.reason : undefined;
        return (
          <div className="stack">
            <MediaTransport disabledReason={reason} />
            <Timeline markers={[]} onAskFill={ask} />
            {reason ? (
              <button type="button" className="btn agent" onClick={() => askFill(def)}>
                Ask about lip-sync
              </button>
            ) : (
              <EmptyAsk onAsk={ask} />
            )}
          </div>
        );
      }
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
      case "render_queue": {
        const status = capabilityStatus("render_export");
        return (
          <div className="stack">
            <ItemList rows={[]} onAskFill={ask} />
            {status.state === "unavailable" ? (
              <p className="hint unavailable">{status.reason}</p>
            ) : null}
          </div>
        );
      }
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
            <div className="kicker">Template · Music video</div>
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
              layout={tool.def.layout}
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
                setEditingId((cur) => (cur === tool.def.id ? null : tool.def.id));
                if (editingId !== tool.def.id) {
                  setBarMessage({
                    id: `edit-${tool.def.id}`,
                    actor: "Agent",
                    text: `Editing ${tool.def.name}. Primitives show on the tool — tell me what to add or change.`,
                    actions: [
                      { id: "add-prim:item_list", label: "Add item list" },
                      { id: "add-prim:long_text", label: "Add long text" },
                      { id: "add-prim:image_preview", label: "Add image preview" },
                      { id: "cancel", label: "Done" },
                    ],
                  });
                } else {
                  setBarMessage(null);
                }
              }}
              onDismiss={() => {
                const prev = tools;
                setTools((list) => list.filter((t) => t.def.id !== tool.def.id));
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
                      ? { ...t, primitives: t.primitives.filter((p) => p.id !== id) }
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
