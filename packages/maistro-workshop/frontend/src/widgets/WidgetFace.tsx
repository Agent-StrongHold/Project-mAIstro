import {
  EmptyAsk,
  ImageGrid,
  ItemList,
  LongText,
  MediaTransport,
  SpendTable,
  Timeline,
} from "../primitives";
import { CompositorFace } from "./CompositorFace";
import type { MusicVideoProject } from "./musicVideoProject";
import { widgetHasContent } from "./toolContent";

type Props = {
  readonly widgetId: string;
  readonly project: MusicVideoProject;
  readonly onAskFill: () => void;
  readonly onSendToStage?: (assetId: string) => void;
};

/** Render a catalog widget from project data. Empty → one Ask (R32). */
export function WidgetFace({
  widgetId,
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
      />
    );
  }

  if (!widgetHasContent(widgetId, project)) {
    return <EmptyAsk onAsk={onAskFill} />;
  }

  switch (widgetId) {
    case "inspiration":
      return (
        <ImageGrid
          urls={project.assets
            .filter((a) => a.kind === "still" && a.url)
            .map((a) => a.url!)}
          onAskFill={onAskFill}
        />
      );
    case "script":
      return <LongText value={project.script} onAskFill={onAskFill} />;
    case "lyrics":
      return (
        <div className="stack">
          {project.lyrics.trim() ? (
            <LongText value={project.lyrics} onAskFill={onAskFill} />
          ) : null}
          {project.sections.length > 0 ? (
            <ItemList
              rows={project.sections.map((s) => ({
                id: s.id,
                label: s.label,
                detail: s.kind,
              }))}
              onAskFill={onAskFill}
            />
          ) : null}
        </div>
      );
    case "song-gen":
      return <MediaTransport label="Song on shelf" />;
    case "shot-list":
      return (
        <ItemList
          rows={project.shots.map((s) => ({ id: s.id, label: s.label }))}
          onAskFill={onAskFill}
        />
      );
    case "clip-gen":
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
          onAskFill={onAskFill}
        />
      );
    case "look-board":
      return (
        <ImageGrid
          urls={project.assets
            .filter((a) => a.kind === "look" && a.url)
            .map((a) => a.url!)}
          onAskFill={onAskFill}
        />
      );
    case "lip-sync":
      return <MediaTransport label="Aligned clip on shelf" />;
    case "beat-markers":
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
    case "render-queue":
      return <EmptyAsk onAsk={onAskFill} />;
    case "cost-tracker":
      return <SpendTable rows={project.spend} onAskFill={onAskFill} />;
    default:
      if (project.notes[widgetId]?.trim()) {
        return <LongText value={project.notes[widgetId]!} onAskFill={onAskFill} />;
      }
      return <EmptyAsk onAsk={onAskFill} />;
  }
}
