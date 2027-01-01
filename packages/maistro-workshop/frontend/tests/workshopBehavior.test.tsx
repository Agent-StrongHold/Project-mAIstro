import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import workshopCss from "../src/styles.css?raw";
import { WorkshopHost } from "../src/host/WorkshopHost";
import {
  clearRoomAround,
  fitLayout,
  layoutUnpinned,
  relatedWidgetIds,
  needsTempLayout,
  relatedWidgetsFar,
  roomForGrowth,
  tempLayoutFor,
} from "../src/host/layout";
import { suggestWidgets } from "../src/host/findWidgets";
import { BLANK_TEMPLATE } from "../src/templates/blank";
import { MUSIC_VIDEO_TEMPLATE } from "../src/templates/music-video";
import { listTemplates, validateTemplate } from "../src/templates/store";
import { WIDGET_CATALOG } from "../src/widgets/catalog";

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function widget(title: string): HTMLElement {
  return screen.getByText(title).closest("article")!;
}

function sendBar(text: string) {
  const input = screen.getByLabelText("Ask the Agent");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
}

describe("blank template is data, not a page", () => {
  it("registers a blank template with no widgets", () => {
    expect(listTemplates().some((t) => t.templateId === "blank")).toBe(true);
    expect(validateTemplate(BLANK_TEMPLATE)).toEqual([]);
    expect(BLANK_TEMPLATE.layoutDefaults).toEqual([]);
    expect(BLANK_TEMPLATE.primaryWidgetId).toBeNull();
  });
});

describe("empty page (R39)", () => {
  it("leaves the canvas blank and asks in the bar what to put there", () => {
    render(<WorkshopHost templateId="blank" />);
    const canvas = screen.getByTestId("workshop-canvas");
    expect(within(canvas).queryByRole("article")).toBeNull();
    expect(screen.getByText(/what do you want to put/i)).toBeTruthy();
  });
});

describe("Move unlocks drag and resize (R37)", () => {
  it("keeps widgets locked until Move, then header drag moves and pins", () => {
    render(<WorkshopHost templateId="music-video" />);
    const lyrics = widget("Lyrics planner");
    const before = lyrics.getAttribute("style") ?? "";
    fireEvent.pointerDown(lyrics.querySelector(".tool-hd")!, {
      clientX: 900,
      clientY: 160,
      pointerId: 1,
    });
    fireEvent.pointerMove(lyrics.querySelector(".tool-hd")!, {
      clientX: 940,
      clientY: 200,
      pointerId: 1,
    });
    fireEvent.pointerUp(lyrics.querySelector(".tool-hd")!, { pointerId: 1 });
    expect(widget("Lyrics planner").getAttribute("style")).toBe(before);

    fireEvent.click(within(lyrics).getByRole("button", { name: "Move" }));
    const unlocked = widget("Lyrics planner");
    fireEvent.mouseDown(unlocked.querySelector(".tool-hd")!, {
      clientX: 900,
      clientY: 160,
    });
    fireEvent.mouseMove(document, { clientX: 940, clientY: 200 });
    fireEvent.mouseUp(document);
    const after = widget("Lyrics planner");
    expect(after.getAttribute("style")).not.toBe(before);
    expect(within(after).getByRole("button", { name: "Unpin" })).toBeTruthy();
  });

  it("resizes from the corner after Move and pins the new size", () => {
    render(<WorkshopHost templateId="music-video" />);
    const cost = widget("Cost tracker");
    const before = cost.getAttribute("style") ?? "";
    fireEvent.click(within(cost).getByRole("button", { name: "Move" }));
    const handle = widget("Cost tracker").querySelector("[data-resize-handle]");
    expect(handle).toBeTruthy();
    fireEvent.mouseDown(handle!, { clientX: 1200, clientY: 620 });
    fireEvent.mouseMove(document, { clientX: 1240, clientY: 660 });
    fireEvent.mouseUp(document);
    const after = widget("Cost tracker");
    expect(after.getAttribute("style")).not.toBe(before);
    expect(within(after).getByRole("button", { name: "Unpin" })).toBeTruthy();
  });
});

