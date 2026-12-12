# ATTEMPT-RETRO — lane `L22` (m4b-gauntlet-promoter-pr-4), epic #22 slice 4 — coverage-gate + develop-sync repair

## What I tried
- Resolved the preserved develop-sync conflict in place: merged `origin/develop` (`7375160644`, epic-878 decomposition docs) with sole conflict on `ATTEMPT-RETRO.md`; resolved to this lane's retro content and committed (`2c535808b7`), proving `origin/develop` is an ancestor of `HEAD` and `quality/*.json` row deltas match (`0/-3` reachability, `2/-5` dispositions, `0/-3` vulture).
- Investigated the sole CI failure at `9763af2617` (`Coverage gate (publish-set floor + diff coverage)`, job `150337123108`; all 84 other checks including all 7 coverage producers passed). Reproduced locally with `coverage run --branch` + `scripts/check-diff-coverage.py --base origin/develop`: `packages/maistro-core/src/maistro/memory/learnings/promoter.py` scored **33.3% of 12 changed lines** (uncovered: 225, 226, 230 in `_promote_validated` exception containment; 282, 293, 294, 297, 298 in `_write_anti_pattern`), failing the 90% per-file diff-coverage floor.
- Also addressed PR #2803's Codex P2 finding on `packages/maistro-core/src/maistro/container.py:2739`: `_wire_learning_promoter` constructed `OutcomeEvidenceGauntlet()` with hardcoded default `0.4` instead of passing `min_confidence=promotion.promotion_min_confidence`.
- Updated `container.py` to pass `min_confidence=promotion.promotion_min_confidence` to `OutcomeEvidenceGauntlet`, and added 3 behavioral tests in `packages/maistro-core/tests/memory/learnings/test_promoter_container_wiring.py`: configured confidence-floor enforcement, store write-fault containment in `_promote_validated`, and `AntiPatternSink` write-back + fault containment in `capture_anti_patterns` / `_write_anti_pattern`.
- Updated `docs/testing/inventory-notes/22-m4b-gauntlet-promoter-wiring.md` (`inventory-delta` `+11` -> `+14`).

## What worked
- Local diff-coverage reproduction pinpointed the exact CI failure (`promoter.py` 33.3% -> **100% lines / 100% branch arcs** across all 8 measured production files under `scripts/check-diff-coverage.py --base origin/develop --fail-under 100 --branch-fail-under 100`).
- All gates passed cleanly: `ruff check .` (0), `ruff format --check .` (7939 files), `mypy` (1034 files, 0 issues), `check-vulture-baseline.py` CI args (1196 -> 1193), `check-ratchet-provenance.py` (`RATCHET_BASE_REV=origin/develop`, all 9 ratchets OK, 56 JSON consumers OK), `check-shipped-surface-truth.py`, `check-suite-inventory.py` (`maistro-core`: 20845 OK; `hive-conductor`: 5419 OK), `check-doc-links.py` (3984 files, 0 broken), `check-backlog-consistency.py` (167 items OK).
- Focused tests passed: `test_promoter_container_wiring.py` 9/9 including real PostgreSQL leg (`auto-22-slice4-pg` on `127.0.0.1:15944`); 200 passed (1 skipped PG leg without DSN) across `test_base.py`, `test_durable_hybrid.py`, `test_promoter_container_wiring.py`, `test_promoter.py`, `test_gauntlet.py`, `test_evidence_promotion.py`, `test_sqlite_learning_lifecycle.py`; 57 passed in Hive adapter trio.

## What didn't
- The CI failure log excerpt in the prompt matched the `::error::` lines from `quality.yml`'s echoed bash script rather than the actual `check-diff-coverage.py` failure message, which could mislead without running `check-diff-coverage.py` locally.
- `uv run mypy packages/maistro-core/src` alone fails on `maistro_bootstrap.cli` unless workspace sibling `src` dirs are passed per `AGENTS.md`.
- `ATTEMPT-RETRO.md` conflicted again on develop sync (sibling lane L878); resolved cleanly in place.

## What might work next
- Branch is develop-synced (`7375160644` ancestor), 100%/100% diff-covered, and clean on every local gate; re-running PR #2803 CI should turn `Coverage gate (publish-set floor + diff coverage)` green.
- Next epic #22 slices per `docs/planning/epic-22-slices.md`: Slice 3 (`m4b-canonical-trial-evaluator`, P1) and Slices 5-7.
