---
inventory-delta:
  tests/: +4
---
# #2724: a promised PostgreSQL leg must fail loud, not skip silently

`packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py` is the
only part of the #2724 evidence pack whose entire content *is* a PostgreSQL leg: it
carries the cross-replica half of `race` and the cancellation typed-contract refusal.
Its `replicas` fixture skipped whenever `pg_pool` was `None`, and `pg_pool` is
`None` whenever `MAISTRO_TEST_PG_DSN` is unset — regardless of
`MAISTRO_REQUIRE_PG_LEGS`. Reproduced on this lane before the change:

```bash
env -u MAISTRO_TEST_PG_DSN MAISTRO_REQUIRE_PG_LEGS=1 \
  uv run pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs
```

printed `12 skipped` and exited **0**. A certification battery that forgot to export
the DSN therefore banked an unexecuted leg as a pass line, which is exactly the mode
`docs/testing/issue-2724-current-attempt.md` recorded as "a skip must never be banked
as a battery pass" but left unfixed in code.

The fix follows the convention every other PostgreSQL leg in this repository already
honors (`packages/maistro-core/tests/events/test_durable_store_conformance.py`,
`.../personas/test_durable_store_pg.py`, `.../runs/test_pg_recovery_disposition_events.py`):
under `MAISTRO_REQUIRE_PG_LEGS` a missing DSN is a `RuntimeError`; everywhere else it
stays the ordinary skip, because a laptop and the service-less `test` job are not
misconfigured. The guard lives in a helper the `replicas` fixture calls, so the skip
stays *conditional* and `_covers_problems` keeps accepting these nodes as citable
coverage (`test_real_pg_suite_stays_citable_under_the_body_skip_rule` still passes).

Adds four executed nodes in `tests/test_external_interaction_certification.py`
(`TestRequiredPgLegFailsLoud`), loading the real PG suite module and calling the real
guard:

* `test_a_required_pg_leg_that_cannot_run_errors` — flag set, no DSN, `pg_pool=None`
  raises `RuntimeError`, and the message names both variables so the failure is
  actionable rather than mysterious.
* `test_an_optional_pg_leg_still_skips_without_a_server` — no flag: the ordinary
  `Skipped`, so this change cannot red an unrelated local or service-less run.
* `test_a_reachable_pg_leg_is_returned_untouched` — a real pool passes straight
  through, proving the guard is not an unconditional error.
* `test_the_guard_is_wired_into_the_replicas_fixture` — AST over the shipped file:
  the guard still reads `MAISTRO_REQUIRE_PG_LEGS`, still offers the skip, and is
  actually called by `replicas()`; no test body of that suite gains a bare
  `pytest.skip()`.

Executed behaviour after the change, same commands as above: `12 errors`, exit **1**
(flag set, no DSN); `12 skipped`, exit 0 (no flag); `12 passed`, exit 0 against real
PostgreSQL (`maistro-test-2721-pg`, `alembic_version` 076 = tree
`alembic/versions/076_referral_attribution.py`).

Production code is untouched: no `packages/*/src/` change, no `scripts/` change, no
`quality/` ledger edit, no new authority. `exit_ready` stays false and `claims` stay
empty in `docs/testing/issue-2724-certification-evidence.json`; the remaining #2724
blockers are still A2 (#2706) verified identity, A8 (#2721) durable invite store, and
AC4 hosted CI/UAT evidence.
