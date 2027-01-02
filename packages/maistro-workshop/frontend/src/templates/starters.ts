import type { WorkspaceTemplate } from "./types";

function starter(
  templateId: string,
  name: string,
  welcome: string,
  zoomLinks: WorkspaceTemplate["zoomLinks"],
  note: string,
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
    tutorial: { note },
  };
}

const LIBRARY_NOTE =
  "Tutorial — these open a starting template from the library. Edit this note, or dismiss it when you do not need it.";

export const HOME_TEMPLATE = starter(
  "home",
  "Home",
  "Open a starter page, or add a widget here.",
  [
    { templateId: "know", label: "Know" },
    { templateId: "do", label: "Do" },
    { templateId: "write", label: "Write" },
    { templateId: "make", label: "Make" },
    { templateId: "build", label: "Build" },
  ],
  "Tutorial — Home opens the starter pages. Each starter page is a shortcut into the template library. Edit this note, or dismiss it.",
);

export const KNOW_TEMPLATE = starter(
  "know",
  "Know",
  "Know holds research. Open a template, or add a widget.",
  [{ templateId: "research", label: "Research" }],
  LIBRARY_NOTE,
);

export const DO_TEMPLATE = starter(
  "do",
  "Do",
  "Do holds work you run. Open a template, or add a widget.",
  [
    { templateId: "plant-shop", label: "Plant shop" },
    { templateId: "stock-trader", label: "Stock trader" },
  ],
  LIBRARY_NOTE,
);

export const WRITE_TEMPLATE = starter(
  "write",
  "Write",
  "Write holds long writing. Open a template, or add a widget.",
  [
    { templateId: "novel-writer", label: "Novel writer" },
    { templateId: "childrens-book", label: "Children's book" },
  ],
  LIBRARY_NOTE,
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
  LIBRARY_NOTE,
);

export const BUILD_TEMPLATE = starter(
  "build",
  "Build",
  "Build opens the template library. Open a template, or add a widget.",
  [
    { templateId: "research", label: "Research" },
    { templateId: "plant-shop", label: "Plant shop" },
    { templateId: "stock-trader", label: "Stock trader" },
    { templateId: "novel-writer", label: "Novel writer" },
    { templateId: "childrens-book", label: "Children's book" },
    { templateId: "deck-builder", label: "Deck builder" },
    { templateId: "music-video", label: "Music video" },
    { templateId: "short-film", label: "Short film" },
    { templateId: "flyer", label: "Flyer" },
    { templateId: "infographic", label: "Infographic" },
  ],
  LIBRARY_NOTE,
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
