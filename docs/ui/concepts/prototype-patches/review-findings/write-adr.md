# write-adr

## Implementer summary
I wrote a Proposed ADR, ADR-121526-ba6e, titled "Editor substrate for Write (long-form prose) and Make (visual)". The id follows the date-based ADR-062026-9b30 scheme: created 2026-12-15, hash = sha1 of the slug 'editor-substrate-for-write-and-make', first 4 characters. I also added its row to docs/adr/ADR-INDEX.md. It is documentation only, with no code changes.

**Context checked against the code.**
- The frontend has no editor library.
- There are two visual editors. FixedPageEditor.tsx is a layer editor with stable `layer-<id>` ids. FixedPageArtifactEditor.tsx and DeckBuilder.tsx edit sanitized HTML through contentEditable.
- Neither saves the artwork to the server. DesignStudio keeps it in localStorage.
- visualArtifactRenderer.tsx is the single sanitizer boundary. Its allowlist has no a, img, ins, del or mark tags and no href/src attributes. It also strips data-* attributes. Only id/class survive, so ids stored as data-* would be stripped.
- maistro_design/versions.py already has human/agent origin, draft/accepted/rejected states, and region locks on dotted addresses. Nothing calls it yet.
- Video already exists as an external render slot (`RenderSlot.VIDEO`, `renderer.video`).
- Konva is used only in the maistro-canvas book-maker proof of concept.

**Options covered.** For prose: ProseMirror/TipTap, Lexical, Slate and plain contentEditable. For visual: extending the layer editor, keeping the contentEditable HTML editors, or Konva. Each is assessed against nine requirements: selection as AI context, suggestion marks, stable addresses, versioning through versions.py, the single sanitizer boundary, accessibility, licence, bundle size and collaboration readiness.

**Licence and size data.** Licences and versions come from live `npm view` runs. Every candidate is MIT. TipTap Pro/Cloud is excluded. Remotion is flagged because npm reports its licence as "SEE LICENSE IN LICENSE.md", which is not an open-source licence. Sizes come from the bundlephobia API: minified and gzipped, whole package, dependencies included, not tree-shaken. The ADR labels them as a rough ranking, not measured in our Vite build.

**Recommendation.**
- Write uses ProseMirror through TipTap's MIT packages only.
- Make extends the layer editor, with decks as lists of fixed pages and text layers using the Write editor. Konva is not used in hive-conductor for v1.
- The saved document is schema-validated JSON stored in versions.py lineages, not HTML.
- Every block and layer gets a persistent dotted address that matches versions.py region locks.
- Selection context sends addresses, and the server re-reads the saved version.
- Suggestions are shown as the diff between an agent draft and the accepted version, styled with the agent actor colour plus a cue that does not rely on colour.
- The sanitizer stays the single boundary, and the editor schema may only be narrower. Adding a or img tags is a separate change that needs a security review.
- Editor routes load lazily.
- Video is integrated through an external renderer, not built as a timeline editor, for v1.

It also covers consequences, 11 open questions, and a spike to run before ratification.

