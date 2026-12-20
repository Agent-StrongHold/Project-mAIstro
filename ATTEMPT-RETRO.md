# ATTEMPT-RETRO — #2889 slice 2 (`subagent-wallet-spawn`), lane L2889 — salvage round 3

## What I tried
- Backed up the uncommitted salvage first (`git diff > ../incoming-2889-salvage-*.patch`, 31 lines in
  `spawner.py`, `agent_spec.py`, `pg_agents.py`), then identified it: a partial repair of the three Codex
  review findings on PR #2906 (P1 registry drops the wallet axes; P2 `KeyError` escapes `spawn()`; P2 coercing
  `int` launders `true`/`1.0`). No check-*.log files exist in the job dir (manifest `checks: []`).
- Proved the P1 repair was incomplete and would break production: the salvaged `pg_agents.py` references
  `wallet_principal_id`/`lightning_key_fingerprint`, which migration 005/018 never created.
- Added `alembic/versions/077_agent_wallet_identity.py` (guarded catalog probe, 071 convention); proved it on
  real pgvector pg18 (`upgrade` → `downgrade -1` → `upgrade`; single head 077).
- Updated both SQLite mirrors; added +21 tests (funnel 14, SQLite round-trip 4, real-schema 3); updated the
  three migration head pins that 077 trips (same files the 076 commit bumped); inventory note → `+38`.
- Reconciled two ratchet gates without touching a ledger: `StrictInt` instead of a validator *method* (vulture
  flags a new method identity; unbankable outside an exact-debt round), and `_text_or_empty` helper so
  `_coerce_row` stays at its authorized complexity 14 (radon).
- Ran every CI gate with its exact argv and true exit capture; committed.

## What worked
- Regression proven at committed HEAD (modules loaded via `git show`, tree untouched): `_to_params` never wrote
  the axes, `_coerce_row` rebuilt `''`; `True`/`1.0`/`"500"` all validated to ints that pass the money guard;
  `spawn()` RAISED `KeyError: "unknown wallet principal: 'maistro-nobody-funded'"`.
- Salvage-alone failure proven on real PG: `asyncpg.exceptions.UndefinedColumnError: column "wallet_principal_id"
  of relation "agents" does not exist` (and `sqlite3.OperationalError` on the mirrors) → now 11/11 real-schema pass.
- Post-repair: funnel+SQLite 58 passed; real-schema 11; `tests/agents` 1014; persistence dir 878 (PG);
  migration chain 18 (PG); `test_container_postgres` 15; root gates tree (CI argv, `--timeout=30`) 7395 passed.
- Gates exit 0: ruff check/format, mypy (7 modules + 077), vulture (CI argv: `1195 -> 1194`), radon (0 regressed),
  reachability, stale-baselines, provenance verify, promotion-surface, shipped-surface-truth, ratchet-provenance,
  durable-tables, suite-inventory (`21 suite(s) match`), model/design-egress, direct-effects, adr-index, backlog,
  test-duplicates, check-diff-coverage vs PR base (`ok: every measured file ... at or above 90%/80%`).

## What didn't
- Salvage as found: `UndefinedColumnError` above; `_persist_agent_record` swallows the `SQLAlchemyError`, so every
  built-in agent would silently stop reaching the registry (the #297 shape). Fixed by 077 + the real-schema test.
- Salvage's validator: vulture exit 1 — `agent_spec.py:82: unused method '_strict_microchip_amount' (60% confidence)`
  "not in the ledger". Cannot bank it in an ordinary PR → replaced with `StrictInt` (same refusals, plain `int`).
- Radon exit 1 — `pg_agents.py:253 _coerce_row -> C (16) (baseline: 14)` → helper restores 14.
- 077 tripped three literal head pins: `assert directory.get_heads() == ["076"]` (x2 files) and `_versions() == {"076"}`.
- `test_pg_store_wiring.py::test_an_unreachable_server_fails_without_leaking_the_password` fails locally only:
  `Failed: Timeout (>30.0s)` — WSL mirrored networking hangs on `127.0.0.1:1` (`TimeoutError` after 8s on a raw
  socket); file untouched by this diff; CI's runner refuses instantly.
- GitHub job logs unreadable (`gh`: `HTTP 403: API rate limit exceeded`); the publish-set 87% floor is UNVERIFIED
  locally (needs all producers' combined data) — the Coverage gate failure was downstream of the root-gates
  producer, which is now green locally.

## What might work next
- Slice 3 (`admission-balance-gate`): replace the interim `RuntimeError` in `Agent._record_outcome` (base.py:1256)
  with a principal-named charge; wire zero-balance admission refusal (issue AC-2). The scoped `PrincipalWallet`
  now survives a registry reload, so that work can key off `identity.wallet_principal_id`.
- Slices 4/5 (revocation cascade, settlement reconciliation) per the committed `docs/planning/epic-2889-slices.md`.
- When 078 lands, bump the same three pins (`test_goal_installed_base_upgrade`, `test_capability_invocation_effect
  _index_migration`, `test_legacy_principal_ownership_live`) in the same commit.
- Run vulture/radon with CI's exact argv and an *unquoted* `packages/*/src` glob; `cmd > log; echo $?`, never a pipe.
