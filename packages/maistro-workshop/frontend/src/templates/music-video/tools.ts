import type { PrimitiveSpec } from "../../primitives/types";
import type { ToolLayout } from "../../state/types";

export type MusicVideoToolId =
  | "compositor"
  | "inspiration"
  | "script"
  | "lyrics"
  | "song_gen"
  | "shot_list"
  | "clip_gen"
  | "storyboard"
  | "look_board"
  | "lip_sync"
  | "beat_markers"
  | "render_queue"
  | "cost_tracker";

export type MusicVideoToolDef = {
  readonly id: MusicVideoToolId;
  readonly name: string;
  readonly purpose: string;
  readonly layout: ToolLayout;
  /** Primary = compositor stage; support = asset creators feeding the shelf. */
  readonly role: "primary" | "support";
  readonly group: "song" | "visual" | "production" | "stage";
  readonly primitives: readonly PrimitiveSpec[];
  readonly generator?: "song_gen" | "clip_gen" | "image_gen" | "lip_sync" | "render_export";
  /** Asset kinds this tool publishes into the shared shelf. */
  readonly publishes: readonly string[];
};

function binding(projectId: string, path: string) {
  return { projectId, path };
}

/**
 * Compositor-first layout (Blake): large Canvas compositor is the main surface;
 * other tools are supporting asset creators. No overlaps; ~1280×720 canvas.
 *
 *   [======== Canvas compositor (stage + asset shelf) ========] [ song rail ]
 *   [ support strip: visual + production asset tools .................... ]
 */
