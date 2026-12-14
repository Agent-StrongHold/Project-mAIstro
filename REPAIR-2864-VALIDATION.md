# Issue #2864 repair validation

## Frozen scope and preserved work
- Issue #2864 only; assigned head `550fd8838787c6845d557ff2729babed6069bddd`, supplied base `5fe850ae093d3792725f70eddd3b68a73a65ed61`.
- Writer lane: focused validation, resolve the already-started develop merge, and commit locally. No remote enumeration or GitHub mutation.
- Initial tree was **not clean**: the supplied base was already `MERGE_HEAD`, 18 incoming paths were staged, and only `ATTEMPT-RETRO.md` conflicted. All incoming product/test/planning changes were preserved unchanged.
- Before editing, saved unstaged/staged diffs and the conflicted report to `../incoming-2864.patch`, `../incoming-2864-index.patch`, and `../incoming-2864-ATTEMPT-RETRO.md`. Replaced the generated retrospective with this attempt's required four-section report.
- Inspected supplied check-0..4 logs: dependency sync, ruff, format, 128 commerce tests and inventory passed. Independently repeated acceptance-relevant validation below rather than relying on those claims.

## Executed validation on the merged working tree
All gate commands below used `RATCHET_BASE_REV=5fe850ae093d3792725f70eddd3b68a73a65ed61`.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0; 1190 findings, 0 unclassified, 0 commerce-unused-function.
- `uv run python scripts/check-ratchet-provenance.py`: exit 0; 56 quality JSON consumers have explicit provenance.
- `uv run python scripts/check-shipped-surface-truth.py --require-clean`: exit 0.
- These match all three blocking commands in `.github/workflows/vulture-ratchet.yml:76-85`. The named exact-debt-ledger failure does **not** reproduce; no new ledger amendment is justified.
- `uv run python scripts/check-execution-lifecycles.py`: exit 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Completed the preserved merge as `89f1f2ede6`; `git merge-base HEAD 5fe850ae093d3792725f70eddd3b68a73a65ed61` now returns the supplied base. Repeated all four gates on that commit: Vulture=0, provenance=0, shipped-surface=0, execution-lifecycles=1. All ratchets now report trusted base `5fe850ae093d`; the exact same lifecycle authorization failure remains.
- `uv run ruff check .`: exit 0.
- `uv run ruff format --check .`: exit 0; 8043 files already formatted.
- `uv run pytest packages/commerce/tests -x -q`: exit 0; 128 passed in 0.80s. Dependency warnings only (asyncio fixture scope unset; CallSpec2 renamed).
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`: exit 0; 128 unique identities, no duplicate evidence, recorded inventory matches.
- No tests added or changed by this repair. Existing commerce inventory note accurately states the +128 count and the stubbed/live acceptance boundary; no inventory amendment needed. Incoming develop tests and their inventory note were preserved.

## Architecture and acceptance reconciliation
Read Accepted ADR-081226-a66b (Run/NodeRun/Attempt ownership) and ADR-081226-6b46 (authorized Binding/Provider/Invocation and just-in-time credentials). Proposed ADR-120826-2711 is contextual only, not policy authorization. No scheduler, execution authority, payment ledger, authorization path, or candidate grant was added. The lifecycle policy blocker cannot be repaired by renaming the enum or self-authorizing a candidate grant.

- **Order lifecycle, variables, artifact refs, price and cost:** `types.py:24,413-571` plus executed `test_types.py`, service and CLI serialization tests cover the domain data and local transitions. No payment processing added. Lifecycle policy remains BLOCKED by the actual gate failure.
- **Print-on-demand estimate/preflight/submit, sandbox default, secrets backend:** production provider is `providers/lulu/provider.py:49-144`; executed provider and CLI tests cover local quotes, PDF validation, HTTP-stubbed submission, sandbox default, and provider-level lazy SecretBackend resolution (`test_lulu_provider.py:374-424`). Live provider acceptance and fully composed backend-only service submission remain UNVERIFIED; the service checks synchronous `is_configured` before calling the provider (`services/commerce.py:167-171`), while provider backend resolution is lazy. Do not infer integration acceptance from private-method tests.
- **Honest preflight:** production `services/preflight.py:175-252` reads local artifacts and rejects remote URLs; `services/commerce.py:118-150` gates submission on passed preflight state. Executed CLI/service tests cover real generated PDFs, remote URL refusal, invalid page counts, missing artifacts and containment escape.
- **Order table and fulfillment status widgets:** executed `test_widgets.py` covers presentation. **Server-side governed-action reauthorization UNVERIFIED**: `widgets/order_table.py:97-175` only emits status-based metadata; service mutations accept workspace identity, not a principal policy decision (`services/commerce.py:82-150`). Workspace isolation is not action authorization.
- **Finalized BookMaker artifact -> sandbox order from shell:** **UNVERIFIED**. `test_cli.py:35-65,136-215` runs the production shell dispatch with generated blank PDFs and a stubbed Lulu HTTP client, not a finalized BookMaker export and actual provider receipt. No artifact pair or sandbox credentials supplied for live execution.
- **Non-book orders without canvas:** executed `test_cli.py:349-531` registers a custom poster format, creates orders and performs generic preflight/estimation through production dispatch. No canvas dependency is required; this does not prove a live provider accepts arbitrary non-catalog formats.

## Handoff
- Checked 1 issue; completed focused validation; skipped 0 issues; 1 blocking gate. No speculative production, test, grant or quality-ledger edits.
- Preserved base merge and post-merge gate validation are complete. The lifecycle failure remains; an authorized owner must land the policy decision separately on the trusted base.
- Connect governed actions to the existing canonical authorization boundary with meaningful allow/deny tests; verify backend-only credential composition rather than only provider private methods.
- Obtain finalized BookMaker PDFs and secret-backed sandbox access, then retain privacy-safe submission evidence. Hosted/integration CI remains UNVERIFIED.
- Verdict: BLOCKED; this is not integration approval.

## Round 3 (2026-12-14, job bfeab5fdf063425aa455666ac5e8538b, base 0d811a2355)
- Found the develop-sync merge of `origin/develop` `0d811a2355` (the assigned base) already in progress and unresolved: staged incoming files (governed-invocation identity guard, ADR-121426-1c9d, +4 maistro-core refusal tests with inventory note, COMPLETED.md, find_approval_location notes) and one conflict in `ATTEMPT-RETRO.md`. Resolved the conflict in place preserving both lanes' retros and committed the merge as `c98025332a`; `git merge-base HEAD origin/develop` = `0d811a2355`. `git diff --numstat origin/develop -- quality/` shows only branch-side additions (4/1/9/9+5 rows), no row loss.
- exact-debt-ledger at `c98025332a` with CI-exact argv (`.github/workflows/vulture-ratchet.yml:76-85`) and `RATCHET_BASE_REV=origin/develop`: vulture `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 (1190 findings, 0 unclassified, 0 never-allowlist); `check-ratchet-provenance.py` exit 0 (56 consumers); `check-shipped-surface-truth.py --require-clean` exit 0. The named merge-queue failure does **not** reproduce; no ledger amendment justified.
- `uv run python scripts/check-execution-lifecycles.py` exit 1 at `c98025332a`: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization` (base `0d811a2355`). The incoming develop commit touches no `quality/*.json`, so this is not a stale merge-base artifact: the grant must be landed by an authorized owner on the trusted base (two-merge rule). No self-authorization, no enum rename.
- `uv run ruff check .` exit 0; `ruff format --check .` 8049 files clean; `uv run pytest packages/commerce/tests -x -q` 128 passed; `check-suite-inventory.py --suite packages/commerce/tests` exit 0 (128 unique identities, 0 duplicates). No test changes; no inventory delta needed.
- Independent production-code re-verification: remote-URL refusal `services/preflight.py:186-198` (`ARTIFACT_NOT_LOCAL`); SUBMITTING set only on passed preflight `services/commerce.py:118-121`; submission requires SUBMITTING + provider `is_configured` `services/commerce.py:146-171`; sandbox default true `providers/lulu/provider.py:82-84`; credentials via explicit args > SecretBackend > env `provider.py:54-75`; no hardcoded secrets in `packages/commerce/src`; shell entry `pyproject.toml:18-19` + `cli.py:1304 def main`.
- Widgets: `widgets/order_table.py:97-180` emits status-based action metadata and `widgets/fulfillment_status.py` renders status timelines; repo grep shows **no principal/policy/approval wiring** between widget actions and service mutations — "governed actions reauthorized server-side" remains UNVERIFIED/not implemented. Workspace isolation is not action authorization.
- DoD: `tests/test_cli.py:3,61-75,134` states the HTTP boundary is stubbed (`StubLuluClient`, sandbox URLs) and artifacts are generated blank PDFs; live sandbox submission of a finalized BookMaker artifact remains UNVERIFIED (no credentials/artifacts supplied). Non-book orders without canvas verified locally (poster format registration, `test_cli.py:127-129`).
- Verdict remains BLOCKED on the execution-lifecycle authorization only; all deterministic checks are green at `c98025332a`.
