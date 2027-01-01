type Props = {
  readonly label?: string;
  readonly disabledReason?: string;
};

export function Upload({
  label = "Upload into project",
  disabledReason,
}: Props) {
  return (
    <div className="primitive-upload">
      <button type="button" className="btn" disabled={Boolean(disabledReason)} title={disabledReason}>
        {label}
      </button>
      {disabledReason ? <p className="hint unavailable">{disabledReason}</p> : null}
    </div>
  );
}
