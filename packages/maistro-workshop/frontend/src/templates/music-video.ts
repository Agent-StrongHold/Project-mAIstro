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
  tutorial: {
    note: "Tutorial — the canvas compositor is the main stage. Supporting tools put assets on its shelf. Edit or dismiss this note.",
    lyricPart: {
      label: "Tutorial",
      text: "Tutorial — write a part of the song here. Edit this, or remove the part.",
    },
  },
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
      layout: { x: 12, y: 12, w: 820, h: 760 },
    },
    {
      widgetId: "beat-markers",
      position: 1,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 12, w: 400, h: 168 },
    },
    {
      widgetId: "lyrics",
      position: 2,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 188, w: 400, h: 700 },
    },
    {
      widgetId: "song-gen",
      position: 3,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 896, w: 194, h: 220 },
    },
    {
      widgetId: "script",
      position: 4,
      pinned: false,
      role: "support",
      layout: { x: 1054, y: 896, w: 194, h: 220 },
    },
    {
      widgetId: "render-queue",
      position: 5,
      pinned: false,
      role: "support",
      layout: { x: 848, y: 1124, w: 194, h: 180 },
    },
    {
      widgetId: "cost-tracker",
      position: 6,
      pinned: false,
      role: "support",
      layout: { x: 1054, y: 1124, w: 194, h: 180 },
    },
    {
      widgetId: "inspiration",
      position: 7,
      pinned: false,
      role: "support",
      layout: { x: 12, y: 784, w: 199, h: 280 },
    },
    {
      widgetId: "storyboard",
      position: 8,
      pinned: false,
      role: "support",
      layout: { x: 219, y: 784, w: 199, h: 280 },
    },
    {
      widgetId: "shot-list",
      position: 9,
      pinned: false,
      role: "support",
      layout: { x: 426, y: 784, w: 199, h: 280 },
    },
    {
      widgetId: "look-board",
      position: 10,
      pinned: false,
      role: "support",
      layout: { x: 633, y: 784, w: 199, h: 280 },
    },
    {
      widgetId: "clip-gen",
      position: 11,
      pinned: false,
      role: "support",
      layout: { x: 840, y: 1312, w: 199, h: 228 },
    },
    {
      widgetId: "lip-sync",
      position: 12,
      pinned: false,
      role: "support",
      layout: { x: 1047, y: 1312, w: 201, h: 228 },
    },
  ],
};
