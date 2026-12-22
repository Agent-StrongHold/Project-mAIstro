# #2864 repair validation — 2026-12-15

## Scope and salvage

Frozen assignment: issue #2864; starting head `af7a3c461b694aa8c79df55b2844d2d0ca824a90`;
trusted develop `330ca84812cf0ec04d6b28044772de45d4030ffd`.
The worktree contained a preserved merge of that develop commit, with only
`ATTEMPT-RETRO.md` conflicted. Staged and unstaged diffs and retrospective
versions were backed up outside the worktree to `../incoming-2864*`.
`git fetch origin` succeeded and resolved to the same develop commit.
Merge `85c3b137a9` preserves all incoming develop changes unchanged and resolves
the retrospective. `git merge-base --is-ancestor origin/develop HEAD` exits 0.
No production code, tests, quality ledger, grant, or gate was edited this round.

## Independently executed validation

Commands below ran with long (1000-second) timeouts, not inferred from prior logs.
All three steps of `.github/workflows/vulture-ratchet.yml`'s `exact-debt-ledger`
job passed with `RATCHET_BASE_REV=origin/develop`:

- `uv run python scripts/check-ratchet-provenance.py`: exit 0, 60 consumers.
- `uv run python scripts/check-shipped-surface-truth.py --require-clean`: exit 0.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  exit 0, 1190 findings, zero unclassified, `commerce-unused-function: 0`.
  No speculative ledger repair was warranted.

Additional checks:

- `uv run ruff check .`: pass.
- `uv run ruff format --check .`: 8059 files already formatted.
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; dependency deprecation warnings only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`:
  128 unique tests, no duplicate evidence, recorded inventory matches.
- `uv run commerce --help`: exit 0; installed shell entry point resolves.
- `git diff --check`: pass.
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-execution-lifecycles.py`:
  **exit 1**, `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.

The supplied job's `check-0.log` through `check-4.log` were inspected as well;
their lint, format, test, and inventory successes agree with the independent checks.
No tests were added; the existing +128 inventory note requires no change.

## Acceptance audit

| Issue criterion | Evidence and limit |
| --- | --- |
| Order lifecycle, variables, artifact references, price/cost, no payment processing | `types.py` and passing `test_types.py`, `test_services.py`, and CLI persistence tests exercise these fields and transitions. Lifecycle authorization gate still blocks integration. No payment settlement was added. |
| Print-on-demand cost estimate, preflight, submission; sandbox default; secret backend | Passing `test_lulu_provider.py` tests sandbox default, estimates, SecretBackend resolution, and upload containment; `test_cli.py::TestBookShellPath::test_full_path_reaches_sandbox_order` exercises submission through StubLuluClient. Live provider acceptance is UNVERIFIED. |
| Preflight validates both artifacts and refuses honestly | `services/preflight.py:180` runs both local validations; CLI and service tests pass for actual generated PDFs and refusals of remote URLs, missing/unknown artifacts and containment violations. |
| Order table and fulfillment status widgets; governed actions reauthorized server-side | Presentation tests in `test_widgets.py` pass. `widgets/order_table.py:94` returns status-dependent action metadata; it is not an authorization handler. `services/commerce.py:173` calls the provider directly. Canonical governed action execution and server-side allow/deny acceptance are UNVERIFIED. |
| Finalized BookMaker artifact passes preflight and reaches sandbox order from shell | Console entry point is reachable and generated-PDF/stub-client CLI path passes. Actual finalized BookMaker export and live sandbox order are UNVERIFIED, not established by the stub. |
| Non-book pattern takes orders without canvas | Passing `test_cli.py::TestNonBookPattern::test_custom_format_order_lifecycle` exercises shell format registration, creation, and generic preflight without canvas. |

## Policy reconciliation and handoff

Accepted ADR-032 requires prior trusted-base authorization for candidate-only
lifecycle identities. Do not rename OrderStatus to evade detection, change the
gate, or self-authorize it in this branch. The authorized policy owner must land
the approval separately, then the lifecycle gate must be rerun.
Accepted ADR-081226-6b46 requires authorized Binding/Invocation fulfillment;
widget confirmation metadata is not evidence of that boundary. Any future
widget execution repair must use the existing governed seam and meaningful
allow/deny tests, not a parallel authorization mechanism.

Result: named exact-debt-ledger failure no longer reproduces after preserved
sync, but the issue remains BLOCKED by lifecycle policy and incomplete acceptance.
Hosted CI was not queried and is UNVERIFIED. No GitHub mutations were performed.

## Revalidation at `cc61c504c633` (job `aad84fd9199e48ebac6904519fb0e4e9`)

Frozen scope: issue #2864 and its named exact-debt-ledger repair only. The assigned
worktree started clean at `cc61c504c633fba19d428c1b49e584697cfe962a`; the supplied
base `eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa` resolves locally. No develop sync
conflict was present. No production, test, policy, grant or ledger edit was made.
The named failure does not reproduce, so no speculative ledger amendment is justified.

Independently executed with 1200-second command timeouts:

- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`:
  exit 0, 1251 findings, zero unclassified, `commerce-unused-function: 0`.
  The gate reports the supplied trusted base `eebe672ba4ef`.
