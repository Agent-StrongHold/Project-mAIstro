import type { WorkspaceTemplate } from "./types";

/**
 * Music video pattern — data only.
 * Video is moving images, so the canvas compositor is the main stage here.
 */
export const MUSIC_VIDEO_TEMPLATE: WorkspaceTemplate = {
  templateId: "music-video",
  name: "Music video",
  version: "0.1.0",
  primaryWidgetId: "canvas-compositor",
  kicker: "Template · Music video — compositor is the main stage",
  welcome:
    "Canvas compositor is the main stage. Supporting tools create assets for its shelf — ask me to fill one.",
  primaryKeepMessage:
    "Canvas compositor is the main stage — keep it on the page.",
  assetFlowHint: " Assets you create land on the compositor’s shelf.",
  worksurfaces: [
    {
      id: "cut",
      title: "Cut",
      widgets: [
        "canvas-compositor",
        "beat-markers",
        "lyrics",
        "song-gen",
        "script",
        "render-queue",
        "cost-tracker",
        "inspiration",
        "storyboard",
        "shot-list",
        "look-board",
        "clip-gen",
        "lip-sync",
      ],
    },
  ],
  layoutDefaults: [
    {
      widgetId: "canvas-compositor",
      position: 0,
      pinned: false,
      role: "primary",
      layout: { x: 12, y: 12, w: 820, h: 528 },
    },
    {
      widgetId: "beat-markers",
      position: 1,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 12, w: 400, h: 132 },
    },
    {
      widgetId: "lyrics",
      position: 2,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 152, w: 400, h: 132 },
    },
    {
      widgetId: "song-gen",
      position: 3,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 292, w: 194, h: 168 },
    },
    {
      widgetId: "script",
      position: 4,
      pinned: false,
      role: "support",
      layout: { x: 1054, y: 292, w: 194, h: 168 },
    },
    {
      widgetId: "render-queue",
      position: 5,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 468, w: 194, h: 156 },
    },
    {
      widgetId: "cost-tracker",
      position: 6,
      pinned: false,
      role: "support",
      layout: { x: 1054, y: 468, w: 194, h: 156 },
    },
    {
      widgetId: "inspiration",
      position: 7,
      pinned: false,
      role: "support",
      layout: { x: 12, y: 640, w: 199, h: 210 },
    },
    {
      widgetId: "storyboard",
      position: 8,
      pinned: false,
      role: "support",
      layout: { x: 219, y: 640, w: 199, h: 210 },
    },
    {
      widgetId: "shot-list",
      position: 9,
      pinned: false,
      role: "support",
      layout: { x: 426, y: 640, w: 199, h: 210 },
    },
    {
      widgetId: "look-board",
      position: 10,
      pinned: false,
      role: "support",
      layout: { x: 633, y: 640, w: 199, h: 210 },
    },
    {
      widgetId: "clip-gen",
      position: 11,
      pinned: false,
      role: "support",
      layout: { x: 840, y: 640, w: 199, h: 210 },
    },
    {
      widgetId: "lip-sync",
      position: 12,
      pinned: false,
      role: "support",
      layout: { x: 1047, y: 640, w: 201, h: 210 },
    },
  ],
};
