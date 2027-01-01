import {
  ActionButtons,
  AttributeForm,
  EmptyAsk,
  FilePicker,
  ImageGrid,
  ImagePreview,
  ItemList,
  LongText,
  MediaTransport,
  ProgressRow,
  PromptField,
  SpendTable,
  Timeline,
  Upload,
  type PrimitiveKind,
} from "../primitives";
import { CompositorFace } from "./CompositorFace";
import { LyricsPlanner } from "./LyricsPlanner";
import type { MusicVideoProject } from "./musicVideoProject";
import { compositorShelfAssets } from "./musicVideoProject";
import { widgetHasContent } from "./toolContent";

type PrimitiveRef = {
  readonly id: string;
  readonly kind: PrimitiveKind;
  readonly label: string;
  readonly binding: { readonly projectId: string; readonly path: string };
};

type Props = {
  readonly widgetId: string;
  readonly primitives: readonly PrimitiveRef[];
  readonly project: MusicVideoProject;
  readonly onAskFill: () => void;
  readonly onSendToStage?: (assetId: string) => void;
  readonly onTextChange?: (path: string, value: string) => void;
  readonly onProject?: (next: MusicVideoProject) => void;
  readonly onUnavailable?: (reason: string) => void;
};

function textFor(
  spec: PrimitiveRef,
  widgetId: string,
  project: MusicVideoProject,
): string {
  const path = spec.binding.path;
  if (path === "lyrics" || path.startsWith("lyrics")) return project.lyrics;
  if (path === "script" || path.startsWith("script")) return project.script;
  if (path === "songPrompt" || path === "clips.prompt") {
    return path === "songPrompt" ? project.songPrompt : (project.notes[path] ?? "");
  }
  const note = project.notes[path] ?? project.notes[widgetId] ?? "";
  return note;
}

function listRows(
  spec: PrimitiveRef,
  widgetId: string,
  project: MusicVideoProject,
): { id: string; label: string; detail?: string }[] {
  const path = spec.binding.path;
  if (path === "shots" || path.startsWith("shots")) {
    return project.shots.map((s) => ({ id: s.id, label: s.label }));
  }
  if (path === "render.jobs") return [];
  if (
    path === "sections" ||
    path.startsWith("sections") ||
    path === "storyboard" ||
    widgetId === "lyrics" ||
    widgetId === "script" ||
    widgetId === "beat-markers"
  ) {
    return project.sections.map((s) => ({
      id: s.id,
      label: s.label,
      detail: s.kind,
    }));
  }
  return [];
}

function imageUrls(
  spec: PrimitiveRef,
  widgetId: string,
  project: MusicVideoProject,
): string[] {
  const path = spec.binding.path;
  if (widgetId === "storyboard" || path.startsWith("storyboard")) {
    return project.assets
      .filter(
        (a) => a.kind === "still" && a.sourceToolId === "storyboard" && a.url,
      )
      .map((a) => a.url!);
  }
  if (widgetId === "look-board" || path.startsWith("refs.looks") || path === "looks") {
    return project.assets
      .filter((a) => a.kind === "look" && a.url)
      .map((a) => a.url!);
  }
  return project.assets
    .filter((a) => a.kind === "still" && a.url)
    .map((a) => a.url!);
}

function attrFields(
  spec: PrimitiveRef,
  project: MusicVideoProject,
): { key: string; label: string; value: string }[] {
  if (spec.binding.path === "song.attrs") {
    return ["Style", "Tempo", "Voice"].map((label) => {
      const key = `song.attrs.${label.toLowerCase()}`;
      return { key, label, value: project.notes[key] ?? "" };
    });
  }
  if (spec.binding.path === "looks") {
    return ["Character", "Wardrobe", "Palette"].map((label) => {
      const key = `looks.${label.toLowerCase()}`;
      return { key, label, value: project.notes[key] ?? "" };
    });
  }
  return [];
}

