---
inventory-delta:
  packages/maistro-core/tests: +11
---
# 22-m4b-gauntlet-promoter-wiring

Issue #22 ([EPIC M4-B]) slice 4 — `m4b-gauntlet-promoter-production-wiring`:
the container now constructs the Gauntlet-gated promotion door and passes it
through to every agent, so the turn-path promotion calls
(`agents/base.py` `check_and_promote` / `capture_anti_patterns`) are reachable
in shipped composition instead of dead. All eleven collected nodes are new;
none removed or renamed.

## What moved and why

Six nodes in the new
`packages/maistro-core/tests/memory/learnings/test_promoter_container_wiring.py`:

| Node | What it pins down |
|------|-------------------|
| `test_without_evaluator_no_promoter_is_constructed` | One door: with no learning evaluator the container wires `learning_promoter=None` (in-memory and SQLite compositions asserted), and a candidate that would clear every legacy threshold stays `active`/`MEMORY` — no shipped configuration promotes a learning that lacks validation provenance. |
| `test_promoter_is_gauntlet_configured_with_explicit_knobs` | The wired promoter carries `ChainedGauntlet(IndependentTrialsGauntlet(evaluator, run_store=container.run_store), OutcomeEvidenceGauntlet())`, and the threshold/coverage knobs come from `config.learnings` (non-default values asserted), never inherited silently. |
| `test_gauntlet_door_promotes_accepted_and_contains_rejected` × 3 | Parametrized over in-memory, SQLite and PostgreSQL (the PG leg needs `MAISTRO_TEST_PG_DSN`): a Gauntlet-accepted candidate reaches `stage=REPERTOIRE`/`status='promoted'` with `validated_by`, `validated_evaluator_version`, `validation_run_ids`, `validation_content_hash` set, every trial Run resolving to a COMPLETED canonical Run on the container's own run store bound to the frozen-content hash; a rejected candidate stays active, local, evidence intact. The PostgreSQL parametrization was executed against a real migrated PG 18 container. |
| `test_promoter_is_the_only_production_promotion_caller` | Structural pin that no module under `packages/*/src` outside the promoter (and the two store-side delegation wrappers) calls `promote_learning`/`check_auto_promotions` — a new caller is a second promotion door and fails here. |

Five nodes in `packages/maistro-core/tests/agents/test_base.py`
(`TestHandleRcaAndLearningExtraction`): promotion-failure and capture-failure
containment (a decision that raises leaves the turn's response intact), and
three SYSTEM_MANAGED turn tests — the Gauntlet-accepted promotion lands via
the system principal with full provenance, a rejection leaves the row active
with evidence, and a legacy (Gauntlet-less) promoter's agent-principal denial
is contained to the pass with nothing promoted.

Two existing `test_durable_hybrid.py` delegation tests were extended (not
rewritten) to pass `authority`/`actor` through the wrappers: the forwarding is
now pinned by assertion, since a delegation layer that rewrote the ADR-057
principal would silently move who promotes.

## Production changes under the tests (visible to readers, not the count)

- `container.py`: `_wire_learning_promoter` + the `learning_evaluator`
  parameter + the `Container.learning_promoter` field. No evaluator ⇒ no door.
- `promoter.py`: the Gauntlet path promotes as `Actor.SYSTEM` (the evaluator,
  not the producer, promotes); store faults in `promote_learning` and
  `mark_anti_pattern` are contained to the candidate. Sync-versus-deferred is
  recorded in the class docstring.
- `agents/base.py`: both turn-path promotion calls are contained — a failed
  promotion pass cannot retroactively fail a turn whose Run is persisted.
- `protocols/memory.py`: `LearningStore.promote_learning`/`check_auto_promotions`
  grew the `authority`/`actor` parameters the stores already accepted.
- `types/config.py`: `LearningsConfig` gained the explicit promotion knobs
  (`promotion_min_confidence`, `gauntlet_*`), boot-time-validated.
- `hive-conductor` bridge: passes `container.learning_promoter` through
  `create_agents` via a direct attribute read (required by the wiring-reads
  ratchet #1084 — a `getattr` default would make the field unread); the
  stub-container tests were updated to carry `learning_promoter=None`.
- The full suites were executed locally: `packages/maistro-core/tests`
  (19413 passed / 1420 skipped / 9 xfailed) and
  `packages/hive-conductor/backend/tests` (5298 passed / 121 skipped), both
  exit 0; the PostgreSQL parametrization ran against the migrated PG 18
  container (`MAISTRO_TEST_PG_DSN`, alembic head `076`).
- Independent verification re-run on this head: full maistro-core suite
  19417 passed / 1416 skipped / 9 xfailed (4 tests that skipped without the
  local service stack ran here — every suite exit 0, no failure either way),
  hive-conductor backend 5298 passed / 121 skipped; the PostgreSQL wiring
  parametrization and the sqlite/pg learning-lifecycle persistence suites
  re-passed against the same migrated PG 18 container. The stale
  `memory-advanced-retrieval` dispositions (approval/promoter/mutations) were
  pruned so `scripts/check-ratchet-provenance.py` passes at EXIT 0 alongside
  the vulture (CI args, 1196→1193), shipped-surface, radon, xenon (124 =
  baseline), mypy --strict, pyright (22 ≤ 23) and suite-inventory gates.
- Post-develop-sync verification round (head f53d29b629 = merge of origin/develop
  f53fbc9612, docs-only delta; Python identical to 8bb6672b33): the develop-sync
  conflict in `ATTEMPT-RETRO.md` was resolved in place, and every gate re-ran
  EXIT 0 with CI's exact arguments — check-ratchet-provenance (reachability
  dispositions 75→72, 72/1611 unreachable), check-vulture-baseline (1196→1193),
  shipped-surface-truth, suite-inventory (21 suites), ruff check/format, doc-links,
  backlog-consistency (167 items), mypy (915 files), pyright ratchet (22 ≤ 23
  after `uv sync --locked --all-extras` then install), xenon (124 = baseline,
  module/average clean). Focused tests re-passed: wiring file 6/6 including the
  PostgreSQL leg against migrated PG 18 (alembic head 076), test_base.py 95,
  stage-grants + durable-hybrid 19 passed/1 skipped (PG leg without DSN), hive
  adapter trio 57, learning lifecycle/promoter/gauntlet/evidence 112. No
  inventory-delta change: still +11.
