import type { PrimitiveSpec } from "./types";
import { PRIMITIVE_KIND_LABELS } from "./types";

type Props = {
  readonly spec: PrimitiveSpec;
  readonly onConfigure: (id: string) => void;
  readonly onRemove: (id: string) => void;
};

/** R45 B — while editing, primitives show as dashed slots on the tool. */
export function DashedPrimitiveSlot({ spec, onConfigure, onRemove }: Props) {
  return (
    <div className="dashed-slot" data-primitive-id={spec.id}>
      <div>
        <div className="lab">{spec.label}</div>
        <div className="meta">
          {PRIMITIVE_KIND_LABELS[spec.kind]}
          {spec.binding.path ? ` · ${spec.binding.path}` : ""}
        </div>
      </div>
      <div className="acts">
        <button type="button" className="btn" onClick={() => onConfigure(spec.id)}>
          Configure
        </button>
        <button type="button" className="btn" onClick={() => onRemove(spec.id)}>
          Remove
        </button>
      </div>
    </div>
  );
}
