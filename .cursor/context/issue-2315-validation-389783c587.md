# Issue #2315 — validation round at head 389783c587 (2026-11-30)

Repairs nothing in the tree; corrects the *measurement environment* of the
previous repair round, whose central finding was an artifact.

## The finding that this round retires

The 2026-11-30 verify round recorded that `quality/ac-state-notes/auto-2315-…​.json`
banked `design_coverage: 45.122` with `measured_with_tests: true` and called it
"unreproducible — a false ledger record", measuring 40.495 locally. The gate was
run **without the CI service environment**. The `Quality / Acceptance state` job
(`.github/workflows/quality.yml`, "Quality / Acceptance state") runs with:

- a `pgvector/pgvector:pg18` service on 127.0.0.1:5432 (`maistro/maistro/maistro_test`),
- `MAISTRO_TEST_PG_DSN` and `DATABASE_URL` exported,
- `uv sync --locked --all-extras`.

Without the DSN, 111 service-backed AC-marked tests in `packages/maistro-core/tests`
skip alone; skips sink 53 claimed AC ids (a skip proves nothing per
`scripts/ac_outcome_plugin.py`), and 15 criteria fall off the `reachable` rung:
40.495 instead of 45.122. Both numbers are real; only the second is comparable
with the ledger.

## Reproduction (CI-exact, executed locally, exit 0)

```
docker run -d --name auto-2315-validation-pg -e POSTGRES_USER=maistro \
  -e POSTGRES_PASSWORD=maistro -e POSTGRES_DB=maistro_test \
  -p 127.0.0.1:15432:5432 pgvector/pgvector:pg18
uv sync --locked --all-extras
MAISTRO_TEST_PG_DSN=postgresql://maistro:maistro@127.0.0.1:15432/maistro_test \
DATABASE_URL=postgresql://maistro:maistro@127.0.0.1:15432/maistro_test \
  uv run alembic upgrade head
# same env:
uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate f4579ae07bbf
```

Result: exit 0 — `design coverage: 45.122% over 168 taken decisions (87 at zero)`,
exactly the banked value; ratchet, criterion mandate, chain mandate, decision
mandate all OK. Without the DSN the identical command exits 1 at 40.495 —
expected, not a defect.

## Evidence recorded this round

- Hosted CI at this exact head (dispatch check-run source for 389783c, captured
  2026-11-30T11:06Z, runs completed 10:05–10:54Z): 81 checks — 78 success, 3
  deliberately skipped (`strike-ladder`, `object storage (MinIO)`,
  `durable-events`), **zero failures**, including `Quality / Acceptance state`,
  `test`, and `exact-debt-ledger`.
- `check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` → exit 0 (1210 reviewed identities).
- `check-reachability.py` → exit 0 (1544 modules, 75 unreachable);
  `check-reachability-dispositions.py` → exit 0 (27 groups, all disposed).
- Acceptance-lane tests, 141 passed: server task-policy admission / auth
  selector / cookie-CSRF / strikes admin, core tool-guardrail (#2315 marker),
  strike recovery, container security wiring, sandbox server, hive
  acceptance-policy + startup-atomicity.
- The `.git/objects/32/2549f6… is empty` block from the merge-queue evaluation
  was in the queue's own clone. This worktree is a linked worktree (`.git` is a
  pointer file); its shared object store at the canonical clone passes
  `git fsck --connectivity-only` clean.
- Known local-only artifact: the gate writes gitignored `quality/ac-state.json`,
  which makes `tests/test_branch_independence_repository.py` fail on a dev
  checkout that ran the gate. Delete the generated file; CI checkouts never see
  it.

## Acceptance status for #2315

- task_policy, trust_boundary, guardrail, strike_recovery: wired and executed on
  the Workspace Agent path (container → agents/base.py per-execution
  ToolGuardrail, queue admission 403s in tasks/webhooks/missions, sandbox
  per-op grants). Proven by the passing suites above.
- auth backends: `build_auth_providers` selects the JWT backend from env; the
  demo backend has no construction path (quarantined by documented decision).
- warden.flag_response remains CONNECT-parked with recorded rationale in
  `quality/reachability-dispositions.json` (deliberate, gate-visible decision).
- #1202 coordination: the diff adds no scanner; it reuses existing
  trust_boundary and task_policy surfaces.
