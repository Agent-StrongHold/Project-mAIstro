import { MUSIC_VIDEO_TEMPLATE } from "./music-video";
import type { WorkspaceTemplate } from "./types";
import { WIDGET_ID_RE } from "./types";
import { getWidget } from "../widgets/catalog";

const TEMPLATES: readonly WorkspaceTemplate[] = [MUSIC_VIDEO_TEMPLATE];

export function listTemplates(): readonly WorkspaceTemplate[] {
  return TEMPLATES;
}

export function getTemplate(templateId: string): WorkspaceTemplate | undefined {
  return TEMPLATES.find((t) => t.templateId === templateId);
}

export function requireTemplate(templateId: string): WorkspaceTemplate {
  const found = getTemplate(templateId);
  if (!found) {
    throw new Error(`Unknown template ${templateId}`);
  }
  return found;
}

/** Fail closed: every layout widget must exist in the catalog. */
export function validateTemplate(template: WorkspaceTemplate): readonly string[] {
  const errors: string[] = [];
  if (!WIDGET_ID_RE.test(template.templateId)) {
    errors.push(`template id ${template.templateId} is not an id`);
  }
  const seen = new Set<string>();
  for (const region of template.layoutDefaults) {
    if (!WIDGET_ID_RE.test(region.widgetId)) {
      errors.push(`widget id ${region.widgetId} is not a registry id`);
    }
    if (!getWidget(region.widgetId)) {
      errors.push(`layout names unknown widget ${region.widgetId}`);
    }
    if (seen.has(region.widgetId)) {
      errors.push(`duplicate widget ${region.widgetId} on this surface`);
    }
    seen.add(region.widgetId);
  }
  for (const surface of template.worksurfaces) {
    for (const widgetId of surface.widgets) {
      if (!getWidget(widgetId)) {
        errors.push(`worksurface ${surface.id} names unknown widget ${widgetId}`);
      }
    }
  }
  if (
    template.primaryWidgetId &&
    !template.layoutDefaults.some((r) => r.widgetId === template.primaryWidgetId)
  ) {
    errors.push(`primary widget ${template.primaryWidgetId} is not on the layout`);
  }
  return errors;
}
