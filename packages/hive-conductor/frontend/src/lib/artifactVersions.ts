/**
 * Versioned Make artifacts (SPEC-092826-a780, make-versions slice).
 *
 * The client half of `/v1/design/workspaces/{ws}/artifacts`: DeckBuilder and
 * the fixed-page editor save addressable documents as append-only versions,
 * and agent output lands as a draft version reviewed slide by slide. The
 * server owns every status here — origin, review state, version numbers and
 * diffs are projected verbatim, never derived in the browser.
 *
 * localStorage holds only an unsent-draft convenience copy; it is never the
 * record of a save.
 */
import { apiGet, apiPost } from "./api";
import { sanitizeDeckMarkup } from "./deckSanitizer";
import { randomId } from "./ids";

export type ArtifactEditor = "deck" | "fixed_page";

export type DeckSlideDoc = { address: string; html: string; notes: string };
export type DeckDocument = { kind: "deck"; title: string; slides: DeckSlideDoc[] };

export type PageLayerDoc = {
  address: string;
  name: string;
  text: string;
  x: number;
  y: number;
  width: number;
  height: number;
  color: string;
  background: string;
};
export type FixedPageDocument = { kind: "fixed_page"; title: string; layers: PageLayerDoc[] };

export type ArtifactDiffRow = {
  address: string;
  change: "added" | "modified" | "removed" | "unchanged";
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
};

export type ArtifactVersionRecord = {
  lineage_id: string;
  version: number;
  kind: string;
  origin: "human" | "agent";
  state: "draft" | "accepted" | "rejected";
  author: string;
  run_id: string | null;
  parent_version: number | null;
  created_at: string;
  document: DeckDocument | FixedPageDocument | null;
  diff?: ArtifactDiffRow[] | null;
  changed_addresses?: string[];
};

export type ArtifactLineage = {
  lineage_id: string;
  workspace_id: string;
  design_project_id: string;
  editor: ArtifactEditor;
  title: string;
  created_by: string;
  created_at: string;
};

/** Selection-as-context v0: one selected slide, by its stable address. */
export type SlideSelectionRef = { kind: "slide"; address: string };

/** A slide or layer as the editors hold it: a stable id plus content. */
export type EditorSlide = { id: string; html: string; notes: string };

export const SLIDE_PREFIX = "slides.";
export const LAYER_PREFIX = "layers.";

export function slideAddress(id: string): string {
  return `${SLIDE_PREFIX}${id}`;
}

export function toDeckDocument(title: string, slides: EditorSlide[]): DeckDocument {
  return {
    kind: "deck",
    title,
    slides: slides.map((slide) => ({ address: slideAddress(slide.id), html: slide.html, notes: slide.notes })),
  };
}

export function fromDeckDocument(document: DeckDocument): EditorSlide[] {
  return document.slides.map((slide) => ({
    id: slide.address.startsWith(SLIDE_PREFIX) ? slide.address.slice(SLIDE_PREFIX.length) : slide.address,
    html: slide.html,
    notes: slide.notes,
  }));
}

/** A fixed-page layer as the editor holds it (`id` is the address suffix). */
export type EditorLayer = Omit<PageLayerDoc, "address"> & { id: string };

export function toFixedPageDocument(title: string, layers: EditorLayer[]): FixedPageDocument {
  return {
    kind: "fixed_page",
    title,
    layers: layers.map(({ id, ...layer }) => ({ ...layer, address: `${LAYER_PREFIX}${id}` })),
  };
}

export function isDeckDocument(document: unknown): document is DeckDocument {
  return typeof document === "object" && document !== null && (document as { kind?: unknown }).kind === "deck";
}

export function createArtifact(
  workspaceId: string,
  designProjectId: string,
  editor: ArtifactEditor,
  content: DeckDocument | FixedPageDocument,
): Promise<{ lineage: ArtifactLineage; version: ArtifactVersionRecord }> {
  return apiPost(`/v1/design/workspaces/${encodeURIComponent(workspaceId)}/artifacts`, { design_project_id: designProjectId, editor, content });
}

