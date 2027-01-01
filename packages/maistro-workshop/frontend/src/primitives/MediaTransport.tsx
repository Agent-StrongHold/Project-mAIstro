type Props = {
  readonly label?: string;
  readonly disabledReason?: string;
};

export function MediaTransport({
  label = "00:00 / 00:00",
  disabledReason,
}: Props) {
  return (
    <div className="primitive-transport">
      <button type="button" className="btn" disabled={Boolean(disabledReason)} title={disabledReason}>
        Play
      </button>
      <span>{label}</span>
      {disabledReason ? <p className="hint unavailable">{disabledReason}</p> : null}
    </div>
  );
}
