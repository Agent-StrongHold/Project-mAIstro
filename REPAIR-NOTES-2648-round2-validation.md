# REPAIR-NOTES-2648 round 2 — independent validation of the tests-only WIP

Scope: lane L2648, branch `auto-2648`, head `68d61e451c3781f63dddfc9915971d38b2cf8d1d`
(only commit over base `22a01826727ede2c18720fc700b3f50446242c1a`; diff is
`test_registration_policy_durability.py` + its inventory note, nothing else).
This round is validation only: **no production code changed, no tests changed,
no gate weakened, no ledger edited.**

## Re-checking the issue's acceptance against reachable production behavior

- `durable()` persists policy decisions — `Foundation._init_state` binds
  `PersistedRegistrationRecordStore(persisted)`
  (`services/foundation.py:196-198`); `PersistedStore.put_raw`
  (`maistro-core/src/maistro/state.py:762`) submits a single upsert to the
  serialized State writer and blocks until it commits. Pinned by
  `test_a_policy_written_after_startup_reaches_the_state_file`, which reads the
  row back through a bare `sqlite3` connection with no flush.
- `read()` returns them under the scoped reader — `PersistedStore.get_raw`
  (`state.py:927`) reads through `State.open_reader()`; the namespace
  (`registration_policy` / `current`) is pinned by
  `test_the_persisted_store_writes_the_canonical_name_and_key`, restart by
  `TestRestartDurability::test_policy_and_invitations_survive_a_restart`.
- `write()` atomic and race-tested (#1248) — `put_raw` is one upsert executed
  by the single writer thread, so concurrent callers serialize on the writer;
  concurrent registration races are covered by six existing cases in
  `test_registration_policy.py` (`test_concurrent_redemption_creates_exactly_one_account`,
  `test_concurrent_redeem_invitation_spends_the_token_exactly_once`,
  `test_concurrent_register_race_through_the_open_window_mints_one_account`,
  `test_concurrent_open_registration_claims_username_once`,
  `test_independent_process_writers_publish_one_username`,
  `test_invitation_that_loses_the_redemption_race_is_refused`).

The issue's "docstring-only stubs" claim itself is false: lines 107-116 are a
`typing.Protocol` declaration and both concrete stores implement all three
verbs. The new tests pin that reading, including a module-wide guard against a
real docstring-only verb outside a Protocol.

## Commands run this round (all in this worktree, all green)

| Command | Outcome |
| --- | --- |
| `uv run pytest packages/hive-conductor/backend/tests/test_registration_policy_durability.py packages/hive-conductor/backend/tests/test_registration_policy.py -q` | 66 passed |
| negative control: comment out `configure_registration_policy(PersistedRegistrationRecordStore(persisted))` in `foundation.py`, re-run the durability file | 3 failed, 6 passed — exactly the three startup cases, so they track the production binding, not a constant; file restored from byte-identical copy, `git status` clean |
| re-run durability file after restore | 9 passed |
| `uv run ruff check .` / `uv run ruff format --check .` | pass / 7648 files already formatted |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | 1208 reviewed identities = 1208 findings, exit 0 |
| `uv run python scripts/check-suite-inventory.py --suite packages/hive-conductor/backend/tests` | ok, matches recorded inventory |

## The two failed CI checks, reproduced and cleared locally

`hive-conductor-e2e` failed at this head with npm `EIDLETIMEOUT` against
`registry.npmjs.org:443` during the hive image build; `integration-scope`
failed only because it requires the e2e job. Both are the documented
transient-registry class (#204, #683). The same gate was executed here at the
same commit, mirroring CI's steps:

1. `scripts/prepull-base-images.sh packages/hive-conductor/Dockerfile packages/hive-conductor/tests/Dockerfile` — pass.
2. `docker compose -f docker-compose.test.yml --profile test build hive api-tests` — both built; the flaky `RUN npm ci --audit-level=high` step completed.
3. `docker compose -f docker-compose.test.yml --profile test up --build --abort-on-container-exit --exit-code-from api-tests api-tests` — api-tests exit 0 (14 passed, 14 skipped; skips are the harness's documented F3 stub-key degraded mode).
4. Restart-and-recovery step: hive restarted, reached `healthy`, `pytest tests/e2e/test_scheduler_timezone_container.py -k restart_recovery` — 1 passed.
5. `docker compose ... down -v` — stack torn down.

Conclusion: the CI red is infrastructure, not this head. No repair to code or
gates is warranted; re-running the hosted job is the remaining step, which this
lane cannot do (no GitHub mutations).

## Residual risks

- Hosted CI has to be re-run by an actor with push access; this note cannot
  clear a red check on GitHub.
- The e2e job's npm step still has no in-build retry (only pre-pull retry
  exists); if registry flakiness recurs, that hardening belongs in its own
  CI-infra change, not this issue's lane.
