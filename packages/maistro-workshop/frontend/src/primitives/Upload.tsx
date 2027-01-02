type Props = {
  readonly label?: string;
  readonly onUpload?: () => void;
};

export function Upload({ label = "Upload", onUpload }: Props) {
  return (
    <div className="primitive-upload">
      <button type="button" className="btn" onClick={onUpload}>
        {label}
      </button>
    </div>
  );
}