function PrimitiveFace({
  spec,
  widgetId,
  project,
  onTextChange,
  onUnavailable,
}: {
  readonly spec: PrimitiveRef;
  readonly widgetId: string;
  readonly project: MusicVideoProject;
  readonly onTextChange?: (path: string, value: string) => void;
  readonly onUnavailable?: (reason: string) => void;
}) {
  const cannotRun = (what: string) =>
    onUnavailable?.(`Can't run this yet — ${what} is not wired.`);

  switch (spec.kind) {
    case "long_text":
      return (
        <LongText
          label={spec.label}
          value={textFor(spec, widgetId, project)}
          onChange={(value) => onTextChange?.(spec.binding.path || widgetId, value)}
        />
      );
    case "item_list":
    case "thumbnail_strip":
      return (
        <ItemList
          label={spec.label}
          rows={
            spec.kind === "thumbnail_strip"
              ? compositorShelfAssets(project).map((a) => ({
                  id: a.id,
                  label: a.label,
                  detail: a.kind,
                }))
              : listRows(spec, widgetId, project)
          }
        />
      );
    case "spend_table":
      return <SpendTable label={spec.label} rows={project.spend} />;
    case "timeline":
      return (
        <Timeline
          label={spec.label}
          markers={project.sections.map((s) => ({
            id: s.id,
            label: s.label,
            startMs: s.startMs,
            endMs: s.endMs,
          }))}
        />
      );
    case "image_grid":
      return <ImageGrid label={spec.label} urls={imageUrls(spec, widgetId, project)} />;
    case "image_preview":
    case "image_region":
      return (
        <ImagePreview
          label={spec.label}
          src={project.assets.find((a) => a.url)?.url ?? null}
        />
      );
    case "media_transport":
    case "audio_strip":
      return (
        <MediaTransport
          label={spec.label}
          onPlay={() => cannotRun("playback")}
        />
      );
    case "prompt_field":
      return (
        <PromptField
          label={spec.label}
          value={textFor(spec, widgetId, project)}
          onChange={(value) => onTextChange?.(spec.binding.path || widgetId, value)}
          onSubmit={() => cannotRun("the generator")}
        />
      );
    case "attribute_form":
      return (
        <AttributeForm
          label={spec.label}
          fields={attrFields(spec, project)}
          onChange={(key, value) => onTextChange?.(key, value)}
        />
      );
    case "upload":
      return <Upload label={spec.label === "Upload" ? "Upload" : spec.label} onUpload={() => cannotRun("upload")} />;
    case "file_picker":
      return <FilePicker label="Browse" onPick={() => cannotRun("file browse")} />;
    case "progress_row":
      return <ProgressRow label={spec.label} />;
    case "action_buttons":
      return (
        <ActionButtons
          label={spec.label}
          actions={["Add spend"]}
          onAction={() => cannotRun("spend entry")}
        />
      );
    default:
      return <EmptyAsk onAsk={() => undefined} />;
  }
}

/** Render a catalog widget from its current primitives and project data. */
export function WidgetFace({
  widgetId,
  primitives,
  project,
  onAskFill,
  onSendToStage,
  onTextChange,
  onProject,
  onUnavailable,
}: Props) {
  if (widgetId === "lyrics") {
    const plannerPrimitive = (id: string) =>
      id.includes("lyrics-parts") ||
      id.includes("lyrics-text") ||
      id.includes("lyrics-order") ||
      id.includes("lyrics-sections");
    return (
      <div className="stack">
        <LyricsPlanner
          project={project}
          showParts={primitives.some(
            (p) => p.id.includes("lyrics-parts") || p.id.includes("lyrics-text"),
          )}
          showOrder={primitives.some(
            (p) => p.id.includes("lyrics-order") || p.id.includes("lyrics-sections"),
          )}
          onAskFill={onAskFill}
          onProject={(next) => onProject?.(next)}
        />
        {primitives
          .filter((spec) => !plannerPrimitive(spec.id))
          .map((spec) => (
            <PrimitiveFace
              key={spec.id}
              spec={spec}
              widgetId={widgetId}
              project={project}
              onTextChange={onTextChange}
              onUnavailable={onUnavailable}
            />
          ))}
      </div>
    );
  }

  if (widgetId === "canvas-compositor") {
    return (
      <CompositorFace
        project={project}
        onAskFill={onAskFill}
        onSendToStage={onSendToStage}
        showStage={primitives.some(
          (p) => p.kind === "image_preview" || p.kind === "image_region",
        )}
        showTimeline={primitives.some((p) => p.kind === "timeline")}
        showShelf={primitives.some((p) => p.kind === "thumbnail_strip")}
        showRegion={primitives.some((p) => p.kind === "image_region")}
      />
    );
  }

  const empty = !widgetHasContent(widgetId, project);

  return (
    <div className="stack">
      {primitives.map((spec) => (
        <PrimitiveFace
          key={spec.id}
          spec={spec}
          widgetId={widgetId}
          project={project}
          onTextChange={onTextChange}
          onUnavailable={onUnavailable}
        />
      ))}
      {empty ? <EmptyAsk onAsk={onAskFill} /> : null}
    </div>
  );
}