describe("Pin owns position; Agent lays out unpinned (R40/R42)", () => {
  it("keeps a pinned widget still when a new widget is added", () => {
    render(<WorkshopHost templateId="music-video" />);
    const lyrics = widget("Lyrics planner");
    fireEvent.click(within(lyrics).getByRole("button", { name: "Pin here" }));
    const pinnedStyle = widget("Lyrics planner").getAttribute("style");

    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    sendBar("write lyrics");
    fireEvent.click(screen.getByRole("button", { name: /Place Lyrics planner/i }));

    expect(
      screen.getAllByText("Lyrics planner")[0]!.closest("article")!.getAttribute("style"),
    ).toBe(pinnedStyle);
    expect(screen.getAllByText("Lyrics planner").length).toBeGreaterThan(1);
    const compositor = widget("Canvas compositor").getAttribute("style") ?? "";
    const added = screen.getAllByText("Lyrics planner")[1]!.closest("article")!;
    const addedStyle = added.getAttribute("style") ?? "";
    expect(addedStyle).not.toBe(compositor);
  });

  it("hands position and size back to the Agent on Unpin", () => {
    const pinned = MUSIC_VIDEO_TEMPLATE.layoutDefaults.map((region, i) => ({
      id: `w${i}`,
      pinned: region.widgetId === "lyrics",
      layout: region.layout,
      role: region.role ?? "support",
    }));
    const moved = pinned.map((row) =>
      row.id === "w2" ? { ...row, layout: { x: 40, y: 40, w: 180, h: 90 } } : row,
    );
    const afterUnpin = layoutUnpinned(
      moved.map((row) =>
        row.id === "w2" ? { ...row, pinned: false } : row,
      ),
    );
    const lyrics = afterUnpin.find((row) => row.id === "w2")!;
    expect(lyrics.layout).not.toEqual({ x: 40, y: 40, w: 180, h: 90 });
  });
});

describe("Add widget finds by need (R27)", () => {
  it("starts a bar interview and never offers fill content as tools", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    expect(screen.getByText(/what do you need/i)).toBeTruthy();
    expect(screen.queryByText(/Pull from this page/i)).toBeNull();
  });

  it("suggests matching widgets and says what each one does", () => {
    const hits = suggestWidgets("lyrics and story", WIDGET_CATALOG);
    expect(hits.some((w) => w.widgetId === "lyrics")).toBe(true);
    expect(hits[0]?.purpose.length).toBeGreaterThan(0);
  });

  it("places the chosen widget only after the user picks it", () => {
    render(<WorkshopHost templateId="blank" />);
    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    sendBar("write lyrics");
    expect(screen.queryByText("Lyrics planner")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Place Lyrics planner/i }));
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
  });
});

