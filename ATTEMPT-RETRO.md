# Attempt retrospective — lane L2981 (issue #2981, epic #906 slice taint-provenance-labels)

## What I tried
- Recovered the slice scope from git history (`docs/planning/epic-906-slices.{json,md}` at 6f5b71c11b, retired by #3092) because the ledger file is gone from the tree; grounded the slice's four ACs in current-head seams: `Sentinel.process_output` (`security/sentinel/policy.py`, renamed from the plan's `_post_call_pipeline`), `InMemoryLearningStore.store` (`memory/learnings/store.py`), `wrap_external_content` (`security/external_content.py`).
- Wrote the research instrument `packages/maistro-core/tests/research/_flow_labels.py` (lattice + meet, seam adapters, sink-policy oracle, bypass fixtures, matched-workload benchmark) and 31 tests in `test_m8g1_flow_labels_research.py`, following the `_fuzzlab` test-tree-only precedent including its AST inertness guard.
- Updated `docs/research/906-information-flow-provenance-agent-security.md`: two leaf dispositions WATCH -> INCUBATE with executed evidence, six-dimension table, reproducible procedure.
- Recorded the +31 inventory delta via `scripts/check-suite-inventory.py --update --note 2981-taint-provenance-labels --suite packages/maistro-core/tests` and wrote the note prose.
- Validation: `ruff check .` / `format --check .` clean; `check-doc-links.py` 0 broken; suite inventory ok; targeted pytest green (research 103, learnings 330, security 1596 passed/28 skipped).

## What worked
- The seams accept label attachment with zero production changes; all 31 tests pass in the plain uv env with no services (AC1).
- The matched-workload measurement (380.7 -> 391.9 us/op, ~2.9%) reproduces across runs and is recorded in the note with machine context (AC3).
- The bypass tests genuinely discriminate: `contains_markers` is False after one Base64 transform while the label survives — verified against the real production functions, not fakes.

## What didn't
- `check-suite-inventory.py --update` without `--suite` collects every recipe and fails on 10 pre-existing environment collection errors (other suites need PYTHONPATH/bare-python env); scoped `--suite packages/maistro-core/tests` works.
- First lattice test encoded the meet law with inverted operand naming; first `ACTOR_LABEL_FLOOR` keyed by enum-name strings but indexed by `actor.value` ("agent" != "AGENT") — both caught by the tests themselves before any false confidence.
- Memory dedup collapsed two fixture learnings (same tool + trigger keys); fixed with distinct trigger keys, not by weakening the store.

## What might work next
- Slices 3/4 (#906) can reuse `LabeledLearningStore`/`check_system_context_block` for the injection-persistence corpus and trust-aware assembly; the note records the unwrapped-re-quote gap as their entry point.
- False-positive/developer-burden evidence on real tool paths is the recorded next requirement before any GRADUATE; nothing in this slice blocks it.
- Supervisor note: prior lane retro's "check-*.log" claim re-verified here — no such files exist for this job; nothing was reproduced from them.

## Commit
- 670e50f4e5 on `auto-2981-2981-per-value-information-flow-labels-at` (base a2d6ae9cb1); tree clean; no push, no GitHub mutation.
