type Props = {
  readonly label?: string;
  readonly onPick?: () => void;
};

export function FilePicker({ label = "Browse", onPick }: Props) {
  return (
    <div className="primitive-file-picker">
      <button type="button" className="btn" onClick={onPick}>
        {label}
      </button>
    </div>
  );
}
