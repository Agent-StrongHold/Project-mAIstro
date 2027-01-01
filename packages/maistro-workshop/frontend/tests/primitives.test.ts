import { describe, expect, it } from "vitest";
import {
  PRIMITIVE_KIND_LABELS,
  capabilityStatus,
  type PrimitiveKind,
} from "../src/primitives/types";
import { emptyMusicVideoProject } from "../src/widgets/musicVideoProject";
import { MUSIC_VIDEO_TEMPLATE } from "../src/templates/music-video";
import { getWidget } from "../src/widgets/catalog";

describe("capabilityStatus", () => {
  it("never claims generators are ready in slice 1", () => {
    for (const cap of [
      "song_gen",
      "clip_gen",
      "image_gen",
      "lip_sync",
      "render_export",
    ] as const) {
      const status = capabilityStatus(cap);
      expect(status.state).toBe("unavailable");
      if (status.state === "unavailable") {
        expect(status.reason.toLowerCase()).toContain("can't run this yet");
      }
    }
  });
});

describe("primitive catalog labels", () => {
  it("labels every primitive kind", () => {
    const kinds = Object.keys(PRIMITIVE_KIND_LABELS) as PrimitiveKind[];
    expect(kinds.length).toBeGreaterThanOrEqual(12);
    for (const kind of kinds) {
      expect(PRIMITIVE_KIND_LABELS[kind].length).toBeGreaterThan(0);
    }
  });
});

describe("music video template wiring", () => {
  it("starts with an empty project and empty asset shelf (no canned content)", () => {
    const project = emptyMusicVideoProject();
    expect(project.assets).toEqual([]);
    expect(project.composition).toEqual([]);
    expect(project.sections).toEqual([]);
    expect(project.shots).toEqual([]);
    expect(project.script).toBe("");
    expect(project.lyrics).toBe("");
    expect(project.lyricParts).toEqual([]);
    expect(project.lyricOrder).toEqual([]);
    expect(project.notes).toEqual({});
  });

  it("composes catalog widgets from primitives", () => {
    for (const region of MUSIC_VIDEO_TEMPLATE.layoutDefaults) {
      const widget = getWidget(region.widgetId)!;
      expect(widget.primitives.length).toBeGreaterThan(0);
      for (const prim of widget.primitives) {
        expect(prim.kind in PRIMITIVE_KIND_LABELS).toBe(true);
      }
    }
  });
});
