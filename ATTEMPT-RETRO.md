# Attempt retrospective — lane L2832 (#2832 factory quality practice, writer)

## What I tried
- Resolved the preserved develop-sync conflict: merged origin/develop (b51b303) into the
  branch, kept this lane's ATTEMPT-RETRO over develop's L41 retro, kept develop's 41-draft
  amendment (commit 8192254caf).
- Implemented #2832 by acceptance criterion (the 3/3 prior-retro consensus plan):
  - C3/C4: `packages/maistro-core/src/maistro/factory/promotion.py` — `EvidenceBundle`
    (eval hash, scores, seed, model, cost_micros) + `AdversarialReviewRecord` +
    `promote_pack(pack_id, tier, evidence, review)`: no bundle → refused on every tier;
    `preferred` → refused without a passing review naming reviewer models. Exported from
    `maistro.factory`; named tests in `tests/factory/test_promotion.py` (12).
  - C1: `tests/factory_quality/` — bounded Hypothesis fuzzers (max_examples=50) for the
    three named surfaces: `inspect_pack_manifest`, react tool-call decoders
    (`_model_message`/`_parse_tool_args`/`_raw_arguments_error`/`_truncate_tool_result`),
    and the SSE normalizer (`_responses_event_to_chunk`/`_stream_usage`/`_StreamSummary`/
    `_stream_body`); wired as a "Factory surface fuzzers" step in the quality-hypothesis
    job (`--timeout=120`).
  - C2: `scripts/check-package-boundaries.py` — install/lanes/evolve/RSI may not import
    each other's internals; RSI's 65 measured pre-existing edges banked verbatim as a
    multiset (two-sided ratchet: new edges fail, stale rows fail); lanes sealed both ways;
    `Quality / Package boundaries` job added to quality.yml; named tests in
    `tests/test_check_package_boundaries.py` (15) incl. the deliberate-violation test.
  - C5: criterion→test map in `docs/testing/inventory-notes/2832-factory-quality-practice.md`
    (delta measured by `check-suite-inventory.py --update`: core +24, root +17).

## What worked
- All validation green: ruff check + format (7958 files), mypy strict (1036 files),
  vulture baseline with CI's exact args (1196/1196 reviewed, exit 0), radon baseline
  (124→124), interrogate core (60.6% ≥ 46%), doc-links, workflow-write-safety +
  workflow-inventory (35 workflows), suite-inventory targeted gate ok, 90 touched tests
  passed (63 factory + 12 fuzzers + 15 boundary), fuzz module runs ~3–5 s (budget).
- Fuzzer teeth proven: a deliberately broken parser fails the sha-invariant property.
- Gate teeth proven: synthetic-tree tests flip the boundary gate to exit 1.

## What didn't
- Full four-way boundary enforcement today is impossible without refactoring RSI's 53
  documented internal imports of evolve (+12 of bootstrap) — banked verbatim instead, as
  documented in the script and note; this is a reconciliation, not a bypass.
- Two crash paths found but not fixed (out of scope): `react._execute_one_tool_call`
  raises AttributeError on non-dict `tc["function"]` and TypeError on non-str
  `fn["arguments"]` (well-typed-domain fuzzer therefore skips those shapes; noted for
  follow-up).
- No check-*.log verifier logs existed in this job's directory; prior result.json shows
  only ruff checks at the old head.

## What might work next
- Watch CI on 7da4a0f698: new `Quality / Package boundaries` job and the new fuzz step in
  `Quality / Hypothesis`; `gates-ran` should aggregate both automatically (by workflow).
- Follow-up issue: harden react's `_execute_one_tool_call` against malformed
  provider tool_calls (the two crash paths above), then widen the tool-call fuzzer domain.
- Owner decision still open: whether "preferred" promotion should live on design packs'
  lifecycle too once the pack-contract sibling lands (current gate is the Factory
  contract seam, consistent with the factory package's evidence-predicate pattern).

## Historical appendix — retro from origin/develop d1564fe1 (repair round #2829, writer; retains its own L41 appendix at b51b303)
- Merged b51b303cfa; regenerated hive frontend `api/types.gen.ts` (+106) so CI's
  OpenAPI-types step passes; `exact-debt-ledger` proven with CI's exact three steps
  (1196/1196 reviewed, exit 0); acceptance suites: pack 101 passed, PG legs on a
  disposable pgvector:pg18 container 38+82 passed, root tests 7123 passed,
  maistro-core 19422 passed; bandit Medium+ 0; frontend lint+build green.
- PG "hard kill" failures were cross-process interference from the live
  `maistro-hive-conductor` shared-stack container, not a branch regression: all 38
  pass on a disposable PG. Run PG-gated legs against a disposable container only.