export function listArtifactVersions(
  workspaceId: string,
  lineageId: string,
): Promise<{ lineage: ArtifactLineage; versions: ArtifactVersionRecord[] }> {
  return apiGet(`/v1/design/workspaces/${encodeURIComponent(workspaceId)}/artifacts/${encodeURIComponent(lineageId)}/versions`);
}

export function recordManualEdit(
  workspaceId: string,
  lineageId: string,
  parentVersion: number,
  content: DeckDocument | FixedPageDocument,
): Promise<ArtifactVersionRecord> {
  return apiPost(`/v1/design/workspaces/${encodeURIComponent(workspaceId)}/artifacts/${encodeURIComponent(lineageId)}/edits`, {
    parent_version: parentVersion,
    content,
  });
}

export function recordAgentRefinement(
  workspaceId: string,
  lineageId: string,
  body: { parent_version: number; run_id: string; reply: string; selection: SlideSelectionRef | null },
): Promise<ArtifactVersionRecord> {
  return apiPost(`/v1/design/workspaces/${encodeURIComponent(workspaceId)}/artifacts/${encodeURIComponent(lineageId)}/refinements`, body);
}

export function resolveAgentDraft(
  workspaceId: string,
  lineageId: string,
  version: number,
  acceptedAddresses: string[],
): Promise<{ draft: ArtifactVersionRecord; merged: ArtifactVersionRecord | null }> {
  return apiPost(
    `/v1/design/workspaces/${encodeURIComponent(workspaceId)}/artifacts/${encodeURIComponent(lineageId)}/versions/${version}/resolve`,
    { accepted_addresses: acceptedAddresses },
  );
}

/** The diff rows a person must decide: everything the draft changed. */
export function reviewRows(draft: ArtifactVersionRecord): ArtifactDiffRow[] {
  return (draft.diff ?? []).filter((row) => row.change !== "unchanged");
}

/** One reviewable slide change: current vs suggested, both sanitized. */
export type ArtifactReviewRow = {
  address: string;
  change: ArtifactDiffRow["change"];
  label: string;
  beforeHtml: string | null;
  afterHtml: string | null;
};

/**
 * A pending agent suggestion under review. `server` drafts are recorded
 * versions (resolved through the API); `local` ones exist only in this
 * browser because the deck is not versioned yet, and say so.
 */
export type ArtifactReview = {
  source: "server" | "local";
  version: number | null;
  createdAt: string;
  rows: ArtifactReviewRow[];
  draftSlides: EditorSlide[];
};

function htmlOf(item: Record<string, unknown> | null): string | null {
  return item && typeof item.html === "string" ? sanitizeDeckMarkup(item.html) : null;
}

/** Review rows for a server draft, labelled by position in the suggested deck. */
export function serverReview(draft: ArtifactVersionRecord): ArtifactReview {
  const suggested = isDeckDocument(draft.document) ? draft.document.slides.map((slide) => slide.address) : [];
  return {
    source: "server",
    version: draft.version,
    createdAt: draft.created_at,
    draftSlides: isDeckDocument(draft.document) ? fromDeckDocument(draft.document) : [],
    rows: reviewRows(draft).map((row) => {
      const position = suggested.indexOf(row.address);
      return {
        address: row.address,
        change: row.change,
        label: position >= 0 ? `Slide ${position + 1}` : "Removed slide",
        beforeHtml: htmlOf(row.before),
        afterHtml: htmlOf(row.after),
      };
    }),
  };
}

const SLIDE_BLOCK = /<slide(?:\s+index="(\d+)")?>([\s\S]*?)<\/slide>/gi;

export function hasSlideMarkup(reply: string): boolean {
  return /<slide(?:\s+index="\d+")?>[\s\S]*?<\/slide>/i.test(reply);
}

/**
 * A local (unversioned) suggestion, built with the same grammar the server
 * applies: an indexed block replaces that slide, the first unindexed block
 * replaces the selected slide, any other block is a new slide. Returns null
 * when the reply proposes nothing.
 */
