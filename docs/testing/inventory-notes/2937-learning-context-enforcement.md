---
inventory-delta:
  packages/maistro-core/tests: +17
---
# 2937-learning-context-enforcement

Seventeen node IDs added to `packages/maistro-core/tests` when the persisted
applicability and epistemic contract became effective at the prompt boundary
(#2937, slice `m4b-scoped-retrieval-prohibition-rendering`): `find_relevant` and
`get_promoted` on every backend apply the one shared
`learning_in_context` predicate, and `_render_learnings_block` renders
`ANTI_PATTERN` rows as prohibitions. No test was removed or renamed, and no
existing test changed its node count, so there is no compensating change hidden
in this number.

- `tests/persistence/test_learning_context_enforcement.py` (+7): the store
  boundary, parametrized over the three backends (`memory`, `sqlite`,
  `postgres`) — `test_learning_whose_avoid_in_matches_the_context_is_not_served`
  and `test_declared_applicability_gates_injection_and_empty_preserves_it` are
  2 x 3 = 6 cases (the PostgreSQL case skips at run time without
  `MAISTRO_TEST_PG_DSN`, but a skip still collects a node ID, which is why the
  count does not depend on a server); `test_learning_in_context_predicate_rules`
  is the predicate's own edge rules (exact case-insensitive match, an
  unevaluable declared axis matches nothing, empty lists declare nothing).
- `tests/agents/test_context_builder_prohibitions.py` (+7): the prompt
  boundary through `ContextBuilder.build` — an `ANTI_PATTERN` row lands in the
  `prohibitions` corrections block with the `Do NOT: ` imperative, an
  affirmative row never does, `works_when`/`avoid_in` are rendered as
  qualification and neutralized, unvalidated promoted rows are labelled, the
  classified task type and declared tools reach learning selection, and an
  anti-pattern round-trips from a real store.
- `tests/agents/test_context_builder_delimiters.py` (+3): the new
  `prohibitions` block type crosses the same delimiter trust boundary
  (a hostile tag opens and closes nothing) and its budget is measured on the
  sanitized entry. The existing token-budget tests are untouched.

`test_context_builder.py` and `test_durable_hybrid.py` changed without moving
their counts: their fakes only grew the `context` keyword the stores now
accept.

The delta was measured with `pytest --collect-only -q` on the base head
(`0857318467`: 22542) and on this tree (22559), both **without**
`MAISTRO_TEST_PG_DSN`. `check-suite-inventory.py --update` run with that
variable exported records `+38`, because a configured PostgreSQL server makes
21 further PG-conditional cases collect; CI's collection sets no DSN
(`BASE_ENV` is `REQUIRE_AUTH=false`/`MAISTRO_DRY_RUN=1`), so `+17` is the
number that matches the gate, and the 21 are not this change's to record.
