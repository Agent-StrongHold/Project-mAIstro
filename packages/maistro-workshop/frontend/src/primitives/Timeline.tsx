export type TimelineMarker = {
  readonly id: string;
  readonly label: string;
  readonly startMs: number;
  readonly endMs: number;
};

type Props = {
  readonly label: string;
  readonly markers: readonly TimelineMarker[];
};

export function Timeline({ label, markers }: Props) {
  return (
    <div className="primitive-field">
      <span>{label}</span>
      <div className="primitive-timeline" role="list" aria-label={label}>
        <div className="timeline-track" aria-hidden />
        {markers.map((m) => (
          <div key={m.id} className="timeline-marker" role="listitem">
            <span className="lab">{m.label}</span>
            <span className="meta">
              {(m.startMs / 1000).toFixed(1)}s – {(m.endMs / 1000).toFixed(1)}s
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
