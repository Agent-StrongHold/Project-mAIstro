import { EmptyAsk, ImagePreview, ItemList, Timeline } from "../primitives";
import type { MusicVideoProject, ProjectAsset } from "./musicVideoProject";
import { compositorShelfAssets } from "./musicVideoProject";
import { widgetHasContent } from "./toolContent";

type Props = {
  readonly project: MusicVideoProject;
  readonly onAskFill: () => void;
  readonly onSendToStage?: (assetId: string) => void;
  readonly showStage?: boolean;
  readonly showTimeline?: boolean;
  readonly showShelf?: boolean;
  readonly showRegion?: boolean;
};

/**
 * Canvas compositor widget face: stage, timeline, region, and asset shelf.
 * Edit can hide a part by removing its primitive.
 */
export function CompositorFace({
  project,
  onAskFill,
  onSendToStage,
  showStage = true,
  showTimeline = true,
  showShelf = true,
  showRegion = true,
}: Props) {
  const shelf = compositorShelfAssets(project);
  const stageUrl =
    project.assets.find((asset) => asset.url && project.composition.some((p) => p.assetId === asset.id))
      ?.url ?? null;

  return (
    <div className="compositor-face">
      {showStage ? (
        <div className="compositor-stage" data-testid="compositor-stage">
          <ImagePreview label="Stage" src={stageUrl} />
          {project.composition.length > 0 ? (
            <ul className="composition-list">
              {project.composition.map((p) => {
                const asset = shelf.find((a) => a.id === p.assetId);
                return (
                  <li key={p.id}>
                    <span>{asset?.label ?? p.assetId}</span>
                    <span className="meta">
                      track {p.track} · {(p.startMs / 1000).toFixed(1)}s–
                      {(p.endMs / 1000).toFixed(1)}s
                    </span>
                  </li>
                );
              })}
            </ul>
          ) : null}
        </div>
      ) : null}
      {showTimeline ? (
        <Timeline
          label="Edit timeline"
          markers={project.composition.map((p) => ({
            id: p.id,
            label: shelf.find((a) => a.id === p.assetId)?.label ?? p.assetId,
            startMs: p.startMs,
            endMs: p.endMs,
          }))}
        />
      ) : null}
      {showRegion ? <ImagePreview label="Region / crop" src={null} /> : null}
      {showShelf ? (
        <div className="asset-shelf" data-testid="asset-shelf">
          <ItemList
            label="Asset shelf"
            rows={shelf.map((asset) => ({
              id: asset.id,
              label: asset.label,
              detail: asset.kind,
            }))}
          />
          {shelf.map((asset) => (
            <ShelfItem
              key={asset.id}
              asset={asset}
              onSend={() => onSendToStage?.(asset.id)}
            />
          ))}
        </div>
      ) : null}
      {!widgetHasContent("canvas-compositor", project) ? (
        <EmptyAsk
          onAsk={onAskFill}
          label="Nothing on the stage yet. Supporting tools create assets for this shelf."
        />
      ) : null}
    </div>
  );
}

function ShelfItem({
  asset,
  onSend,
}: {
  readonly asset: ProjectAsset;
  readonly onSend: () => void;
}) {
  return (
    <div className="shelf-item">
      <div>
        <div className="lab">{asset.label}</div>
        <div className="meta">
          {asset.kind} · from {asset.sourceToolId}
        </div>
      </div>
      <button type="button" className="btn" onClick={onSend}>
        Send to stage
      </button>
    </div>
  );
}
