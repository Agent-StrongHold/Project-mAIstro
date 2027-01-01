type Props = {
  readonly label?: string;
  readonly onPick?: () => void;
  readonly disabledReason?: string;
};

export function FilePicker({
  label = "Choose project file",
  onPick,
  disabledReason,
}: Props) {
  return (
    <div className="primitive-file-picker">
      <button
        type="button"
        className="btn"
        disabled={Boolean(disabledReason)}
        title={disabledReason}
        onClick={onPick}
      >
        {label}
      </button>
      {disabledReason ? <p className="hint unavailable">{disabledReason}</p> : null}
    </div>
  );
}
