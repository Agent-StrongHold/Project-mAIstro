import {
  EmptyAsk,
  ImageGrid,
  ImagePreview,
  ItemList,
  LongText,
  MediaTransport,
  SpendTable,
  Timeline,
  type PrimitiveKind,
} from "../primitives";
import { getWidget } from "./catalog";
import { CompositorFace } from "./CompositorFace";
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
};

function textFor(
  spec: PrimitiveRef,
  widgetId: string,
  project: MusicVideoProject,
): string {
  const path = spec.binding.path;
  if (path === "lyrics" || path.startsWith("lyrics")) return project.lyrics;
  if (path === "script" || path.startsWith("script")) return project.script;
  if (path === "songPrompt") return project.songPrompt;
  const note = project.notes[widgetId] ?? (path ? project.notes[path] : "");
  return note?.trim() ? note : "";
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

function primitiveHasData(
  spec: PrimitiveRef,
  widgetId: string,
  project: MusicVideoProject,
): boolean {
  switch (spec.kind) {
    case "long_text":
      return textFor(spec, widgetId, project).trim().length > 0;
    case "item_list":
      return listRows(spec, widgetId, project).length > 0;
    case "spend_table":
      return project.spend.length > 0;
    case "timeline":
      return project.sections.length > 0 || project.composition.length > 0;
    case "image_grid":
      return imageUrls(spec, widgetId, project).length > 0;
    case "image_preview":
      return (
        project.composition.length > 0 ||
        project.assets.some((a) => Boolean(a.url))
      );
    case "thumbnail_strip":
      return compositorShelfAssets(project).length > 0;
    case "media_transport":
      return project.assets.some(
        (a) => a.kind === "song" || a.kind === "audio" || a.kind === "clip",
      );
    case "prompt_field":
      return project.songPrompt.trim().length > 0;
    default:
      return false;
  }
}

function PrimitiveFace({
  spec,
  widgetId,
  project,
  onAskFill,
}: {
  readonly spec: PrimitiveRef;
  readonly widgetId: string;
  readonly project: MusicVideoProject;
  readonly onAskFill: () => void;
}) {
  switch (spec.kind) {
    case "long_text":
      return (
        <LongText
          value={textFor(spec, widgetId, project)}
          onAskFill={onAskFill}
        />
      );
    case "item_list":
      return (
        <ItemList
          rows={listRows(spec, widgetId, project)}
          onAskFill={onAskFill}
        />
      );
    case "spend_table":
      return <SpendTable rows={project.spend} onAskFill={onAskFill} />;
    case "timeline":
      return (
        <Timeline
          markers={project.sections.map((s) => ({
            id: s.id,
            label: s.label,
            startMs: s.startMs,
            endMs: s.endMs,
          }))}
          onAskFill={onAskFill}
        />
      );
    case "image_grid":
      return (
        <ImageGrid
          urls={imageUrls(spec, widgetId, project)}
          onAskFill={onAskFill}
        />
      );
    case "image_preview": {
      const url =
        project.assets.find((a) => a.url)?.url ?? null;
      return <ImagePreview src={url} onAskFill={onAskFill} />;
    }
    case "media_transport":
      return <MediaTransport label={spec.label} />;
    case "thumbnail_strip":
      return (
        <ItemList
          rows={compositorShelfAssets(project).map((a) => ({
            id: a.id,
            label: a.label,
            detail: a.kind,
          }))}
          onAskFill={onAskFill}
        />
      );
    default:
      return <EmptyAsk onAsk={onAskFill} />;
  }
}

/** Render a catalog widget from its current primitives and project data. Empty → one Ask (R32). */
export function WidgetFace({
  widgetId,
  primitives,
  project,
  onAskFill,
  onSendToStage,
}: Props) {
  if (widgetId === "canvas-compositor") {
    return (
      <CompositorFace
        project={project}
        onAskFill={onAskFill}
        onSendToStage={onSendToStage}
        showStage={primitives.some(
          (p) =>
            p.kind === "image_preview" ||
            p.kind === "image_region" ||
            p.kind === "timeline",
        )}
        showShelf={primitives.some((p) => p.kind === "thumbnail_strip")}
      />
    );
  }

  const catalogIds = new Set(
    getWidget(widgetId)?.primitives.map((p) => p.id) ?? primitives.map((p) => p.id),
  );
  const fromCatalog = (spec: PrimitiveRef) =>
    catalogIds.has(spec.id) ||
    [...catalogIds].some((id) => spec.id.includes(id));
  const userAdded = primitives.some((spec) => !fromCatalog(spec));
  if (!widgetHasContent(widgetId, project) && !userAdded) {
    return <EmptyAsk onAsk={onAskFill} />;
  }

  const visible = primitives.filter(
    (spec) =>
      primitiveHasData(spec, widgetId, project) || !fromCatalog(spec),
  );

  if (visible.length === 0) {
    return <EmptyAsk onAsk={onAskFill} />;
  }

  if (visible.length === 1) {
    return (
      <PrimitiveFace
        spec={visible[0]!}
        widgetId={widgetId}
        project={project}
        onAskFill={onAskFill}
      />
    );
  }

  return (
    <div className="stack">
      {visible.map((spec) => (
        <PrimitiveFace
          key={spec.id}
          spec={spec}
          widgetId={widgetId}
          project={project}
          onAskFill={onAskFill}
        />
      ))}
    </div>
  );
}
