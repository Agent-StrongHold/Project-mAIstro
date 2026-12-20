# Issue #2724 validation — head `59fa9e59a4a7`

Verifier/writer repair round, job `ab70971ba89540ab9c17ee694013fe67`. Starting
tree clean at the exact assigned head `59fa9e59a4a7ec8e327dd1768dace96c7f63a3da`;
develop base `09ad85d61ee5` verified an ancestor (`git merge-base --is-ancestor`
exit 0) — no develop-sync conflict. Prior implementation preserved; no source or
ledger edits made or needed.

## Dispatch evidence state (checked, not assumed)

- Supplied job directory contains **no `check-*.log`**: driver verification is
  unavailable for this round; every result below was re-executed locally.
- The immediately prior job (`bbc709318f`, same starting head) died to a provider
  error ~2 s in (`result.json`: "provider error (gemini/gemini-3.5-flash-lite):
  400 ... thought_signature", `success: false`): it performed no validation work,
  so its outcome is not evidence either way.
- All 722 captured comments read through `2026-12-15T00:31:15Z`: newest entries
  are progress markers and the provider-error retro — **no new owner CI/UAT
  artifact**. Certification ledger unchanged: `exit_ready=false`,
  `candidate_sha=null`, `claims={}`.

## Executed battery (this round, at this head)

| Check | Outcome |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; **ADMISSIBLE**, 9/9 surfaces landed, `certified=False`, sha `59fa9e59a4a7…` |
| Same, `--gate` | **exit 1** — intended strict refusal while the claims table is empty |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; 1195 reviewed identities = 1195 findings, never_allowlist 0 |
| `uv run ruff check .` / `uv run ruff format --check .` | exit 0 / exit 0 (8141 files) |
| Focused pack (same eight paths as `issue-2724-validation-5b13362d.md`) | **305 passed, 1 xfailed** (38.5 s); the xfail is the documented in-memory reference-store reconstruction boundary |
| **Real-PG pack** (same seven paths as `issue-2724-validation-5b13362d.md`) with `MAISTRO_REQUIRE_PG_LEGS=1` | **47 passed, 0 skipped** (23.8 s) on a fresh database migrated `alembic upgrade head` zero → **077** — first real-PG re-execution at this head |
| `python scripts/check-suite-inventory.py` | exit 0; 21 suites match, 0 duplicates |
| `python scripts/check-doc-links.py` | exit 0; every relative link resolves |
| `uv run pytest packages/hive-conductor/backend/tests -k 'hitl or interaction'` | **169 passed**, 5381 deselected (14.6 s) |

Real-PG notes: fresh database `cert2724_59fa9e` in the reused pgvector/pg18
container (port 55562); credentials stayed in the subprocess environment and are
not committed. The `MAISTRO_TEST_PG_DSN` must be the plain `postgresql://` form —
`asyncpg.create_pool` rejects the `postgresql+asyncpg://` dialect form (observed
as 31 setup errors on the first attempt with the dialect form; re-run with the
plain form passed everything). The real-PG pack covers durable invite-store
restart reconstruction and one-use replica races, cross-replica settlement,
independent-branch progress under a parked human pause (both parameters), the
shipped OIDC door with the real PyJWT verifier fetching JWKS over loopback HTTP,
HTTP→PG canonical continuation (answer and cancel), composition pins, and an
actual SIGKILL uvicorn process restart settling an outstanding invite.

## Acceptance disposition

| Criterion | Evidence and limit |
| --- | --- |
| AC1 no account, independent progress, restart/replay/race, revoked/forwarded links | Executed at this head: focused vectors + 47 real-PG tests incl. process restart and cross-replica race. Deployed email/provider lifecycle remains UNVERIFIED. |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Executed: adversarial vectors, real-OIDC door negatives/positives, durable cancellation refusal. Deployed Entra AND Google UAT remains UNVERIFIED. |
| AC3 internal HITL regression preserved | Executed: 169 hive HITL/interaction nodes; durable-approval/fail-closed nodes inside the 305-pack. |
| AC4 exact SHA and CI/UAT evidence | Exact tested SHA published (`59fa9e59a4a7…`). Hosted CI at a pinned candidate SHA and deployed email → Entra AND Google → scoped UI → exact-effect signing UAT (positive/negative) UNVERIFIED — no owner artifact exists in the supplied dispatch and the lane may not push. Strict gate exits 1 by design. |
| DoD merged production path, AC-by-AC evidence at candidate SHA | UNVERIFIED. Preflight ADMISSIBLE is composition availability, not certification; nothing is claimed. |

## Disposition

**BLOCKED — owner evidence, not a local repair.** Everything executable from
this lane is green at this exact head (including the real-PG legs that the two
rounds at this head had not re-executed). The single remaining criterion (AC4)
requires owner-supplied, candidate-pinned hosted CI plus deployed Entra AND
Google UAT; fabricating or hand-editing the claims ledger to manufacture it is
forbidden by the ledger's own contract and the certification gate. No test, no
source and no quality-ledger change was made this round: suite inventory is
unchanged, so no `inventory-notes` delta is required. Canonical
Goal → Graph → Run → NodeRun → Attempt untouched.

Progress: checked 1; certified 0; skipped 0; unexpected errors 0 (the initial
DSN-dialect setup error was operator environment error, corrected above).
Next: owner artifacts (green hosted CI at the candidate SHA; deployed
positive/negative lifecycle UAT), then a strict-gate certification round.