describe("Create widget is a bar draft (R38)", () => {
  it("asks one question at a time and puts nothing on the page until finished", () => {
    render(<WorkshopHost templateId="blank" />);
    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    fireEvent.click(screen.getByRole("button", { name: /Create a new widget/i }));
    expect(screen.getByText(/what should this widget be called/i)).toBeTruthy();
    sendBar("Cue sheet");
    expect(screen.queryByText("Cue sheet")).toBeNull();
    expect(screen.getByText(/what should it show/i)).toBeTruthy();
    sendBar("Timed cue notes");
    expect(screen.getByText(/which project data/i)).toBeTruthy();
    sendBar("none");
    expect(screen.getByText(/what actions/i)).toBeTruthy();
    sendBar("none");
    expect(screen.getByText("Cue sheet")).toBeTruthy();
    expect(screen.getByText(/can't back/i)).toBeTruthy();
  });
});

function clearLyricsTutorial() {
  const lyrics = widget("Lyrics planner");
  const remove = within(lyrics).queryByRole("button", { name: "Remove part" });
  if (remove) fireEvent.click(remove);
}

describe("Fill interview stays in the bar (R33/R34)", () => {
  it("asks one question at a time when the page has nothing to reuse", () => {
    render(<WorkshopHost templateId="music-video" />);
    clearLyricsTutorial();
    fireEvent.click(
      within(widget("Lyrics planner")).getByText("Ask Agent to fill this"),
    );
    expect(screen.queryByRole("button", { name: /Pull from this page/i })).toBeNull();
    expect(screen.getByText(/what should go in/i)).toBeTruthy();
    expect(within(widget("Lyrics planner")).getByText("Ask Agent to fill this")).toBeTruthy();
  });

  it("writes the user's words into the widget and does not invent content", () => {
    render(<WorkshopHost templateId="music-video" />);
    clearLyricsTutorial();
    fireEvent.click(
      within(widget("Lyrics planner")).getByText("Ask Agent to fill this"),
    );
    sendBar("Night drive, keep the chorus short");
    expect(screen.getByText("Night drive, keep the chorus short")).toBeTruthy();
    expect(within(widget("Lyrics planner")).queryByText("Ask Agent to fill this")).toBeNull();
  });

  it("offers a short choice list when this page already has reusable fill data", () => {
    render(<WorkshopHost templateId="music-video" />);
    clearLyricsTutorial();
    fireEvent.click(
      within(widget("Lyrics planner")).getByText("Ask Agent to fill this"),
    );
    sendBar("Night drive, keep the chorus short");
    fireEvent.click(
      within(widget("Script planner")).getByText("Ask Agent to fill this"),
    );
    expect(screen.getByRole("button", { name: /Pull from this page/i })).toBeTruthy();
    expect(screen.getByRole("button", { name: "I’ll describe it" })).toBeTruthy();
  });
});

describe("Edit interviews in the bar (R44/R45)", () => {
  it("asks a follow-up when Configure is pressed on a dashed slot", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(within(widget("Cost tracker")).getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Configure" })[0]!);
    expect(screen.getByText(/which project data/i)).toBeTruthy();
  });
});

function box(title: string): { x: number; y: number; w: number; h: number } {
  const style = widget(title).getAttribute("style") ?? "";
  const x = Number(/left:\s*(\d+)px/.exec(style)?.[1] ?? 0);
  const y = Number(/top:\s*(\d+)px/.exec(style)?.[1] ?? 0);
  const w = Number(/width:\s*(\d+)px/.exec(style)?.[1] ?? 0);
  const h = Number(/height:\s*(\d+)px/.exec(style)?.[1] ?? 0);
  return { x, y, w, h };
}

function overlaps(
  a: { x: number; y: number; w: number; h: number },
  b: { x: number; y: number; w: number; h: number },
): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

describe("Dynamic widgets shrink and grow", () => {
  it("lets unpinned widgets shrink and grow, and leaves pinned widgets the same size", () => {
    render(<WorkshopHost templateId="music-video" />);
    const lyrics = widget("Lyrics planner");
    expect(within(lyrics).getByRole("button", { name: "Shrink" }).textContent).toBe("−");
    expect(within(lyrics).getByRole("button", { name: "Grow" }).textContent).toBe("+");

    const lyricsBefore = box("Lyrics planner");
    const songBefore = box("Song gen");
    const costBefore = box("Cost tracker");

    fireEvent.click(within(lyrics).getByRole("button", { name: "Pin here" }));
    expect(within(widget("Lyrics planner")).queryByRole("button", { name: "Shrink" })).toBeNull();
    expect(within(widget("Lyrics planner")).queryByRole("button", { name: "Grow" })).toBeNull();
    sendBar("shrink Lyrics planner");
    expect(box("Lyrics planner")).toEqual(lyricsBefore);
    expect(screen.getByText(/pinned and stays the same size/i)).toBeTruthy();

    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Unpin" }));
    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Shrink" }));
    expect(widget("Lyrics planner").className).toMatch(/minimal/);
    expect(box("Lyrics planner").h).toBeLessThanOrEqual(72);
    expect(widget("Lyrics planner").className).not.toMatch(/pinned/);
    expect(box("Song gen")).toEqual(songBefore);
    expect(box("Cost tracker")).toEqual(costBefore);

    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Grow" }));
    expect(widget("Lyrics planner").className).not.toMatch(/minimal/);
    expect(box("Lyrics planner")).toEqual(lyricsBefore);

    sendBar("grow Lyrics planner");
    const lyricsOpen = box("Lyrics planner");
    expect(lyricsOpen.w).toBeGreaterThan(lyricsBefore.w);
    expect(lyricsOpen.h).toBeGreaterThan(lyricsBefore.h);
    expect(box("Song gen")).toEqual(songBefore);
    expect(within(widget("Lyrics planner")).getByRole("button", { name: "Add part" })).toBeTruthy();

    sendBar("shrink Cost tracker");
    expect(widget("Cost tracker").className).toMatch(/minimal/);
    expect(box("Lyrics planner")).toEqual(lyricsOpen);
  });

  it("grows the selected unpinned widget back to the size it needs", () => {
    render(<WorkshopHost templateId="music-video" />);
    const before = box("Lyrics planner");
    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Shrink" }));
    expect(widget("Lyrics planner").className).toMatch(/minimal/);

    fireEvent.click(within(widget("Lyrics planner")).getByText("Lyrics planner"));
    expect(widget("Lyrics planner").className).not.toMatch(/minimal/);
    expect(box("Lyrics planner")).toEqual(before);
    expect(within(widget("Lyrics planner")).getByRole("button", { name: "Add part" })).toBeTruthy();

    fireEvent.click(within(widget("Song gen")).getByRole("button", { name: "Pin here" }));
    const songPinned = box("Song gen");
    fireEvent.click(within(widget("Song gen")).getByText("Song gen"));
    expect(box("Song gen")).toEqual(songPinned);
  });

  it("moves unpinned widgets out from under a grown widget and leaves pinned ones", () => {
    const grown = fitLayout({ x: 848, y: 188, w: 400, h: 700 }, 400, 1200);
    expect(grown.h).toBeGreaterThan(700);
    const next = clearRoomAround(
      [
        {
          id: "lyrics",
          pinned: false,
          layout: grown,
          role: "support",
        },
        {
          id: "song",
          pinned: true,
          layout: { x: 848, y: 896, w: 194, h: 220 },
          role: "support",
        },
        {
          id: "cost",
          pinned: false,
          layout: { x: 1054, y: 1124, w: 194, h: 180 },
          role: "support",
        },
      ],
      "lyrics",
    );
    const lyrics = next.find((row) => row.id === "lyrics")!;
    const song = next.find((row) => row.id === "song")!;
    const cost = next.find((row) => row.id === "cost")!;
    expect(song.layout).toEqual({ x: 848, y: 896, w: 194, h: 220 });
    expect(lyrics.layout.h).toBeLessThan(grown.h);
    expect(overlaps(lyrics.layout, song.layout)).toBe(false);
    expect(overlaps(lyrics.layout, cost.layout)).toBe(false);
    expect(cost.layout.w).toBe(194);
    expect(cost.layout.h).toBe(180);
  });

  it("opens a temporary layout when linked widgets sit in far corners", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(screen.getByRole("button", { name: /Edit Context Links/i }));
    fireEvent.click(widget("Lyrics planner"));
    fireEvent.click(widget("Lip-sync align"));
    fireEvent.click(screen.getByRole("button", { name: /Edit Context Links/i }));

    fireEvent.click(within(widget("Lyrics planner")).getByText("Lyrics planner"));
    const temp = document.querySelector(".canvas.temp-layout") as HTMLElement;
    expect(temp).toBeTruthy();
    expect(within(temp).getByText("Lyrics planner")).toBeTruthy();
    expect(within(temp).getByText("Lip-sync align")).toBeTruthy();
    expect(within(temp).queryByText("Cost tracker")).toBeNull();
    expect(screen.getByTestId("page-underlay")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Temporary layout" })).toBeTruthy();
    expect(screen.getByText(/Escape goes back/i)).toBeTruthy();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(document.querySelector(".canvas.temp-layout")).toBeNull();
    expect(screen.getByText("Cost tracker")).toBeTruthy();
    expect(screen.queryByText(/Escape goes back/i)).toBeNull();
    fireEvent.click(within(widget("Cost tracker")).getByText("Cost tracker"));
    expect(document.querySelector(".canvas.temp-layout")).toBeNull();
  });

  it("asks before a temporary layout when the set is only the current widget", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(within(widget("Song gen")).getByRole("button", { name: "Pin here" }));
    expect(
      needsTempLayout(
        "lyrics",
        ["lyrics"],
        [
          { id: "lyrics", pinned: false, layout: { x: 848, y: 188, w: 400, h: 700 }, role: "support" },
          { id: "song", pinned: true, layout: { x: 848, y: 896, w: 194, h: 220 }, role: "support" },
        ],
        400,
        900,
      ),
    ).toBe(true);
    fireEvent.click(within(widget("Lyrics planner")).getByText("Lyrics planner"));
    expect(document.querySelector(".canvas.temp-layout")).toBeNull();
  });

  it("does not treat two clicks in a row as widgets that belong together", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(within(widget("Lyrics planner")).getByText("Lyrics planner"));
    fireEvent.click(within(widget("Lip-sync align")).getByText("Lip-sync align"));
    expect(document.querySelector(".canvas.temp-layout")).toBeNull();
  });

  it("treats far linked widgets as needing a temporary layout, and refuses growth that leaves the canvas", () => {
    const ids = relatedWidgetIds(
      "lyrics",
      [
        { id: "lyrics", mark: null },
        { id: "lip", mark: null },
        { id: "cost", mark: "minus" },
      ],
      [{ fromId: "lyrics", toId: "lip" }],
    );
    expect(ids).toEqual(["lyrics", "lip"]);
    expect(
      relatedWidgetsFar(ids, [
        { id: "lyrics", layout: { x: 848, y: 188, w: 400, h: 700 } },
        { id: "lip", layout: { x: 1047, y: 1312, w: 201, h: 228 } },
      ]),
    ).toBe(true);
    expect(
      roomForGrowth(
        { x: 848, y: 188, w: 400, h: 700 },
        400,
        1600,
        [{ id: "lyrics", pinned: false, layout: { x: 848, y: 188, w: 400, h: 700 }, role: "support" }],
        "lyrics",
      ),
    ).toBe(true);
    expect(
      needsTempLayout(
        "lyrics",
        ["lyrics"],
        [
          { id: "lyrics", pinned: false, layout: { x: 848, y: 188, w: 400, h: 700 }, role: "support" },
          { id: "song", pinned: true, layout: { x: 848, y: 896, w: 194, h: 220 }, role: "support" },
        ],
        400,
        900,
      ),
    ).toBe(true);
    const placed = tempLayoutFor(
      [
        { id: "lyrics", layout: { x: 848, y: 188, w: 400, h: 700 }, neededW: 400, neededH: 900 },
        { id: "lip", layout: { x: 1047, y: 1312, w: 201, h: 228 } },
      ],
      "lyrics",
    );
    expect(placed.lyrics!.h).toBeGreaterThanOrEqual(900);
    expect(placed.lip!.y).toBeGreaterThanOrEqual(placed.lyrics!.y);
  });
});

