type Props = {
  readonly label: string;
  readonly urls: readonly string[];
};

export function ImageGrid({ label, urls }: Props) {
  return (
    <div className="primitive-field">
      <span>{label}</span>
      <div className="primitive-image-grid" aria-label={label}>
        {urls.length === 0 ? (
          <p className="hint">No images yet.</p>
        ) : (
          urls.map((url) => <img key={url} src={url} alt="" />)
        )}
      </div>
    </div>
  );
}
