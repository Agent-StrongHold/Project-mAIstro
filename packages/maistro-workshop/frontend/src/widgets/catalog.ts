import type { WidgetDefinition } from "../templates/types";

/**
 * Host widget registry. Templates compose these ids; they do not own pages.
 * Adding a template means adding data, not a new *Page.tsx.
 */
export const WIDGET_CATALOG: readonly WidgetDefinition[] = [
  {
    widgetId: "canvas-compositor",
    title: "Canvas compositor",
    purpose: "Main stage — compose clips and objects from the asset shelf",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "comp-stage", kind: "image_preview", label: "Stage", path: "composition.stage" },
      { id: "comp-timeline", kind: "timeline", label: "Edit timeline", path: "composition" },
      { id: "comp-shelf", kind: "thumbnail_strip", label: "Asset shelf", path: "assets" },
      { id: "comp-region", kind: "image_region", label: "Region / crop", path: "compositor.region" },
    ],
    publishes: [],
  },
  {
    widgetId: "beat-markers",
    title: "Beat & section markers",
    purpose: "Shared song timeline assets for the shelf",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "beats-tl", kind: "timeline", label: "Sections & beats", path: "sections" },
    ],
    publishes: ["section"],
  },
  {
    widgetId: "lyrics",
    title: "Lyrics planner",
    purpose: "Song parts, their words, and the order those parts repeat",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "lyrics-parts", kind: "item_list", label: "Parts", path: "lyrics.parts" },
      { id: "lyrics-order", kind: "item_list", label: "Order", path: "lyrics.order" },
    ],
    publishes: ["lyric_block", "section"],
  },
  {
    widgetId: "song-gen",
    title: "Song gen",
    purpose: "Style/tempo/voice song → audio asset on the shelf",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "song-prompt", kind: "prompt_field", label: "Prompt", path: "songPrompt" },
      { id: "song-attrs", kind: "attribute_form", label: "Style / tempo / voice", path: "song.attrs" },
      { id: "song-play", kind: "media_transport", label: "Playback", path: "song.audio" },
    ],
    publishes: ["song", "audio"],
    generator: "song_gen",
  },
  {
    widgetId: "script",
    title: "Script planner",
    purpose: "Story beats → script assets",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "script-text", kind: "long_text", label: "Script", path: "script" },
      { id: "script-beats", kind: "item_list", label: "Beats", path: "sections" },
    ],
    publishes: ["script_beat"],
  },
  {
    widgetId: "render-queue",
    title: "Render / export queue",
    purpose: "Encode the compositor cut",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "rq-list", kind: "item_list", label: "Jobs", path: "render.jobs" },
      { id: "rq-progress", kind: "progress_row", label: "Progress", path: "render.progress" },
    ],
    publishes: [],
    generator: "render_export",
  },
  {
    widgetId: "cost-tracker",
    title: "Cost tracker",
    purpose: "Spend for gens and renders",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "cost-table", kind: "spend_table", label: "Spend table", path: "spend" },
      { id: "cost-actions", kind: "action_buttons", label: "Actions", path: "spend.actions" },
    ],
    publishes: [],
  },
  {
    widgetId: "inspiration",
    title: "Inspiration context",
    purpose: "Mood refs → still assets on the shelf",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "insp-grid", kind: "image_grid", label: "Reference board", path: "assets" },
      { id: "insp-browse", kind: "file_picker", label: "Browse", path: "assets" },
      { id: "insp-upload", kind: "upload", label: "Upload", path: "assets" },
    ],
    publishes: ["still"],
    acceptsUpload: true,
  },
  {
    widgetId: "storyboard",
    title: "Storyboard",
    purpose: "Ordered frames → still assets timed to sections",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "sb-frames", kind: "image_grid", label: "Frames", path: "storyboard.frames" },
      { id: "sb-list", kind: "item_list", label: "Frame order", path: "storyboard" },
      { id: "sb-browse", kind: "file_picker", label: "Browse", path: "storyboard.frames" },
    ],
    publishes: ["still"],
  },
  {
    widgetId: "shot-list",
    title: "Shot list planner",
    purpose: "Shots with refs → shot assets for clip gen / compositor",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "shots-list", kind: "item_list", label: "Shots", path: "shots" },
      { id: "shot-ref", kind: "image_preview", label: "Shot reference", path: "shots.ref" },
      { id: "shot-browse", kind: "file_picker", label: "Browse", path: "shots.ref" },
    ],
    publishes: ["shot", "still"],
  },
  {
    widgetId: "look-board",
    title: "Character / look board",
    purpose: "Looks → look assets for consistent clip gen",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "look-grid", kind: "image_grid", label: "Looks", path: "refs.looks" },
      { id: "look-attrs", kind: "attribute_form", label: "Look attributes", path: "looks" },
      { id: "look-browse", kind: "file_picker", label: "Browse", path: "refs.looks" },
    ],
    publishes: ["look"],
  },
  {
    widgetId: "clip-gen",
    title: "Clip generator",
    purpose: "Shots + looks → clip assets on the shelf",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "clip-prompt", kind: "prompt_field", label: "Prompt", path: "clips.prompt" },
      { id: "clip-preview", kind: "media_transport", label: "Clip preview", path: "clips" },
    ],
    publishes: ["clip"],
    generator: "clip_gen",
  },
  {
    widgetId: "research-desk",
    title: "Research desk",
    purpose: "Sources and notes for this project",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "research-sources", kind: "item_list", label: "Sources", path: "research.sources" },
      { id: "research-notes", kind: "long_text", label: "Notes", path: "research-desk" },
    ],
    publishes: [],
  },
  {
    widgetId: "deck",
    title: "Deck",
    purpose: "Slides and the words on the current slide",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "deck-slides", kind: "item_list", label: "Slides", path: "deck.slides" },
      { id: "deck-text", kind: "long_text", label: "Slide text", path: "deck" },
    ],
    publishes: [],
  },
  {
    widgetId: "manuscript",
    title: "Manuscript",
    purpose: "Chapters or pages and the words in them",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "ms-chapters", kind: "item_list", label: "Chapters", path: "manuscript.chapters" },
      { id: "ms-text", kind: "long_text", label: "Pages", path: "manuscript" },
    ],
    publishes: [],
  },
  {
    widgetId: "plants",
    title: "Plant list",
    purpose: "Plants in this shop and notes about them",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "plant-rows", kind: "item_list", label: "Plants", path: "plants.rows" },
      { id: "plant-notes", kind: "long_text", label: "Notes", path: "plants" },
    ],
    publishes: [],
  },
  {
    widgetId: "holdings",
    title: "Holdings",
    purpose: "Holdings and notes. No prices are filled in for you.",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "holding-rows", kind: "item_list", label: "Holdings", path: "holdings.rows" },
      { id: "holding-notes", kind: "long_text", label: "Notes", path: "holdings" },
    ],
    publishes: [],
  },
  {
    widgetId: "brief",
    title: "Brief",
    purpose: "What this piece is for and what it should say",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "brief-text", kind: "long_text", label: "Brief", path: "brief" },
    ],
    publishes: [],
  },
  {
    widgetId: "lip-sync",
    title: "Lip-sync align",
    purpose: "Align performance → updated clip assets",
    version: "0.1.0",
    host: "project",
    primitives: [
      { id: "lip-audio", kind: "media_transport", label: "Song", path: "song.audio" },
      { id: "lip-timeline", kind: "timeline", label: "Align", path: "lip_sync" },
    ],
    publishes: ["clip"],
    generator: "lip_sync",
  },
];

const BY_ID = new Map(WIDGET_CATALOG.map((w) => [w.widgetId, w]));

export function getWidget(widgetId: string): WidgetDefinition | undefined {
  return BY_ID.get(widgetId);
}

export function requireWidget(widgetId: string): WidgetDefinition {
  const found = BY_ID.get(widgetId);
  if (!found) {
    throw new Error(`Unknown widget ${widgetId}`);
  }
  return found;
}
