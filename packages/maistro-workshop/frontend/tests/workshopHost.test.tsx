import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { App } from "../src/App";
import { materializeTemplate } from "../src/host/materialize";
import { MUSIC_VIDEO_TEMPLATE } from "../src/templates/music-video";
import { listTemplates, validateTemplate } from "../src/templates/store";
import { INSTANCE_ID_RE } from "../src/templates/types";
import { getWidget } from "../src/widgets/catalog";

afterEach(() => {
  cleanup();
  localStorage.clear();
  window.history.replaceState({}, "", "/");
});

function openMusicVideo() {
  window.history.replaceState({}, "", "/?template=music-video");
}

describe("template system", () => {
  it("ships templates as data that name registered widgets", () => {
    for (const template of listTemplates()) {
      expect(validateTemplate(template)).toEqual([]);
    }
  });

  it("keeps compositor copy on the Music video template, not on every template", () => {
    expect(MUSIC_VIDEO_TEMPLATE.primaryWidgetId).toBe("canvas-compositor");
    expect(MUSIC_VIDEO_TEMPLATE.kicker.toLowerCase()).toContain("compositor");
    expect(MUSIC_VIDEO_TEMPLATE.assetFlowHint?.toLowerCase()).toContain(
      "compositor",
    );
  });

  it("materializes Music video from layout defaults, not a page module", () => {
    const instances = materializeTemplate(MUSIC_VIDEO_TEMPLATE, "p1");
    expect(instances).toHaveLength(MUSIC_VIDEO_TEMPLATE.layoutDefaults.length);
    for (const inst of instances) {
      expect(INSTANCE_ID_RE.test(inst.id)).toBe(true);
      expect(getWidget(inst.widgetId)).toBeTruthy();
    }
    const compositor = instances.find((i) => i.widgetId === "canvas-compositor")!;
    expect(compositor.role).toBe("primary");
    for (const other of instances) {
      if (other.widgetId === "canvas-compositor") continue;
      expect(other.layout.w * other.layout.h).toBeLessThan(
        compositor.layout.w * compositor.layout.h,
      );
    }
  });

  it("does not overlap layout rectangles in any template defaults", () => {
    for (const template of listTemplates()) {
      const regions = template.layoutDefaults;
      for (let i = 0; i < regions.length; i++) {
        for (let j = i + 1; j < regions.length; j++) {
          const a = regions[i]!.layout;
          const b = regions[j]!.layout;
          const overlapX = a.x < b.x + b.w && a.x + a.w > b.x;
          const overlapY = a.y < b.y + b.h && a.y + a.h > b.y;
          expect(
            overlapX && overlapY,
            `${template.templateId}: ${regions[i]!.widgetId} overlaps ${regions[j]!.widgetId}`,
          ).toBe(false);
        }
      }
    }
  });

  it("does not overlap layout rectangles in Music video defaults", () => {
    const regions = MUSIC_VIDEO_TEMPLATE.layoutDefaults;
    for (let i = 0; i < regions.length; i++) {
      for (let j = i + 1; j < regions.length; j++) {
        const a = regions[i]!.layout;
        const b = regions[j]!.layout;
        const overlapX = a.x < b.x + b.w && a.x + a.w > b.x;
        const overlapY = a.y < b.y + b.h && a.y + a.h > b.y;
        expect(
          overlapX && overlapY,
          `${regions[i]!.widgetId} overlaps ${regions[j]!.widgetId}`,
        ).toBe(false);
      }
    }
  });

  it("does not keep a one-off template page module", () => {
    const pages = import.meta.glob("../src/**/*Page.tsx");
    expect(Object.keys(pages)).toEqual([]);
  });

  it("puts compositor only on image and video templates", () => {
    const imageOrVideo = new Set([
      "music-video",
      "short-film",
      "childrens-book",
      "flyer",
      "infographic",
    ]);
    for (const template of listTemplates()) {
      const usesCompositor = template.layoutDefaults.some(
        (row) => row.widgetId === "canvas-compositor",
      );
      expect(usesCompositor).toBe(imageOrVideo.has(template.templateId));
    }
  });

  it("opens starter pages onto the planned templates", () => {
    window.history.replaceState({}, "", "/?template=make");
    render(<App />);
    expect(screen.getByRole("button", { name: /Open Music video/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Open Deck builder/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Open Short film/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Open Children's book/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Open Music video/ }));
    expect(screen.getByText("Canvas compositor")).toBeTruthy();
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
  });

  it("shows the template library on Build and a dismissible tutorial on a starter page", () => {
    window.history.replaceState({}, "", "/?template=build");
    render(<App />);
    expect(screen.getByRole("button", { name: /Open Research/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Open Music video/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Open Plant shop/ })).toBeTruthy();
    const note = screen.getByLabelText("Tutorial note");
    expect((note as HTMLTextAreaElement).value).toMatch(/template/i);
    fireEvent.change(note, { target: { value: "I will open Music video from here." } });
    expect((screen.getByLabelText("Tutorial note") as HTMLTextAreaElement).value).toBe(
      "I will open Music video from here.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Dismiss tutorial" }));
    expect(screen.queryByLabelText("Tutorial note")).toBeNull();
  });

  it("starts a project template with tutorial content the user can edit or delete", () => {
    window.history.replaceState({}, "", "/?template=research");
    render(<App />);
    const source = screen.getByDisplayValue(/Tutorial source/i);
    fireEvent.change(source, { target: { value: "A paper I am reading" } });
    expect(screen.getByDisplayValue("A paper I am reading")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Delete A paper I am reading" }));
    expect(screen.queryByDisplayValue("A paper I am reading")).toBeNull();
  });

  it("keeps a dismissed tutorial gone after a reload", () => {
    window.history.replaceState({}, "", "/?template=plant-shop");
    const first = render(<App />);
    fireEvent.click(screen.getByRole("button", { name: /Delete Tutorial plant/i }));
    first.unmount();
    render(<App />);
    expect(screen.queryByDisplayValue(/Tutorial plant/i)).toBeNull();
  });

  it("lets a starter tab be deleted", () => {
    render(<App />);
    fireEvent.click(screen.getByRole("button", { name: "Delete Build tab" }));
    expect(screen.queryByRole("button", { name: "Build" })).toBeNull();
    expect(screen.getByRole("button", { name: "Know" })).toBeTruthy();
  });
});

describe("WorkshopHost", () => {
  it("renders compositor stage and supporting widgets from the template", () => {
    openMusicVideo();
    render(<App />);
    expect(screen.getByTestId("workshop-canvas")).toBeTruthy();
    expect(screen.getByText("Canvas compositor")).toBeTruthy();
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
    expect(screen.getByText("Song gen")).toBeTruthy();
    expect(screen.getByText("Cost tracker")).toBeTruthy();
    expect(
      screen.getAllByText(/compositor is the main stage/i).length,
    ).toBeGreaterThan(0);
  });

  it("always shows the shared asset shelf on the compositor", () => {
    openMusicVideo();
    render(<App />);
    const shelf = screen.getByTestId("asset-shelf");
    expect(within(shelf).getByText("Asset shelf")).toBeTruthy();
    expect(within(shelf).getByText(/No rows yet/i)).toBeTruthy();
  });

  it("shows exactly one Ask Agent per empty widget including compositor (R32)", () => {
    openMusicVideo();
    render(<App />);
    const lyrics = screen.getByText("Lyrics planner").closest("article")!;
    expect(within(lyrics).queryByText("Ask Agent to fill this")).toBeNull();
    expect(screen.getAllByText("Ask Agent to fill this")).toHaveLength(
      MUSIC_VIDEO_TEMPLATE.layoutDefaults.length - 1,
    );
  });

  it("keeps unavailable / generate chrome out of widget faces (R33/R35)", () => {
    openMusicVideo();
    render(<App />);
    const canvas = screen.getByTestId("workshop-canvas");
    expect(within(canvas).queryByText(/Can't run this yet/i)).toBeNull();
    expect(within(canvas).queryByText(/isn't wired/i)).toBeNull();
    expect(within(canvas).queryByText("Generate song")).toBeNull();
    expect(within(canvas).queryByText("Generate clip")).toBeNull();
  });

  it("surfaces generator unavailability in the bar when the user tries (R35)", () => {
    openMusicVideo();
    render(<App />);
    const song = screen.getByText("Song gen").closest("article")!;
    fireEvent.click(within(song).getByText("Ask Agent to fill this"));
    expect(screen.getByText(/Filling Song gen/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Generate song" }));
    expect(screen.getByText(/Can't run this yet/i)).toBeTruthy();
    expect(within(song).queryByText(/Can't run this yet/i)).toBeNull();
  });

  it("shows dashed primitive slots on the widget when Edit is pressed (R45 B)", () => {
    openMusicVideo();
    render(<App />);
    const cost = screen.getByText("Cost tracker").closest("article")!;
    const editBtn = within(cost)
      .getAllByRole("button")
      .find((b) => b.textContent === "Edit");
    fireEvent.click(editBtn!);
    expect(screen.getByText("Spend table")).toBeTruthy();
    expect(screen.getByText("+ Add a primitive")).toBeTruthy();
  });

  it("dismisses a support widget immediately with Undo; keeps compositor (R43)", () => {
    openMusicVideo();
    render(<App />);
    const inspiration = screen
      .getByText("Inspiration context")
      .closest("article")!;
    fireEvent.click(within(inspiration).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Inspiration context")).toBeNull();
    expect(screen.getByText(/Inspiration context removed/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText("Inspiration context")).toBeTruthy();

    const compositor = screen.getByText("Canvas compositor").closest("article")!;
    fireEvent.click(within(compositor).getByRole("button", { name: "Dismiss" }));
    expect(screen.getByText("Canvas compositor")).toBeTruthy();
    expect(screen.getByText(/keep it on the page/i)).toBeTruthy();
  });

  it("declares which asset kinds supporting widgets publish", () => {
    expect(getWidget("song-gen")!.publishes).toContain("song");
    expect(getWidget("clip-gen")!.publishes).toContain("clip");
    expect(getWidget("shot-list")!.publishes).toContain("shot");
    expect(getWidget("canvas-compositor")!.publishes).toEqual([]);
  });
});
