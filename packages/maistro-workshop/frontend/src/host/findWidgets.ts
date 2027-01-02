import type { WidgetDefinition } from "../templates/types";

function tokens(text: string): string[] {
  return text
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((part) => part.length > 1);
}

/** Match a user's need against catalog titles and purposes. */
export function suggestWidgets(
  need: string,
  catalog: readonly WidgetDefinition[],
): WidgetDefinition[] {
  const needTokens = tokens(need);
  if (needTokens.length === 0) return [];
  const scored = catalog
    .map((widget) => {
      const hay = `${widget.title} ${widget.purpose} ${widget.widgetId}`.toLowerCase();
      let score = 0;
      if (widget.title.toLowerCase() === need.trim().toLowerCase()) score += 20;
      for (const token of needTokens) {
        if (hay.includes(token)) score += 3;
        if (widget.title.toLowerCase().includes(token)) score += 4;
      }
      return { widget, score };
    })
    .filter((row) => row.score > 0)
    .sort((a, b) => b.score - a.score);
  return scored.map((row) => row.widget);
}

export function exactTitleMatch(
  need: string,
  catalog: readonly WidgetDefinition[],
): WidgetDefinition | undefined {
  const needle = need.trim().toLowerCase();
  return catalog.find((widget) => widget.title.toLowerCase() === needle);
}