export function localReview(slides: EditorSlide[], reply: string, selection: SlideSelectionRef | null): ArtifactReview | null {
  const next = slides.map((slide) => ({ ...slide }));
  let selectionUsed = false;
  let matched = false;
  for (const match of reply.matchAll(SLIDE_BLOCK)) {
    matched = true;
    const html = sanitizeDeckMarkup(match[2].trim());
    const index = match[1] ? Number.parseInt(match[1], 10) - 1 : -1;
    if (match[1] && index >= 0 && index < slides.length) {
      next[index] = { ...next[index], html };
      continue;
    }
    if (!match[1] && selection && !selectionUsed) {
      const at = next.findIndex((slide) => slideAddress(slide.id) === selection.address);
      if (at >= 0) {
        next[at] = { ...next[at], html };
        selectionUsed = true;
        continue;
      }
    }
    next.push({ id: randomId(), html, notes: "" });
  }
  if (!matched) return null;
  const before = new Map(slides.map((slide) => [slide.id, slide]));
  const rows: ArtifactReviewRow[] = [];
  next.forEach((slide, position) => {
    const prior = before.get(slide.id);
    if (prior && prior.html === slide.html && prior.notes === slide.notes) return;
    rows.push({
      address: slideAddress(slide.id),
      change: prior ? "modified" : "added",
      label: `Slide ${position + 1}`,
      beforeHtml: prior ? sanitizeDeckMarkup(prior.html) : null,
      afterHtml: sanitizeDeckMarkup(slide.html),
    });
  });
  return { source: "local", version: null, createdAt: new Date().toISOString(), rows, draftSlides: next };
}

/** Accepted rows from the draft, the rest from the current deck (agent replies never delete). */
export function mergeAccepted(current: EditorSlide[], draft: EditorSlide[], accepted: Set<string>): EditorSlide[] {
  const old = new Map(current.map((slide) => [slide.id, slide]));
  const merged: EditorSlide[] = [];
  for (const slide of draft) {
    const prior = old.get(slide.id);
    if (accepted.has(slideAddress(slide.id))) merged.push(slide);
    else if (prior) merged.push(prior);
    old.delete(slide.id);
  }
  return [...merged, ...old.values()];
}

/** Age of a wait, from the server's timestamp ("ages on every wait"). */
export function waitAge(createdAt: string, now: number = Date.now()): string {
  const started = Date.parse(createdAt);
  if (Number.isNaN(started)) return "age not recorded";
  const seconds = Math.max(0, Math.round((now - started) / 1000));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.round(minutes / 60);
  return hours < 48 ? `${hours}h` : `${Math.round(hours / 24)}d`;
}

// ── unsent-draft convenience (browser-local, never the record) ──────────────

const UNSENT_PREFIX = "maistro.make.unsent.";

export function unsentDraftKey(editor: ArtifactEditor, scope: string | null | undefined): string {
  return `${UNSENT_PREFIX}${editor}.${scope || "local"}`;
}

export function loadUnsentDraft<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

export function saveUnsentDraft(key: string, document: DeckDocument | FixedPageDocument | string): void {
  try {
    window.localStorage.setItem(key, typeof document === "string" ? document : JSON.stringify(document));
  } catch {
    // Storage can be unavailable; the in-memory editor remains usable.
  }
}

export function clearUnsentDraft(key: string): void {
  try {
    window.localStorage.removeItem(key);
  } catch {
    // Nothing to clear when storage is unavailable.
  }
}

// ── the deck assistant turn ─────────────────────────────────────────────────

/**
 * One assistant turn for the deck. A dedicated fetch rather than the shared
 * client: a model turn can outlast the shared client's 30s CRUD budget.
 * `selection` rides as a typed field so the server receives the reference
 * itself, not only its prose rendering in the message.
 */
export async function askDeckAssistant(
  content: string,
  selection: SlideSelectionRef | null,
): Promise<{ reply: string; runId: string | null }> {
  const response = await fetch("/v1/chat/complete", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ messages: [{ role: "user", content }], selection }),
  });
  const data: unknown = await response.json();
  const record = (typeof data === "object" && data !== null ? data : {}) as {
    choices?: { message?: { content?: unknown } }[];
    content?: unknown;
    run_id?: unknown;
  };
  const raw = record.choices?.[0]?.message?.content ?? record.content;
  return {
    reply: typeof raw === "string" && raw ? raw : "No response",
    runId: typeof record.run_id === "string" && record.run_id ? record.run_id : null,
  };
}