- With `RATCHET_BASE_REV=eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa`,
  `uv run python scripts/check-ratchet-provenance.py`: exit 0, 59 consumers;
  `uv run python scripts/check-shipped-surface-truth.py --require-clean`: exit 0.
  These complete the three exact-debt-ledger steps from
  `.github/workflows/vulture-ratchet.yml`.
- Against the same explicit base,
  `uv run python scripts/check-execution-lifecycles.py`: **exit 1**,
  `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- `uv run ruff check .`: pass; `uv run ruff format --check .`: 5109 files clean.
- `uv run pytest packages/commerce/tests -x -q`: **128 passed**, dependency
  deprecation warnings only.
- `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`:
  pass, 128 unique identities, zero copied evidence. Existing +128 inventory note
  remains accurate; no new tests or inventory delta.
- `uv run commerce --help` and `git diff --check`: pass.

All five supplied driver logs were also inspected; their passing outcomes agree
with the independent runs. Raw revalidation logs are in the job directory.

Acceptance was checked against production and adjacent tests, not just old reports:

- Order fields and lifecycle have passing type/service/CLI tests, but
  `types.py:24` remains blocked by trusted-base lifecycle policy. The candidate
  classification at `quality/execution-lifecycles.json:47` cannot authorize itself:
  the gate loads authorization from the base at `scripts/check-execution-lifecycles.py:787`.
- Lulu estimates, sandbox default and SecretBackend resolution are exercised by
  provider tests; `providers/lulu/provider.py:53` implements that boundary.
  Actual live submission remains **UNVERIFIED**.
- `services/preflight.py:180` validates both local artifacts and refuses remote
  URLs; passing CLI/service tests exercise real PDF parsing and refusal cases.
- Widget metadata is tested, but `widgets/order_table.py:94` only computes
  status-dependent actions and `services/commerce.py:173` directly invokes the
  provider. Server-side governed action reauthorization remains **UNVERIFIED**.
- `tests/test_cli.py:136` exercises the shell dispatch path, but its artifacts
  are generated blank PDFs (`:37`) and its provider is `StubLuluClient` (`:60`).
  A finalized BookMaker export reaching a real sandbox order is **UNVERIFIED**.
- `tests/test_cli.py:352` proves custom non-book format order creation,
  confirmation and generic preflight without canvas, not live fulfillment.

Accepted ADR-032 section 7 prohibits candidate self-authorization; accepted
ADR-121326-2861 preserves the canonical execution chain and mounted-manifest
widget contract; accepted ADR-081226-6b46 requires authorized Binding/Invocation
fulfillment. The commercial ownership ADR-120826-2711 is Proposed, not a new
accepted authority. No gate bypass or parallel authorization path was introduced.

Handoff remains **BLOCKED**: obtain the authorized, separately landed lifecycle
classification/grant before rerunning the unchanged gate; wire widget actions
through the existing governed boundary with meaningful denied-action tests; and
supply an actual finalized BookMaker artifact and approved sandbox credentials
for a real receipt. Hosted CI at this head is **UNVERIFIED**. No GitHub mutations.

## Revalidation at `325db64943ba` (job `23d5e36655ed4a5f9c50f892aa8ce3b2`)

Frozen scope: issue #2864, the named exact-debt-ledger failure and outstanding
acceptance. Initial worktree was clean. The supplied develop ref
`5204c35302755e3f16ed70736e3bc08f0e9684df` resolves locally (also origin/develop);
the gates correctly select its merge base with this candidate,
`21a8223a9ce98f71700e15d514c69e4311781c4a`. No sync conflict was present.
No production code, tests, grants, ledgers or gates changed in this round.

Independently executed with 1200-second timeouts; raw logs reside in the job
directory above, outside the repository:

- With `RATCHET_BASE_REV=5204c35302755e3f16ed70736e3bc08f0e9684df`, all three
  exact-debt-ledger steps pass: `uv run python scripts/check-ratchet-provenance.py`,
  `uv run python scripts/check-shipped-surface-truth.py --require-clean`, and
  `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`.
  Vulture reports 1251 findings, zero unclassified, commerce-unused-function zero.
  The reported merge-queue failure does not reproduce; no speculative ledger
  amendment is justified.
- Against that same base, `uv run python scripts/check-execution-lifecycles.py`
  exits **1**: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run pytest packages/commerce/tests -x -q` (128 passed),
  `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`
  (128 unique identities), `uv run commerce --help`, and `git diff --check` pass.