## Not done
- I could not read the concept docs (docs/ui/concepts/*) from this worktree because they are not on this branch. I read them by absolute path from the ui-design-exploration worktree, and the ADR cites them by their branch path.
- The bundle sizes are not measured in our Vite build. They are bundlephobia whole-package numbers, and @lexical/react returned no data. The ADR says this and recommends a measurement spike.
- Accessibility claims about the libraries come from their design and docs, not from testing with a screen reader or IME. The ADR lists this as open question 8 and a step to do before ratification.
- I set `contracts` to `[]` because declaring `boundary` with no tests counts as test-evidence debt. A later Accepted version should add contracts and tests.
- No owner ratification: the status stays Proposed. I did not commit (as instructed).
- Running uv created a gitignored .venv in the worktree. It is not in the patch.

## Review findings
- [high] docs/adr/ADR-INDEX.md hunk @@ -244,6 +244,7 @@
  PROBLEM: The patch does not apply to the worktree. `git apply --check` reports "patch failed: docs/adr/ADR-INDEX.md:244". The hunk's context contains the row `| ADR-121326-2861 | v1 | Accepted | ...`, but neither that row nor an ADR-121326-2861 file exists in this tree, so the patch was cut against a different base. Applying only the ADR file leaves the tree broken: `scripts/check-adr-index.py` fails with "ADR-121526-ba6e: ADR exists but is missing from the index". The implementer's 'check-adr-index OK' result came from a tree this worktree does not have.
  FIX: Regenerate the index hunk against this branch's HEAD (91c7118a), inserting the row directly after the `| ADR-121426-1c9d |` row. I applied it that way in a scratch copy: check-adr-index.py prints OK and `maistro-registry validate` on the ADR is clean.
- [high] docs/adr/ADR-121526-ba6e-editor-substrate-for-write-and-make.md:264-267 (Decision 4), also :88 (Context)
  PROBLEM: Decision 4 says an agent edit declares the addresses it touches, which lets region locks refuse it. versions.py cannot do this. `CreativeArtifactService.record_refinement` (versions.py:644-692) has no `changed_addresses` parameter and calls `_assert_not_locked` without addresses. `_address_conflict` (versions.py:455-466) treats `addresses is None` as a collision. Result: every agent refinement in a lineage with any region lock is refused, whatever it touched. Only `record_manual_edit` (the human path) accepts `changed_addresses`. As written, the ADR misstates what the current module supports and leaves out a required engine change.
  FIX: Correct the Context and Decision 4. State that `record_refinement` must gain a `changed_addresses` argument, and that the server must derive it by diffing the draft against its parent, not from the agent's own claim. List this change as a prerequisite next to 'build-order step 14'.
- [high] docs/adr/...:60 (and R3 at :106, Decision 2/4)
  PROBLEM: The ADR says layer ids are `layer-<random>`, 'so it already has stable addresses'. That is false, and the ADR's own R3 rules it out ('Runtime-only keys do not qualify'). FixedPageEditor.tsx:40-60 creates ids with `makeId()` inside the `useState` initializer. The layers are never saved: `saveDraft` only calls `onSave()` for project metadata (FixedPageEditor.tsx:129-140). Every mount generates new ids, so nothing survives a reload. Option E's 'R1/R3' assessment and the cost comparison rest on this wrong premise.
  FIX: Restate it this way: the layer editor has a per-layer id *slot*, but the ids are runtime-only and not persisted. Persistent ids arrive with server-side layer JSON (Decision 3). Also note that 8 hex characters of randomId is a short id space for a lineage-long address.
- [medium] docs/adr/...:122 and :184 (Licence and size table, Lexical weakness)
  PROBLEM: The size comparison is wrong in TipTap's favour. Running `npm view @tiptap/core@3.35.2` shows ProseMirror is a peer dependency (`@tiptap/pm`), and bundlephobia excludes peer dependencies. So the 37 KB for @tiptap/core does not include ProseMirror. That contradicts the note that TipTap and ProseMirror dependencies are 'counted more than once'. Adding up option A from the table gives about 137 KB gzip (tiptap core 37 + react 9 + pm-model 15 + pm-state 19 + pm-view 57), before prosemirror-transform/tables/history etc. from @tiptap/pm. Lexical core is 72 KB. The claim that Lexical's 'whole-package size is the largest of the prose options' does not hold. `@tiptap/pm`, the package actually installed, is missing from the table.
  FIX: Add a `@tiptap/pm` row and a per-option total. Remove or reverse the 'largest of the prose options' claim against Lexical. Fix the note about double counting: TipTap is counted without ProseMirror, not more than once.
- [medium] docs/adr/...:260-261 (Decision 3) and :107 (R4)
  PROBLEM: The first save of a human-authored Write document has no path in versions.py. `record_manual_edit` calls `_require_parent` and raises `ArtifactVersionNotFoundError` when the lineage has no versions (versions.py:978-991). The only way to create v1 is `record_generation`, which is agent-only and refuses to run outside a canonical Run. Decision 3, 'Saving creates a `human` / `manual_edit` version', therefore fails for every new document a person starts. Also, a `manual_edit` version is created in `VersionState.DRAFT` (the dataclass default), so a human save is itself an unaccepted draft. The ADR does not say whether human saves are auto-accepted or need an explicit accept.
  FIX: Add a required versions.py change, a human-origin initial version (for example `record_human_creation`, kind MANUAL_EDIT, parent None). State the review state of human saves, for example accepted on save by the author. Add both to Open questions or Consequences if they are not decided.
- [medium] docs/adr/...:162 and :272-276 (Decision 6)
  PROBLEM: Suggestions are defined as the diff between 'the accepted parent' and the agent draft. `record_refinement` takes `parent_version` or defaults to the lineage tip (versions.py:985-986), which can be a draft human save or an earlier unaccepted agent draft. An accepted parent may not exist at all. Diffing against 'the accepted version' would then show the human's own pending edits as agent suggestions, which breaks the projection rule (presenting state the server did not record) and attributes edits to the wrong actor.
  FIX: Define the suggestion diff as the agent draft against its recorded `parent_version`, never against 'latest accepted'. Add stacked agent drafts (a draft on top of a draft) to the hard cases next to partial accept.
- [medium] docs/adr/...:269-271 (Decision 5, selection as context)
  PROBLEM: Security gaps in the selection-context contract. (1) `{lineage_id, version, addresses[]}` comes from the client. The ADR does not require the server to resolve the lineage only within the caller's authorized org_id/project_id (versions.py keys every read by org/project), which leaves room for cross-project reads (IDOR). (2) The server-resolved content is model-authored or pasted, so it is untrusted, and it is injected into the agent turn. NEXT-STEPS.md 'Found in passing' already notes that the gate scans raw messages *before* server context is added, so server-injected content goes unscanned. Without a Warden requirement, this ADR adds a new unscanned injection path for prompt injection hidden in documents.
  FIX: Add to Decision 5: the server authorizes the lineage against the caller's org/project and project permission before resolving it (a 404 on mismatch). The resolved excerpt passes Warden at the trust boundary before it enters the agent context, and the echo shows what was scanned.
- [low] docs/adr/...:203-204 vs :265
  PROBLEM: The address schemes contradict each other. Option E gives `page.<layer-id>` and `page.<layer-id>.<block-id>`. Decision 4 gives `page.<page-id>.<layer-id>[.<block-id>]`. Because `covers_address` matches on prefix, the two schemes are not interchangeable: a lock on `page.X` means different things under each.
  FIX: Use the Decision 4 form in option E. Also say how the literal `page` and `doc` roots relate to multi-page decks (a lock on the `page` root covers every page).
- [low] docs/adr/...:272-280 (Decision 6)
  PROBLEM: Presentation law (ui-options-catalog section 2, 'ages on every wait') is not applied. A pending agent draft awaiting accept or reject is a wait. The ADR specifies colour and non-colour cues but no age, even though `ArtifactVersion.created_at` is available. Per-suggestion accept (R2 'one at a time') is presented as satisfied while versions.py only supports whole-version accept or reject. That gap appears only as open question 1.
  FIX: Require each pending suggestion or draft to show its age from the server `created_at`. In Decision 6, say plainly that per-hunk accept is not supported until open question 1 is resolved.
- [info] Owner decisions D1-D5
  PROBLEM: There is no D1-D5 list in this worktree's concept docs (docs/ui/concepts/NEXT-STEPS.md lists 'Decisions needed 1-5'). The ADR correctly answers decision 5 (editor library, layer vs contentEditable) and build-order step 15 as cited in `history.reason`. It does not mark decisions 1-4 as decided, which is correct for its scope. Other wave-2 patches use 'D5' for earned trust, so the numbering differs between documents. I could not confirm owner-ratified wording for D1-D5 for this slice.
  FIX: Optionally cite NEXT-STEPS 'Decisions needed #5' explicitly in Context so the numbering cannot be confused with the D1-D5 owner decisions.
