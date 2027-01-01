type Props = {
  readonly label: string;
  readonly src: string | null;
  readonly alt?: string;
};

export function ImagePreview({ label, src, alt = "Preview" }: Props) {
  return (
    <div className="primitive-field">
      <span>{label}</span>
      <figure className="primitive-image-preview" aria-label={label}>
        {src ? <img src={src} alt={alt} /> : <div className="preview-empty" />}
      </figure>
    </div>
  );
}
