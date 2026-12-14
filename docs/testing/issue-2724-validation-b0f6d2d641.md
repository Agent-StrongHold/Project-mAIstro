# Issue #2724 validation at b0f6d2d641

## Frozen scope

- Assigned issue: #2724 only; starting HEAD b0f6d2d641e4a0e8c8823b584f8d721357f90cf6;
  base 321354779fd11d8005736791e01a99f598c11ed2.
- Snapshot: supplied dispatch-context.json (2026-12-11T18:05:06Z), not refreshed.
- Preserve all existing commits; initial `git diff --stat` and `git status --short`
  were empty. No incoming uncommitted work to salvage.
- Process one item: focused acceptance revalidation and evidence-driven repair of
  #2724, including exact vulture debt gate. No GitHub mutations.
- Frozen inspection/validation surfaces: repository AGENTS.md, relevant external
  interaction/execution ADRs; existing interaction gateway/store/principal and
  canonical settlement composition; certification scripts, their tests, evidence
  manifest, adjacent PG/API tests; quality workflow and vulture gate/ledger.
- Deliverable files: this validation note, ATTEMPT-RETRO.md, and only concrete
  evidence-driven fixes plus their adjacent tests/inventory notes if needed.

## Initial state / ambiguity

- Prior attempts already produced substantial implementation, but the supplied
  history says deployed Entra/Google UAT and pinned hosted CI remain unverified.
  Repeating the prior broad implementation approach cannot establish live proof.
  Strategy: reproduce local gates and isolate the smallest actual defect, if any;
  otherwise commit an honest blocked handoff rather than invent a repair.
- Assigned role is writer (repair lane), so local edits/commit are authorized;
  the prompt's verifier-only no-edit instruction is not the assigned role.
- No `check-*.log` files were present in the supplied job-directory listing.
  Driver evidence is unavailable here; run checks directly instead.

## Results

- Dispatch issue body confirms AC1 lifecycle/no-account/independent branches;
  AC2 adversarial security/cancellation; AC3 internal HITL regression; AC4 exact
  SHA plus CI/UAT evidence. Scope explicitly requires shipped composition, real
  PG, deployed email through Entra/Google, scoped UI, signing, continuation.
- Prior result artifact exists and reports NEEDS-DEEP-REVIEW, not certification.
  It claims local green but identifies no shipped consumer of the verified OIDC
  producer. Those claims will be checked, not inherited.
- Executed `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'`: PASS, 1196 reviewed
  identities = 1196 findings, unclassified=0, never_allowlist=0, base 321354779fd1.
  No unbanked identities exist at this head. A speculative ledger amendment
  would not repair evidence, so quality/vulture-baseline.json remains untouched.
- Read repository AGENTS.md and the existing certification manifest: exit_ready
  is false, candidate_sha null, claims empty. It explicitly documents the missing
  shipped provider consumer, URL token carriage, undecided retention and missing
  deployed/hosted proof. These are not hidden by a green preflight.
- Code inspection reproduces the composition blocker: main.py:848 installs
  RefusingExternalPrincipalVerifier; the only non-test producer definition is
  hive-conductor/backend/services/oauth_login.py:632, with no production caller
  in the search results. This is a fail-closed door, not deployed OIDC coverage.
- Read ADR-120826-b7f4 (Proposed, not accepted): typed interactions project
  canonical pauses and must use canonical settlement verbs, never shadow them.
  A guessed descriptive filename for referenced ADR-082926-d0dc was not found;
  skipped that path. Resolve actual filenames before further reads.
- Workflow confirms exact vulture invocation and certification preflight at
  quality.yml:2601. Gateway forwarding uses canonical continuation before the
  audit write; absent deployed verification remains separate from continuation.
- `uv run ruff check .`: PASS; `uv run ruff format --check .`: PASS,
  8020 files already formatted. No nested AGENTS.md in inspected package/test
  surfaces. Docker confirms existing maistro-postgres at 127.0.0.1:5433.
- Read accepted ADR-082826-d9f5: canonical RunStore is sole execution authority;
  Graph continuation is keyed beside it. No replacement execution path proposed.
  The reference to ADR-082926-d0dc in the proposed interaction ADR actually
  resolves to save-as-template provenance, not a HITL-pause ADR; do not infer a
  different accepted policy from the guessed filename.
- `uv run pytest tests/test_external_interaction_certification.py
  tests/test_external_interaction_production_vectors_2724.py -x -q`: PASS,
  188 passed, 1 xfailed (51.50s). The strict reconstruction xfail is the
  in-memory fixture's known limitation, not shipped PG or provider evidence.