describe("Zoom fills the window (R9–R11)", () => {
  it("zooms a widget to fill the canvas and Escape zooms back out", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.doubleClick(within(widget("Lyrics planner")).getByText("Lyrics planner"));
    const zoomed = document.querySelector("article.zoomed");
    expect(zoomed).toBeTruthy();
    expect(screen.getByRole("button", { name: "Lyrics planner" })).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(document.querySelector("article.zoomed")).toBeNull();
  });
});

describe("Context links stay hidden until the corner control (R20–R21)", () => {
  it("draws an orthogonal link after clicking two widgets in edit mode", () => {
    render(<WorkshopHost templateId="music-video" />);
    expect(screen.queryByTestId("context-link")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Edit Context Links/i }));
    fireEvent.click(widget("Lyrics planner"));
    fireEvent.click(widget("Canvas compositor"));
    expect(screen.getByTestId("context-link")).toBeTruthy();
  });

  it("marks a whole widget plus or minus from the Agent bar while editing links", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(screen.getByRole("button", { name: /Edit Context Links/i }));
    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Plus" }));
    expect(widget("Lyrics planner").className).toMatch(/mark-plus/);
    fireEvent.click(within(widget("Cost tracker")).getByRole("button", { name: "Minus" }));
    expect(widget("Cost tracker").className).toMatch(/mark-minus/);
  });
});

