import type { ReactNode } from "react";
import { DashedPrimitiveSlot, type PrimitiveSpec } from "../primitives";

type Props = {
  readonly name: string;
  readonly purpose: string;
  readonly pinned: boolean;
  readonly editing: boolean;
  readonly moving: boolean;
  readonly layout: { x: number; y: number; w: number; h: number };
  readonly primitives: readonly PrimitiveSpec[];
  readonly children: ReactNode;
  readonly onPinToggle: () => void;
  readonly onMove: () => void;
  readonly onEdit: () => void;
  readonly onDismiss: () => void;
  readonly onConfigurePrimitive: (id: string) => void;
  readonly onRemovePrimitive: (id: string) => void;
  readonly onAddPrimitive: () => void;
};

export function ToolShell({
  name,
  purpose,
  pinned,
  editing,
  moving,
  layout,
  primitives,
  children,
  onPinToggle,
  onMove,
  onEdit,
  onDismiss,
  onConfigurePrimitive,
  onRemovePrimitive,
  onAddPrimitive,
}: Props) {
  return (
    <article
      className={`tool-shell${pinned ? " pinned" : ""}${editing ? " editing" : ""}${moving ? " moving" : ""}`}
      style={{ left: layout.x, top: layout.y, width: layout.w, height: layout.h }}
      data-tool-name={name}
    >
      <header className="tool-hd">
        <b title={purpose}>{name}</b>
        <div className="acts">
          <button type="button" className={`btn${pinned ? " pin" : ""}`} onClick={onPinToggle}>
            {pinned ? "Unpin" : "Pin here"}
          </button>
          <button type="button" className={`btn${moving ? " pin" : ""}`} onClick={onMove}>
            Move
          </button>
          <button type="button" className={`btn${editing ? " edit" : ""}`} onClick={onEdit}>
            Edit
          </button>
          <button type="button" className="btn" onClick={onDismiss}>
            Dismiss
          </button>
        </div>
        <div className="kicker" title={purpose}>
          Tool · {purpose}
        </div>
      </header>
      <div className="tool-bd">
        {editing ? (
          <div className="edit-slots">
            {primitives.map((spec) => (
              <DashedPrimitiveSlot
                key={spec.id}
                spec={spec}
                onConfigure={onConfigurePrimitive}
                onRemove={onRemovePrimitive}
              />
            ))}
            <button type="button" className="dashed-slot add" onClick={onAddPrimitive}>
              + Add a primitive
            </button>
          </div>
        ) : (
          children
        )}
      </div>
    </article>
  );
}
