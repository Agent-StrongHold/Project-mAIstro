## What I tried
- Frozen scope: issue #2724 at 7d2001d09bdefce770ab490d4a95197a33cf078a, base 716bdc32bfacdff2129f5fca4a27010889890a3f; only evidence-based repair, required vulture gate, and focused certification validation.
- Inspected git log and diff: clean tree; retained prior implementation and validation commits. No salvage patch needed.
- Job ce26d9e6e1844f878b607698febc8b6d contains no check-*.log; dispatch issue body requires deployed email/Entra/Google, real PG, exact-SHA CI/UAT.
- Prior attempts exhausted repeated local batteries without obtaining owner certification evidence; avoid repeating that unchanged strategy.

## What worked
- Snapshot and existing work preserved; no GitHub mutations or authority changes.
- `uv run ruff check .`, `uv run ruff format --check .`, and `uv run python scripts/check-suite-inventory.py` passed (8081 formatted files; 21 suites).
- Certification `--require-admissible` passed (9/9); strict `--gate` failed closed as required.
- `uv run pytest` core focused paths (test_external_canonical_settlement_2724.py, test_oidc_principal_verifier.py, test_durable_hitl_approval.py, test_human_verdict_fail_closed.py), `-x -q`: 79 passed, including 39 internal HITL regressions.
- Server focused pytest (test_interaction_invite_store_composition.py, test_interactions_gateway_2719.py), `-x -q`: 39 passed. These prove local seams only, not deployed lifecycle. No tests added; no inventory delta required.
- Required CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` passed: 1196 reviewed identities = 1196 findings; unclassified/never_allowlist 0. No ledger repair justified.

## What didn't
- Strict certification command returned exit 1: "admissible=True, certified=False". Ledger still has exit_ready=false, candidate_sha=null, claims={}; this refusal is correct, not a scanner defect.
- No deployed-provider UAT evidence supplied in the latest issue comments; AC1/AC2 whole-path, AC4 and DOD remain UNVERIFIED. Prior local real-PG results were not re-executed or assumed proven in this bounded round.
- Frozen dispatch check-runs at 7d2001d09bde include Analyze (actions) and Analyze (python): status="queued", conclusion=null; statuses=[] is not green hosted CI. No re-fetch performed.

## What might work next
- Release owner must supply completed green hosted CI at the exact candidate SHA and deployed email -> Entra AND Google -> scoped UI -> policy-required exact-effect signing -> canonical continuation positive/negative UAT.
- Then re-run real-PG/provider tests and strict certification with truthful candidate claims. Do not dispatch another local-only battery without those inputs.
- ADR-120826-b7f4 is Proposed; accepted ADR-083026-6c72 keeps deadline/cancellation authority in the canonical store. No reconciliation or production change needed.
- Outcome: checked 1 issue, done 0 certifications, skipped 0 issues, errors 0 unexpected; next owner evidence. Only ATTEMPT-RETRO.md changed; no production/test/ledger edits justified.