describe("Suggestions wait for Pin / Not this (R31)", () => {
  it("does not put canned suggestion boxes on a fresh template page", () => {
    render(<WorkshopHost templateId="music-video" />);
    expect(screen.queryByText("Not this")).toBeNull();
    expect(document.querySelector(".suggestion")).toBeNull();
  });

  it("shows one Ask on a widget placed from the catalog", () => {
    render(<WorkshopHost templateId="blank" />);
    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    sendBar("lyrics");
    fireEvent.click(screen.getByRole("button", { name: /Place Lyrics planner/i }));
    expect(
      within(widget("Lyrics planner")).getAllByText("Ask Agent to fill this"),
    ).toHaveLength(1);
  });

  it("places an exact-name find as a dashed proposal until Pin", () => {
    render(<WorkshopHost templateId="blank" />);
    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    sendBar("Lyrics planner");
    const proposal = document.querySelector(".suggestion") as HTMLElement;
    expect(proposal).toBeTruthy();
    expect(within(proposal).getByRole("button", { name: /^Pin$/ })).toBeTruthy();
    expect(within(proposal).getByRole("button", { name: "Not this" })).toBeTruthy();
    expect(screen.queryByRole("article")).toBeNull();
    fireEvent.click(within(proposal).getByRole("button", { name: /^Pin$/ }));
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
  });
});

