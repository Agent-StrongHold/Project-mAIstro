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
- Verification on the #2940 port (develop base `eebe672ba4`, this branch's
  commits; prior-round claims below were not carried over as evidence):
  focused suites with a real migrated PG 18 (`MAISTRO_TEST_PG_DSN`, alembic
  head `080`) — `tests/memory/learnings` + `tests/agents` + every
  `tests/test_container_*.py` + `test_model_egress_container_composition.py`
  1672 passed; the 40 hive-conductor backend modules that construct the
  adapter 958 passed / 37 skipped; the wiring file alone 9/9 including the
  PostgreSQL leg. Mutation checks killed: a second `promote_learning` caller
  module fails the only-door pin; a Gauntlet-less promoter on the no-evaluator
  path fails `test_without_evaluator_no_promoter_is_constructed`; the
  SYSTEM->AGENT principal swap fails the SYSTEM_MANAGED turn promotion test.
  Gates with CI arguments against `RATCHET_BASE_REV=origin/develop`: ruff
  check/format, `mypy --strict packages/maistro-core/src` (988 files clean),
  radon-baseline (122 -> 122), wiring-reads, agent-store-writes,
  owned-store-access, promotion-surface, shipped-surface-truth, model-egress,
  reachability-dispositions, stale-baselines, doc-links, suite-inventory
  (`+14` accepted) and diff-coverage (every measured changed file >= 90%
  lines / 80% arcs, focused suites) all EXIT 0. Three ledger ratchets fail
  *because the debt was fixed* and are deferred to the exact-debt-ledger
  CI-repair round (no ledger edits in an implementation round):
  `check-vulture-baseline.py` asks to prune
  `config/settings.py::unused variable 'promotion_threshold'`,
  `types/config.py::unused variable 'promotion_threshold'` and
  `memory/learnings/promoter.py::unused class 'LearningPromoter'`;
  `check-reachability.py` / `check-reachability-provenance.py` /
  `capture-baseline-provenance.py --mode verify` ask to drop
  `maistro.memory.learnings.approval`, `maistro.memory.learnings.promoter`
  and `maistro.memory.mutations` from `quality/reachability-baseline.json`
  (78 -> 75 unreachable of 1693) and the matching
  `memory-advanced-retrieval` disposition rows.
