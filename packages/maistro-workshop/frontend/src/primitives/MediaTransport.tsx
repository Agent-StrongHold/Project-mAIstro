type Props = {
  readonly label?: string;
  readonly onPlay?: () => void;
};

export function MediaTransport({
  label = "00:00 / 00:00",
  onPlay,
}: Props) {
  return (
    <div className="primitive-transport">
      <button type="button" className="btn" onClick={onPlay}>
        Play
      </button>
      <span>{label}</span>
    </div>
  );
}
