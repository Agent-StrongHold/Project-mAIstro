# Issue #2724 acceptance revalidation at `9ab902c97705e1083e269dc107d07ef920634710`

## Frozen scope

- One assigned item: issue #2724, at the exact supplied starting SHA. No remote
  actions, issue mutations, provider credentials, or external test-bed access.
- Worktree was clean at start. The supplied job directory had no `check-*.log`
  files; the prior attempt's `check-1.log` reports a C901 error at an older
  state, so it was not treated as evidence for this SHA.
- The code boundary is `packages/maistro-server/src/maistro_server/main.py:841-849`
  and `packages/maistro-core/src/maistro/interactions/principal.py:150-171`.
  The server deliberately composes `RefusingExternalPrincipalVerifier`; it
  throws `ExternalPrincipalUnverified` for every external credential until a
  host composes a real verifier. No production Entra/Google journey can succeed
  in this shipped composition.

## Governing architecture

- Accepted ADR-082826-d9f5 makes the canonical Run store the sole record for
  `Run`, `NodeRun`, and `Attempt`; graph traversal data remains keyed alongside
  it. No alternate execution authority is proposed.
- Accepted ADR-090726-9a4e requires human approvals to bind presence, authority,
  and the integrity of the decision record. Test doubles do not establish
  deployed policy-required signing.
- ADR-120826-b7f4 is proposed, not accepted; it does not override accepted ADRs.

## Executed evidence

- `uv run python scripts/check-external-interaction-certification.py --gate`:
  exit 1. Output says `ADMISSIBLE (admissible=True, certified=False)` at the
  exact candidate SHA. Source-marker preflight is not production certification.
- `uv run pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -x -q`: 188 passed,
  1 xfailed. These are local executable checks, not deployed provider UAT.
- `uv run ruff check .`: passed.
- `uv run ruff format --check .`: passed (8020 files).
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`: passed; 1196 reviewed
  identities, 1196 findings, unclassified=0, never_allowlist=0. No ledger change.
- The previous validation at `b0f6d2d641` records 33 real-PG tests and broader
  internal HITL suites. Those results are not claimed as rerun at this SHA;
  this round did not operate a real PG/provider deployment.

## Acceptance assessment

| Criterion | Evidence and status |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links | Production lifecycle **UNVERIFIED**. Local vectors passed; the shipped verifier refuses all external claims, and no end-to-end provider journey or restart/UAT ran. |
| AC2: adversarial identity/factor/payload/scanner/input/cancellation | Local certification/vector tests passed. Deployed Entra/Google verification and policy-required exact-payload signing **UNVERIFIED**. |
| AC3: preserve internal HITL regression | Prior validation documents passing core/server suites, but they were not rerun in this round; **UNVERIFIED at this candidate by this run**. |
| AC4: exact SHA plus CI/UAT | Candidate SHA is recorded above. Local checks listed above ran; hosted CI and deployed-provider UAT **UNVERIFIED**. |
| DOD: merged production path, executable positive/negative tests, canonical authority | Local test suite and accepted canonical authority are evidenced; complete production provider path and deployed certification **UNVERIFIED**. Certification gate exits 1. |

Verdict: **BLOCKED**. No supported local repair can manufacture deployed
Entra/Google composition, provider UAT, or hosted CI evidence. The smallest
correct next step belongs to the product identity/gateway owner: compose the
OIDC verifier at the existing host seam without introducing a server-to-
reference-app dependency, then execute and publish the end-to-end UAT and hosted
CI evidence at one pinned SHA. Do not weaken fail-closed behavior or the gate.
