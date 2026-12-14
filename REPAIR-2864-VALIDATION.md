# Issue #2864 repair validation

## Frozen scope
- Issue #2864 only; assigned head `82e323c60e84e602bfa409088e0aca8710eb906a`, supplied base `5fe850ae093d3792725f70eddd3b68a73a65ed61`.
- Process local commerce implementation/tests, relevant ADRs, CI exact-debt-ledger and execution-lifecycle gates; no remote enumeration or GitHub mutation.
- Starting tree clean. Existing implementation and historical retrospective preserved in git history.
- Writer assumption: explicit repair assignment permits focused edits and requires a committed retrospective; verifier-only no-edit instruction does not apply to this writer lane.

## Initial evidence
- Driver check-0..4 logs inspected: dependency sync, ruff, format, commerce tests (128 passed), inventory (128 unique) all passed.
- Prior claims are not acceptance evidence for this attempt; independently validate the named gate and remaining blockers before deciding whether code changes are warranted.

## Gate results
- CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1190 findings, 0 unclassified, 0 commerce-unused-function. No actual unbanked identities; no ledger amendment justified.
- `RATCHET_BASE_REV=5fe850ae093d3792725f70eddd3b68a73a65ed61 uv run python scripts/check-ratchet-provenance.py`: exit 0.
- Same base with `check-shipped-surface-truth.py --require-clean`: exit 0.
- Same base with `check-execution-lifecycles.py`: exit 1, `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Verified supplied base exists; merge-base is `c8580af36f82d78cbc152863e49daeb70638d924`. The lifecycle block is reproduced against supplied integration base, not an assumed earlier ref.
- Read accepted ADR-081226-a66b, ADR-068, ADR-097 and proposed ADR-120826-2711. No new execution or authorization authority will be introduced to bypass policy. Proposed commercial ADR is context, not authorization.
- Status: named debt gate passes; policy blocker remains. No production repair justified by the named failure.

## Independently executed validation
- `uv run ruff check .`: exit 0.
- `uv run ruff format --check .`: exit 0 (8038 files).
- `uv run pytest packages/commerce/tests -x -q`: exit 0, 128 passed; pytest asyncio fixture-scope and anyio CallSpec2 deprecation warnings only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: exit 0; 128 collected / unique identities, no duplicates. Existing inventory note correctly describes test limits; no tests added or inventory changes needed.
- Repeated CI-exact Vulture scan with explicit supplied `RATCHET_BASE_REV`: exit 0, same 1190 findings / 0 unclassified.

## Acceptance assessment
- Order lifecycle, variables, artifact refs, price/cost: local type/service/session tests pass (`test_types.py:191-247`, `test_services.py:328-493`, `test_cli.py:624`); policy authorization for the new lifecycle remains BLOCKED. No payment implementation added.
- Fulfillment provider estimate/preflight/submit, default sandbox and SecretBackend seam: local provider/CLI tests pass, including `test_lulu_provider.py:184,374-424` and `test_cli.py:136-215`. Real provider acceptance remains UNVERIFIED: client is stubbed at `test_cli.py:49-65,90-92`.
- Preflight format validation / honest refusal: executed tests at `test_cli.py:218-300` and `test_services.py:600-708` exercise production local-PDF validation and refusal of remote URLs, invalid page counts and escaped paths.
- Widgets: presentation covered by `test_widgets.py`; server-side governed-action reauthorization UNVERIFIED. `widgets/order_table.py:97-175` returns state-dependent metadata, not authorization. Service methods enforce workspace lookup/state transitions, not a principal policy decision (`services/commerce.py:82-150`). Scope isolation tests are not proof of action authorization.
- Finalized BookMaker artifact -> sandbox fulfillment order from shell: UNVERIFIED. `test_cli.py:35-46,136-215` uses generated blank PDF documents and a stub HTTP client, not an actual BookMaker export/provider receipt.
- Non-book orders without canvas: executed `test_cli.py:349-531` covers custom-format local shell flow using generic preflight and stubbed provider; live submission remains UNVERIFIED.

## Handoff
- Checked 1 issue; completed 1 bounded validation; skipped 0; errors/blockers 1 (lifecycle policy); no new items started.
- Authorized owner must land the lifecycle policy separately on the trusted base; candidate ledger edits cannot self-authorize it. Then re-run the lifecycle gate and integration checks.
- Product follow-up must connect widget actions to the existing canonical authorization boundary and prove server-side allow/deny; do not add a parallel authorization system.
- Obtain an actual finalized BookMaker export and secret-backed sandbox receipt for DoD. No credentials or artifact inputs were supplied for live acceptance in this repair.
- No production, test, or ledger files changed; only this evidence document and ATTEMPT-RETRO.md. Verdict BLOCKED, not integration approval.
