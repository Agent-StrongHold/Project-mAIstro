import {
  type ClipboardEvent,
  type DragEvent,
  type FocusEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
// #768: every executable sink stays inside the shared visualArtifactRenderer.
// This file must not assign innerHTML or spread dangerouslySetInnerHTML
// itself; sanitizeDeckMarkup/createSanitizedVisualArtifactFragment/
// writeSanitizedVisualArtifact/SanitizedVisualArtifact all forward to that one
// reviewed boundary (enforced by visual-artifact-boundary.spec.ts).
import {
  createSanitizedVisualArtifactFragment,
  escapeDeckText,
  sanitizeDeckMarkup,
  SanitizedVisualArtifact,
  writeSanitizedVisualArtifact,
} from "../lib/deckSanitizer";
import { DECK_TEMPLATES } from "../lib/deckTemplates"; import { randomId } from "../lib/ids";
import { askDeckAssistant, clearUnsentDraft, createArtifact, fromDeckDocument, isDeckDocument, loadUnsentDraft, recordAgentRefinement, recordManualEdit, resolveAgentDraft, saveUnsentDraft, slideAddress, toDeckDocument, unsentDraftKey, waitAge, hasSlideMarkup, localReview, mergeAccepted, serverReview, type ArtifactReview, type ArtifactVersionRecord, type DeckDocument, type SlideSelectionRef } from "../lib/artifactVersions";

const C = { bg: "#0a0914", card: "#11101e", border: "rgba(196,166,97,0.14)", gold: "#c4a661", ink: "#f3f0fb", muted: "#b5adc9", dim: "#80789d", acc: "#a78bfa", danger: "#e87c7c" };
interface Slide { id: string; html: string; notes: string; }
type DeckBuilderProps = { initialPrompt?: string; onExit?: () => void; onSave?: () => Promise<string | void>; workspaceId?: string | null; designProjectId?: string | null };

function uid() { return randomId(); }

function safeSlide(slide: Slide): Slide { return { ...slide, html: sanitizeDeckMarkup(slide.html) }; }
const BLANK_SLIDE = (prompt = ""): Slide => ({ id: uid(), html: `<h1>${escapeDeckText(prompt || "Title")}</h1><p>Content</p>`, notes: "" });

function insertFragmentAtSelection(target: HTMLElement, fragment: DocumentFragment): void {
  const selection = window.getSelection();
  const range = selection?.rangeCount ? selection.getRangeAt(0) : null;
  const lastInserted = fragment.lastChild;
  if (range && target.contains(range.commonAncestorContainer)) {
    range.deleteContents();
    range.insertNode(fragment);
    if (selection && lastInserted) {
      range.setStartAfter(lastInserted);
      range.collapse(true);
      selection.removeAllRanges();
      selection.addRange(range);
    }
    return;
  }
  target.appendChild(fragment);
}

// Agent identity colour (actor quartet, workspace-tokens.css): suggestions are
// lilac and dashed until a person decides them. Fallbacks cover hosts that
// mount the editor without the Workspace tokens loaded.
const AGENT_INK = "var(--actor-agent, #c9b8ee)";
const AGENT_SOFT = "var(--actor-agent-soft, rgba(167,139,250,0.16))";

function DeckChat({ slides, activeIdx, selection, onClearSelection, onAgentReply, busy }: { slides: Slide[]; activeIdx: number; selection: SlideSelectionRef | null; onClearSelection: () => void; onAgentReply: (reply: string, runId: string | null, selection: SlideSelectionRef | null) => Promise<string>; busy: boolean }) {
  const [value, setValue] = useState("");
  const [msgs, setMsgs] = useState<{ role: string; content: string }[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("Describe a change to the selected slide.");
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (ref.current) ref.current.scrollTop = ref.current.scrollHeight; }, [msgs]);
  const selectedIndex = selection ? slides.findIndex((slide) => slideAddress(slide.id) === selection.address) : -1;

  const submit = async () => {
    if (!value.trim() || loading) return;
    if (busy) { setStatus("Review the pending suggestion before asking for another."); return; }
    const userMsg = value.trim();
    setValue("");
    setMsgs((current) => [...current, { role: "user", content: userMsg }]);
    setLoading(true);
    setStatus("Generating a response...");
    // Selection-as-context v0: the typed ref rides with the request, and the
    // selected slide's visible text is named in the context line.
    const selectedText = selectedIndex >= 0 ? (createSanitizedVisualArtifactFragment(slides[selectedIndex].html).textContent ?? "").replace(/\s+/g, " ").trim().slice(0, 1500) : "";
    const context = selection && selectedIndex >= 0
      ? `[DECK CONTEXT: ${slides.length} slides; selected=slide ${selectedIndex + 1} (${selection.address}); selected text: ${selectedText}]`
      : `[DECK CONTEXT: ${slides.length} slides, active=#${activeIdx + 1}]`;
    try {
      const { reply, runId } = await askDeckAssistant(`${context}\n\n${userMsg}`, selectedIndex >= 0 ? selection : null);
      setMsgs((current) => [...current, { role: "assistant", content: reply }]);
      setStatus(await onAgentReply(reply, runId, selectedIndex >= 0 ? selection : null));
    } catch { setMsgs((current) => [...current, { role: "assistant", content: "Connection error - check that the backend is running." }]); setStatus("Generation failed; the draft is unchanged."); }
    setLoading(false);
  };

  return <section aria-labelledby="deck-chat-title" style={{ borderTop: `1px solid ${C.border}`, marginTop: "1rem", paddingTop: "0.75rem" }}>
    <h2 id="deck-chat-title" style={{ fontSize: "var(--text-floor)", color: C.muted, margin: "0 0 6px", textTransform: "uppercase" }}>Slide assistant</h2>
    {msgs.length > 0 && <div ref={ref} aria-label="Assistant messages" style={{ maxHeight: 150, overflowY: "auto", marginBottom: 8, display: "flex", flexDirection: "column", gap: 4 }}>{msgs.slice(-6).map((message, index) => <div key={index} style={{ fontSize: "var(--text-floor)", color: message.role === "user" ? C.gold : C.muted, lineHeight: 1.4 }}><span style={{ fontWeight: 600 }}>{message.role === "user" ? "You" : "Assistant"}: </span>{message.content.replace(/<slide[^>]*>[\s\S]*?<\/slide>/gi, "[slide suggested]").slice(0, 200)}</div>)}</div>}
    <div role="status" aria-live="polite" style={{ color: C.muted, fontSize: "var(--text-floor)", marginBottom: 6 }}>{status}</div>
    {selection && selectedIndex >= 0 && <p style={{ display: "flex", alignItems: "center", gap: 6, margin: "0 0 6px", fontSize: "var(--text-floor)", color: C.ink }}><span style={{ border: `1px solid ${C.acc}`, borderRadius: 999, padding: "2px 10px" }}>Selected: slide {selectedIndex + 1}</span><button type="button" onClick={onClearSelection} aria-label={`Clear selection of slide ${selectedIndex + 1}`}>Clear</button></p>}
    <div style={{ display: "flex", gap: 6 }}><label htmlFor="deck-assistant-input" style={{ position: "absolute", width: 1, height: 1, overflow: "hidden" }}>Describe slide changes</label><input id="deck-assistant-input" value={value} onChange={(event) => setValue(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") void submit(); }} placeholder="Describe slides to generate, or ask to edit..." style={{ flex: 1, background: C.card, border: `1px solid ${C.border}`, borderRadius: 8, padding: "8px 12px", color: C.ink, fontSize: "var(--text-floor)" }} /><button type="button" onClick={() => void submit()} disabled={loading}>{loading ? "Generating..." : "Generate"}</button></div>
  </section>;
}

function SuggestionReview({ review, decisions, onDecide, onApply, onAcceptAll, onRejectAll }: { review: ArtifactReview; decisions: Record<string, boolean>; onDecide: (address: string, accept: boolean) => void; onApply: () => void; onAcceptAll: () => void; onRejectAll: () => void }) {
  const decided = review.rows.every((row) => decisions[row.address] !== undefined);
  const origin = review.source === "server" ? `Draft version ${review.version}` : "Local suggestion (not in version history until the deck is saved to a project)";
  return <section aria-labelledby="deck-review-title" style={{ marginTop: 12, border: `2px dashed ${AGENT_INK}`, borderRadius: 12, padding: 12, background: AGENT_SOFT }}>
    <h2 id="deck-review-title" style={{ fontSize: "var(--text-floor)", color: AGENT_INK, margin: "0 0 4px", textTransform: "uppercase" }}>Agent suggestion</h2>
    <p style={{ margin: "0 0 8px", fontSize: "var(--text-floor)", color: C.muted }}>{origin} · waiting {waitAge(review.createdAt)} · {review.rows.length} slide{review.rows.length === 1 ? "" : "s"} changed</p>
    {review.rows.length === 0 && <p style={{ fontSize: "var(--text-floor)", color: C.muted }}>The suggestion matches the current deck.</p>}
    <ul style={{ display: "grid", gap: 10, padding: 0, margin: 0 }}>{review.rows.map((row) => {
      const decision = decisions[row.address];
      return <li key={row.address} style={{ listStyle: "none", border: `1px solid ${C.border}`, borderRadius: 10, padding: 10, background: C.card }}>
        <p style={{ margin: "0 0 6px", fontSize: "var(--text-floor)", color: C.ink }}>{row.label} · {row.change === "added" ? "new slide" : row.change}</p>
        <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) minmax(0, 1fr)", gap: 8 }}>
          <figure style={{ margin: 0 }}><figcaption style={{ fontSize: "var(--text-floor)", color: C.muted, marginBottom: 4 }}>Current</figcaption>{row.beforeHtml !== null ? <SanitizedVisualArtifact markup={row.beforeHtml} style={{ maxHeight: 160, overflow: "auto", border: `1px solid ${C.border}`, borderRadius: 8, padding: 8, fontSize: "0.75rem" }} /> : <p style={{ fontSize: "var(--text-floor)", color: C.muted }}>No slide here yet.</p>}</figure>
          <figure style={{ margin: 0 }}><figcaption style={{ fontSize: "var(--text-floor)", color: AGENT_INK, marginBottom: 4 }}>Suggested by agent</figcaption>{row.afterHtml !== null ? <SanitizedVisualArtifact markup={row.afterHtml} style={{ maxHeight: 160, overflow: "auto", border: `2px dashed ${AGENT_INK}`, borderRadius: 8, padding: 8, fontSize: "0.75rem", background: AGENT_SOFT }} /> : <p style={{ fontSize: "var(--text-floor)", color: C.muted }}>Removes this slide.</p>}</figure>
        </div>
        <div role="group" aria-label={`Decision for ${row.label}`} style={{ display: "flex", gap: 6, marginTop: 6 }}>
          <button type="button" aria-pressed={decision === true} onClick={() => onDecide(row.address, true)}>Accept</button>
          <button type="button" aria-pressed={decision === false} onClick={() => onDecide(row.address, false)}>Reject</button>
        </div>
      </li>;
    })}</ul>
    <div style={{ display: "flex", gap: 6, marginTop: 10, flexWrap: "wrap" }}>
      <button type="button" onClick={onApply} disabled={!decided}>Apply decisions</button>
      <button type="button" onClick={onAcceptAll}>Accept all suggestions</button>
      <button type="button" onClick={onRejectAll}>Reject all suggestions</button>
    </div>
  </section>;
}

export default function DeckBuilder({ initialPrompt = "", onExit, onSave, workspaceId = null, designProjectId = null }: DeckBuilderProps) {
  const [slides, setSlides] = useState<Slide[]>([BLANK_SLIDE(initialPrompt)]);
  const [active, setActive] = useState(0);
  const [title, setTitle] = useState("Untitled Deck");
  const [presenting, setPresenting] = useState(false);
  const [presentationSlide, setPresentationSlide] = useState(0);
  const [status, setStatus] = useState("Deck editor ready. Select a slide or use the ordered-page controls.");
  const [saving, setSaving] = useState(false);
  // Versioned Make (SPEC-092826-a780): the lineage this deck saves to, the
  // version the editor's content is based on, and the snapshot of what that
  // version holds. Browser storage keeps only an unsent-draft convenience copy.
  const [projectId, setProjectId] = useState<string | null>(designProjectId);
  const [lineageId, setLineageId] = useState<string | null>(null);
  const [baseVersion, setBaseVersion] = useState<number | null>(null);
  const [savedSnapshot, setSavedSnapshot] = useState(() => JSON.stringify(toDeckDocument("Untitled Deck", slides)));
  const [unsentRestore, setUnsentRestore] = useState<DeckDocument | null>(() => loadUnsentDraft<DeckDocument>(unsentDraftKey("deck", designProjectId)));
  const [selectionCleared, setSelectionCleared] = useState(false);
  const [review, setReview] = useState<ArtifactReview | null>(null);
  const [decisions, setDecisions] = useState<Record<string, boolean>>({});
  const unsentKey = unsentDraftKey("deck", lineageId ?? projectId);
  const currentDocument = toDeckDocument(title, slides);
  const currentJson = JSON.stringify(currentDocument);
  const dirty = currentJson !== savedSnapshot;
  const selection: SlideSelectionRef | null = !selectionCleared && slides[active] ? { kind: "slide", address: slideAddress(slides[active].id) } : null;
  // WCAG 2.4.7 focus visibility for the editable slide canvas: inline styles
  // cannot express :focus-visible, so focus is tracked in state and the
  // resting outline (none) is swapped for a 2px accent outline while focused.
  const [editorFocused, setEditorFocused] = useState(false);
  const previewRef = useRef<HTMLDivElement>(null);
  const presentationExitRef = useRef<HTMLButtonElement>(null);
  // Dialog container for the aria-modal presentation surface. Tab is trapped
  // inside it while presenting (see the keydown handler below), so a handle
  // on the container is needed to enumerate its focusable controls.
  const presentationRef = useRef<HTMLDivElement>(null);
  // Deterministic entry focus: Design Studio swaps this editor in for the page
  // behind it (and /decks mounts it at its route), so the control that opened
  // the editor is unmounted and focus would otherwise fall to <body>. Focusing
  // the visible Deck title input gives the editor a real first tab stop that
  // keyboard users can see and announce (WCAG 2.4.3 / 2.4.7).
  const deckTitleRef = useRef<HTMLInputElement>(null);
  // Live handle on the Present button. The editor unmounts while presenting,
  // so a stored element from entry time would be detached by exit time and
  // focus restoration would silently no-op; the ref re-resolves after the
  // editor remounts.
  const presentButtonRef = useRef<HTMLButtonElement>(null);
  // True only when presentation was actually entered, so the restore effect
  // never steals focus on the editor's first mount.
  const restorePresentationFocusRef = useRef(false);

  useEffect(() => {
    deckTitleRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!presenting) return;
    presentationExitRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setPresenting(false); return; }
      if (event.key === "Tab") {
        const container = presentationRef.current;
        if (!container) return;
        // aria-modal="true" tells assistive tech nothing outside the dialog
        // exists; the keyboard must honor that promise too. Cycle Tab and
        // Shift+Tab among the dialog's focusable controls (disabled ones are
        // skipped, matching the browser's own Tab behavior) so focus can never
        // escape into the app shell behind the full-screen overlay.
        event.preventDefault();
        const focusable = Array.from(container.querySelectorAll<HTMLElement>("button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [href], [tabindex]:not([tabindex='-1'])"));
        if (focusable.length === 0) return;
        const current = focusable.indexOf(document.activeElement as HTMLElement);
        const next = event.shiftKey
          ? (current <= 0 ? focusable.length - 1 : current - 1)
          : (current === focusable.length - 1 ? 0 : current + 1);
        focusable[next].focus();
        return;
      }
      if (event.key === "ArrowRight" || event.key === "PageDown") { event.preventDefault(); setPresentationSlide((current) => Math.min(slides.length - 1, current + 1)); }
      if (event.key === "ArrowLeft" || event.key === "PageUp") { event.preventDefault(); setPresentationSlide((current) => Math.max(0, current - 1)); }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [presenting, slides.length]);

  useEffect(() => {
    if (!presenting && restorePresentationFocusRef.current) {
      restorePresentationFocusRef.current = false;
      presentButtonRef.current?.focus();
    }
  }, [presenting]);

  useEffect(() => {
    // The unsent-draft convenience copy: written while there are edits no
    // version holds yet, cleared only by a successful save.
    if (dirty) saveUnsentDraft(unsentKey, currentJson);
  }, [dirty, unsentKey, currentJson]);
  const updateSlide = useCallback((index: number, html: string) => setSlides((current) => current.map((slide, i) => i === index ? { ...slide, html: sanitizeDeckMarkup(html) } : slide)), []);
  const insertPreviewContent = useCallback((target: HTMLDivElement, raw: string, asHtml: boolean) => {
    const fragment = asHtml
      ? createSanitizedVisualArtifactFragment(raw)
      : document.createDocumentFragment();
    if (!asHtml) fragment.appendChild(document.createTextNode(raw));
    insertFragmentAtSelection(target, fragment);
    updateSlide(active, target.innerHTML);
    setStatus("Edited slide content updated safely.");
  }, [active, updateSlide]);
  const handlePreviewPaste = useCallback((event: ClipboardEvent<HTMLDivElement>) => { event.preventDefault(); if (event.clipboardData.files.length > 0) return; const html = event.clipboardData.getData("text/html"); insertPreviewContent(event.currentTarget, html || event.clipboardData.getData("text/plain"), Boolean(html)); }, [insertPreviewContent]);
  const handlePreviewDrop = useCallback((event: DragEvent<HTMLDivElement>) => { event.preventDefault(); if (event.dataTransfer.files.length > 0) return; const html = event.dataTransfer.getData("text/html"); const text = event.dataTransfer.getData("text/plain"); if (html || text) insertPreviewContent(event.currentTarget, html || text, Boolean(html)); }, [insertPreviewContent]);
  const handlePreviewBlur = useCallback((event: FocusEvent<HTMLDivElement>) => {
    const safeHtml = sanitizeDeckMarkup(event.currentTarget.innerHTML);
    // Do not leave an edited DOM value live in the browser between blur and
    // React's state commit. The same boundary protects both the DOM and state;
    // the write goes through writeSanitizedVisualArtifact so no raw innerHTML
    // assignment lives outside the shared renderer.
    writeSanitizedVisualArtifact(event.currentTarget, safeHtml);
    updateSlide(active, safeHtml);
  }, [active, updateSlide]);

  function selectSlide(index: number): void { setActive(index); setSelectionCleared(false); setStatus(`Slide ${index + 1} selected.`); }
  function addSlide(template?: string): void { const slide = safeSlide({ id: uid(), html: template ?? "<h1>Title</h1><p>Content</p>", notes: "" }); setSlides((current) => [...current, slide]); setActive(slides.length); setStatus(`Slide ${slides.length + 1} added and selected.`); }
  function removeSlide(index: number): void { if (slides.length <= 1) return; setSlides((current) => current.filter((_, i) => i !== index)); const next = Math.max(0, index - 1); setActive(next); setStatus(`Slide ${index + 1} deleted.`); }
  function moveSlide(from: number, direction: -1 | 1): void { const to = from + direction; if (to < 0 || to >= slides.length) return; setSlides((current) => { const next = [...current]; [next[from], next[to]] = [next[to], next[from]]; return next; }); setActive(to); setStatus(`Slide moved to position ${to + 1}.`); }
  function startPresentation(): void { restorePresentationFocusRef.current = true; setPresentationSlide(active); setPresenting(true); }
  function errorText(error: unknown): string { return error instanceof Error ? error.message : String(error); }
  function markSaved(document: DeckDocument): void { setSavedSnapshot(JSON.stringify(document)); setUnsentRestore(null); clearUnsentDraft(unsentKey); }
  // Persist the editor's content as a version: the first save starts the
  // lineage (saving the Design project first when this editor has none yet),
  // later saves append a manual edit on top of the version they are based on.
  // Null means there is nowhere durable to save: no Workspace, or no project.
  async function persist(document: DeckDocument): Promise<{ lineage: string; base: number } | null> {
    if (!workspaceId) return null;
    if (lineageId && baseVersion !== null) {
      if (JSON.stringify(document) === savedSnapshot) return { lineage: lineageId, base: baseVersion };
      const version = await recordManualEdit(workspaceId, lineageId, baseVersion, document);
      setBaseVersion(version.version);
      markSaved(document);
      return { lineage: lineageId, base: version.version };
    }
    let pid = projectId;
    if (!pid && onSave) { const saved = await onSave(); pid = typeof saved === "string" && saved ? saved : null; if (pid) setProjectId(pid); }
    if (!pid) return null;
    const created = await createArtifact(workspaceId, pid, "deck", document);
    setLineageId(created.lineage.lineage_id);
    setBaseVersion(created.version.version);
    markSaved(document);
    return { lineage: created.lineage.lineage_id, base: created.version.version };
  }
  async function saveDeck(): Promise<void> {
    if (saving) return;
    if (review) { setStatus("Decide the pending agent suggestion before saving."); return; }
    setSaving(true);
    setStatus("Saving a version through the Design service...");
    const document = toDeckDocument(title, slides);
    try {
      const saved = await persist(document);
      if (saved) setStatus(`Saved as version ${saved.base}.`);
      else { saveUnsentDraft(unsentKey, document); setStatus(workspaceId ? "Kept as a local unsent draft: save the project in Design Studio to version this deck." : "Kept as a local unsent draft: no Workspace is selected, so nothing was sent."); }
    } catch (error) {
      saveUnsentDraft(unsentKey, document);
      setStatus(`Save failed: ${errorText(error)}. Your changes are kept as a local unsent draft.`);
    } finally { setSaving(false); }
  }
  function restoreUnsent(): void {
    if (!unsentRestore || !isDeckDocument(unsentRestore) || unsentRestore.slides.length === 0) { setUnsentRestore(null); return; }
    setSlides(fromDeckDocument(unsentRestore).map(safeSlide));
    setTitle(unsentRestore.title || title);
    setActive(0);
    setUnsentRestore(null);
    setStatus("Unsent local draft restored. It is not a version until you save.");
  }
  // Agent output never replaces slides directly: it lands as a draft version
  // (or, on a deck with nowhere to version it, a clearly labelled local
  // suggestion) and each changed slide is accepted or rejected by a person.
  async function proposeFromReply(reply: string, runId: string | null, ref: SlideSelectionRef | null): Promise<string> {
    if (!hasSlideMarkup(reply)) return "Response received; no slide markup was suggested.";
    if (review) return "Decide the pending suggestion before asking for another.";
    if (workspaceId && runId) {
      try {
        const saved = await persist(toDeckDocument(title, slides));
        if (saved) {
          const draft: ArtifactVersionRecord = await recordAgentRefinement(workspaceId, saved.lineage, { parent_version: saved.base, run_id: runId, reply, selection: ref });
          setReview(serverReview(draft));
          setDecisions({});
          return `Agent suggestion recorded as draft version ${draft.version}. Review each slide.`;
        }
      } catch (error) { return `The suggestion could not be recorded: ${errorText(error)}. Nothing was applied.`; }
    }
    const local = localReview(slides, reply, ref);
    if (!local) return "Response received; no slide markup was suggested.";
    setReview(local);
    setDecisions({});
    return "Agent suggestion ready to review. It is local only: save the deck to a project to keep version history.";
  }
  async function applyReview(all?: boolean): Promise<void> {
    if (!review) return;
    if (all === undefined && review.rows.some((row) => decisions[row.address] === undefined)) { setStatus("Accept or reject every suggested slide first."); return; }
    const accepted = review.rows.filter((row) => (all === undefined ? decisions[row.address] === true : all)).map((row) => row.address);
    if (review.source === "server" && workspaceId && lineageId && review.version !== null) {
      try {
        const result = await resolveAgentDraft(workspaceId, lineageId, review.version, accepted);
        const landed = result.merged ?? result.draft;
        if ((result.merged || result.draft.state === "accepted") && isDeckDocument(landed.document)) {
          const next = fromDeckDocument(landed.document).map(safeSlide);
          setSlides(next);
          setActive((current) => Math.min(current, next.length - 1));
          setSavedSnapshot(JSON.stringify(landed.document));
        }
        setBaseVersion(landed.version);
        setReview(null);
        setDecisions({});
        setStatus(result.merged ? `Kept ${accepted.length} of ${review.rows.length} suggested slides as version ${result.merged.version}; draft version ${result.draft.version} is recorded as ${result.draft.state}.` : `Draft version ${result.draft.version} is recorded as ${result.draft.state}.`);
      } catch (error) { setStatus(`The decision could not be recorded: ${errorText(error)}. The suggestion is still pending.`); }
      return;
    }
    const next = mergeAccepted(slides, review.draftSlides, new Set(accepted)).map(safeSlide);
    setSlides(next);
    setActive((current) => Math.min(current, next.length - 1));
    setReview(null);
    setDecisions({});
    setStatus(`Applied ${accepted.length} of ${review.rows.length} suggested slides to the local draft.`);
  }
  function exportHTML(): void { const safeTitle = escapeDeckText(title); const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${safeTitle}</title></head><body><main>${slides.map((slide) => `<section>${sanitizeDeckMarkup(slide.html)}</section>`).join("\n")}</main></body></html>`; const url = URL.createObjectURL(new Blob([html], { type: "text/html" })); const link = document.createElement("a"); link.href = url; link.download = `${title.replace(/[^a-z0-9._-]+/gi, "-").replace(/^-+|-+$/g, "") || "deck"}.html`; link.click(); URL.revokeObjectURL(url); setStatus("Deck exported as HTML."); }

  if (presenting) return <div ref={presentationRef} role="dialog" aria-modal="true" aria-labelledby="presentation-title" style={{ position: "fixed", inset: 0, background: C.bg, zIndex: 9999, color: C.ink, overflow: "hidden", padding: 16 }}><h1 id="presentation-title" style={{ position: "absolute", width: 1, height: 1, overflow: "hidden" }}>{title} presentation</h1><div style={{ height: "calc(100vh - 70px)", display: "flex", alignItems: "center", justifyContent: "center" }}><div style={{ width: "min(100%, 1000px)", maxHeight: "100%", aspectRatio: "16/9", overflow: "auto", padding: "4rem", boxSizing: "border-box" }}><SanitizedVisualArtifact markup={slides[presentationSlide]?.html || ""} style={{ width: "100%" }} /></div></div><div style={{ position: "fixed", bottom: 12, left: 12, right: 12, display: "flex", justifyContent: "center", gap: 8, alignItems: "center" }}><button type="button" onClick={() => setPresentationSlide((current) => Math.max(0, current - 1))} disabled={presentationSlide === 0}>Previous slide</button><span aria-live="polite">Slide {presentationSlide + 1} of {slides.length}</span><button type="button" onClick={() => setPresentationSlide((current) => Math.min(slides.length - 1, current + 1))} disabled={presentationSlide === slides.length - 1}>Next slide</button></div><button ref={presentationExitRef} type="button" onClick={() => setPresenting(false)} style={{ position: "fixed", top: 12, right: 12 }}>{"Exit (Esc)"}</button></div>;

  return <div aria-labelledby="deck-editor-title" style={{ minHeight: "100vh", background: C.bg, color: C.ink, fontFamily: "var(--sans)", padding: "1.5rem 2rem" }}>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1rem", gap: 12, flexWrap: "wrap" }}><div style={{ display: "flex", alignItems: "center", gap: 12 }}><label htmlFor="deck-title" style={{ position: "absolute", width: 1, height: 1, overflow: "hidden" }}>Deck title</label><input id="deck-title" ref={deckTitleRef} value={title} onChange={(event) => setTitle(event.target.value)} style={{ background: "transparent", border: "none", color: C.ink, fontSize: "1.2rem", fontWeight: 700, width: 300 }} /><span style={{ fontSize: "0.75rem", color: C.muted }}>{slides.length} slides</span></div><div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>{onExit && <button type="button" onClick={onExit}>Back to Design Studio</button>}<button type="button" onClick={() => void saveDeck()} disabled={saving || review !== null}>{saving ? "Saving..." : workspaceId && (lineageId || projectId || onSave) ? "Save version" : "Save local draft"}</button><button ref={presentButtonRef} type="button" onClick={startPresentation}>Present</button><button type="button" onClick={exportHTML}>Export HTML</button><button type="button" onClick={() => { window.print(); setStatus("Print dialog opened."); }}>Print/PDF</button></div></div>
    <h1 id="deck-editor-title" style={{ position: "absolute", width: 1, height: 1, overflow: "hidden" }}>Deck editor</h1><p role="status" aria-live="polite" style={{ minHeight: 18, color: C.muted, fontSize: "0.75rem" }}>{status}</p>
    <div style={{ display: "grid", gridTemplateColumns: "140px minmax(0, 1fr)", gap: "1rem" }}><aside aria-labelledby="deck-pages-title"><h2 id="deck-pages-title" style={{ fontSize: "0.75rem", color: C.muted }}>Pages</h2><div role="listbox" aria-label="Ordered deck pages" aria-describedby="deck-pages-help" style={{ display: "grid", gap: 4 }}>{slides.map((slide, index) => <button key={slide.id} type="button" role="option" aria-selected={index === active} aria-label={`Slide ${index + 1}`} onClick={() => selectSlide(index)} style={{ textAlign: "left", borderColor: index === active ? C.acc : C.border, background: index === active ? "rgba(167,139,250,0.14)" : C.card, color: index === active ? C.ink : C.muted }}>Slide {index + 1}</button>)}</div><p id="deck-pages-help" style={{ fontSize: "0.75rem", color: C.muted, lineHeight: 1.4 }}>Tab to a page and press Enter. Reorder with Move earlier/later; no drag operation is required.</p><button type="button" onClick={() => addSlide()}>+ Add slide</button></aside>
      <section aria-labelledby="active-slide-title"><h2 id="active-slide-title" style={{ fontSize: "0.75rem", color: C.muted }}>Slide {active + 1} editor</h2><div style={{ display: "flex", gap: 4, marginBottom: 8, flexWrap: "wrap" }}><button type="button" onClick={() => moveSlide(active, -1)} disabled={active === 0}>Move earlier</button><button type="button" onClick={() => moveSlide(active, 1)} disabled={active === slides.length - 1}>Move later</button><button type="button" onClick={() => removeSlide(active)} disabled={slides.length <= 1}>Delete slide</button></div><SanitizedVisualArtifact ref={previewRef} role="textbox" aria-multiline="true" aria-label={`Edit slide ${active + 1} content`} aria-describedby="slide-edit-help" contentEditable suppressContentEditableWarning onPaste={handlePreviewPaste} onDragOver={(event) => event.preventDefault()} onDrop={handlePreviewDrop} onFocus={() => setEditorFocused(true)} onBlur={(event) => { setEditorFocused(false); handlePreviewBlur(event); }} markup={slides[active]?.html || ""} style={{ aspectRatio: "16/9", background: C.bg, border: `1px solid ${C.border}`, borderRadius: 12, padding: 24, overflow: "auto", outline: editorFocused ? `2px solid ${C.acc}` : "none", outlineOffset: 2, fontSize: "0.9rem" }} /><p id="slide-edit-help" style={{ color: C.muted, fontSize: "0.75rem" }}>Editable slide content. Paste and drop are sanitized before insertion. Use Tab to reach controls and do not rely on dragging.</p><label htmlFor="speaker-notes" style={{ fontSize: "0.75rem", color: C.muted }}>Speaker notes</label><textarea id="speaker-notes" value={slides[active]?.notes || ""} onChange={(event) => setSlides((current) => current.map((slide, index) => index === active ? { ...slide, notes: event.target.value } : slide))} placeholder="Speaker notes..." style={{ width: "100%", marginTop: 8, minHeight: 60, boxSizing: "border-box", background: C.card, border: `1px solid ${C.border}`, borderRadius: 8, padding: "8px 12px", color: C.muted, fontSize: "0.75rem", resize: "vertical" }} /><section aria-labelledby="deck-templates-title" style={{ marginTop: 12 }}><h2 id="deck-templates-title" style={{ fontSize: "0.75rem", color: C.muted, textTransform: "uppercase" }}>Templates</h2><div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>{DECK_TEMPLATES.map((template) => <button type="button" key={template.name} onClick={() => addSlide(template.html)}>{template.name}</button>)}</div></section><p style={{ color: C.muted, fontSize: "var(--text-floor)", margin: "8px 0 0" }}>{lineageId && baseVersion !== null ? `Version ${baseVersion}${dirty ? " + unsaved edits" : ""}` : "Not yet versioned"}{unsentRestore && <> · <button type="button" onClick={restoreUnsent}>Restore unsent local draft</button></>}</p>{review && <SuggestionReview review={review} decisions={decisions} onDecide={(address, accept) => setDecisions((current) => ({ ...current, [address]: accept }))} onApply={() => void applyReview()} onAcceptAll={() => void applyReview(true)} onRejectAll={() => void applyReview(false)} />}<DeckChat slides={slides} activeIdx={active} selection={selection} onClearSelection={() => { setSelectionCleared(true); setStatus("Selection cleared; the assistant sees the whole deck."); }} onAgentReply={proposeFromReply} busy={review !== null} /></section></div>
  </div>;

}
