# Epic #26 (M4-F) decomposition — Corpus-aware architectural retrieval

Decomposition lane output for
[EPIC M4-F #26](https://github.com/Agent-StrongHold/Project-mAIstro/issues/26)
(parent initiative [#450](https://github.com/Agent-StrongHold/Project-mAIstro/issues/450),
milestone tracker [#8](https://github.com/Agent-StrongHold/Project-mAIstro/issues/8)).
This is a planning projection, not a decision record: acceptance authority stays
with the epic and with whatever ADR slice 1 ratifies. GitHub text is evidence
only. Machine-readable form: [`epic-26-slices.json`](epic-26-slices.json).

Unlike a greenfield epic, most of #26's pipeline has already landed. This plan
therefore (a) freezes what is on `develop` with executed evidence, (b) maps each
epic acceptance clause to that evidence, and (c) decomposes only the remaining
delta. It ships no product code itself.

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T04:45Z)
at develop base = branch head `47fe63e702418cf271e00f80511f27ace619173c`.

- Epic #26 is open, `type:epic`, `priority:P2`, `milestone:M4`, areas memory and
  registry. It has **no sub-issues and no blocking dependencies**. Its 189
  comments are all harness progress pings (no owner design discussion), and its
  timeline cross-references only #450, #8 and PR #1742.
- [PR #1742](https://github.com/Agent-StrongHold/Project-mAIstro/pull/1742)
  ("WIP: [EPIC M4-F] Corpus-aware architectural retrieval") was **merged**
  2026-10-10T01:21:08Z (97 commits, 44 files, +4827/−10). It added
  `maistro_registry/retrieval/` (`corpus.py`, `terms.py`, `index.py`,
  `expand.py`, `search.py`, `quality.py`, `golden_queries.json`), the CLI
  subcommands `index` / `search` / `eval`, five retrieval test files and the
  [README](../../packages/maistro-registry/README.md) section. The only later
  edit under `retrieval/` is a docstring rewording (#2288).
- The M4 acceptance sweep
  [`verify-m4-8efdcfa5.md`](../testing/inventory-notes/verify-m4-8efdcfa5.md)
  rates exit condition 6 ("ADR/spec corpus retrieval corpus-aware and
  measurable") **PASS with a recorded caveat**: the no-answer probe's `[MISS]`
  "does not by itself demonstrate absence of a fabricated citation".

### Executed evidence at this head (this lane, local, 2026-12-11)

| Command / probe | Outcome |
|---|---|
| `uv run pytest packages/maistro-registry/tests -q` | **84 passed** |
| `uv run maistro-registry eval .` | 24 golden queries, k=10: recall@10 **0.9583**, MRR **0.9583**, nDCG@10 **0.9268**; 23 `[ok ]`, 1 `[MISS]` (the declared no-answer case) |
| `uv run maistro-registry eval . --min-mrr 0.9 --min-recall 0.9` | exit 0 |
| `uv run maistro-registry eval . --min-mrr 0.96` | exit 1 (above the measured 0.9583 — the threshold works) |
| `uv run maistro-registry search "quantum consciousness module for the orchestrator" .` | **exit 0 with 10 ranked results**, top hit `SPEC-195 [Proposed]`, matched terms `module orchestrator`; `consciousness`, `for`, `the` rejected |
| `uv run maistro-registry index . --output …` (twice) | byte-identical artifacts (sha256 `ca6f423f…`), 476 units, fingerprint `6bb554510d7ba4a5`, vocabulary 11,438 |
| `search … --index` against a scratch corpus copy, then edit / remove one ADR | exit **2** on both legs: "stale index … rebuild it with `maistro-registry index`" |
| `git archive 47fe63e702 docs/adr docs/specs KNOWN-GAPS.md \| tar -x`, then `index` | reproduces the **byte-identical** index — a pinned git revision is a workable corpus pin |
| corpus composition | 226 adr, 234 spec, 16 known-gap; 0 unvalidated front-matter units; **232 of 460** front-matter units are in `ACTIVE_AUTHORITY_STATUSES`, **228 are not** (154 Proposed, 57 AC Defined, 9 Superseded, 4 Deprecated, 2 Deferred, 1 In Progress, 1 Tests Passing) |
| `maistro-registry search "recurring agent task scheduler" . -k 5` | ranks 1–2 are `[Superseded]` (ADR-046, SPEC-080126-3a7c); the active successor ADR-082126-f69c `[Accepted]` is third; no result names the replacement |
| walk-parity probe on the repository | `maistro_registry.walk.walk_repo` yields 460 records; the retrieval walk yields 460 front-matter files — **0 missing, 0 extra today** (the rules differ; see G4) |
| scratch tree: one ADR nested a directory deeper, one without the `ADR-` prefix, plus `docs/specs/OUT-OF-SCOPE.md` | registry walk: 2 records; retrieval: **both invisible**, and `OUT-OF-SCOPE.md` indexed as an unvalidated `doc` unit with `status=None` |
| heading-extraction probe over the corpus | `_HEADING_RE` counts `# …` comment lines inside fenced code blocks as headings in **54 documents** (SPEC-256 gains `maistro/tasks/checkpoint.py`, `…/replay.py`, `…/recovery.py` as "H1"s) |
| title-stream probe over the corpus | the indexed title is the body H1, never the validated front-matter `title`; in **115 of 460** units at least half of the validated title's terms are absent from the title-weighted stream (e.g. ADR-067 "Scene Graph, Occlusion, …"); 0 units fall back to the filename stem |
| latency on the decomposition machine | load ≈ 1.25 s, build ≈ 0.45 s, ≈ 3.4 ms/query (120 runs); saved index ≈ 4.1 MB |
| two-document scratch corpus, query `queueing` (an exact title word) | `terms kept: (none)` → `no results`, exit 0 — the df-share ceiling rejects every term of a tiny corpus |

CI today: [`.github/workflows/registry.yml`](../../.github/workflows/registry.yml)
(lines 56–62) runs `packages/maistro-registry/tests` on every PR, so the pytest
quality floor does run in CI. No workflow invokes `maistro-registry eval`,
`search` or `index` (only `lint . --strict`, line 79).

## Epic acceptance evidence → coverage at base

| # | Epic clause | At base | Evidence |
|---|---|---|---|
| 1 | Pin a corpus revision and a reviewable question/relevance set (exact IDs, terminology, paraphrases, linked ACs, supersession, no-answer) | **PARTIAL** | The golden set ships and covers every named case ([`golden_queries.json`](../../packages/maistro-registry/src/maistro_registry/retrieval/golden_queries.json), 24 queries). Nothing pins the corpus revision: `report_to_dict` ([`quality.py:227`](../../packages/maistro-registry/src/maistro_registry/retrieval/quality.py)) carries no fingerprint, and the recorded numbers have drifted — the README cites "corpus @ 2026-10-03, 432 documents" and nDCG 0.930 ([`README.md:71`](../../packages/maistro-registry/README.md), `:77-78`, `:86`) against 476 units and 0.9268 measured now; [`terms.py:59`](../../packages/maistro-registry/src/maistro_registry/retrieval/terms.py) still says 426. |
| 2 | BM25 baseline first; compare enrichment, expansion and term filtering separately on the same set; report quality, latency/cost and regressions | **PARTIAL** | Baseline, threshold eval and a four-variant table exist. Only "term filtering disabled" is reproducible from code (`--max-df-share 1.0`); "enrichment disabled" and "static expansion candidates" have no flag or test. Latency is prose ([`README.md:100-106`](../../packages/maistro-registry/README.md); expansion "not measured offline"). The regression gate is the pytest floor MRR/recall ≥ 0.90 ([`test_retrieval_quality.py:55-56`](../../packages/maistro-registry/tests/test_retrieval_quality.py)) — no nDCG floor, 0.058 headroom under the measured value, no eval step in CI. The enrichment under measurement also mis-extracts: code-fence comments count as headings ([`index.py:62`](../../packages/maistro-registry/src/maistro_registry/retrieval/index.py), 54 documents) and the title stream ignores the validated `title` ([`corpus.py:101-106`](../../packages/maistro-registry/src/maistro_registry/retrieval/corpus.py), 115 documents). |
| 3 | Every result resolves to the exact source document/version and relevant location; enrichment cannot overwrite original text, status or provenance | **MOSTLY MET** | Frozen `CorpusDocument` with path/id/status/version ([`corpus.py:55-83`](../../packages/maistro-registry/src/maistro_registry/retrieval/corpus.py)); every result renders it ([`search.py:59-65`](../../packages/maistro-registry/src/maistro_registry/retrieval/search.py)); enrichment is a derived projection that never mutates the document ([`index.py:115-124`](../../packages/maistro-registry/src/maistro_registry/retrieval/index.py)). Gap: "relevant location" for an ADR/spec hit is the whole file — `section` is set only for KNOWN-GAPS units — and no test states the non-overwrite property. |
| 4 | Tests cover renamed source + stable ID, changed content, superseded decision, duplicate identity, useless expansion terms, no relevant result; missing evidence cannot produce a fabricated governing citation | **PARTIAL — last clause contradicted** | The six cases have tests (renamed: `test_retrieval_corpus.py::test_renamed_source_keeps_stable_id_but_moves_the_fingerprint`; changed content: `::test_version_changes_when_bytes_change`; superseded: `::test_superseded_decision_is_retrieved_with_its_status`; duplicate identity: `::test_duplicate_identity_keeps_both_documents_addressable` and `test_retrieval_quality.py::test_duplicate_identity_keeps_metrics_within_bounds`; useless expansion terms: `test_retrieval_expansion.py::test_expansion_terms_face_corpus_statistics`; no hits: `test_retrieval_cli.py::test_search_with_no_hits_says_so`, which exercises only an all-terms-unseen query). But the searcher returns every document with a positive score ([`search.py:138`](../../packages/maistro-registry/src/maistro_registry/retrieval/search.py)), so the no-answer probe returns 10 results including `[Proposed]` and `[Superseded]` documents, and [`test_retrieval_quality.py:278`](../../packages/maistro-registry/tests/test_retrieval_quality.py) asserts `all(case.ranked_ids …)` — the suite *requires* the no-answer query to return documents. |
| 5 | Corpus refresh/removal invalidates stale indexed content; reproducible from the authoritative files | **MET** | `stale_index_reason` ([`index.py:222`](../../packages/maistro-registry/src/maistro_registry/retrieval/index.py)) is enforced on every `--index` use in `_load_searcher` ([`cli.py:262-279`](../../packages/maistro-registry/src/maistro_registry/cli.py)); `save_index` writes deterministic JSON ([`index.py:289`](../../packages/maistro-registry/src/maistro_registry/retrieval/index.py)). Executed legs in the table above. |
| 6 | Authority boundary: the registry's validated IDs, status **and reference graph** as source identity; superseded/historical material retrievable with its status but never presented as active governing authority | **PARTIAL** | Identity and status come from validated front matter only ([`corpus.py:86-98`](../../packages/maistro-registry/src/maistro_registry/retrieval/corpus.py), `:169-193`). The reference graph is unused: no retrieval module reads `superseded_by`, `implements` or `related`, and the serialized index drops them ([`index.py:181-205`](../../packages/maistro-registry/src/maistro_registry/retrieval/index.py)). For "recurring agent task scheduler" ranks 1–2 are `[Superseded]` ([ADR-046](../adr/ADR-046-scheduler.md), SPEC-080126-3a7c) and the active successor [ADR-082126-f69c](../adr/ADR-082126-f69c-recurrence-produces-runs.md) is third; no result names the replacement although validated `superseded-by:` exists on all 9 superseded units. [`citations.py`](../../packages/maistro-registry/src/maistro_registry/citations.py) (#374) already defines `ACTIVE_AUTHORITY_STATUSES` and the replacement-chain walk; retrieval consumes neither. Corpus discovery is also a second, drifting walk ([`corpus.py:42-47`, `:153-166`](../../packages/maistro-registry/src/maistro_registry/retrieval/corpus.py) versus [`walk.py:36`, `:65`, `:102-113`](../../packages/maistro-registry/src/maistro_registry/walk.py)). |
| 7 | Pre-implementation: document the evaluation metric/target, corpus inclusion rules and consuming public seam; these remain to be ratified | **NOT MET** | No ADR or spec mentions the retrieval path, the golden set or corpus-aware retrieval (grep over `docs/adr` + `docs/specs`: 0 files). The README documents behavior but ratifies nothing. Inclusion rules are implicit in code; the epic's "AC" and "incident" kinds have no rule (`Kind` is `adr`/`spec` only, [`schema.py:58-60`](../../packages/maistro-registry/src/maistro_registry/schema.py); no incident documents exist in the repository; ACs are in-spec sections in 144 specs). The consuming public seam is the CLI plus the Python package by default, not by decision. |

## Residual gaps this plan closes

- **G1 — No ratified contract** (clause 7). Metric, target, inclusion rules,
  public seam and authority-presentation rule are undocumented decisions.
- **G2 — No-answer is not abstention** (clause 4). A query the corpus cannot
  answer yields a full ranked list of status-labelled documents; the suite
  asserts that behavior. The M4 sweep recorded it as an open follow-up.
- **G3 — Authority is a status string, not a classification** (clause 6). Half
  the corpus is non-active authority; results show a status label, never the
  active replacement, and the validated reference graph is never read.
- **G4 — Corpus ingestion drifts and mis-extracts** (clauses 2 and 6). The
  retrieval glob predates the #813 total walk (sets coincide today, rules do
  not); heading extraction counts code-fence comments (54 documents); the
  title stream ignores the validated front-matter title (115 documents).
- **G5 — Measurement is neither reproducible nor pinned** (clauses 1, 2). The
  comparison table cannot be regenerated, numbers have drifted with corpus
  growth, and the only regression gate is a loose floor on a moving corpus.
- **G6 — No in-document location** (clause 3). A hit names the file, not the
  section that matched.
- **G7 — No assembled epic-level evidence.** Each clause is evidenced somewhere
  different, at different heads; nothing maps clause → command → outcome on one
  revision, which is what closing the epic needs.

## Slices (dependency order)

### Slice 1 — `epic-26-ratify-retrieval-contract` (P1)

Ratify the decisions the epic requires "before implementation" as an ADR, so
every later slice builds against a ratified contract instead of adding more
unratified surface. Documentation only.

Scope:

- A new ADR under `docs/adr/` (date-based id per
  [ADR-062026-9b30](../adr/ADR-062026-9b30-date-based-adr-spec-ids.md), front
  matter per [ADR-031](../adr/ADR-031-front-matter-and-registry.md) with
  [ADR-097](../adr/ADR-097-lifecycle-status-machine.md) lifecycle evidence)
  that records:
  - **Evaluation metric and target.** Recall@10, MRR, nDCG@10 on the shipped
    golden set, plus the two no-answer metrics slice 3 introduces
    (fabricated-citation rate, false-abstention rate). Proposed target, on the
    pinned corpus revision, at k=10: MRR ≥ 0.95, recall@10 ≥ 0.95, nDCG@10 ≥
    0.92, fabricated-citation rate 0, false-abstention rate 0 (measured
    0.9583 / 0.9583 / 0.9268 at `47fe63e702`, fingerprint `6bb554510d7ba4a5`).
    The numbers are a proposal to ratify, not a decision made here.
  - **Corpus inclusion rules**, one disposition per kind the epic names:
    ADR and spec registry records (in, via the registry walk); KNOWN-GAPS.md
    sections (in, as `known-gap` units, never governing); AC (in as in-spec
    sections — there is no standalone AC record kind); incident (**no source
    exists in this repository**: an explicit non-member until a registry kind
    exists, which is an ADR-031 schema change outside this epic); the
    disposition ledgers the walk declares non-records (`OUT-OF-SCOPE.md`,
    `DECISION-BACKLOG.md`) — out by default, or in as a declared extra with
    non-governing authority. Also the validity domain of the df-share ceiling:
    it is a share, so a tiny corpus rejects every term.
  - **Consuming public seam.** Recommended default: the `maistro-registry`
    CLI (`index` / `search` / `eval`, JSON output) and the
    `maistro_registry.retrieval` Python API for in-repo consumers. An
    agent-tool, HTTP/MCP consumer, a persisted index service or a vector index
    each need their own issue; the epic authorizes none by implication.
  - **Authority-presentation rule** (the contract slice 4 implements): what
    "active governing authority" means for a result, and what a status-less
    unit (known gap, unvalidated document) may be presented as.
- The retrieval README points at the ADR and replaces its stale counts with
  the values measured at the ratifying head, citing the fingerprint.

Acceptance criteria:

- [ ] The ADR exists with valid front matter and passes
      `python -m maistro_registry.cli lint . --strict`, `tools/lint_lifecycle.py`,
      `scripts/check-adr-index.py` (row added with `--add-missing`) and
      `scripts/check-adr-status-language.py`.
- [ ] Every kind named in the epic's corpus ("ADR/spec/AC/incident/known-gap")
      has an explicit in/out disposition; "incident" is recorded as absent, not
      silently empty.
- [ ] Metric, target, seam and non-goals are each stated in one place and
      referenced from the package README; no README number predates the
      ratifying head's fingerprint.

Depends on: nothing.

### Slice 2 — `epic-26-corpus-ingestion-correctness` (P2)

Make ingestion read the right documents and extract the right term streams:
one walk authority, fence-aware headings, the validated title. It changes
scoring, so it lands — and is measured — before anything is calibrated or
pinned on top of it.

Scope:

- `load_corpus` takes its front-matter units from
  `maistro_registry.walk.walk_repo` — consuming `WALK_TREES`, the recursive
  walk and the total `NON_RECORD_FILES` skip list instead of mirroring them in
  `_WALK_PATTERNS` ([`corpus.py:42-47`, `:153-166`](../../packages/maistro-registry/src/maistro_registry/retrieval/corpus.py)).
  KNOWN-GAPS.md stays a declared extra under slice 1's inclusion rule (it is
  not in a registry tree). The stale docstring at `corpus.py:11` ("mirroring
  the registry CLI's walk (`cli._walk`)") is corrected.
- Heading extraction skips fenced code blocks ([`index.py:62`](../../packages/maistro-registry/src/maistro_registry/retrieval/index.py)):
  today a `# path/to/file.py` comment inside a fence is weighted as a heading.
- The title-weighted stream is built from the validated front-matter `title`
  (ADR-031 identity field), with the body H1 as a secondary stream; documents
  without validated front matter keep the H1 / filename-stem fallback
  ([`corpus.py:101-106`](../../packages/maistro-registry/src/maistro_registry/retrieval/corpus.py)).
- Validated identity and the body-only degradation for broken front matter are
  unchanged.
- Tests: parity with the registry walk on the real repository; on a temporary
  tree, an ADR without the `ADR-` filename prefix and one nested a directory
  deeper are retrievable under their validated ids (today both are invisible —
  scratch-tree probe above); a file named in `NON_RECORD_FILES` placed under
  `docs/specs/` is not indexed as an unvalidated pseudo-document (today it is,
  as `kind=doc`, `status=None`); a fenced `# comment` contributes no heading
  term; a front-matter title's subtitle terms reach the title stream.
- Golden metrics are re-measured before and after on the same corpus and
  recorded as a named delta in the README comparison — not absorbed.

Acceptance criteria:

- [ ] On the repository root, the set of front-matter corpus paths equals
      `{ p for p in walk_repo(root) }` — asserted by test, not by a one-off
      probe.
- [ ] A nested or non-prefixed registry record is retrievable by validated id;
      a declared non-record is not (negative test).
- [ ] Structural test over the real corpus: every parsed heading lies outside
      a fenced block. It fails against the current parser (SPEC-256 yields
      three code-comment "H1"s today).
- [ ] A document whose validated title carries terms absent from its H1 has
      those terms in its title stream (fixture-built, not pinned to a live
      document).
- [ ] The corpus fingerprint is unchanged (it hashes path + version, not
      extraction); golden metrics meet the ratified floors after the
      re-measurement, and the before/after numbers are reported.

Depends on: slice 1 (inclusion rules).

### Slice 3 — `epic-26-no-answer-abstention` (P1)

Close the one acceptance clause the suite currently contradicts: a query the
corpus cannot answer must yield an explicit, reasoned "no answer" — never a
ranked list a consumer could cite.

Scope:

- A **measured** relevance signal per response (candidates, to be chosen on
  evidence: top-hit coverage of the kept query terms; top-hit score normalized
  by the summed idf of the kept terms) and an `abstained` flag with a reason
  code on `SearchResponse`. When abstaining, results are withheld from the
  ranking (and never rendered as citable).
- Reason codes distinguish the degenerate cases that today all print the same
  `no results`: every query term rejected by the corpus filter (tiny corpus or
  out-of-vocabulary query), terms kept but no document covering them, and an
  ordinary hit list.
- The golden set gains at least five more declared no-answer probes built from
  in-corpus vocabulary, so the rule is calibrated on several negatives rather
  than one. `quality.py` adds per-report **fabricated-citation rate** (results
  returned for a declared no-answer query) and **false-abstention rate**
  (abstained on an answerable query).
- [`test_retrieval_quality.py:278`](../../packages/maistro-registry/tests/test_retrieval_quality.py)
  is replaced by its inverse: no-answer cases must abstain, answerable cases
  must not.
- `search` gains `--json` (response, audit trail, abstention) and prints
  `no relevant result (<reason>)`; an abstained query exits 0 — a truthful
  no-answer is a successful query, not an error.

Feasibility at this head: the shipped no-answer probe's top hit covers 2 of 3
kept terms (0.67) with normalized score 0.66; every answerable golden query is
at ≥ 0.83 coverage (one case) and ≥ 1.77 normalized score. The separation
exists today; one negative example is not enough to trust it, hence the extra
probes. Slice 2 changes term streams, so the calibration is re-run on its
output, not copied from these numbers.

Acceptance criteria:

- [ ] At the default setting the shipped no-answer probe and every new probe
      return **zero** results (fabricated-citation rate 0.0 in the eval report),
      and all answerable golden queries still rank (false-abstention rate 0.0)
      with MRR/recall/nDCG at or above the ratified target.
- [ ] A regression test fails against the pre-fix searcher (it returns ranked
      documents for a no-answer probe).
- [ ] A two-document corpus reports "every query term rejected by the corpus
      filter" rather than a bare `no results` (degenerate path tested).
- [ ] The chosen rule, its calibration numbers and its failure modes are
      written into the README and the slice 1 ADR's metric section; the golden
      set change ships with an inventory note.

Depends on: slice 1 (metric and target), slice 2 (calibrate on the final
corpus membership and term streams).

### Slice 4 — `epic-26-authority-classification` (P1)

Make "must not be presented as active governing authority" a property of the
result record, not a string a reader must interpret.

Scope:

- The serialized index carries the validated fields classification needs
  (`status`, `superseded_by`; `implements` for decision ↔ spec linkage), so a
  prebuilt index can classify without re-reading the corpus;
  `INDEX_FORMAT_VERSION` is bumped and older files raise `IndexVersionError`
  naming the rebuild.
- `SearchResult.authority` is a partition of the registry's own `Status`
  vocabulary, derived from [`citations.py`](../../packages/maistro-registry/src/maistro_registry/citations.py)
  (#374) — **no second status table**: `governing` (in
  `ACTIVE_AUTHORITY_STATUSES`), `in-progress` (the remaining
  `ACTIVE_SOURCE_STATUSES`), `historical` (Superseded, Deprecated, with
  `active_replacement` ids), `non-governing` (Proposed, Deferred, Denied, Will
  Not Implement). Status-less units are never `governing`; slice 1 fixes
  whether they render `non-governing` or `unknown`.
- Replacement resolution promotes `citations._replacement_chain` to a public
  helper used by both the citation checker and retrieval — one walk, not two. A
  broken chain (no replacement named, missing target, cycle, ambiguous) yields
  no replacement and the same reason text #374 produces; nothing is guessed,
  and body "Superseded by" banners are never parsed (front matter is
  canonical, #387).
- Render (`[Superseded → ADR-082126-f69c]`), `search --json`, `eval --json`,
  and an optional `--authority` filter that filters after ranking and keeps the
  audit trail.
- An explicit non-overwrite test: after `build_index`, every indexed document
  equals the `CorpusDocument` loaded from disk (body, status, version), and the
  serialized round trip preserves status.

Acceptance criteria:

- [ ] For both supersession golden queries, the report shows the superseded
      ADR/spec as `historical` with its successor id and the successor as
      `governing`.
- [ ] A result whose status is outside `ACTIVE_AUTHORITY_STATUSES` can never be
      rendered or serialized as `governing` (negative test).
- [ ] The partition is exhaustive over `Status`: a test iterates every enum
      member, so a future status fails until it is classified.
- [ ] A superseded unit with a broken replacement chain reports the reason and
      no replacement (negative test); replacement ids come only from validated
      `superseded-by`.
- [ ] Golden metrics are unchanged (classification is additive to ranking).

Depends on: slice 1 (authority rule). Shares the index-format bump with
slice 5 — one bump if landed together.

### Slice 5 — `epic-26-result-location` (P2)

Satisfy "relevant location" under its stricter reading: a hit in a long ADR or
spec names the section that matched.

Scope:

- At index time, record a compact location index per front-matter unit —
  fence-aware heading paths with line spans, and matched-term positions
  bucketed by heading — so the saved artifact stays small (report the size
  delta).
- `SearchResult.location` (`heading_path`, `line_start`, `line_end`) for the
  best-matching region: the heading section holding the most weighted matched
  terms, the H1 for a title-only match. KNOWN-GAPS units keep their `section`
  anchors and gain a line span within the file.
- `render --terms`, `search --json` and `eval --json` include the location.
- Save/load round trip preserves it; documents without headings fall back to
  the matched line span, or `None` with a reason.

Acceptance criteria:

- [ ] For the linked-AC golden query the SPEC-256 hit reports a location whose
      section text contains matched terms, and the heading-derived terms
      resolve to the `### Pure-function claims verified by …` heading under
      `## Acceptance criteria` — asserted by heading text and by the span
      lying inside that section, never by a pinned line number.
- [ ] A title-only match locates to the H1; a body-only match to its nearest
      heading; a heading-less document reports the fallback.
- [ ] Location survives `save_index` / `load_index`; an older saved index is
      refused with the rebuild command rather than served without locations.
- [ ] Ranking and golden metrics are unchanged.

Depends on: slice 1; slice 2 (the fence-aware heading parser); slice 4 (shared
serialization change).

### Slice 6 — `epic-26-measured-ablation-ci-gate` (P1)

Turn "measurable" from a one-off table into a reproducible, pinned, gated
measurement of the final pipeline.

Scope:

- `eval --variant {baseline,no-term-filter,no-enrichment,static-expansion}`
  with `--expansion-terms <file>`: all variants scored against one index build
  of one corpus and printed side by side under one fingerprint. The static
  expansion fixture lives in the tests, not in product data. This regenerates
  the README comparison instead of transcribing it.
- **Pinned corpus revision.** A sidecar next to the golden set records the
  git revision, fingerprint and unit counts by kind (for example
  `golden_queries.corpus.json`). The regression gate evaluates on that
  revision; the live corpus is reported alongside for drift (fingerprint and
  metric delta) but is not tightly gated, because the recorded nDCG moved from
  0.930 to 0.9268 as the corpus grew from 432 to 476 units, and the only edit
  under `retrieval/` since the merge is a docstring rewording (#2288). The
  saved index is ≈ 4.1 MB and is not committed; CI rebuilds from
  `git archive <revision>` (already shown to reproduce the byte-identical
  index) and fails loudly if the pinned revision is not reachable — it never
  falls back to the live corpus.
- `report_to_dict` gains a `corpus` block (fingerprint, unit counts,
  revision when available) and a `timing` block (index build ms, mean
  per-query ms, expansion call count; expansion latency only when a gateway is
  configured, otherwise `null` with a reason — replacing "not measured
  offline").
- A step in the existing required `Registry CI` job runs `eval` on the pinned
  corpus with the ratified floors (`--min-mrr`, `--min-recall`, `--min-ndcg`,
  plus the no-answer metrics) and uploads the JSON report as an artifact.
  Floors are reviewed constants; raising one is an explicit diff. No new
  `quality/*.json` ledger is introduced.

Acceptance criteria:

- [ ] One documented command prints the four-variant table; a test asserts
      every variant carries the same fingerprint and matches the recorded
      table within a stated tolerance on the pinned corpus.
- [ ] `eval --json` contains `corpus.fingerprint`, unit counts and `timing`;
      a test asserts the fingerprint equals `corpus_fingerprint(load_corpus(root))`.
- [ ] The CI step is shown failing on a deliberate regression (for example a
      lowered enrichment weight or a shuffled golden entry), then restored —
      recorded in the inventory note.
- [ ] The README numbers are command output at the pinned revision; latency
      figures come from the report, not prose.

Depends on: slices 1–5 (it pins and gates the pipeline they produce).

### Slice 7 — `epic-26-acceptance-evidence-closeout` (P2)

Assemble the epic's own evidence on one exact head.

Scope:

- Run the whole battery at one head — registry suite, `lint . --strict`,
  `eval` on the pinned and the live corpus with the ratified floors, index
  reproducibility (two builds compared), both staleness legs, every no-answer
  probe, authority classification on both supersession queries — and write
  `docs/testing/inventory-notes/epic-26-closeout-<head>.md` mapping each epic
  clause (the five acceptance bullets, the authority-boundary sentence and the
  pre-implementation paragraph) to the executed command and outcome, with the
  corpus fingerprint.
- State residual limits truthfully; confirm the README carries no stale
  numbers. Closing the issue stays an owner action.

Acceptance criteria:

- [ ] Every epic acceptance clause cites one executed command and its outcome
      at that head; no clause is UNVERIFIED or rests on prose.
- [ ] The note lists what remains explicitly out of scope (below).
- [ ] No new product code.

Depends on: slices 1–6.

## Dependency graph

```
S1 ratify ──┬──→ S2 ingestion-correctness ──→ S3 no-answer-abstention ──┐
            │                                                           │
            └──→ S4 authority-classification ──┬──→ S5 result-location ─┤
                                               └────────────────────────┴──→ S6 measured-ablation-ci-gate ──→ S7 closeout
```

S1 gates everything: the epic says the metric, inclusion rules and seam are to
be ratified, and implementation already ran ahead of that. S2 precedes S3
because abstention is calibrated on the final corpus membership and term
streams. S4 is additive to ranking and independent of S3; S5 consumes S2's
fence-aware heading parser and shares S4's index-format change. S6 pins and
gates the pipeline S2–S5 produce, so it runs after all of them. S7 is last.

## Priority rationale

The epic is labeled `priority:P2`, and no slice here is a shipped-product
regression — the only consumer today is the CLI. Four slices are raised to P1
because each closes an acceptance clause with live counter-evidence or carries
the epic's headline promise: S1 (required "before implementation", gates the
rest), S3 (a clause the suite currently asserts against), S4 (the unread half
of the authority boundary), S6 ("measurable" currently rests on an
irreproducible table and a loose floor on a moving corpus). S2, S5 and S7 stay
at the epic's own level: extraction and location are accuracy improvements
without a live acceptance contradiction, and evidence assembly must run last.

## Ambiguities recorded (proceeding assumptions)

- **"Relevant location"** — a document-level path may satisfy the clause. This
  plan takes the stricter reading (heading and line span) and prices it P2
  (S5), so the owner can drop it without touching the rest.
- **"Incident" as a corpus kind** — no such documents or registry kind exist.
  Assumption: ratify as an explicit non-member (S1); admitting incident
  material is an ADR-031 schema change outside this epic.
- **Title source** — the validated front-matter `title` is assumed canonical
  for the title stream (ADR-031 identity field), with the body H1 secondary.
- **Consuming public seam** — assumed to remain CLI + Python API for this
  epic; any agent-tool or service consumer is a follow-up issue after
  ratification.
- **Abstention rule** — not prescribed. Two candidates are measured at this
  head (term coverage, normalized score); S3 chooses on evidence from several
  negatives and records the choice.
- **PR #1742 merged under a "WIP" title while the epic stayed open** — the
  merged code is treated as the landed baseline to verify, not as acceptance.
- **`ATTEMPT-RETRO.md`** — the lane harness mandates it at the worktree root
  while this deliverable allows only the two planning docs; it is committed
  separately so the PR diff can exclude it.

## Constraints every slice must respect

- **Governed model egress.** Expansion stays on `execute_model_chat`
  ([ADR-081226-6b46](../adr/ADR-081226-6b46-capability-provider-binding-invocation.md),
  `quality/model-egress.json`). The first #26 candidate failed CI's `test` gate
  on direct model HTTP
  ([`auto-26-repair-governed-egress.md`](../testing/inventory-notes/auto-26-repair-governed-egress.md)).
  Outbound calls go through the central guard
  ([ADR-102](../adr/ADR-102-central-ssrf-guard-for-sibling-packages.md)); the
  DevSkim DS162092 suppression on the loopback example expires 2027-12-31.
- **No new external dependencies** ([ADR-039](../adr/ADR-039-external-library-adoption-policy.md)):
  the baseline stays stdlib plus the package's existing pyyaml/pydantic/httpx.
- **Gates that bit this lane before.** Reachability
  (`scripts/check-reachability.py`): a new retrieval module must be reachable
  from the `maistro-registry` console script. Vulture (`--min-confidence 60`):
  every new public name needs a wired consumer. The radon ratchet failed on
  new blocks in `cli.py`, `corpus.py` and `quality.py` (commit `09d127fec9`):
  keep new blocks below the recorded grade. Diff coverage: changed lines in
  `cli.py` and `retrieval/*` must be exercised by
  `packages/maistro-registry/tests` or the root registry tests, which the
  registry producer names explicitly. The root reachability and
  security-inventory self-checks already needed structural repairs for tree
  growth
  ([`auto-26-repair-reachability-walk-cache.md`](../testing/inventory-notes/auto-26-repair-reachability-walk-cache.md));
  avoid adding per-claim repository walks.
- **Registry CI.** `lint . --strict`, `tools/lint_lifecycle.py`,
  `scripts/check-adr-index.py`, `scripts/check-adr-status-language.py`, and
  the generated `docs/specs/README.md` all run as required checks
  ([`REQUIRED-CHECKS.md`](../ci/REQUIRED-CHECKS.md),
  [`quality-gates.md`](../quality-gates.md)).
- **Tests and inventory.** Any test addition ships with
  `docs/testing/inventory-notes/<name>.md` carrying an `inventory-delta:`
  block; `scripts/check-suite-inventory.py` must stay green. Show a new test
  failing against the behavior it names.
- **Authority boundaries.** Retrieval is a rebuildable projection: no
  scheduler, Goal store, event authority, Memory authority, production search
  backend, or new `quality/*.json` ledger in ordinary PRs. It consumes
  `walk.py` (#813/#814) and `citations.py` (#374); it does not redefine either.

## Explicitly out of scope (per epic)

- A vector service or embeddings index. "Hybrid BM25 + vector" memory ranking
  ([SPEC-243](../specs/SPEC-243-memory-retrieval-ranking.md), ADR-080 part D)
  and session search
  ([SPEC-250](../specs/SPEC-250-session-search-snippets.md), ADR-048) are the
  product *memory* lane; only the term "BM25" is shared with this corpus seam.
- A new Memory authority, a production search backend, or an agent-tool /
  HTTP / MCP consumer (follow-up issue after slice 1 ratifies the seam).
- Governing-citation policy itself (#374, closed) and registry walk/identity
  rules (#813/#814, closed): this epic consumes both.
- Closing issue #26 or milestone tracker #8 — owner actions.
