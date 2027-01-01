import { EmptyAsk } from "./EmptyAsk";

type Props = {
  readonly src: string | null;
  readonly alt?: string;
  readonly onAskFill: () => void;
};

export function ImagePreview({ src, alt = "Preview", onAskFill }: Props) {
  if (!src) {
    return <EmptyAsk onAsk={onAskFill} label="No image yet." />;
  }
  return (
    <figure className="primitive-image-preview">
      <img src={src} alt={alt} />
    </figure>
  );
}
