import type { ContextLink, MaterializedInstance, WidgetDefinition } from "../templates/types";
import {
  normalizeMusicVideoProject,
  type MusicVideoProject,
} from "../widgets/musicVideoProject";

export type PendingSuggestion = {
  readonly widgetId: string;
  readonly title: string;
  readonly purpose: string;
  readonly layout: { x: number; y: number; w: number; h: number };
};

export type SavedPageMemory = {
  readonly id: string;
  readonly name: string;
  readonly instances: readonly MaterializedInstance[];
};

export type PageMemory = {
  readonly project: MusicVideoProject;
  readonly instances: readonly MaterializedInstance[];
  readonly customWidgets: readonly WidgetDefinition[];
  readonly links: readonly ContextLink[];
  readonly savedPages: readonly SavedPageMemory[];
  readonly suggestion: PendingSuggestion | null;
  readonly ignoredVisits: number;
};

const PREFIX = "maistro.workshop.page.";

export function pageMemoryKey(templateId: string): string {
  return `${PREFIX}${templateId}`;
}

export function loadPageMemory(templateId: string): PageMemory | null {
  if (typeof localStorage === "undefined") return null;
  const raw = localStorage.getItem(pageMemoryKey(templateId));
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as PageMemory;
    if (!parsed || !Array.isArray(parsed.instances) || !parsed.project) return null;
    return {
      project: normalizeMusicVideoProject(parsed.project),
      instances: parsed.instances.map((row) => ({
        ...row,
        moving: false,
        shrunk: row.shrunk === true,
        restoreLayout: row.restoreLayout ?? null,
      })),
      customWidgets: Array.isArray(parsed.customWidgets) ? parsed.customWidgets : [],
      links: Array.isArray(parsed.links) ? parsed.links : [],
      savedPages: Array.isArray(parsed.savedPages) ? parsed.savedPages : [],
      suggestion: parsed.suggestion ?? null,
      ignoredVisits: Number.isFinite(parsed.ignoredVisits) ? parsed.ignoredVisits : 0,
    };
  } catch {
    return null;
  }
}

export function savePageMemory(templateId: string, memory: PageMemory): void {
  if (typeof localStorage === "undefined") return;
  localStorage.setItem(pageMemoryKey(templateId), JSON.stringify(memory));
}

export function noteIgnoredVisit(templateId: string): void {
  const saved = loadPageMemory(templateId);
  if (!saved?.suggestion) return;
  savePageMemory(templateId, {
    ...saved,
    ignoredVisits: saved.ignoredVisits + 1,
  });
}
