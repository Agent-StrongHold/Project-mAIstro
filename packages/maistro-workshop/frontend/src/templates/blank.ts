import type { WorkspaceTemplate } from "./types";

/** Empty starting page — R39: canvas stays blank; the bar asks what to put there. */
export const BLANK_TEMPLATE: WorkspaceTemplate = {
  templateId: "blank",
  name: "New page",
  version: "0.1.0",
  primaryWidgetId: null,
  kicker: "Empty page",
  welcome: "This page is empty. What do you want to put here?",
  primaryKeepMessage: "Keep the main widget on the page.",
  assetFlowHint: null,
  worksurfaces: [{ id: "page", title: "Page", widgets: [] }],
  layoutDefaults: [],
};
