# Issue #2724 bounded repair — job 693842f8

## Frozen scope
- Sole item: issue #2724 at starting HEAD `8523f3dabf427f70e881ab7a6c1d6eb54696f58c`, base `45850601b46e9afdbef7790ebf71b769ce264179`.
- Inputs: supplied dispatch-context.json, existing certification ledger, production gateway/OIDC/canonical settlement, adjacent certification/vector tests and relevant ADRs.
- Deliverable files: this evidence note and ATTEMPT-RETRO.md; code/ledger repair only if executed checks reveal an actual defect.
- Initial `git log --oneline -20`, `git diff --stat`, `git status --short`: substantial preserved prior implementation; no uncommitted work. No salvage patch needed.
- Job directory contains no check-*.log files. Driver verification claims therefore unavailable, not assumed true.
- Prior attempts stopped at owner-side certification evidence, not missing local artifacts. Strategy: bounded validation, no repeat full-service reconstruction absent a new failure, no fabricated CI/UAT.

## Results
Executed at starting HEAD: `uv run ruff check .` exit 0; `uv run ruff format --check .` exit 0 (8080 files); CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 (1196 reviewed identities = 1196 findings, unclassified/never_allowlist 0). No actual debt defect exists, so no quality ledger amendment is justified.

`check-external-interaction-certification.py --require-admissible` exit 0: ADMISSIBLE 9/9, certified=False. Strict `--gate` exit 1 with the same uncertified result: expected fail-closed, not closure evidence. `check-suite-inventory.py` exit 0, all 21 suites match, 41506 unique identities.

Focused pytest pack executed: `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` → 262 passed, 1 xfailed (47.13s). The strict xfail documents reference in-memory invite loss, not a shipped durable restart pass. Vector fixtures use an in-memory store and deterministic principal verifier; these are not deployed-provider lifecycle proof.

Two exploratory paths were absent: the initial canonical-settlement ADR filename (resolved existing `docs/adr/ADR-083026-6c72-hitl-deadline-and-cancellation.md`), and `packages/maistro-server/tests/api/test_external_interaction_production_vectors_2724.py` (corrected to existing root `tests/test_external_interaction_production_vectors_2724.py` before execution). No command executed against an unresolved git ref.

Internal regression: `uv run pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -x -q` → 39 passed; `uv run pytest packages/hive-conductor/backend/tests -k hitl -x -q` → 90 passed, 5459 deselected. Deprecation warnings only; no failed assertions.

## Acceptance and architecture reconciliation
- AC1: local no-account/replay/race/revoked/forwarded refusal vectors pass in the above pack. Real-PG independent progress, process restart and replica races were NOT re-executed this round; earlier notes are not fresh evidence. Whole deployed lifecycle remains UNVERIFIED.
- AC2: local cross-tenant/weak-factor/payload/identity/scanner/malicious-input vectors and canonical refusal contract pass. Delivered email -> Entra AND Google -> scoped UI -> policy-required exact-effect signing -> real-PG continuation remains UNVERIFIED.
- AC3: 39 core + 90 product HITL regression tests pass at the exact starting SHA above.
- AC4: exact local tested SHA published here; hosted CI and deployed UAT at that SHA remain UNVERIFIED. Ledger remains `exit_ready=false`, `candidate_sha=null`, `claims={}` (`docs/testing/issue-2724-certification-evidence.json:6-7`). No new release-owner certification was supplied to this execution.
- DOD: UNVERIFIED; local preflight is not merged whole-path production certification.

Read accepted ADR-083026-6c72 and ADR-090726-9a4e. Production inspection confirms `main.py:96` composes the canonical adapter with the Container store, `main.py:722` composes configured OIDC or the refusing default, `canonical_settlement.py:132` forwards to `settle_interaction`, and `gateway.py:250-252` forwards before recording a settlement. This preserves the existing execution authority. The adapter explicitly refuses governed approvals: OIDC `amr=mfa` alone must NOT be represented as the Hybrid ADR's WebAuthn signature over an exact effect. Provider-test loopback coverage is not proof that deployed Entra/Google, email delivery and signing are composed.

## Handoff
Checked=1, done=0 certified, skipped=0 issues, errors=2 exploratory missing paths recovered. No production or test edits; no new inventory delta required. No ledger amendment: exact-debt gate is already balanced. Release owner must provide reachable deployed/provider test-bed credentials and whole-path positive/negative evidence plus hosted green CI at a pinned candidate SHA; then execute required real-PG legs and strict certification. Do not restart this lane solely to repeat local scans without new certification inputs.
