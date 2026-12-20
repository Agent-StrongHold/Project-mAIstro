---
inventory-delta:
  packages/maistro-core/tests: +14
---
# 22-m4b-gauntlet-promoter-wiring

Issue #22 ([EPIC M4-B]) slice 4 — `m4b-gauntlet-promoter-production-wiring`:
the container now constructs the Gauntlet-gated promotion door and passes it
through to every agent, so the turn-path promotion calls
(`agents/base.py` `check_and_promote` / `capture_anti_patterns`) are reachable
in shipped composition instead of dead. All fourteen collected nodes are new;
none removed or renamed.

## What moved and why

Nine nodes in the new
`packages/maistro-core/tests/memory/learnings/test_promoter_container_wiring.py`:

| Node | What it pins down |
|------|-------------------|
| `test_without_evaluator_no_promoter_is_constructed` | One door: with no learning evaluator the container wires `learning_promoter=None` (in-memory and SQLite compositions asserted), and a candidate that would clear every legacy threshold stays `active`/`MEMORY` — no shipped configuration promotes a learning that lacks validation provenance. |
| `test_promoter_is_gauntlet_configured_with_explicit_knobs` | The wired promoter carries `ChainedGauntlet(IndependentTrialsGauntlet(evaluator, run_store=container.run_store), OutcomeEvidenceGauntlet(min_confidence=promotion.promotion_min_confidence))`, and the threshold/confidence/coverage knobs come from `config.learnings` (non-default values asserted), never inherited silently. |
| `test_wired_promoter_enforces_configured_min_confidence` | Behavioral pin for the configured confidence floor: with `promotion_min_confidence=0.9`, a candidate with 3/4 successes (confidence 0.75, clearing OutcomeEvidenceGauntlet's 0.4 default) is rejected even when independent trials pass, while a candidate at confidence 1.0 promotes. |
| `test_promoter_contains_store_failure_on_validated_promotion` | Containment pin for `LearningPromoter._promote_validated`: when `promote_learning` raises for one Gauntlet-accepted candidate, the pass does not abort — the failing row stays `active`/`MEMORY` and subsequent accepted candidates still promote. |
| `test_capture_anti_patterns_persists_through_sink_and_contains_write_faults` | Persistence and containment pin for `LearningPromoter._write_anti_pattern`: `capture_anti_patterns` writes reclassifications through `AntiPatternSink.mark_anti_pattern`, and a write-back exception on one row is contained so both rows keep their in-memory reclassification and subsequent rows persist. |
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
- Coverage-gate + develop-sync repair round (merged `origin/develop` `7375160644`,
  epic-878 decomposition): reproduced the CI `Coverage gate (publish-set floor +
  diff coverage)` failure locally via `scripts/check-diff-coverage.py`
  (`promoter.py` was at 33.3% / 58.3% of 12 changed lines because the
  exception-containment paths in `_promote_validated` and `_write_anti_pattern`
  were uncovered), fixed the Codex P2 finding in `_wire_learning_promoter`
  (`OutcomeEvidenceGauntlet(min_confidence=promotion.promotion_min_confidence)`),
  and added 3 nodes (+11 -> +14) covering configured confidence enforcement,
  promotion write-fault containment, and anti-pattern sink write-back + fault
  containment. All 8 measured changed files now reach 100% lines / 100% branch
  arcs under `scripts/check-diff-coverage.py --base origin/develop`.
