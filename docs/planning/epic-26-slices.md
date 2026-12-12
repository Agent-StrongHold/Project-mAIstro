# Epic #26 (M4-F) slice plan — Corpus-aware architectural retrieval

**Source**: [EPIC M4-F #26](https://github.com/Agent-StrongHold/Project-mAIstro/issues/26)
(parent initiative #450, milestone M4). Planning projection, not a decision record.
Acceptance authority stays with the epic and the ADR that slice 1 ratifies.
Machine-readable form: [epic-26-slices.json](epic-26-slices.json).

## Baseline snapshot (frozen)

Verified 2026-12-11 against the dispatch snapshot (captured 2026-12-11T14:58:50Z)
and re-executed at synced merge head `0c9bcb4d66` (develop base
`444e6f4a5dc6e94fee3095136c83c10986183eaa`; zero product-code, registry, ADR,
spec, or `KNOWN-GAPS.md` changes between `47fe63e702` and `origin/develop`).

- Epic #26 is open, `type:epic`, `priority:P2`, `milestone:M4`, areas memory and registry.
  No sub-issues and no blocking dependencies. Its 231 comments are all
  harness-generated (`maistro-progress` pings and attempt retrospectives; 0
  non-progress owner design comments), and its timeline cross-references come
  only from #450, #8, PR #1742 and this lane's own draft PR #2768. (The
  dispatch also lists PRs #2694, #2730, #2737, #2738, #2748 and #2750: unrelated
  develop merges that entered this branch through the develop sync; none
  references #26.)
- [PR #1742](https://github.com/Agent-StrongHold/Project-mAIstro/pull/1742)
  ("WIP: [EPIC M4-F] Corpus-aware architectural retrieval") was merged
  2026-10-10T01:21:08Z (44 files, +4827/−10). It added
  `maistro_registry/retrieval/` (`corpus.py`,
  `terms.py`, `index.py`, `expand.py`, `search.py`, `quality.py`,
  `golden_queries.json`), the CLI subcommands `index` / `search` / `eval`, five
  retrieval test files, the registry README section and its `auto-26-*` inventory
  notes. The only later edit under
  `retrieval/` is a docstring rewording (#2288).
- The M4 acceptance sweep
  [`verify-m4-8efdcfa5.md`](../testing/inventory-notes/verify-m4-8efdcfa5.md)
  rates exit condition 6 ("ADR/spec corpus retrieval corpus-aware and
  measurable") **PASS with a recorded caveat**: the no-answer probe's `[MISS]`
  "does not by itself demonstrate absence of a fabricated citation".
- Re-executed baseline at this head: `uv run pytest packages/maistro-registry/tests -q`
  passes (84 passed); `load_corpus(".")` loads 476 units (226 `adr`, 234 `spec`,
  16 `known-gap`) with `corpus_fingerprint` `6bb554510d7ba4a5`; `save_index` is
  byte-deterministic (4,095,105 bytes, sha256 `ca6f423fc3b97f65…`); `eval` over
  the 24 shipped golden queries (23 answerable + 1 no-answer) scores
  recall@10 `0.9583`, MRR `0.9583`, nDCG@10 `0.9268` (or `1.0000` / `1.0000` /
  `0.9670` over the 23 answerable queries alone).

## Residual gaps this plan closes

| # | Gap | Epic clause |
|---|-----|-------------|
| G1 | No ratified contract — metric, target, inclusion rules, public seam, authority rule | 7 |
| G2 | No-answer is not abstention — suite returns ranked list of status-labelled docs | 4 |
| G3 | Authority is a status string, not a classification — half the corpus is non-active | 6 |
| G4 | Corpus ingestion drifts and mis-extracts — two walks, fence-headings, title stream | 2, 3, 5, 6 |
| G5 | Measurement is neither reproducible nor pinned — numbers drifted with corpus growth | 1, 2 |
| G6 | No in-document location — hit names the file, not the section | 3 |
| G7 | No assembled epic-level evidence — each clause evidenced somewhere different | — |

## Slices (dependency order)

### Slice 1 — `epic-26-ratify-retrieval-contract` (P1)

Ratify the decisions the epic requires "before implementation" as an ADR, so
every later slice builds against a ratified contract instead of adding more
unratified surface. Documentation only.

**Scope**:

- New ADR under `docs/adr/` (date-based id per ADR-062026-9b30, front matter per
  ADR-031 with ADR-097 lifecycle evidence) that records:
  - **Evaluation metric and target**. Recall@10, MRR, and nDCG@10 on the shipped
    golden set, aggregated over **answerable queries only** (queries with a
    non-empty `relevant` mapping), plus two separate abstention metrics:
    **fabricated-citation rate** (share of declared no-answer queries returning
    any ranked result) and **false-abstention rate** (share of answerable
    queries on which the searcher abstains). Proposed target on the pinned
    corpus revision at k=10: answerable MRR ≥ 0.95, answerable recall@10 ≥ 0.95,
    answerable nDCG@10 ≥ 0.92, fabricated-citation rate = 0.0, false-abstention
    rate = 0.0. Record both baseline views at this head (fingerprint
    `6bb554510d7ba4a5`, 476 units, 24 golden queries = 23 answerable + 1
    no-answer): today's `quality.py::evaluate` divides by all 24 queries so the
    empty-`relevant` no-answer case scores 0 by construction (capping all-query
    MRR/recall at 23/24 ≈ 0.9583, measured `0.9583 / 0.9583 / 0.9268`); over the
    23 answerable queries alone the baseline is `1.0000 / 1.0000 / 0.9670`.
    Explicitly ratifying answerable-only aggregation for ranking metrics ensures
    that adding ≥ 5 no-answer probes in Slice 3 cannot drag the ranking ceiling
    down to 23/29 ≈ 0.793 and make the 0.95/0.95/0.92 floors unattainable.
  - **Corpus inclusion rules**, one disposition per kind the epic names:
    ADR and spec registry records (in, via the registry walk); KNOWN-GAPS.md
    sections (in, as `known-gap` units, never governing); AC (in as in-spec
    sections — no standalone AC record kind); incident (no source exists in this
    repository: explicit non-member until a registry kind exists, outside this
    epic). The validity domain of the df-share ceiling: it is a share, so a tiny
    corpus rejects every term.
  - **Consuming public seam**. Recommended default: the `maistro-registry` CLI
    (`index` / `search` / `eval`, JSON output) and the
    `maistro_registry.retrieval` Python API. An agent-tool, HTTP/MCP consumer, a
    persisted index service or a vector index each need their own issue; the
    epic authorizes none by implication.
  - **Authority-presentation rule**: what "active governing authority" means for
    a result, and what a status-less unit (known gap, unvalidated document) may
    be presented as.
- The retrieval README points at the ADR and replaces stale counts with the
  values measured at the ratifying head, citing the fingerprint.

**Acceptance criteria**:

- [ ] The ADR exists with valid front matter and passes
      `python -m maistro_registry.cli lint . --strict`, `tools/lint_lifecycle.py`,
      `scripts/check-adr-index.py` (row added with `--add-missing`) and
      `scripts/check-adr-status-language.py`.
- [ ] Every kind named in the epic's corpus ("ADR/spec/AC/incident/known-gap")
      has an explicit in/out disposition; "incident" is recorded as absent, not
      silently empty.
- [ ] Metric, target (including answerable-only ranking aggregation and separate
      fabricated-citation / false-abstention rates), seam and non-goals are each
      stated in one place and referenced from the package README; no README
      number predates the ratifying head's fingerprint.

**Depends on**: nothing.

### Slice 2 — `epic-26-corpus-ingestion-correctness` (P2)

Make ingestion read the right documents and extract the right term streams: one
walk authority, fence-aware headings, the validated title. It changes scoring,
so it lands — and is measured — before anything is calibrated or pinned on top of it.

**Scope**:

- `load_corpus` takes its front-matter units from
  `maistro_registry.walk.walk_repo` — consuming `WALK_TREES`, the recursive walk
  and the `NON_RECORD_FILES` skip list instead of mirroring them in
  `_WALK_PATTERNS` (`corpus.py:42-47`, `:153-166`). KNOWN-GAPS.md stays a
  declared extra under slice 1's inclusion rule (it is not in a registry tree).
  The stale docstring at `corpus.py:11` ("mirroring the registry CLI's walk
  (`cli._walk`)") is corrected.
- Heading extraction skips fenced code blocks (`index.py:62`): today a `# path/to/file.py`
  comment inside a fence is weighted as a heading.
- The title-weighted stream is built from the validated front-matter `title`
  (ADR-031 identity field), with the body H1 as a secondary stream; documents
  without validated front matter keep the H1 / filename-stem fallback
  (`corpus.py:101-106`).
- Validated identity and the body-only degradation for broken front matter are
  unchanged.

**Acceptance criteria**:

- [ ] On the repository root, the set of front-matter corpus paths equals
      `{ p for p in walk_repo(root) }` — asserted by test, not by a one-off probe.
- [ ] A nested or non-prefixed registry record is retrievable by validated id;
      a declared non-record is not (negative test).
- [ ] Structural test over the real corpus: every parsed heading lies outside a
      fenced block. It fails against the current parser (54 documents carry
      headings inside code fences today: 134 in all, 126 of them `# ` comment lines).
- [ ] A document whose validated title carries terms absent from its H1 has those
      terms in its title stream (fixture-built).
- [ ] The corpus fingerprint is unchanged (it hashes path + version, not
      extraction); golden metrics meet the ratified floors after re-measurement,
      and the before/after numbers are reported.

**Depends on**: slice 1 (inclusion rules).

### Slice 3 — `epic-26-no-answer-abstention` (P1)

Close the one acceptance clause the suite currently contradicts: a query the
corpus cannot answer must yield an explicit, reasoned "no answer" — never a
ranked list a consumer could cite.

**Scope**:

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
  than one.
- Update `quality.py::evaluate`
  (`packages/maistro-registry/src/maistro_registry/retrieval/quality.py:209-216`)
  so `mean_recall`, `mean_mrr`, and `mean_ndcg` are aggregated over **answerable
  queries only** (non-empty `relevant`), instead of dividing by `len(cases)`
  across all queries — preventing the added no-answer probes from depressing the
  aggregate ceiling to 23/29 ≈ 0.793 — while adding per-report
  **fabricated-citation rate** (results returned for a declared no-answer query)
  and **false-abstention rate** (abstained on an answerable query) to
  `QualityReport` and `report_to_dict`.
- [`test_retrieval_quality.py:278`](../../packages/maistro-registry/tests/test_retrieval_quality.py)
  is replaced by its inverse: no-answer cases must abstain (empty results),
  answerable cases must not.
- `search` gains `--json` (response, audit trail, abstention) and prints
  `no relevant result (<reason>)`; an abstained query exits 0 — a truthful
  no-answer is a successful query, not an error.

**Feasibility at this head** (re-measured at `0c9bcb4d66`): the shipped no-answer
probe (`quantum consciousness module for the orchestrator`) keeps `quantum`,
`module`, `orchestrator` (`consciousness` is rejected by the corpus filter) and
returns 10 ranked hits whose top hit covers 2 of 3 kept terms (`0.6667`) with
normalized score `0.6619`; every answerable golden query is at ≥ 0.83 coverage
(min `0.8333`) and ≥ 1.77 normalized score (min `1.7681`). The separation exists
today; one negative example is not enough to trust it, hence the extra probes.
Slice 2 changes term streams, so the calibration is re-run on its output, not
copied from these numbers.

**Acceptance criteria**:

- [ ] At the default setting the shipped no-answer probe and every new probe
      return **zero** results (`fabricated_citation_rate == 0.0` in the eval
      report), and all answerable golden queries still rank
      (`false_abstention_rate == 0.0`) with answerable-only MRR/recall/nDCG at
      or above the ratified target (per the slice 1 ADR metric section).
- [ ] A regression test fails against the pre-fix searcher (it returns 10 ranked
      documents for the shipped no-answer probe) and against all-query averaging
      once ≥ 5 negatives are present.
- [ ] A two-document corpus reports "every query term rejected by the corpus
      filter" rather than a bare `no results` (degenerate path tested).
- [ ] The chosen rule, its calibration numbers and its failure modes are
      written into the README and the slice 1 ADR's metric section; the golden
      set change ships with an inventory note.

**Depends on**: slice 1 (metric and target), slice 2 (calibrate on the final
corpus membership and term streams).

### Slice 4 — `epic-26-authority-classification` (P1)

Make "must not be presented as active governing authority" a property of the
result record, not a string a reader must interpret.

**Scope**:

- The serialized index carries the validated fields classification needs
  (`status`, `superseded_by`; `implements` for decision ↔ spec linkage), so a
  prebuilt index can classify without re-reading the corpus;
  `INDEX_FORMAT_VERSION` is bumped and older files raise `IndexVersionError`
  naming the rebuild.
- `SearchResult.authority` is a partition of the registry's own `Status`
  vocabulary (12 members in `maistro_registry.schema.Status`), derived from
  `citations.py` (#374) — **no second status table**: `governing` (the 2
  `ACTIVE_AUTHORITY_STATUSES`), `in-progress` (the remaining 4
  `ACTIVE_SOURCE_STATUSES`), `historical` (2: Superseded, Deprecated, with
  `active_replacement` ids), `non-governing` (4: Proposed, Deferred, Denied,
  Will Not Implement). Status-less units are never `governing`; slice 1 fixes
  whether they render `non-governing` or `unknown`.
- Replacement resolution promotes `citations._replacement_chain` to a public
  helper used by both the citation checker and retrieval — one walk, not two.
  A broken chain (no replacement named, missing target, cycle, ambiguous) yields
  no replacement and the same reason text #374 produces; nothing is guessed,
  and body "Superseded by" banners are never parsed (front matter is canonical,
  #387).
- `SearchResult.render()` (for example `[Superseded → ADR-082126-f69c]` for
  ADR-046, whose validated `superseded-by` names `maistro-engine#ADR-082126-f69c`),
  `search --json`, `eval --json`, and an optional `--authority` filter that
  filters after ranking and keeps the audit trail.
- An explicit non-overwrite test: after `build_index`, every indexed document
  equals the `CorpusDocument` loaded from disk (body, status, version), and the
  serialized round trip preserves status.

**Acceptance criteria**:

- [ ] For both supersession golden queries, the report shows the superseded ADR/spec
      as `historical` with its successor id and the successor as `governing`.
- [ ] A result whose status is outside `ACTIVE_AUTHORITY_STATUSES` can never be
      rendered or serialized as `governing` (negative test).
- [ ] The partition is exhaustive over `Status`: a test iterates every enum
      member, so a future status fails until it is classified.
- [ ] A superseded unit with a broken replacement chain reports the reason and
      no replacement (negative test); replacement ids come only from validated
      `superseded-by`.
- [ ] Golden metrics are unchanged (classification is additive to ranking).

**Depends on**: slice 1 (authority rule). Shares the index-format bump with
slice 5 — one bump if landed together.

### Slice 5 — `epic-26-result-location` (P2)

Satisfy "relevant location" under its stricter reading: a hit in a long ADR or
spec names the section that matched.

**Scope**:

- At index time, record a compact location index per front-matter unit —
  fence-aware heading paths with line spans, and matched-term positions bucketed
  by heading — so the saved artifact stays small (report the size delta).
- `SearchResult.location` (`heading_path`, `line_start`, `line_end`) for the
  best-matching region: the heading section holding the most weighted matched
  terms, the H1 for a title-only match. KNOWN-GAPS units keep their `section`
  anchors and gain a line span within the file.
- `search --terms` (the `SearchResult.render()` line), `search --json` and
  `eval --json` include the location.
- Save/load round trip preserves it; documents without headings fall back to the
  matched line span, or `None` with a reason.

**Acceptance criteria**:

- [ ] For both golden queries whose relevant set names SPEC-256 (`task crash
      recovery checkpoint replay`, `pure function claims verified by checkpoint
      replay test`) the SPEC-256 hit reports a location whose section text
      contains matched terms, and the heading-derived terms resolve to the
      `### Pure-function claims verified by \`test_checkpoint_replay.py\``
      heading under `## Acceptance criteria` (the next `##` is `## Testing`) —
      asserted by heading text and by the span lying inside that section, never
      by a pinned line number.
- [ ] A title-only match locates to the H1; a body-only match to its nearest
      heading; a heading-less document reports the fallback.
- [ ] Location survives `save_index` / `load_index`; an older saved index is
      refused with the rebuild command rather than served without locations.
- [ ] Ranking and golden metrics are unchanged.

**Depends on**: slice 1; slice 2 (the fence-aware heading parser); slice 4 (shared
serialization change).

### Slice 6 — `epic-26-measured-ablation-ci-gate` (P1)

Turn "measurable" from a one-off table into a reproducible, pinned, gated
measurement of the final pipeline.

**Scope**:

- `eval` gains `--variant {baseline,no-term-filter,no-enrichment,static-expansion}`,
  `--expansion-terms <file>` and `--min-ndcg` (today `cli.py:506-535` has only
  `--golden`, `--index`, `-k`, `--min-mrr`, `--min-recall`, `--max-df-share` and
  `--json`, and the README's four-row table was produced by hand-run flags): all
  variants scored against one index build of one corpus and printed side by side
  under one fingerprint. The static expansion fixture lives in the tests, not in
  product data. This regenerates the README comparison instead of transcribing it.
- **Pinned corpus revision.** A sidecar next to the golden set records the git
  revision, fingerprint and unit counts by kind (for example
  `golden_queries.corpus.json`). The regression gate evaluates on that revision;
  the live corpus is reported alongside for drift (fingerprint and metric delta)
  but is not tightly gated, because the recorded nDCG moved from 0.930 to 0.9268
  as the corpus grew from 432 to 476 units, and the only edit under `retrieval/`
  since the merge is a docstring rewording (#2288). The saved index is 4,095,105
  bytes (≈ 4.1 MB) and is not committed; CI rebuilds from
  `git archive <revision> <paths>` (reproducing the live build byte for byte,
  sha256 `ca6f423fc3b97f65…`) and fails loudly if the pinned revision is not
  reachable — it never falls back to the live corpus.
- `report_to_dict` gains a `corpus` block (fingerprint, unit counts,
  revision when available) and a `timing` block (index build ms, mean per-query
  ms, expansion call count; expansion latency only when a gateway is configured,
  otherwise `null` with a reason — replacing the README's "*not* measured offline").
- A step in the existing `Registry CI` workflow job runs `eval` on the pinned
  corpus with the ratified answerable-only ranking floors (`--min-mrr`,
  `--min-recall`, `--min-ndcg`) plus the zero-tolerance abstention checks
  (fabricated-citation rate and false-abstention rate), and uploads the JSON
  report as an artifact. Floors are reviewed constants; raising one is an
  explicit diff. No new `quality/*.json` ledger is introduced.

**Acceptance criteria**:

- [ ] One documented command prints the four-variant table; a test asserts
      every variant carries the same fingerprint and matches the recorded table
      within a stated tolerance on the pinned corpus.
- [ ] `eval --json` contains `corpus.fingerprint`, unit counts and `timing`;
      a test asserts the fingerprint equals `corpus_fingerprint(load_corpus(root))`.
- [ ] The CI step is shown failing on a deliberate regression (for example a
      lowered enrichment weight or a shuffled golden entry), then restored —
      recorded in the inventory note.
- [ ] The README numbers are command output at the pinned revision; latency
      figures come from the report, not prose.

**Depends on**: slices 1–5 (it pins and gates the pipeline they produce).

### Slice 7 — `epic-26-acceptance-evidence-closeout` (P2)

Assemble the epic's own evidence on one exact head.

**Scope**:

- Run the whole battery at one head — registry suite, `lint . --strict`,
  `eval` on the pinned and the live corpus with the ratified floors, index
  reproducibility (two builds compared), both staleness legs, every no-answer
  probe, authority classification on both supersession queries — and write
  `docs/testing/inventory-notes/epic-26-closeout-<head>.md` mapping each epic
  clause (the five acceptance bullets, the authority-boundary sentence and the
  pre-implementation paragraph) to the executed command and outcome, with the
  corpus fingerprint.
- State residual limits truthfully; confirm the README carries no stale numbers.
  Closing the issue stays an owner action.

**Acceptance criteria**:

- [ ] Every epic acceptance clause cites one executed command and its outcome
      at that head; no clause is UNVERIFIED or rests on prose.
- [ ] The note lists what remains explicitly out of scope.
- [ ] No new product code.

**Depends on**: slices 1–6.

## Dependency graph

```
S1 ratify ──┬──→ S2 ingestion-correctness ──→ S3 no-answer-abstention ──┐
            │                                                           │
            └──→ S4 authority-classification ──┬──→ S5 result-location ─┤
                                               └────────────────────────┴──→ S6 measured-ablation-ci-gate ──→ S7 closeout
```

S1 gates everything: the epic says the metric, inclusion rules and seam are to
be ratified, and implementation already ran ahead of that. S2 precedes S3 because
abstention is calibrated on the final corpus membership and term streams. S4 is
additive to ranking and independent of S3; S5 consumes S2's fence-aware heading
parser and shares S4's index-format change. S6 pins and gates the pipeline
S2–S5 produce, so it runs after all of them. S7 is last.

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
  Assumption: ratify as an explicit non-member (S1); admitting incident material
  is an ADR-031 schema change outside this epic.
- **Title source** — the validated front-matter `title` is assumed canonical for
  the title stream (ADR-031 identity field), with the body H1 secondary.
- **Consuming public seam** — assumed to remain CLI + Python API for this epic;
  any agent-tool or service consumer is a follow-up issue after ratification.
- **Abstention rule** — not prescribed. Two candidates are measured at this head
  (term coverage, normalized score); S3 chooses on evidence from several
  negatives and records the choice.
- **PR #1742 merged under a "WIP" title while the epic stayed open** — the
  merged code is treated as the landed baseline to verify, not as acceptance.
- **`ATTEMPT-RETRO.md`** — the lane harness mandates it at the worktree root
  while this deliverable allows only the two planning docs; it is committed
  separately so the PR diff can exclude it.

## Explicitly out of scope (per epic)

- A vector service or embeddings index. "Hybrid BM25 + vector" memory ranking
  (SPEC-243, ADR-080 part D) and session search (SPEC-250, ADR-048) are the
  product *memory* lane; only the term "BM25" is shared with this corpus seam.
- A new Memory authority, a production search backend, or an agent-tool / HTTP /
  MCP consumer (follow-up issue after slice 1 ratifies the seam).
- Governing-citation policy itself (#374, closed) and the registry
  proof/discovery/identity rules (#812–#814, the epic's source-contract line):
  this epic consumes both.
- Closing issue #26 or milestone tracker #8 — owner actions.

## Constraints every slice must respect

- **Governed model egress.** Expansion keeps calling `execute_model_chat` — "the
  approved gateway call" (`retrieval/expand.py` module docstring) — so
  `maistro_registry.retrieval.expand` never joins the frozen physical-model-HTTP
  set in `quality/model-egress.json`; `scripts/check-model-egress.py` ratchets
  both ways, so a new direct caller fails (#36, invariant 2). Outbound calls go
  through the central guard (ADR-102); the DevSkim DS162092 suppression on the
  loopback example (`cli.py:489`) expires 2027-12-31.
- **No new external dependencies** (ADR-039): the baseline stays stdlib plus the
  package's existing pyyaml/pydantic/httpx.
- **Gates that bit this lane before.** Reachability (`scripts/check-reachability.py`):
  a new retrieval module must be reachable from the `maistro-registry` console
  script. Vulture (`--min-confidence 60`): every new public name needs a wired
  consumer. The radon ratchet failed on new blocks in `cli.py`, `corpus.py` and
  `quality.py` (commit `09d127fec9`): keep new blocks below the recorded grade.
  Diff coverage: changed lines in `cli.py` and `retrieval/*` must be exercised by
  `packages/maistro-registry/tests` or the root registry tests.
- **Registry CI.** `lint . --strict`, `tools/lint_lifecycle.py`,
  `scripts/check-adr-index.py`, `scripts/check-adr-status-language.py`, and the
  generated `docs/specs/README.md` all run as required checks.
- **Tests and inventory.** Any test addition ships with
  `docs/testing/inventory-notes/<name>.md` carrying an `inventory-delta:`
  block; `scripts/check-suite-inventory.py` must stay green.
- **Authority boundaries.** Retrieval is a rebuildable projection: no scheduler,
  Goal store, event authority, Memory authority, production search backend, or new
  `quality/*.json` ledger in ordinary PRs. It consumes `walk.py` (#812–#814) and
  `citations.py` (#374); it does not redefine either.