- Read accepted ADR-090726-9a4e: exact-payload approvals bind evidence at
  existing canonical seams; a weak-factor policy test alone does not prove
  deployed policy-required signing. No competing approval path introduced.
- Real-PG validation: created an isolated scratch DB
  `maistro_cert2724_cd35fb08` on the already-running maistro-postgres service;
  connection credentials obtained in-process (never printed or persisted).
  `uv run alembic upgrade head` passed through 077. With
  MAISTRO_REQUIRE_PG_LEGS=1 and MAISTRO_TEST_PG_DSN pointing only to that DB,
  `uv run pytest packages/maistro-core/tests/interactions/test_pg_invite_store.py
  packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py
  packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py
  packages/maistro-server/tests/api/test_pg_external_continuation_2724.py -x -q`
  passed: **33 passed, 0 skipped (42.20s)**. Dropped only this round's scratch
  DB afterward. This proves independent pools, persistence, races and HTTP to
  canonical continuation with the test verifier, not deployed OIDC or email/UI.
- `uv run pytest packages/maistro-core/tests/graph/durable_runs
  packages/maistro-core/tests/interactions -x -q`: PASS, 1036 passed,
  93 skipped, 4 xfailed (67.32s); skips/xfails are not claimed as evidence.
- `uv run pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py
  packages/maistro-server/tests/api/test_interaction_invite_store_composition.py
  -x -q`: PASS, 39 passed (5.13s).
- Executed `uv run python scripts/<gate>` for check-route-permissions.py,
  check_enumerations.py, check-enumerations-provenance.py,
  check-public-routes.py, check-radon-baseline.py, check-reachability.py,
  check-suite-inventory.py, check-external-interaction-certification.py:
  all exit 0. Route prefixes 43/0 undeclared; enumeration 1 existing gap,
  no expansion; public routes 11/11; radon 124/124; reachability 75 existing
  unreachable modules; suite inventory all 21 match (41230 unique identities).
  No tests changed, so no inventory delta needed.
- Preflight at exact starting HEAD reports ADMISSIBLE (9/9 surfaces), but
  **certified=False**. Its A2 source-marker hits are not runtime provider
  verification. Local preflight success must not be reported as certification.
- `uv run python scripts/check-external-interaction-certification.py --gate`:
  **exit 1**, with `Verdict: ADMISSIBLE (admissible=True, certified=False)`.
  This is the executed certification failure, not a guessed scanner finding.
  principal.py:167-170 confirms the startup verifier unconditionally raises
  `ExternalPrincipalUnverified("no external principal verifier is composed for
  this deployment")` for every credential.

## Acceptance assessment / handoff

| Criterion | Executed evidence and limit |
| --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded safety | Local vectors plus 33 real-PG cases exercise these boundaries (HTTP continuation uses a deterministic verifier). Full deployed lifecycle **UNVERIFIED**: shipped startup refuses every external proof; no email-to-provider-to-UI journey was executed. Pool reconstruction is not a real process restart. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Local vectors and HTTP/PG cancellation/refusal cases passed. Deployed Entra/Google verification and policy-required signing over the exact payload **UNVERIFIED**; passing weak-factor doubles cannot establish them. |
| AC3: internal HITL regression | Locally exercised by core durable-runs/interactions (1036 passing) and server gateway/composition pack (39 passing). Existing skip/xfail nodes are not counted as passing. No product code changed in this round. |
| AC4: exact SHA, CI/UAT | Exact tested SHA is b0f6d2d641e4a0e8c8823b584f8d721357f90cf6. Local commands recorded above. Hosted CI at this SHA and deployed-provider UAT **UNVERIFIED**; no remote mutation or certification claim made. |
| DOD: merged production path, executable positive/negative tests, canonical authority | Existing local tests pass and accepted canonical authority is preserved. A complete merged, deployed, provider-verified path **UNVERIFIED**; closure gate exits 1. |

Verdict: **BLOCKED**. There is no vulture/exact-debt-ledger repair at this
snapshot. Making up a debt row or changing policy/gates to manufacture a repair
would be wrong. Existing implementation is preserved unchanged. This round
commits only this independently reproduced validation record and the required
retrospective; it does not claim to resolve the missing production composition.

Next: compose the real provider verifier in its owning product slice without a
server-to-reference-app dependency, then execute deployed Entra/Google email,
UI, signing and continuation UAT. Publish hosted CI and AC-by-AC evidence at the
same pinned candidate. Do not simply rerun this unchanged local battery.

Progress: {checked: 1, done: 0, skipped: 0, errors: 0, next: "production provider composition and pinned hosted CI/UAT"}.
