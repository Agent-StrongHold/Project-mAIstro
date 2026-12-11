# Epic #26 (M4-F) slice plan — Corpus-aware architectural retrieval

**Source**: [EPIC M4-F #26](https://github.com/Agent-StrongHold/Project-mAIstro/issues/26)
(parent initiative #450, milestone M4). Planning projection, not a decision record.
Acceptance authority stays with the epic and the ADR that slice 1 ratifies.
Machine-readable form: [epic-26-slices.json](epic-26-slices.json).

## Slices (dependency order)

### S1 — `epic-26-ratify-retrieval-contract` (P1)

Ratify the decisions the epic requires "before implementation" as an ADR, so every later slice builds against a ratified contract instead of adding more unratified surface. Documentation only.

**Scope**:
- New ADR under `docs/adr/` recording: evaluation metric and target (Recall@10, MRR, nDCG@10 on the shipped golden set, plus no-answer fabricated-citation rate and false-abstention rate; proposed target on the pinned corpus revision at k=10: MRR ≥ 0.95, recall@10 ≥ 0.95, nDCG@10 ≥ 0.92, fabricated-citation rate 0, false-abstention rate 0, measured over 24 golden queries; no-answer cases score 0 by construction, floors apply to answerable queries only); corpus inclusion rules (ADR/spec registry records in; KNOWN-GAPS.md sections in as `known-gap` units, never governing; AC in as in-spec sections; incident absent, recorded as non-member); consuming public seam (maistro-registry CLI `index`/`search`/`eval` JSON output, and maistro_registry.retrieval Python API); authority-presentation rule (what "active governing authority" means, and what a status-less unit may be presented as).
- Retrieval README points at the ADR and replaces stale counts with measured values, citing the fingerprint.

**Acceptance criteria**:
- [ ] The ADR exists with valid front matter and passes `python -m maistro_registry.cli lint . --strict`, `tools/lint_lifecycle.py`, `scripts/check-adr-index.py` (row added with `--add-missing`) and `scripts/check-adr-status-language.py`.
- [ ] Every kind named in the epic's corpus ("ADR/spec/AC/incident/known-gap") has an explicit in/out disposition; "incident" is recorded as absent, not silently empty.
- [ ] Metric, target, seam and non-goals are each stated in one place and referenced from the package README; no README number predates the ratifying head's fingerprint.

**Depends on**: nothing.

### S2 — `epic-26-corpus-ingestion-correctness` (P2)

Make ingestion read the right documents and extract the right term streams: one walk authority, fence-aware headings, the validated title. Changes scoring, so it lands — and is measured — before anything is calibrated or pinned on top of it.

**Scope**:
- `load_corpus` takes its front-matter units from `maistro_registry.walk.walk_repo` — consuming `WALK_TREES`, the recursive walk and the `NON_RECORD_FILES` skip list instead of mirroring them in `_WALK_PATTERNS` (`corpus.py:42-47`, `:153-166`). KNOWN-GAPS.md stays a declared extra under slice 1's inclusion rule (it is not in a registry tree). The stale docstring at `corpus.py:11` ("mirroring the registry CLI's walk (`cli._walk`)") is corrected.
- Heading extraction skips fenced code blocks (`index.py:62`): today a `# path/to/file.py` comment inside a fence is weighted as a heading.
- The title-weighted stream is built from the validated front-matter `title` (ADR-031 identity field), with the body H1 as a secondary stream; documents without validated front matter keep the H1 / filename-stem fallback (`corpus.py:101-106`).
- Validated identity and the body-only degradation for broken front matter are unchanged.

**Acceptance criteria**:
- [ ] On the repository root, the set of front-matter corpus paths equals `{ p for p in walk_repo(root) }` — asserted by test, not by a one-off probe.
- [ ] A nested or non-prefixed registry record is retrievable by validated id; a declared non-record is not (negative test).
- [ ] Structural test over the real corpus: every parsed heading lies outside a fenced block. It fails against the current parser (54 documents carry headings inside code fences today: 134 in all, 126 of them `#` comment lines).
- [ ] A document whose validated title carries terms absent from its H1 has those terms in its title stream (fixture-built).
- [ ] The corpus fingerprint is unchanged (it hashes path + version, not extraction); golden metrics meet the ratified floors after re-measurement, and the before/after numbers are reported.

**Depends on**: slice 1 (inclusion rules).

### S3 — `epic-26-no-answer-abstention` (P1)

Close the one acceptance clause the suite currently contradicts: a query the corpus cannot answer must yield an explicit, reasoned "no answer" — never a ranked list a consumer could cite.

**Scope**:
- A measured relevance signal per response (candidates, to be chosen on evidence: top-hit coverage of the kept query terms; top-hit score normalized by the summed idf of the kept terms) and an `abstained` flag with a reason code on `SearchResponse`. When abstaining, results are withheld from the ranking (and never rendered as citable).
- Reason codes distinguish the degenerate cases that today all print the same `no results`: every query term rejected by the corpus filter (tiny corpus or out-of-vocabulary query), terms kept but no document covering them, and an ordinary hit list.
- The golden set gains at least five more declared no-answer probes built from in-corpus vocabulary, so the rule is calibrated on several negatives rather than one. `quality.py` adds per-report fabricated-citation rate (results returned for a declared no-answer query) and false-abstention rate (abstained on an answerable query).
- `test_retrieval_quality.py:278` is replaced by its inverse: no-answer cases must abstain, answerable cases must not.
- `search` gains `--json` (response, audit trail, abstention) and prints `no relevant result (<reason>)`; an abstained query exits 0 — a truthful no-answer is a successful query, not an error.

**Feasibility at this head** (re-measured): the shipped no-answer probe keeps `quantum`, `module`, `orchestrator` (`consciousness` is rejected by the corpus filter) and its top hit covers 2 of 3 kept terms (0.67) with normalized score 0.66; every answerable golden query is at ≥ 0.83 coverage (min 0.833) and ≥ 1.77 normalized score (min 1.768). The separation exists today; one negative example is not enough to trust it, hence the extra probes. Slice 2 changes term streams, so the calibration is re-run on its output, not copied from these numbers.

**Acceptance criteria**:
- [ ] At the default setting the shipped no-answer probe and every new probe return **zero** results (fabricated-citation rate 0.0 in the eval report), and all answerable golden queries still rank (false-abstention rate 0.0) with MRR/recall/nDCG at or above the ratified target, computed over **answerable queries only** — abstentions on declared no-answer probes contribute 0 to no ranking metric and are covered by the separate fabricated-citation/false-abstention rates (per the slice 1 ADR metric section).
- [ ] A regression test fails against the pre-fix searcher (it returns ranked documents for a no-answer probe).
- [ ] A two-document corpus reports "every query term rejected by the corpus filter" rather than a bare `no results` (degenerate path tested).
- [ ] The chosen rule, its calibration numbers and its failure modes are written into the README and the slice 1 ADR's metric section; the golden set change ships with an inventory note.

**Depends on**: slice 1 (metric and target), slice 2 (calibrate on the final corpus membership and term streams).

### S4 — `epic-26-authority-classification` (P1)

Make "must not be presented as active governing authority" a property of the result record, not a string a reader must interpret.

**Scope**:
- The serialized index carries the validated fields classification needs (`status`, `superseded_by`; `implements` for decision ↔ spec linkage), so a prebuilt index can classify without re-reading the corpus; `INDEX_FORMAT_VERSION` is bumped and older files raise `IndexVersionError` naming the rebuild.
- `SearchResult.authority` is a partition of the registry's own `Status` vocabulary, derived from `citations.py` (#374) — no second status table: `governing` (in `ACTIVE_AUTHORITY_STATUSES`), `in-progress` (the remaining `ACTIVE_SOURCE_STATUSES`), `historical` (Superseded, Deprecated, with `active_replacement` ids), `non-governing` (Proposed, Deferred, Denied, Will Not Implement). Status-less units are never `governing`; slice 1 fixes whether they render `non-governing` or `unknown`.
- Replacement resolution promotes `citations._replacement_chain` to a public helper used by both the citation checker and retrieval — one walk, not two. A broken chain (no replacement named, missing target, cycle, ambiguous) yields no replacement and the same reason text #374 produces; nothing is guessed, and body "Superseded by" banners are never parsed (front matter is canonical, #387).
- `SearchResult.render()`, `search --json`, `eval --json`, and an optional `--authority` filter that filters after ranking and keeps the audit trail.
- An explicit non-overwrite test: after `build_index`, every indexed document equals the `CorpusDocument` loaded from disk (body, status, version), and the serialized round trip preserves status.

**Acceptance criteria**:
- [ ] For both supersession golden queries, the report shows the superseded ADR/spec as `historical` with its successor id and the successor as `governing`.
- [ ] A result whose status is outside `ACTIVE_AUTHORITY_STATUSES` can never be rendered or serialized as `governing` (negative test).
- [ ] The partition is exhaustive over `Status`: a test iterates every enum member, so a future status fails until it is classified.
- [ ] A superseded unit with a broken replacement chain reports the reason and no replacement (negative test); replacement ids come only from validated `superseded-by`.
- [ ] Golden metrics are unchanged (classification is additive to ranking).

**Depends on**: slice 1 (authority rule). Shares the index-format bump with slice 5 — one bump if landed together.

### S5 — `epic-26-result-location` (P2)

Satisfy "relevant location" under its stricter reading: a hit in a long ADR or spec names the section that matched.

**Scope**:
- At index time, record a compact location index per front-matter unit — fence-aware heading paths with line spans, and matched-term positions bucketed by heading — so the saved artifact stays small (report the size delta).
- `SearchResult.location` (`heading_path`, `line_start`, `line_end`) for the best-matching region: the heading section holding the most weighted matched terms, the H1 for a title-only match. KNOWN-GAPS units keep their `section` anchors and gain a line span within the file.
- `search --terms` (the `SearchResult.render()` line), `search --json` and `eval --json` include the location.
- Save/load round trip preserves it; documents without headings fall back to the matched line span, or `None` with a reason.

**Acceptance criteria**:
- [ ] For both golden queries whose relevant set names SPEC-256 (`task crash recovery checkpoint replay`, `pure function claims verified by checkpoint replay test`) the SPEC-256 hit reports a location whose section text contains matched terms, and the heading-derived terms resolve to the `### Pure-function claims verified by …` heading under `## Acceptance criteria` (the next `##` is `Testing`) — asserted by heading text and by the span lying inside that section, never by a pinned line number.
- [ ] A title-only match locates to the H1; a body-only match to its nearest heading; a heading-less document reports the fallback.
- [ ] Location survives `save_index` / `load_index`; an older saved index is refused with the rebuild command rather than served without locations.
- [ ] Ranking and golden metrics are unchanged.

**Depends on**: slice 1; slice 2 (the fence-aware heading parser); slice 4 (shared serialization change).

### S6 — `epic-26-measured-ablation-ci-gate` (P1)

Turn "measurable" from a one-off table into a reproducible, pinned, gated measurement of the final pipeline.

**Scope**:
- `eval` gains `--variant {baseline,no-term-filter,no-enrichment,static-expansion}`, `--expansion-terms <file>` and `--min-ndcg` (today it has only `--golden`, `--index`, `--min-mrr`, `--min-recall`, `--max-df-share` and `--json`, and the README's four-row table was produced by hand-run flags): all variants scored against one index build of one corpus and printed side by side under one fingerprint. The static expansion fixture lives in the tests, not in product data. This regenerates the README comparison instead of transcribing it.
- **Pinned corpus revision.** A sidecar next to the golden set records the git revision, fingerprint and unit counts by kind (for example `golden_queries.corpus.json`). The regression gate evaluates on that revision; the live corpus is reported alongside for drift (fingerprint and metric delta) but is not tightly gated, because the recorded nDCG moved from 0.930 to 0.9268 as the corpus grew from 432 to 476 units, and the only edit under `retrieval/` since the merge is a docstring rewording (#2288). The saved index is 4,095,105 bytes (≈ 4.1 MB) and is not committed; CI rebuilds from `git archive <revision> <paths>` (at `b7e9d39d3b` this reproduces the live build byte for byte, sha256 `ca6f423fc3b97f65…`) and fails loudly if the pinned revision is not reachable — it never falls back to the live corpus.
- `report_to_dict` gains a `corpus` block (fingerprint, unit counts, revision when available) and a `timing` block (index build ms, mean per-query ms, expansion call count; expansion latency only when a gateway is configured, otherwise `null` with a reason — replacing the README's "*not* measured offline").
- A step in the existing `Registry CI` workflow job runs `eval` on the pinned corpus with the ratified floors (`--min-mrr`, `--min-recall`, `--min-ndcg`, plus the no-answer metrics) and uploads the JSON report as an artifact. Floors are reviewed constants; raising one is an explicit diff. No new `quality/*.json` ledger is introduced.

**Acceptance criteria**:
- [ ] One documented command prints the four-variant table; a test asserts every variant carries the same fingerprint and matches the recorded table within a stated tolerance on the pinned corpus.
- [ ] `eval --json` contains `corpus.fingerprint`, unit counts and `timing`; a test asserts the fingerprint equals `corpus_fingerprint(load_corpus(root))`.
- [ ] The CI step is shown failing on a deliberate regression (for example a lowered enrichment weight or a shuffled golden entry), then restored — recorded in the inventory note.
- [ ] The README numbers are command output at the pinned revision; latency figures come from the report, not prose.

**Depends on**: slices 1–5 (it pins and gates the pipeline they produce).

### S7 — `epic-26-acceptance-evidence-closeout` (P2)

Assemble the epic's own evidence on one exact head.

**Scope**:
- Run the whole battery at one head — registry suite, `lint . --strict`, `eval` on the pinned and the live corpus with the ratified floors, index reproducibility (two builds compared), both staleness legs, every no-answer probe, authority classification on both supersession queries — and write `docs/testing/inventory-notes/epic-26-closeout-<head>.md` mapping each epic clause (the five acceptance bullets, the authority-boundary sentence and the pre-implementation paragraph) to the executed command and outcome, with the corpus fingerprint.
- State residual limits truthfully; confirm the README carries no stale numbers. Closing the issue stays an owner action.

**Acceptance criteria**:
- [ ] Every epic acceptance clause cites one executed command and its outcome at that head; no clause is UNVERIFIED or rests on prose.
- [ ] The note lists what remains explicitly out of scope.
- [ ] No new product code.

**Depends on**: slices 1–6.