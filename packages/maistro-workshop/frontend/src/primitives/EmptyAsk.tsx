type Props = {
  readonly onAsk: () => void;
  readonly label?: string;
};

/** Empty content face — R32: blank + ask Agent; no canned rows. */
export function EmptyAsk({ onAsk, label = "Nothing here yet." }: Props) {
  return (
    <div className="empty-ask">
      <p>{label}</p>
      <button type="button" className="btn agent" onClick={onAsk}>
        Ask Agent to fill this
      </button>
    </div>
  );
}