export function musicVideoTools(projectId: string): readonly MusicVideoToolDef[] {
  const b = (path: string) => binding(projectId, path);
  return [
    {
      id: "compositor",
      name: "Canvas compositor",
      purpose: "Main stage — compose clips and objects from the asset shelf",
      role: "primary",
      group: "stage",
      layout: { x: 12, y: 12, w: 820, h: 528 },
      publishes: [],
      primitives: [
        { id: "comp-stage", kind: "image_preview", label: "Stage", binding: b("composition.stage") },
        { id: "comp-timeline", kind: "timeline", label: "Edit timeline", binding: b("composition") },
        { id: "comp-shelf", kind: "thumbnail_strip", label: "Asset shelf", binding: b("assets") },
        { id: "comp-region", kind: "image_region", label: "Region / crop", binding: b("compositor.region") },
      ],
    },
    // —— Song support (right rail; no overlap with production row) ——
    {
      id: "beat_markers",
      name: "Beat & section markers",
      purpose: "Shared song timeline assets for the shelf",
      role: "support",
      group: "song",
      layout: { x: 848, y: 12, w: 400, h: 132 },
      publishes: ["section"],
      primitives: [
        { id: "beats-tl", kind: "timeline", label: "Sections & beats", binding: b("sections") },
      ],
    },
    {
      id: "lyrics",
      name: "Lyrics planner",
      purpose: "Hooks, chorus, verse, bridge → lyric assets",
      role: "support",
      group: "song",
      layout: { x: 848, y: 152, w: 400, h: 132 },
      publishes: ["lyric_block", "section"],
      primitives: [
        { id: "lyrics-text", kind: "long_text", label: "Lyrics", binding: b("lyrics") },
        { id: "lyrics-sections", kind: "item_list", label: "Sections", binding: b("sections") },
      ],
    },
    {
      id: "song_gen",
      name: "Song gen",
      purpose: "Style/tempo/voice song → audio asset on the shelf",
      role: "support",
      group: "song",
      layout: { x: 848, y: 292, w: 194, h: 168 },
      generator: "song_gen",
      publishes: ["song", "audio"],
      primitives: [
        { id: "song-prompt", kind: "prompt_field", label: "Prompt", binding: b("songPrompt") },
        { id: "song-attrs", kind: "attribute_form", label: "Style / tempo / voice", binding: b("song.attrs") },
        { id: "song-play", kind: "media_transport", label: "Playback", binding: b("song.audio") },
      ],
    },
    {
      id: "script",
      name: "Script planner",
      purpose: "Story beats → script assets",
      role: "support",
      group: "song",
      layout: { x: 1054, y: 292, w: 194, h: 168 },
      publishes: ["script_beat"],
      primitives: [
        { id: "script-text", kind: "long_text", label: "Script", binding: b("script") },
        { id: "script-beats", kind: "item_list", label: "Beats", binding: b("sections") },
      ],
    },
    {
      id: "render_queue",
      name: "Render / export queue",
      purpose: "Encode the compositor cut",
      role: "support",
      group: "production",
      layout: { x: 848, y: 468, w: 194, h: 156 },
      generator: "render_export",
      publishes: [],
      primitives: [
        { id: "rq-list", kind: "item_list", label: "Jobs", binding: b("render.jobs") },
        { id: "rq-progress", kind: "progress_row", label: "Progress", binding: b("render.progress") },
      ],
    },
    {
      id: "cost_tracker",
      name: "Cost tracker",
      purpose: "Spend for gens and renders",
      role: "support",
      group: "production",
      layout: { x: 1054, y: 468, w: 194, h: 156 },
      publishes: [],
      primitives: [
        { id: "cost-table", kind: "spend_table", label: "Spend table", binding: b("spend") },
        { id: "cost-actions", kind: "action_buttons", label: "Actions", binding: b("spend.actions") },
      ],
    },
    // —— Visual + production support (bottom strip under compositor) ——
    {
      id: "inspiration",
      name: "Inspiration context",
      purpose: "Mood refs → still assets on the shelf",
      role: "support",
      group: "visual",
      layout: { x: 12, y: 640, w: 199, h: 210 },
      publishes: ["still"],
      primitives: [
        { id: "insp-grid", kind: "image_grid", label: "Reference board", binding: b("assets") },
        { id: "insp-upload", kind: "upload", label: "Upload", binding: b("assets") },
      ],
    },
    {
      id: "storyboard",
      name: "Storyboard",
      purpose: "Ordered frames → still assets timed to sections",
      role: "support",
      group: "visual",
      layout: { x: 219, y: 640, w: 199, h: 210 },
      publishes: ["still"],
      primitives: [
        { id: "sb-frames", kind: "image_grid", label: "Frames", binding: b("storyboard.frames") },
        { id: "sb-list", kind: "item_list", label: "Frame order", binding: b("storyboard") },
      ],
    },
    {
      id: "shot_list",
      name: "Shot list planner",
      purpose: "Shots with refs → shot assets for clip gen / compositor",
      role: "support",
      group: "visual",
      layout: { x: 426, y: 640, w: 199, h: 210 },
      publishes: ["shot", "still"],
      primitives: [
        { id: "shots-list", kind: "item_list", label: "Shots", binding: b("shots") },
        { id: "shot-ref", kind: "image_preview", label: "Shot reference", binding: b("shots.ref") },
      ],
    },
    {
      id: "look_board",
      name: "Character / look board",
      purpose: "Looks → look assets for consistent clip gen",
      role: "support",
      group: "visual",
      layout: { x: 633, y: 640, w: 199, h: 210 },
      publishes: ["look"],
      primitives: [
        { id: "look-grid", kind: "image_grid", label: "Looks", binding: b("refs.looks") },
        { id: "look-attrs", kind: "attribute_form", label: "Look attributes", binding: b("looks") },
      ],
    },
    {
      id: "clip_gen",
      name: "Clip generator",
      purpose: "Shots + looks → clip assets on the shelf",
      role: "support",
      group: "production",
      layout: { x: 840, y: 640, w: 199, h: 210 },
      generator: "clip_gen",
      publishes: ["clip"],
      primitives: [
        { id: "clip-prompt", kind: "prompt_field", label: "Prompt", binding: b("clips.prompt") },
        { id: "clip-preview", kind: "media_transport", label: "Clip preview", binding: b("clips") },
      ],
    },
    {
      id: "lip_sync",
      name: "Lip-sync align",
      purpose: "Align performance → updated clip assets",
      role: "support",
      group: "production",
      layout: { x: 1047, y: 640, w: 201, h: 210 },
      generator: "lip_sync",
      publishes: ["clip"],
      primitives: [
        { id: "lip-audio", kind: "media_transport", label: "Song", binding: b("song.audio") },
        { id: "lip-timeline", kind: "timeline", label: "Align", binding: b("lip_sync") },
      ],
    },
  ];
}
