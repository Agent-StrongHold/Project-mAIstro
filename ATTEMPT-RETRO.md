# Attempt retro — lane L2825 salvage/verification (job 88abcf4c38cf487c9108d69c3d001943)

## What I tried
- Salvaged the inherited in-progress merge of develop tip `b51b303c` (#2840, docs-only): only conflict was ATTEMPT-RETRO.md (three lane retros: base L552 / develop L41 / branch L2825); resolved to the branch side, kept the staged 41-draft.md +90 resolution, committed as `3a1d3fbe69` — after which `merge-base(HEAD, b51)` = `b51`, making the local trusted base identical to CI's synthetic merge (what the prior attempt could not achieve).
- Re-ran the named failing gate plus the full battery at `3a1d3fbe69`: `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (exit 0, baseline `b51b303cface`, candidate `3a1d3fbe69a2`, 1196 reviewed → 1194 findings = ledger), `check-ratchet-provenance.py`, `check-shipped-surface-truth.py`, `check-radon-baseline.py` (124=124, 0/0/0), xenon with workflow args (124 block = XENON_BASELINE, 0 module, 0 average), `check-reachability.py` (75 unreachable, exit 0), `check-doc-links.py` (0 broken), `check-backlog-consistency.py` (ok), full `check-suite-inventory.py` (21 suites, 41156 identities, ok), ruff check/format (clean), factory suite 113 passed (62 pack-contract incl. `test_compiled_hash_tracks_ancestor_content`), root baseline tests 56 passed, `tests/test_branch_independence_repository.py` passed.
- AC-state: plain `--ratchet` fails by design ("Nothing was measured or written") — reproduced CI's environment instead: fresh pgvector/pg18 container on :55432, `alembic upgrade head`, `DATABASE_URL`+`MAISTRO_TEST_PG_DSN`, pytest-timeout/maistro-evolve/age-keygen present; `check-ac-state.py --run-tests --ratchet` → **OK**, `design coverage: 46.1598% over 170 taken decisions` exactly on the floor, exit 0.
- Verified AC mapping with explicit runs: 36 AC-focused tests pass by name (`-k "unknown_key or bad_version or ..."`); parity (AC-6) proven at the shared `select_pack`/`promote_pack` entry points.

## What worked
- Completing the inherited merge fixed the trusted-base divergence and confirmed the predicted trivial union: branch tree = develop tree + factory feature only (verified `git diff b51 HEAD --stat`).
- Reproducing CI's Postgres service proved the 41.5529 design-coverage reading was an environment artifact: rung `reachable` requires the ac test to pass (`check_ac_state_impl.py:212-222`), and PG-gated ac tests cannot pass without the service. With PG up the candidate measures exactly the banked floor.
- Every previously-red gate is green at the merged head with CI's exact arguments.

## What didn't
- `check-ac-state.py --run-tests --ratchet` without Postgres fails with `design_coverage: 41.5529 falls below the floor of 46.1598` — a local-env artifact, not a branch regression; the first run also wrote ignored `quality/ac-state.json` (removed; branch-independence test re-passed).
- The issue's "owner walkthrough" evidence remains owner-side and cannot be produced by a worker (GitHub mutations prohibited).

## What might work next
- Integrate: branch `auto-2825-...` tip `3a1d3fbe69` already contains `b51b303c`, so the merge-queue synthetic merge is a no-op against develop@`b51b303c`. If develop advances, expect a possible ATTEMPT-RETRO.md conflict again (per-lane retro artifact); it is markdown-only and cannot affect gates.
- Owner: produce the walkthrough evidence the issue preamble requires; deeper spawner/API wiring stays out of scope per 3/3 prior retros and the issue's non-goals.
