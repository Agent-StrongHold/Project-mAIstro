import { requireWidget } from "../widgets/catalog";
import type {
  MaterializedInstance,
  WorkspaceTemplate,
} from "../templates/types";

/** Turn template layout defaults into runtime widget instances. */
export function materializeTemplate(
  template: WorkspaceTemplate,
  projectId: string,
): MaterializedInstance[] {
  return [...template.layoutDefaults]
    .sort((a, b) => a.position - b.position)
    .map((region, index) => {
      const def = requireWidget(region.widgetId);
      return {
        id: `wi-${template.templateId}-${region.widgetId}-${index + 1}`,
        widgetId: region.widgetId,
        pinned: region.pinned,
        moving: false,
        layout: region.layout,
        role: region.role ?? "support",
        mark: null,
        primitives: def.primitives.map((p) => ({
          id: p.id,
          kind: p.kind,
          label: p.label,
          binding: { projectId, path: p.path },
        })),
      };
    });
}
