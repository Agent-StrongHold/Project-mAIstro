import { STARTER_TAB_IDS } from "../templates/starters";
import { getTemplate } from "../templates/store";

const KEY = "maistro.workshop.starter-tabs";

export type StarterTab = {
  readonly id: string;
  readonly name: string;
};

function defaults(): StarterTab[] {
  return STARTER_TAB_IDS.map((id) => ({
    id,
    name: getTemplate(id)?.name ?? id,
  }));
}

export function loadStarterTabs(): StarterTab[] {
  if (typeof localStorage === "undefined") return defaults();
  const raw = localStorage.getItem(KEY);
  if (!raw) return defaults();
  try {
    const parsed = JSON.parse(raw) as StarterTab[];
    if (!Array.isArray(parsed)) return defaults();
    return parsed.filter(
      (tab) =>
        typeof tab?.id === "string" &&
        typeof tab?.name === "string" &&
        Boolean(getTemplate(tab.id)),
    );
  } catch {
    return defaults();
  }
}

export function saveStarterTabs(tabs: readonly StarterTab[]): void {
  if (typeof localStorage === "undefined") return;
  localStorage.setItem(KEY, JSON.stringify(tabs));
}
