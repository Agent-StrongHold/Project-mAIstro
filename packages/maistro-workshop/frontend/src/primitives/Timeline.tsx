import { EmptyAsk } from "./EmptyAsk";

export type TimelineMarker = {
  readonly id: string;
  readonly label: string;
  readonly startMs: number;
  readonly endMs: number;
};

type Props = {
  readonly markers: readonly TimelineMarker[];
  readonly onAskFill: () => void;
};

export function Timeline({ markers, onAskFill }: Props) {
  if (markers.length === 0) {
    return <EmptyAsk onAsk={onAskFill} label="No sections or beats yet." />;
  }
  return (
    <div className="primitive-timeline" role="list">
      {markers.map((m) => (
        <div key={m.id} className="timeline-marker" role="listitem">
          <span className="lab">{m.label}</span>
          <span className="meta">
            {(m.startMs / 1000).toFixed(1)}s – {(m.endMs / 1000).toFixed(1)}s
          </span>
        </div>
      ))}
    </div>
  );
}
