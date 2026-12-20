# ATTEMPT RETRO — lane L2979 (slice #2979, epic #905 directions E/F/G/I/J)

## What I tried
- Recovered the slice definition: `docs/planning/epic-905-slices.json/.md` was retired from develop; extracted Slice 5 (`unleafed-directions-disposition`) scope + ACs from `git show 98ed831603:docs/planning/epic-905-slices.md` (commit #2770 lineage).
- Read cached dispatch context (job dir): issue #2979 body/comments, epic #905, leaf #905 comments; recorded that driver `checks: []` and no `check-*.log` exist.
- Grounded all five directions at head `a2d6ae9cb1`: `InvocationUsage` has no duration field (slice 1 not landed); `RateLimitCoordinator` has one refuse-side gateway consumer (`llm_gateway.py:62,337-345,363`); `resilience.fallback` still consumerless; **a header-grounded pacer IS wired** on the RSI/evolve callable (`builders/responses_callable.py:300-475`) — the 905 note's "no pacer wired" claim is stale; `ClassifierEngine()` is wired with no LLM client (`container.py:3180`) — shipped classification is keyword-only; `decisions/speculative.py` is a decision-layer prefill buffer, not draft/target decoding.
- Wrote 5 leaf notes (`docs/research/905-direction-{e,f,g,i,j}-*.md`), all ending WATCH with INCUBATE/REJECT triggers + metric-source tables; updated 905-note Disposition with the leaf-note chain + the two stale-claim corrections; added 5 rows to `docs/research/README.md`.
- Added 9-test structural probe module `packages/maistro-core/tests/research/test_m8f5_unleafed_directions_structure.py` (F: variant-as-registry-entry mechanics via YAML; G: pinned specialized variant never falls back; J: keyword-only shipped behavior) + inventory note with `inventory-delta: packages/maistro-core/tests: +9`.

## What worked
- Slice recovery from git history (`git show 98ed831603:...`) unblocked the missing ledger.
- Every stale claim was verified against code before writing; probes encode the notes' load-bearing claims (all 9 pass).
- `uv sync --locked --extra dev` was needed in this fresh worktree venv (extension packages missing) before `check-suite-inventory.py` would collect; after sync: 21 suites match.
- Gates: doc-links 0 broken; model-egress OK (14 modules, no expansion); backlog-consistency OK (167 items); retired-guidance ok; ruff check/format clean; suite-inventory green with the +9 delta.

## What didn't
- First check-suite-inventory run failed with 10 collection errors — environmental (uninstalled extensions in the worktree venv), not drift; resolved by `uv sync`, no gate was weakened.
- Test-file import fixes needed: `TaskTypeConfig` lives in `maistro.types.config`, and my first threshold assertion was bogus (`__defaults__[0]`) — replaced with behavioral `is_ambiguous` pins.

## What might work next
- Slice 2 (`fleet-benchmark-real-infrastructure`) owns A/H final dispositions via the #934 note update on real hardware; Slice 1 (duration telemetry) unblocks measured I/J INCUBATE moves.
- Reviewer: verify the F1–F4/G/J probes are the load-bearing claims by reading the notes alongside the test module; the container-wiring fact (no-LLM client) is cited at `container.py:3180` and not itself pinned by a container-level test (deliberate: container build is DB-coupled; residual risk noted in the notes).
