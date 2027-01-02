import type { MouseEvent, PointerEvent, ReactNode } from "react";
import { DashedPrimitiveSlot, type PrimitiveSpec } from "../primitives";
import type { ContextMark } from "../templates/types";

type Props = {
  readonly name: string;
  readonly purpose: string;
  readonly pinned: boolean;
  readonly editing: boolean;
  readonly moving: boolean;
  readonly dragging: boolean;
  readonly zoomed: boolean;
  readonly minimal: boolean;
  readonly suggestion: boolean;
  readonly mark: ContextMark;
  readonly linkEditing: boolean;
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
  readonly instanceId: string;
  readonly active: boolean;
  readonly onZoom: () => void;
  readonly onSelect: () => void;
  readonly onShrink: () => void;
  readonly onExpand: () => void;
  readonly onHeaderPointerDown: (
    event: PointerEvent<HTMLElement> | MouseEvent<HTMLElement>,
  ) => void;
  readonly onResizePointerDown: (
    event: PointerEvent<HTMLElement> | MouseEvent<HTMLElement>,
  ) => void;
  readonly onLinkPick: () => void;
  readonly onMark: (mark: ContextMark) => void;
  readonly onPinSuggestion?: () => void;
  readonly onRejectSuggestion?: () => void;
};

export function ToolShell({
  name,
  purpose,
  pinned,
  editing,
  moving,
  dragging,
  zoomed,
  minimal,
  suggestion,
  mark,
  linkEditing,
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
  instanceId,
  active,
  onZoom,
  onSelect,
  onShrink,
  onExpand,
  onHeaderPointerDown,
  onResizePointerDown,
  onLinkPick,
  onMark,
  onPinSuggestion,
  onRejectSuggestion,
}: Props) {
  const markClass =
    mark === "plus" ? " mark-plus" : mark === "minus" ? " mark-minus" : "";
  return (
    <article
      className={`tool-shell${pinned ? " pinned" : ""}${editing ? " editing" : ""}${moving ? " moving" : ""}${dragging ? " dragging" : ""}${zoomed ? " zoomed" : ""}${minimal ? " minimal" : ""}${active ? " active" : ""}${suggestion ? " suggestion" : ""}${markClass}`}
      style={{ left: layout.x, top: layout.y, width: layout.w, height: layout.h }}
      data-tool-name={name}
      data-instance-id={instanceId}
      onClick={(event) => {
        if (linkEditing) {
          onLinkPick();
          return;
        }
        if ((event.target as HTMLElement).closest("button")) return;
        onSelect();
      }}
    >
      <header
        className="tool-hd"
        onPointerDown={moving ? onHeaderPointerDown : undefined}
        onMouseDown={moving ? onHeaderPointerDown : undefined}
      >
        <b title={purpose} onDoubleClick={onZoom}>
          {name}
        </b>
        <div className="acts">
          {suggestion ? (
            <>
              <button type="button" className="btn pri" onClick={onPinSuggestion}>
                Pin
              </button>
              <button type="button" className="btn" onClick={onRejectSuggestion}>
                Not this
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                className={`btn${pinned ? " pin" : ""}`}
                onClick={onPinToggle}
              >
                {pinned ? "Unpin" : "Pin here"}
              </button>
              <button
                type="button"
                className={`btn${moving ? " pin" : ""}`}
                onClick={onMove}
              >
                Move
              </button>
              <button
                type="button"
                className={`btn${editing ? " edit" : ""}`}
                onClick={onEdit}
              >
                Edit
              </button>
              <button type="button" className="btn" onClick={onDismiss}>
                Dismiss
              </button>
            </>
          )}
          {suggestion || pinned ? null : (
            <>
              <button
                type="button"
                className="btn size-btn"
                aria-label="Shrink"
                onClick={(event) => {
                  event.stopPropagation();
                  onShrink();
                }}
              >
                −
              </button>
              <button
                type="button"
                className="btn size-btn"
                aria-label="Grow"
                onClick={(event) => {
                  event.stopPropagation();
                  onExpand();
                }}
              >
                +
              </button>
            </>
          )}
          {linkEditing ? (
            <>
              <button
                type="button"
                className="btn"
                onClick={(event) => {
                  event.stopPropagation();
                  onMark(mark === "plus" ? null : "plus");
                }}
              >
                Plus
              </button>
              <button
                type="button"
                className="btn"
                onClick={(event) => {
                  event.stopPropagation();
                  onMark(mark === "minus" ? null : "minus");
                }}
              >
                Minus
              </button>
            </>
          ) : null}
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
      {moving ? (
        <button
          type="button"
          className="resize-handle"
          data-resize-handle="true"
          aria-label={`Resize ${name}`}
          onPointerDown={onResizePointerDown}
          onMouseDown={onResizePointerDown}
        />
      ) : null}
    </article>
  );
}