- Driver check-0 through check-4 logs were inspected and agree. No tests were
  added; the existing +128 inventory note remains accurate.

Acceptance audit from production source and adjacent tests:

| Criterion | Executed evidence and remaining limit |
| --- | --- |
| Order lifecycle, variables, artifact refs, price/cost; no payment processing | Type/service/CLI suite passes; the domain lifecycle still fails trusted-base policy. No settlement implementation added. |
| Print-on-demand estimate, preflight, submission; sandbox default; secrets backend | Provider and CLI tests pass, including sandbox-default and injected SecretBackend resolution tests. Submission is stubbed, not a real provider receipt. |
| Preflight validates interior and cover, refuses honestly | CLI/service tests pass using actual PDF parsing and refusal cases. `services/commerce.py:118` advances only after a passing preflight. |
| Order table and fulfillment status; server-side governed actions | Widget presentation tests pass, but `widgets/order_table.py:94` returns metadata only. `services/commerce.py:173` invokes the provider directly; commerce contains no Binding/Invocation wiring. Server-side reauthorization is **UNVERIFIED**. |
| Finalized BookMaker artifact reaches sandbox order from shell | Console help resolves; `tests/test_cli.py:136` passes using generated blank PDFs (`:37`) and StubLuluClient (`:60`). Actual finalized BookMaker export and real sandbox receipt are **UNVERIFIED**. |
| Non-book pattern takes orders without canvas | `TestNonBookPattern` passes through the CLI composition root with a custom format; no canvas required. |

ADR-032 section 7 requires already-landed authorization; candidate-only
classification cannot approve itself. ADR-081226-6b46 requires fulfillment via
an authorized Binding/Invocation, not new package-local permission machinery.
ADR-121326-2861 preserves mounted-manifest widget composition over
`Goal -> Graph -> Run -> NodeRun -> Attempt`. These accepted constraints override
any interpretation of the issue permitting a parallel execution/permission path.

Handoff: **BLOCKED**. Obtain a separately landed lifecycle authorization from the
policy owner, then rerun the unchanged gate. Widget execution needs canonical
governed wiring plus denied-action no-call/no-mutation tests. Actual BookMaker
artifacts and authorized sandbox access are still needed for the DoD receipt.
Hosted CI remains **UNVERIFIED**; no remote mutation or issue closure performed.

## Exact-debt-ledger repair triage at `18d866ffdb19`

Job: `dcae6f712aff4cbb98fde303b451ccda`. Initial worktree was clean.
The assigned develop ref `7bb8960430938c74d3b9dc82ec567c4ccbb3d278`
resolves locally as `origin/develop`; its effective merge base is
`88847acd9ebd653be2a7824740cba25841eb48f0`. No remote queries were made.

Fresh execution (1200-second timeouts), not inherited verification claims:

- All three `.github/workflows/vulture-ratchet.yml` exact-debt-ledger checks
  pass with `RATCHET_BASE_REV=origin/develop`: `uv run python scripts/check-ratchet-provenance.py`,
  `uv run python scripts/check-shipped-surface-truth.py --require-clean`, and
  `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`.
  The latter reports 1251 findings, zero unclassified, zero never-allowlist,
  and zero commerce-unused-function findings. The named failure does not
  reproduce; changing the ledger or scanner without a finding is unjustified.
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-execution-lifecycles.py`
  exits **1**: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
  Accepted ADR-032 section 7 still requires a separately landed authorization.
- `uv run ruff check .` and `uv run ruff format --check .` pass (5123 files).
  `uv run pytest packages/commerce/tests -x -q` passes **128** tests.
  `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`
  confirms 128 unique identities and no duplicate evidence. No tests changed;
  no inventory delta is needed. `uv run commerce --help` and `git diff --check`
  also pass. Driver check-0 through check-4 logs were read and agree.

Acceptance remains bounded: type/service tests exercise order data and
transitions; provider tests exercise estimates, sandbox defaults and injected
SecretBackend resolution; preflight tests exercise actual PDF parsing and
refusals; custom-format CLI tests exercise non-book orders without canvas.
Widget tests exercise presentation, not server-side action reauthorization:
`widgets/order_table.py:94` returns action metadata and
`widgets/registry.py:54` only declares permission metadata. The submission
service calls the provider directly (`services/commerce.py:173`), not through
the authorized Binding/Invocation required by accepted ADR-081226-6b46.
The shell test uses generated blank PDFs (`tests/test_cli.py:37`) and
`StubLuluClient` (`:60`); an actual finalized BookMaker artifact and real
sandbox order receipt remain **UNVERIFIED**. Proposed ADR-121926-d5af is not
an authorization to replace the accepted effect path.

**BLOCKED**, evidence-only checkpoint: no production, test, ledger or gate
changes. Obtain policy-owner authorization separately; implement governed
widget dispatch with denied-action no-call/no-mutation tests; supply approved
sandbox access and a finalized BookMaker artifact for the outstanding DoD.
Hosted CI and the historical merge-queue failure remain **UNVERIFIED**.

## Supplied-base merge repair at `a215ce8ca631`

Job: `0b43196d585a44889242d49c29016b60`. Frozen scope: issue #2864,
starting head `28897fe64e41a9af4b947df6b02c331ad8f2cf72`, supplied base
`69a7e60ba3b11044a6cf92e6cfefdba23ac2dc5b`. The worktree already held an
interrupted merge of that exact base, with only historical `ATTEMPT-RETRO.md`
conflicted. Saved staged/unstaged patches and all three conflict stages in the
job directory before preserving both sides of the history and committing the
merge. All other incoming develop files were retained unchanged. The current
attempt retrospective lives only in the job directory, not in the repository.

Fresh execution with 1200-second per-command timeouts:

- With `RATCHET_BASE_REV=69a7e60ba3b11044a6cf92e6cfefdba23ac2dc5b`, all three
  CI exact-debt-ledger commands pass: `uv run python scripts/check-ratchet-provenance.py`
  (59 consumers), `uv run python scripts/check-shipped-surface-truth.py --require-clean`,
  and `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  (1251 findings, zero unclassified, zero commerce-unused-function). No reviewed
  retained identity is unbanked; no speculative ledger amendment was warranted.
- Against that same trusted base, `uv run python scripts/check-execution-lifecycles.py`
  exits **1**: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- `uv run ruff check .` and `uv run ruff format --check .` pass (5125 files).
  `uv run pytest packages/commerce/tests -x -q`: **128 passed**.
  `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`:
  128 unique identities, no copied evidence, inventory matches. No new tests or
  inventory delta were authored in this round.
- Incoming develop tests also pass: `uv run pytest packages/maistro-rsi/tests/test_m8e_uncertainty_calibration_research.py packages/maistro-rsi/tests/test_m8i_capability_calibration_canonical_seam.py -x -q`:
  **56 passed**. Dependency deprecation warnings only.
- Supplied `check-0.log` through `check-4.log` were inspected; fresh results agree.
  Raw command output is retained in the job directory as `validation-*.log`.

