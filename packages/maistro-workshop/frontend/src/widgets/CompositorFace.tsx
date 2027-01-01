import { EmptyAsk } from "../primitives";
import type { MusicVideoProject, ProjectAsset } from "./musicVideoProject";
import { compositorShelfAssets } from "./musicVideoProject";

type Props = {
  readonly project: MusicVideoProject;
  readonly onAskFill: () => void;
  readonly onSendToStage?: (assetId: string) => void;
  readonly showStage?: boolean;
  readonly showShelf?: boolean;
};

/**
 * Canvas compositor widget face: stage + shared asset shelf.
 * Edit can hide a part by removing its primitive.
 */
export function CompositorFace({
  project,
  onAskFill,
  onSendToStage,
  showStage = true,
  showShelf = true,
}: Props) {
  const shelf = compositorShelfAssets(project);

  return (
    <div className="compositor-face">
      {showStage ? (
        <div className="compositor-stage" data-testid="compositor-stage">
          {project.composition.length === 0 ? (
            <EmptyAsk
              onAsk={onAskFill}
              label="Nothing on the stage yet. Supporting tools create assets for this shelf."
            />
          ) : (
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
          )}
        </div>
      ) : null}
      {showShelf ? (
        <div className="asset-shelf" data-testid="asset-shelf">
          <div className="shelf-label">Asset shelf</div>
          {shelf.length === 0 ? (
            <p className="hint">Empty bin — fill a supporting tool; assets land here.</p>
          ) : (
            <ul className="shelf-list">
              {shelf.map((asset) => (
                <ShelfItem
                  key={asset.id}
                  asset={asset}
                  onSend={() => onSendToStage?.(asset.id)}
                />
              ))}
            </ul>
          )}
        </div>
      ) : showStage ? null : (
        <EmptyAsk onAsk={onAskFill} />
      )}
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
    <li className="shelf-item">
      <div>
        <div className="lab">{asset.label}</div>
        <div className="meta">
          {asset.kind} · from {asset.sourceToolId}
        </div>
      </div>
      <button type="button" className="btn" onClick={onSend}>
        Send to stage
      </button>
    </li>
  );
}
