# Issue #2724 verification round at `a359246bab366c60679cb79c349f4081218a7555`

## Frozen scope

- One assigned item: issue #2724 (verifier+writer round). No product code was
  changed in this round; the round's only tree change is this record,
  `ATTEMPT-RETRO.md`, and the develop-sync merge commit `a359246bab` (which
  resolves the recurring `ATTEMPT-RETRO.md` cross-lane conflict by writing back
  this lane's committed retro and lands sibling-lane planning docs only — zero
  product-code delta from the develop base `f53fbc96120b`).
- The supplied job directory again contained **no `check-*.log` files** (only
  `dispatch-context.json`, `events.jsonl`, `manifest.json`, `prompt.txt`,
  `state.json`), so no driver-run deterministic checks existed to inspect.
  Every check below was executed locally at this head. Prior attempt claims
  were reproduced from scratch, not trusted.
- Product code at this head is identical to the validated implementation
  candidate `93d4985fad5f950d40346afd5857c87e28e1504f`; the diff since that SHA
  is docs-only (`docs/planning/epic-{20,552}-slices.{md,json}`, retro files).

## Executed evidence (all at `a359246bab`)

- `uv run ruff check .` — All checks passed.
- `uv run ruff format --check .` — 8030 files already formatted.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — 1196 reviewed identities /
  1196 findings, unclassified=0, never_allowlist=0. No ledger amendment made.
- `uv run mypy packages/maistro-core/src packages/maistro-server/src
  packages/maistro-turing/src packages/maistro-canvas/src
  packages/maistro-bootstrap/src packages/maistro-registry/src
  packages/maistro-ext-sdk/src` — Success: no issues found in 1038 source files.
- Fresh `pgvector/pgvector:pg18` container `maistro-2724-1c7016b9-pg` on
  loopback 55571; `DATABASE_URL=…asyncpg… uv run alembic upgrade head` migrated
  empty → 077 (83 steps; head migration is the A10 external-interaction schema).
- Lifecycle pack `MAISTRO_TEST_PG_DSN=… MAISTRO_TEST_DATABASE_URL=…
  MAISTRO_REQUIRE_PG_LEGS=1 uv run pytest packages/maistro-core/tests/interactions
  packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py
  packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py
  packages/maistro-server/tests/api/test_pg_external_continuation_2724.py
  packages/maistro-server/tests/api/test_external_oidc_door_2724.py -x -q` —
  **136 passed, 0 skipped** with real RSA/JWKS over loopback HTTP and real PG.
- Focused OIDC suites without PG env: 37 passed, 1 skipped (PG leg).
- `uv run pytest tests/test_external_interaction_certification.py -q` — 154 passed.
- Broad regression `uv run pytest packages/maistro-core/tests/graph/durable_runs
  packages/maistro-server/tests/api tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -q` —
  **1984 passed, 93 skipped, 5 xfailed** (PG legs separately executed above).
- `uv run pytest packages/hive-conductor/backend/tests/
  test_interaction_invitation_lifecycle.py -x -q` — **43 passed** (internal HITL).
- `uv run python scripts/check-suite-inventory.py` — ok: 21 suite(s) match the
  recorded inventory (develop merge added no tests; no inventory note needed).
- `uv run python scripts/check-external-interaction-certification.py` (default) —
  exit 0: **ADMISSIBLE at a359246bab…, landed=9/9, missing=none**; every AC is
  EXECUTABLE. `--gate` — exit **1** with the same verdict: the report is
  ADMISSIBLE, not CERTIFIED, by design until real certification evidence lands.
- `docs/testing/issue-2724-certification-evidence.json` still honestly records
  `exit_ready: false`, `candidate_sha: null`, 5 `waiting_on` rows.
- Source spot-check of the claim-integrity fix:
  `packages/maistro-core/src/maistro/interactions/oidc.py:336-342` returns the
  raw signed `sub` (no normalization; whitespace-distinct subjects stay
  distinct), and `:352` requires `claims.get("email_verified") is True` —
  non-boolean/string `"false"` claims can never become verified metadata.
  Backing regressions: `docs/testing/inventory-notes/2724-a10-oidc-claim-integrity.md`.

## Acceptance disposition (unchanged, now reproduced at this head)

| Criterion | Evidence and limits |
| --- | --- |
| AC1 no account / independent branches / restart-replay-race / revoked-forwarded links | 136/0 real-PG-OIDC-HTTP pack covers canonical continuation, independent branch progression, fresh-pool reconstruction, cross-replica races and invite refusal; signed-subject collision regressions pass. Deployed process-restart/lifecycle UAT **UNVERIFIED**. |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Vectors present in `tests/test_external_interaction_production_vectors_2724.py` (grep: cross-tenant, weak_factor, payload ×23, wrong_identity, scanner_get, malicious, cancel) and executed in the 1984-test pack; real-OIDC weak-factor/wrong-identity legs in the 136/0 pack. Provider/browser UAT **UNVERIFIED**. |
| AC3 internal HITL preserved | Canonical durable-runs + server API pack green (1984 passed); Hive invitation lifecycle 43 passed; no internal HITL production code changed. |
| AC4 exact SHA, CI/UAT | Candidate implementation SHA `93d4985fad…` recorded; this round's head `a359246bab…`. Hosted CI at the candidate and deployed email → Entra/Google → scoped UI → policy-required signing → real-PG UAT remain **UNVERIFIED** — the lane cannot push and no deployed provider environment exists here. |
| DOD merged production path, executable tests, canonical authority | Composition preflight ADMISSIBLE 9/9; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` and settlement authority untouched; executable positive/negative tests land with the branch. Merge/deployment **UNVERIFIED**. |

Disposition: local implementation and every locally executable check are
verified green at `a359246bab…`; the strict gate stays exit 1 (ADMISSIBLE, not
CERTIFIED) because hosted CI and deployed/provider-test-environment whole-path
certification can only be produced by the authorized owner at this pinned SHA.

Progress: checked=1 issue; done=1 verification round; skipped=0; errors=0;
next=owner-executed hosted CI + deployed UAT at the pinned candidate.