Acceptance was rechecked against production source and executed tests: order
fields/transitions, provider estimates/sandbox default/secret resolution,
actual PDF parsing with honest refusal cases, widget presentation, and non-book
custom-format CLI orders without canvas pass within the existing suite.
However, `widgets/order_table.py:94` still returns action metadata and
`services/commerce.py:173` directly invokes the provider. Server-side governed
action reauthorization is **UNVERIFIED**, not established by workspace scoping.
`tests/test_cli.py:37` generates blank PDFs and `:60` supplies StubLuluClient;
a finalized BookMaker artifact reaching an actual sandbox order is **UNVERIFIED**.

Accepted ADR-032 section 7 requires separately landed trusted-base lifecycle
authorization; accepted ADR-081226-6b46 requires authorized Binding/Invocation;
accepted ADR-121326-2861 preserves composition over the canonical execution spine.
No candidate grant, alternate authorization path, ledger or gate was changed.
Result remains **BLOCKED** despite resolving the merge conflict and not reproducing
the named exact-debt-ledger failure. Obtain policy-owner authorization, canonical
widget dispatch with denied-action no-call/no-mutation tests, and approved real
sandbox/artifact evidence. Hosted CI at this head remains **UNVERIFIED**.

## Assigned-head revalidation at `c7d675b7e099`

Job `47329075450642769ed09861e435a12e`, issue #2864 only. Starting worktree
was clean. Inspected supplied `check-0.log` through `check-4.log`, dispatch issue
body, production service/widget paths and adjacent tests; no earlier verification
claim was treated as proof. No production, test, ledger, grant or gate changes
were justified by the named failure.

Fresh commands (1200-second timeout), with
`RATCHET_BASE_REV=ae1630561a78913b90793baa0102db8459c8c7bf` for architecture gates:

- All three `.github/workflows/vulture-ratchet.yml` exact-debt-ledger steps
  pass: `uv run python scripts/check-ratchet-provenance.py`,
  `uv run python scripts/check-shipped-surface-truth.py --require-clean`, and
  `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`.
  Vulture 2.16 measures 1251 findings, zero unclassified, zero
  `commerce-unused-function`. The historical CI failure is not reproduced;
  amending the ledger without an actual unbanked identity would be speculative.
- `uv run python scripts/check-execution-lifecycles.py` exits **1**:
  `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
  The resolver correctly uses merge base `27748efc0258`, independently confirmed
  by `git merge-base HEAD ae1630561a78913b90793baa0102db8459c8c7bf`.
  ADR-032 section 7 requires separately landed authorization, not a branch grant.
- `uv run pytest packages/commerce/tests -x -q`: **128 passed**, dependency
  deprecation warnings only. `uv run ruff check .` and
  `uv run ruff format --check .` pass. No tests were added or removed, so the
  existing +128 inventory note needs no delta.

Acceptance evidence remains limited to executed behavior: type/service tests
cover order data and transitions; Lulu tests cover estimates, sandbox defaults
and injected SecretBackend resolution; CLI tests parse PDFs and refuse remote
URLs, and exercise custom-format non-book orders without canvas. Widget tests
cover table/status presentation only. `widgets/order_table.py:97` returns
status-dependent action descriptors, not authorization; permission metadata in
`widgets/registry.py:54` does not prove server-side reauthorization.
`services/commerce.py:173` still calls the provider directly, whereas accepted
ADR-081226-6b46 requires authorized Binding/Invocation. Governed widget actions
remain **UNVERIFIED**. Accepted ADR-121326-2861 permits composition over, not
replacement of, the canonical execution spine.

`tests/test_cli.py:37` creates blank PDFs and `:60` supplies `StubLuluClient`;
its passing shell-flow test is not evidence of a finalized BookMaker artifact
or an actual sandbox receipt. That DoD and hosted CI remain **UNVERIFIED**.
No external order was attempted without approved credentials/artifacts.
Result: **BLOCKED** on trusted lifecycle authorization; canonical governed
widget dispatch and real sandbox acceptance evidence are still outstanding.
Raw fresh logs are retained in the job directory, outside the repository.