describe("Lyrics planner structure", () => {
  it("starts with no required chorus, bridge, or hook, and can set order and repeats", () => {
    render(<WorkshopHost templateId="music-video" />);
    clearLyricsTutorial();
    const lyrics = widget("Lyrics planner");
    expect(within(lyrics).queryByLabelText("Chorus")).toBeNull();
    expect(within(lyrics).queryByLabelText("Bridge")).toBeNull();
    expect(within(lyrics).queryByLabelText("Hook")).toBeNull();
    expect(within(lyrics).getByRole("button", { name: "Add part" })).toBeTruthy();
    expect(within(lyrics).getByLabelText("Order")).toBeTruthy();

    fireEvent.change(within(lyrics).getByLabelText("New part kind"), {
      target: { value: "verse" },
    });
    fireEvent.click(within(lyrics).getByRole("button", { name: "Add part" }));
    fireEvent.change(within(lyrics).getByLabelText("New part kind"), {
      target: { value: "chorus" },
    });
    fireEvent.click(within(lyrics).getByRole("button", { name: "Add part" }));

    const partTexts = within(lyrics).getAllByLabelText(/part text/i);
    fireEvent.change(partTexts[0]!, { target: { value: "Headlights on the empty road" } });
    fireEvent.change(partTexts[1]!, { target: { value: "Keep the chorus short" } });

    fireEvent.click(within(lyrics).getByRole("button", { name: "Repeat Chorus" }));
    const order = within(lyrics).getByLabelText("Order");
    expect(within(order).getAllByRole("listitem").map((row) => row.textContent)).toEqual([
      expect.stringContaining("Verse"),
      expect.stringContaining("Chorus"),
      expect.stringContaining("Chorus"),
    ]);
    fireEvent.click(within(order).getAllByRole("button", { name: "Move up" })[2]!);
    expect(within(order).getAllByRole("listitem").map((row) => row.textContent)).toEqual([
      expect.stringContaining("Verse"),
      expect.stringContaining("Chorus"),
      expect.stringContaining("Chorus"),
    ]);
    fireEvent.click(within(order).getAllByRole("button", { name: "Move down" })[0]!);
    expect(within(order).getAllByRole("listitem")[0]!.textContent).toMatch(/Chorus/);
  });
});

