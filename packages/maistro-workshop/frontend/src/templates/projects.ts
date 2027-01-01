import type { TemplateRegion, WorkspaceTemplate } from "./types";

function region(
  widgetId: string,
  position: number,
  layout: TemplateRegion["layout"],
  role: "primary" | "support" = "support",
): TemplateRegion {
  return { widgetId, position, pinned: false, layout, role };
}

function projectTemplate(
  templateId: string,
  name: string,
  primaryWidgetId: string,
  kicker: string,
  welcome: string,
  widgets: readonly string[],
  layoutDefaults: readonly TemplateRegion[],
  assetFlowHint: string | null,
): WorkspaceTemplate {
  return {
    templateId,
    name,
    version: "0.1.0",
    primaryWidgetId,
    kicker,
    welcome,
    primaryKeepMessage: `Keep ${primaryWidgetId === "canvas-compositor" ? "the canvas compositor" : "the main widget"} on the page.`,
    assetFlowHint,
    worksurfaces: [{ id: "page", title: "Page", widgets }],
    layoutDefaults,
  };
}

const IMAGE_HINT = " Assets you create land on the compositor’s shelf.";

export const RESEARCH_TEMPLATE = projectTemplate(
  "research",
  "Research",
  "research-desk",
  "Template · Research",
  "Research desk is the main widget. Add sources and notes. Nothing is filled in for you.",
  ["research-desk"],
  [region("research-desk", 0, { x: 12, y: 12, w: 820, h: 640 }, "primary")],
  null,
);

export const DECK_BUILDER_TEMPLATE = projectTemplate(
  "deck-builder",
  "Deck builder",
  "deck",
  "Template · Deck builder",
  "Deck is the main widget. Add slides and write the slide text.",
  ["deck", "brief"],
  [
    region("deck", 0, { x: 12, y: 12, w: 820, h: 640 }, "primary"),
    region("brief", 1, { x: 848, y: 12, w: 400, h: 280 }),
  ],
  null,
);

export const SHORT_FILM_TEMPLATE = projectTemplate(
  "short-film",
  "Short film",
  "canvas-compositor",
  "Template · Short film — compositor is the main stage",
  "Canvas compositor is the main stage. Supporting tools create assets for its shelf.",
  [
    "canvas-compositor",
    "script",
    "storyboard",
    "shot-list",
    "look-board",
    "clip-gen",
    "inspiration",
    "render-queue",
    "cost-tracker",
  ],
  [
    region("canvas-compositor", 0, { x: 12, y: 12, w: 820, h: 720 }, "primary"),
    region("script", 1, { x: 848, y: 12, w: 400, h: 320 }),
    region("storyboard", 2, { x: 12, y: 748, w: 400, h: 280 }),
    region("shot-list", 3, { x: 428, y: 748, w: 404, h: 280 }),
    region("look-board", 4, { x: 848, y: 348, w: 400, h: 280 }),
    region("clip-gen", 5, { x: 848, y: 644, w: 400, h: 240 }),
    region("inspiration", 6, { x: 12, y: 1044, w: 400, h: 240 }),
    region("render-queue", 7, { x: 428, y: 1044, w: 200, h: 200 }),
    region("cost-tracker", 8, { x: 644, y: 1044, w: 188, h: 200 }),
  ],
  IMAGE_HINT,
);

export const FLYER_TEMPLATE = projectTemplate(
  "flyer",
  "Flyer",
  "canvas-compositor",
  "Template · Flyer — compositor is the main stage",
  "Canvas compositor is the main stage. The brief and references feed the shelf.",
  ["canvas-compositor", "brief", "inspiration"],
  [
    region("canvas-compositor", 0, { x: 12, y: 12, w: 820, h: 720 }, "primary"),
    region("brief", 1, { x: 848, y: 12, w: 400, h: 280 }),
    region("inspiration", 2, { x: 848, y: 308, w: 400, h: 280 }),
  ],
  IMAGE_HINT,
);

export const INFOGRAPHIC_TEMPLATE = projectTemplate(
  "infographic",
  "Infographic",
  "canvas-compositor",
  "Template · Infographic — compositor is the main stage",
  "Canvas compositor is the main stage. The brief and references feed the shelf.",
  ["canvas-compositor", "brief", "inspiration"],
  [
    region("canvas-compositor", 0, { x: 12, y: 12, w: 820, h: 720 }, "primary"),
    region("brief", 1, { x: 848, y: 12, w: 400, h: 280 }),
    region("inspiration", 2, { x: 848, y: 308, w: 400, h: 280 }),
  ],
  IMAGE_HINT,
);

export const PLANT_SHOP_TEMPLATE = projectTemplate(
  "plant-shop",
  "Plant shop",
  "plants",
  "Template · Plant shop",
  "Plant list is the main widget. Add the plants this shop has. Nothing is filled in for you.",
  ["plants"],
  [region("plants", 0, { x: 12, y: 12, w: 820, h: 640 }, "primary")],
  null,
);

export const CHILDRENS_BOOK_TEMPLATE = projectTemplate(
  "childrens-book",
  "Children's book",
  "canvas-compositor",
  "Template · Children's book — compositor is the main stage",
  "Canvas compositor is the main stage. Pages, looks, and frames feed the shelf.",
  ["canvas-compositor", "manuscript", "storyboard", "look-board", "inspiration"],
  [
    region("canvas-compositor", 0, { x: 12, y: 12, w: 820, h: 720 }, "primary"),
    region("manuscript", 1, { x: 848, y: 12, w: 400, h: 420 }),
    region("storyboard", 2, { x: 12, y: 748, w: 400, h: 280 }),
    region("look-board", 3, { x: 428, y: 748, w: 404, h: 280 }),
    region("inspiration", 4, { x: 848, y: 448, w: 400, h: 280 }),
  ],
  IMAGE_HINT,
);

export const NOVEL_WRITER_TEMPLATE = projectTemplate(
  "novel-writer",
  "Novel writer",
  "manuscript",
  "Template · Novel writer",
  "Manuscript is the main widget. Add chapters and write the pages.",
  ["manuscript", "research-desk"],
  [
    region("manuscript", 0, { x: 12, y: 12, w: 820, h: 700 }, "primary"),
    region("research-desk", 1, { x: 848, y: 12, w: 400, h: 420 }),
  ],
  null,
);

export const STOCK_TRADER_TEMPLATE = projectTemplate(
  "stock-trader",
  "Stock trader",
  "holdings",
  "Template · Stock trader",
  "Holdings is the main widget. Add holdings yourself. No prices are filled in.",
  ["holdings"],
  [region("holdings", 0, { x: 12, y: 12, w: 820, h: 640 }, "primary")],
  null,
);

export const PROJECT_TEMPLATES: readonly WorkspaceTemplate[] = [
  RESEARCH_TEMPLATE,
  DECK_BUILDER_TEMPLATE,
  SHORT_FILM_TEMPLATE,
  FLYER_TEMPLATE,
  INFOGRAPHIC_TEMPLATE,
  PLANT_SHOP_TEMPLATE,
  CHILDRENS_BOOK_TEMPLATE,
  NOVEL_WRITER_TEMPLATE,
  STOCK_TRADER_TEMPLATE,
];
