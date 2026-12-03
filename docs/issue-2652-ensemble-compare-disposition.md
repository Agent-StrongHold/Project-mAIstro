# Issue #2652 disposition — `orchestrator/waves/ensemble.py` `compare` NotImplementedError

Verified 2026-12-03 against head `22a01826727ede2c18720fc700b3f50446242c1a`
(develop base; branch `auto-2652`, lane L2652). The job directory supplied no
`check-*.log` files (`"checks": []`); every check below was executed locally in
the lane worktree. Verification and owner-ruled deferral only — **no production
code change**. Local evidence is not merge or acceptance approval.

## The issue's claims, checked against the code

| Claim | Verdict | Evidence |
| --- | --- | --- |
| `ensemble.py:238 compare` raises `NotImplementedError` | True, but it is one stub, not the comparison | The raising method is `LLMJudgeComparator.compare` (`packages/maistro-core/src/maistro/orchestrator/waves/ensemble.py:233-239`), whose message names SPEC-070226-b624 and whose docstring says "Phase 2 (SPEC-070226-b624 non-goal for phase 1) — intentionally not implemented". |
| "The ensemble wave comparison … is unimplemented" | **False** | The shipped comparison is the deterministic `QualityComparator` (`ensemble.py:210-217`): highest `metadata["quality_score"]`, ties resolve to the earliest wave in input order (`max` is stable). `WaveOrchestrator` defaults to it (`ensemble.py:323`, `comparator or QualityComparator()`), and `_compare` (`ensemble.py:502-517`) filters to successful waves, raises `WaveEnsembleError` when every wave failed, emits `waves.compared` (ADR-037), and returns the single winner. The Repertoire contract — "a `ResultComparator` picks the single best result and the rest are discarded" — is the module docstring's own statement of the shipped semantics. |
| "zero overrides" | True for the stub only, and it is unreachable | AST scan over all `packages/**/src` trees at this head: zero instantiations or references to `LLMJudgeComparator` in production code (it is exported from `packages/maistro-core/src/maistro/orchestrator/waves/__init__.py` but never constructed). The only production `.compare` call sites delegate to injected comparators: `ensemble.py:508` (`WaveOrchestrator`, default `QualityComparator`) and `hierarchy.py:440` (`HarnessOrchestrator`'s separate `HarnessTaskResult` comparator). The stub is invoked only by its pinning test. |

## Intended comparison semantics (verified against the design)

- `docs/specs/SPEC-070226-b624-orchestrator-waves.md`, §"Non-goals":
  "Reconciliation/voting across wave results (Phase 2; for now: comparator
  picks single winner)."
- Same spec, §"Implementation status (corrected 2026-07-29)": the stub raises
  "deliberately, per its own docstring … the comparator that ships is the
  deterministic `QualityComparator` in the same file."
- `docs/issue-2628-dead-ends-inventory.md` item 1 (the parent dead-end
  inventory, resolved in d645e74e2 / PR #2631): verdict **DORMANT-MARKED** —
  "genuinely unimplemented, but carries an explicit, truthful marker naming the
  governing spec/ruling and is unreachable from production paths".

## Disposition: explicitly deferred with owner ruling

The ensemble path is **not superseded** and its comparison **is implemented**;
the flagged dead end is the Phase-2 LLM-judge seam. Per the spec's Phase-2
ruling and the #2628 inventory verdict, the stub stays:

- **Not implemented now** — wiring an LLM judge requires an LLM client and
  pairwise judging, which SPEC-070226-b624 scopes to Phase 2; inventing it in
  an inventory round was explicitly rejected by the #2628 resolution.
- **Not removed** — it is a test-pinned designed seam (`Async­ResultComparator`
  protocol partner; pinning test below), and removal "would exceed an
  inventory-round mandate" per the #2628 acceptance mapping.
- The truthful marker already in place (docstring + exception message naming
  SPEC-070226-b624) satisfies the #54 honest-dormancy pattern, acceptance
  option 2.

Implementing the Phase-2 judge or removing the stub belongs to a Phase-2
spec-led change, not to this issue.

## Acceptance mapping (issue body)

- "Verify the intended comparison semantics against the wave orchestration
  design" → done: shipped semantics are `QualityComparator` (deterministic max
  quality_score, earliest-wave tie-break), pinned by tests (below); the design
  ruling is the spec's Phase-1/Phase-2 split quoted above.
- "implement or explicitly defer with owner ruling" → **explicitly deferred**;
  owner rulings: SPEC-070226-b624 §Non-goals + §Implementation status, and
  #2628 inventory item 1 (DORMANT-MARKED). No code path's behavior changed.

## Executed commands and outcomes

- AST reachability scan (all `packages/**/src`, `ast.parse` walk for
  `LLMJudgeComparator` calls and `.compare` attribute refs) → 2 production
  refs, both delegating to injected comparators (`ensemble.py:508`,
  `hierarchy.py:440`); 0 stub instantiations.
- `uv run pytest packages/maistro-core/tests/orchestrator/waves -q` →
  **45 passed**. Pins at this head include `TestQualityComparator`
  (`test_ensemble.py:118-139`: highest score wins, deterministic ties, missing
  score defaults to 0, empty raises `WaveEnsembleError`) and
  `test_llm_judge_is_a_stub` (`test_ensemble.py:137-139`, pins the stub).
- `uv run ruff check .` → all checks passed.
- `uv run ruff format --check .` → all files already formatted.
- `uv run python scripts/check-suite-inventory.py` → exits 1 on **pre-existing,
  environmental** collection failures only: `extensions/reference-greeter`, the
  four `extensions/reference-gallery` packages, and `packages/maistro-ext-harness`
  fail to import (`ModuleNotFoundError: No module named 'reference_greeter'` et
  al. — optional extension packages not installed in this worktree venv; the
  expected without-all-extras gap). This lane's diff is one markdown file — no
  suite or test count changed, so no inventory-note delta is required and the
  gate's own message ("a broken suite, not inventory drift") applies.
- `uv run python scripts/check-doc-links.py` → 0 broken links.