describe("Empty widgets show their own controls", () => {
  it("shows different controls on empty widgets instead of the same blank Ask face", () => {
    render(<WorkshopHost templateId="music-video" />);

    const lyrics = widget("Lyrics planner");
    expect(within(lyrics).getAllByLabelText("Parts").length).toBeGreaterThan(0);
    expect(within(lyrics).getByLabelText("Order")).toBeTruthy();
    expect(within(lyrics).getByRole("button", { name: "Add part" })).toBeTruthy();
    expect(within(lyrics).getByDisplayValue(/Tutorial — write a part/i)).toBeTruthy();
    expect(within(lyrics).queryByText("Ask Agent to fill this")).toBeNull();

    const song = widget("Song gen");
    expect(within(song).getByLabelText("Prompt")).toBeTruthy();
    expect(within(song).getByLabelText("Style")).toBeTruthy();
    expect(within(song).getByRole("button", { name: "Play" })).toBeTruthy();

    const beats = widget("Beat & section markers");
    expect(within(beats).getByLabelText("Sections & beats")).toBeTruthy();
    expect(beats.querySelector(".primitive-timeline")).toBeTruthy();

    const inspiration = widget("Inspiration context");
    expect(within(inspiration).getByRole("button", { name: "Browse" })).toBeTruthy();
    expect(within(inspiration).getByRole("button", { name: "Upload" })).toBeTruthy();

    const compositor = widget("Canvas compositor");
    expect(within(compositor).getByLabelText("Stage")).toBeTruthy();
    expect(within(compositor).getByLabelText("Edit timeline")).toBeTruthy();
    expect(within(compositor).getByText("Asset shelf")).toBeTruthy();

    expect(screen.queryByText("Night drive")).toBeNull();
  });

  it("lets the user type into an empty text field and keeps that text", () => {
    render(<WorkshopHost templateId="music-video" />);
    const lyrics = widget("Lyrics planner");
    clearLyricsTutorial();
    fireEvent.click(within(lyrics).getByRole("button", { name: "Add part" }));
    fireEvent.change(within(lyrics).getByLabelText("Verse part text"), {
      target: { value: "Night drive, keep the chorus short" },
    });
    expect(screen.getByDisplayValue("Night drive, keep the chorus short")).toBeTruthy();
  });

  it("says upload cannot run yet in the bar, not on the widget", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(within(widget("Inspiration context")).getByRole("button", { name: "Upload" }));
    expect(screen.getByText(/can't run this yet/i)).toBeTruthy();
    expect(within(widget("Inspiration context")).queryByText(/can't run this yet/i)).toBeNull();
  });
});

describe("Edit Done and primitive collection", () => {
  it("leaves Edit mode when Done is pressed in the bar", () => {
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(within(widget("Cost tracker")).getByRole("button", { name: "Edit" }));
    expect(screen.getByText("+ Add a primitive")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByText("+ Add a primitive")).toBeNull();
    expect(
      within(widget("Cost tracker")).getByText("Ask Agent to fill this"),
    ).toBeTruthy();
  });

  it("hides a removed primitive after leaving Edit", () => {
    render(<WorkshopHost templateId="music-video" />);
    clearLyricsTutorial();
    fireEvent.click(
      within(widget("Lyrics planner")).getByText("Ask Agent to fill this"),
    );
    sendBar("Night drive, keep the chorus short");
    expect(screen.getByDisplayValue("Night drive, keep the chorus short")).toBeTruthy();
    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Edit" }));
    const lyricsSlot = screen
      .getByText("Parts")
      .closest(".dashed-slot") as HTMLElement;
    fireEvent.click(within(lyricsSlot).getByRole("button", { name: "Remove" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByDisplayValue("Night drive, keep the chorus short")).toBeNull();
  });

  it("shows an added primitive after leaving Edit", () => {
    render(<WorkshopHost templateId="music-video" />);
    clearLyricsTutorial();
    fireEvent.click(
      within(widget("Lyrics planner")).getByText("Ask Agent to fill this"),
    );
    sendBar("Night drive, keep the chorus short");
    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Edit" }));
    fireEvent.click(screen.getByRole("button", { name: "Add item list" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(
      within(widget("Lyrics planner")).getByDisplayValue(
        "Night drive, keep the chorus short",
      ),
    ).toBeTruthy();
    expect(within(widget("Lyrics planner")).getByLabelText("item list")).toBeTruthy();
  });
});

describe("Saved widget combo is a viewport page (R16)", () => {
  it("saves the current combo and opens it from a small named zoomlink", () => {
    vi.useFakeTimers();
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(screen.getByRole("button", { name: "Save this page" }));
    const zoomlink = screen.getByRole("button", { name: /Open Music video \/ Cut/i });
    expect(zoomlink.className).toMatch(/zoomlink/);
    fireEvent.click(zoomlink);
    expect(document.querySelector(".canvas.zoom-in")).toBeTruthy();
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(document.querySelector(".canvas.saved-page")).toBeTruthy();
    fireEvent.keyDown(window, { key: "Escape" });
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(document.querySelector(".canvas.saved-page")).toBeNull();
  });

  it("jumps straight to the saved page when the OS asks for reduced motion", () => {
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: query.includes("prefers-reduced-motion"),
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(screen.getByRole("button", { name: "Save this page" }));
    fireEvent.click(screen.getByRole("button", { name: /Open Music video \/ Cut/i }));
    expect(document.querySelector(".canvas.zoom-in")).toBeNull();
    expect(document.querySelector(".canvas.saved-page")).toBeTruthy();
  });

  it("zooms back out when the browser goes Back", () => {
    vi.useFakeTimers();
    render(<WorkshopHost templateId="music-video" />);
    fireEvent.click(screen.getByRole("button", { name: "Save this page" }));
    fireEvent.click(screen.getByRole("button", { name: /Open Music video \/ Cut/i }));
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(document.querySelector(".canvas.saved-page")).toBeTruthy();
    fireEvent.popState(window);
    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(document.querySelector(".canvas.saved-page")).toBeNull();
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
  });
});

describe("Ignored on-page suggestions (R41)", () => {
  function showLyricsSuggestion() {
    render(<WorkshopHost templateId="blank" />);
    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    sendBar("Lyrics planner");
    expect(document.querySelector(".suggestion")).toBeTruthy();
  }

  function revisitBlank() {
    fireEvent(window, new Event("pagehide"));
    cleanup();
    render(<WorkshopHost templateId="blank" />);
  }

  it("keeps the dashed proposal through four ignored visits", () => {
    showLyricsSuggestion();
    for (let visit = 0; visit < 4; visit += 1) revisitBlank();
    expect(document.querySelector(".suggestion")).toBeTruthy();
    expect(screen.queryByRole("article")).toBeNull();
  });

  it("places the suggestion on the fifth ignored visit and offers Undo", () => {
    showLyricsSuggestion();
    for (let visit = 0; visit < 5; visit += 1) revisitBlank();
    expect(document.querySelector(".suggestion")).toBeNull();
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
    expect(
      screen.getByText(/Accepted earlier suggestion after 5 visits: place Lyrics planner/i),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.queryByText("Lyrics planner")).toBeNull();
  });

  it("does not place the suggestion after Not this", () => {
    showLyricsSuggestion();
    const proposal = document.querySelector(".suggestion") as HTMLElement;
    fireEvent.click(within(proposal).getByRole("button", { name: "Not this" }));
    for (let visit = 0; visit < 5; visit += 1) revisitBlank();
    expect(screen.queryByText("Lyrics planner")).toBeNull();
    expect(document.querySelector(".suggestion")).toBeNull();
  });

  it("never auto-accepts a bottom-bar recommendation", () => {
    render(<WorkshopHost templateId="blank" />);
    fireEvent.click(screen.getByRole("button", { name: "Add widget" }));
    sendBar("lyrics");
    expect(screen.getByRole("button", { name: /Place Lyrics planner/i })).toBeTruthy();
    expect(document.querySelector(".suggestion")).toBeNull();
    for (let visit = 0; visit < 5; visit += 1) revisitBlank();
    expect(screen.queryByText("Lyrics planner")).toBeNull();
  });
});

describe("Page layout survives a reload", () => {
  it("restores moved widgets, filled text, and saved pages", () => {
    render(<WorkshopHost templateId="music-video" />);
    clearLyricsTutorial();
    fireEvent.click(
      within(widget("Lyrics planner")).getByText("Ask Agent to fill this"),
    );
    sendBar("Night drive, keep the chorus short");
    fireEvent.click(within(widget("Lyrics planner")).getByRole("button", { name: "Pin here" }));
    fireEvent.click(screen.getByRole("button", { name: "Save this page" }));
    cleanup();
    render(<WorkshopHost templateId="music-video" />);
    expect(screen.getByDisplayValue("Night drive, keep the chorus short")).toBeTruthy();
    expect(
      within(widget("Lyrics planner")).getByRole("button", { name: "Unpin" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: /Open Music video \/ Cut/i }),
    ).toBeTruthy();
  });
});

describe("Agent layout motion", () => {
  it("moves widgets in under half a second and jumps when motion is reduced", () => {
    const css = workshopCss;
    expect(css).toMatch(/\.tool-shell\s*\{[^}]*transition:\s*left 0\.4s/s);
    expect(css).toMatch(/@media \(prefers-reduced-motion: reduce\)/);
    expect(css).toMatch(/prefers-reduced-motion: reduce[\s\S]*\.tool-shell\s*\{[\s\S]*transition:\s*none/);
  });
});
