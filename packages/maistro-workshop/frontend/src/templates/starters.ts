import type { WorkspaceTemplate } from "./types";

function starter(
  templateId: string,
  name: string,
  welcome: string,
  zoomLinks: WorkspaceTemplate["zoomLinks"],
): WorkspaceTemplate {
  return {
    templateId,
    name,
    version: "0.1.0",
    primaryWidgetId: null,
    kicker: `Starter · ${name}`,
    welcome,
    primaryKeepMessage: "Keep this starter page.",
    assetFlowHint: null,
    worksurfaces: [{ id: "page", title: name, widgets: [] }],
    layoutDefaults: [],
    zoomLinks,
    starter: true,
  };
}

export const HOME_TEMPLATE = starter(
  "home",
  "Home",
  "This page is empty. What do you want to put here?",
  [],
);

export const KNOW_TEMPLATE = starter(
  "know",
  "Know",
  "Know holds research. Open a template, or add a widget.",
  [{ templateId: "research", label: "Research" }],
);

export const DO_TEMPLATE = starter(
  "do",
  "Do",
  "Do holds work you run. Open a template, or add a widget.",
  [
    { templateId: "plant-shop", label: "Plant shop" },
    { templateId: "stock-trader", label: "Stock trader" },
  ],
);

export const WRITE_TEMPLATE = starter(
  "write",
  "Write",
  "Write holds long writing. Open a template, or add a widget.",
  [
    { templateId: "novel-writer", label: "Novel writer" },
    { templateId: "childrens-book", label: "Children's book" },
  ],
);

export const MAKE_TEMPLATE = starter(
  "make",
  "Make",
  "Make holds things you build as images, video, or decks. Open a template, or add a widget.",
  [
    { templateId: "deck-builder", label: "Deck builder" },
    { templateId: "music-video", label: "Music video" },
    { templateId: "short-film", label: "Short film" },
    { templateId: "childrens-book", label: "Children's book" },
    { templateId: "flyer", label: "Flyer" },
    { templateId: "infographic", label: "Infographic" },
  ],
);

export const BUILD_TEMPLATE = starter(
  "build",
  "Build",
  "This page is empty. What do you want to put here?",
  [],
);

export const STARTER_TEMPLATES: readonly WorkspaceTemplate[] = [
  HOME_TEMPLATE,
  KNOW_TEMPLATE,
  DO_TEMPLATE,
  WRITE_TEMPLATE,
  MAKE_TEMPLATE,
  BUILD_TEMPLATE,
];

export const STARTER_TAB_IDS = ["know", "do", "write", "make", "build"] as const;
