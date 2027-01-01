import { EmptyAsk } from "./EmptyAsk";

type Props = {
  readonly urls: readonly string[];
  readonly onAskFill: () => void;
};

export function ImageGrid({ urls, onAskFill }: Props) {
  if (urls.length === 0) {
    return <EmptyAsk onAsk={onAskFill} label="No references yet." />;
  }
  return (
    <div className="primitive-image-grid">
      {urls.map((url) => (
        <img key={url} src={url} alt="" />
      ))}
    </div>
  );
}
