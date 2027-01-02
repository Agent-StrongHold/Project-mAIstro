import { BLANK_TEMPLATE } from "./blank";
import { MUSIC_VIDEO_TEMPLATE } from "./music-video";
import { PROJECT_TEMPLATES } from "./projects";
import { STARTER_TEMPLATES } from "./starters";
import type { WorkspaceTemplate } from "./types";
import { WIDGET_ID_RE } from "./types";
import { getWidget } from "../widgets/catalog";

const TEMPLATES: readonly WorkspaceTemplate[] = [
  ...STARTER_TEMPLATES,
  MUSIC_VIDEO_TEMPLATE,
  ...PROJECT_TEMPLATES,
  BLANK_TEMPLATE,
];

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
  for (const region of template.layoutDefaults) {
    if (!WIDGET_ID_RE.test(region.widgetId)) {
      errors.push(`widget id ${region.widgetId} is not a registry id`);
    }
    if (!getWidget(region.widgetId)) {
      errors.push(`layout names unknown widget ${region.widgetId}`);
    }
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
  for (const link of template.zoomLinks ?? []) {
    if (!getTemplate(link.templateId)) {
      errors.push(`zoom link names unknown template ${link.templateId}`);
    }
  }
  return errors;
}
