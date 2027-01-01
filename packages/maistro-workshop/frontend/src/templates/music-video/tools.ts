import type { PrimitiveSpec } from "../../primitives/types";
import type { ToolLayout } from "../../state/types";

export type MusicVideoToolId =
  | "inspiration"
  | "script"
  | "lyrics"
  | "song_gen"
  | "shot_list"
  | "clip_gen"
  | "compositor"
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
  readonly primitives: readonly PrimitiveSpec[];
  /** Generator capability that must stay honest when missing. */
  readonly generator?: "song_gen" | "clip_gen" | "image_gen" | "lip_sync" | "render_export";
};

function binding(projectId: string, path: string) {
  return { projectId, path };
}

export function musicVideoTools(projectId: string): readonly MusicVideoToolDef[] {
  const b = (path: string) => binding(projectId, path);
  return [
    {
      id: "inspiration",
      name: "Inspiration context",
      purpose: "Refs and notes that set the video’s mood",
      layout: { x: 16, y: 16, w: 300, h: 220 },
      primitives: [
        { id: "insp-grid", kind: "image_grid", label: "Reference board", binding: b("refs") },
        { id: "insp-notes", kind: "long_text", label: "Notes", binding: b("inspiration.notes") },
        { id: "insp-upload", kind: "upload", label: "Upload", binding: b("refs") },
      ],
    },
    {
      id: "script",
      name: "Script planner",
      purpose: "Story beats for the video",
      layout: { x: 332, y: 16, w: 300, h: 220 },
      primitives: [
        { id: "script-text", kind: "long_text", label: "Script", binding: b("script") },
        { id: "script-beats", kind: "item_list", label: "Beats", binding: b("sections") },
      ],
    },
    {
      id: "lyrics",
      name: "Lyrics planner",
      purpose: "Hooks, chorus, verse, bridge — song structure",
      layout: { x: 648, y: 16, w: 320, h: 220 },
      primitives: [
        { id: "lyrics-text", kind: "long_text", label: "Lyrics", binding: b("lyrics") },
        { id: "lyrics-sections", kind: "item_list", label: "Sections", binding: b("sections") },
        {
          id: "lyrics-kind",
          kind: "attribute_form",
          label: "Section type",
          binding: b("sections.kind"),
        },
      ],
    },
    {
      id: "song_gen",
      name: "Song gen",
      purpose: "Style, tempo, and voice-aware song generation",
      layout: { x: 16, y: 252, w: 300, h: 240 },
      generator: "song_gen",
      primitives: [
        { id: "song-prompt", kind: "prompt_field", label: "Prompt", binding: b("songPrompt") },
        {
          id: "song-attrs",
          kind: "attribute_form",
          label: "Style / tempo / voice",
          binding: b("song.attrs"),
        },
        { id: "song-play", kind: "media_transport", label: "Playback", binding: b("song.audio") },
      ],
    },
    {
      id: "shot_list",
      name: "Shot list planner",
      purpose: "Shots with a reference image each",
      layout: { x: 332, y: 252, w: 300, h: 240 },
      primitives: [
        { id: "shots-list", kind: "item_list", label: "Shots", binding: b("shots") },
        { id: "shot-ref", kind: "image_preview", label: "Shot reference", binding: b("shots.ref") },
      ],
    },
    {
      id: "clip_gen",
      name: "Clip generator",
      purpose: "Generate clips from shots and looks",
      layout: { x: 648, y: 252, w: 320, h: 240 },
      generator: "clip_gen",
      primitives: [
        { id: "clip-prompt", kind: "prompt_field", label: "Prompt", binding: b("clips.prompt") },
        { id: "clip-preview", kind: "media_transport", label: "Clip preview", binding: b("clips") },
      ],
    },
    {
      id: "compositor",
      name: "Canvas compositor",
      purpose: "Compose and edit clips / objects",
      layout: { x: 16, y: 508, w: 460, h: 220 },
      primitives: [
        { id: "comp-preview", kind: "image_preview", label: "Frame", binding: b("compositor.frame") },
        { id: "comp-timeline", kind: "timeline", label: "Edit timeline", binding: b("clips") },
        { id: "comp-region", kind: "image_region", label: "Region / crop", binding: b("compositor.region") },
      ],
    },
    {
      id: "storyboard",
      name: "Storyboard",
      purpose: "Ordered frames timed to song sections",
      layout: { x: 492, y: 508, w: 240, h: 220 },
      primitives: [
        { id: "sb-frames", kind: "image_grid", label: "Frames", binding: b("storyboard.frames") },
        { id: "sb-list", kind: "item_list", label: "Frame order", binding: b("storyboard") },
      ],
    },
    {
      id: "look_board",
      name: "Character / look board",
      purpose: "Faces, wardrobe, palette for consistency",
      layout: { x: 748, y: 508, w: 220, h: 220 },
      primitives: [
        { id: "look-grid", kind: "image_grid", label: "Looks", binding: b("refs.looks") },
        { id: "look-attrs", kind: "attribute_form", label: "Look attributes", binding: b("looks") },
      ],
    },
    {
      id: "lip_sync",
      name: "Lip-sync align",
      purpose: "Match performance to the song",
      layout: { x: 984, y: 16, w: 260, h: 220 },
      generator: "lip_sync",
      primitives: [
        { id: "lip-audio", kind: "media_transport", label: "Song", binding: b("song.audio") },
        { id: "lip-timeline", kind: "timeline", label: "Align", binding: b("lip_sync") },
      ],
    },
    {
      id: "beat_markers",
      name: "Beat & section markers",
      purpose: "Shared song timeline every tool pins to",
      layout: { x: 984, y: 252, w: 260, h: 240 },
      primitives: [
        { id: "beats-tl", kind: "timeline", label: "Sections & beats", binding: b("sections") },
      ],
    },
    {
      id: "render_queue",
      name: "Render / export queue",
      purpose: "Encode and ship cuts",
      layout: { x: 984, y: 508, w: 260, h: 220 },
      generator: "render_export",
      primitives: [
        { id: "rq-list", kind: "item_list", label: "Jobs", binding: b("render.jobs") },
        { id: "rq-progress", kind: "progress_row", label: "Progress", binding: b("render.progress") },
      ],
    },
    {
      id: "cost_tracker",
      name: "Cost tracker",
      purpose: "Spend for gens and renders",
      layout: { x: 492, y: 744, w: 240, h: 160 },
      primitives: [
        { id: "cost-table", kind: "spend_table", label: "Spend table", binding: b("spend") },
        { id: "cost-actions", kind: "action_buttons", label: "Actions", binding: b("spend.actions") },
      ],
    },
  ];
}
