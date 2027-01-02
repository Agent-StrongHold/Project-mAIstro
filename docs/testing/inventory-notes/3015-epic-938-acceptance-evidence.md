---
inventory-delta:
  packages/maistro-ext-sdk/tests: +0
  packages/maistro-ext-harness/tests: +0
---
# #3015: Epic 938 acceptance evidence assembly

Slice `epic-938-acceptance-evidence` (P1) of the epic #938 decomposition plan
`docs/planning/epic-938-slices.{md,json}` — retired from `develop` by
`72cb96dd2` and recoverable from git history (`72cb96dd2^`). Scope is
verify/docs-only: run the full acceptance battery in one place, record
criterion → command → outcome, and file every residual gap feeding slices
2–4. No product code and no tests are changed by this slice (the deltas above
are explicit zeros).

All commands below were executed locally in the lane worktree at head
`c9ab6ac1f65999ea3d73b01f01d04e90f448b3fe` (the `develop` base of this
attempt, after a fast-forward sync from the exact starting head
`90311ea9f`). `uv sync --locked --extra dev` was refreshed before running.

## Executed battery (head `c9ab6ac1f`)

| # | Command | Outcome |
|---|---|---|
| 1 | `uv run pytest packages/maistro-ext-sdk/tests packages/maistro-ext-harness/tests -q` | **445 passed** (1 deprecation warning from pytest itself) |
| 2 | `uv run pytest packages/maistro-core/tests/extensions -q` | **1369 passed, 5 skipped** |
| 3 | `uv run python scripts/check-extension-imports.py` | `ok: 1 extension package(s) import only the public SDK` |
| 4 | `uv run python scripts/check-reference-extension.py` | `ok: reference-greeter builds and tests in a clean environment` |
| 5 | `uv run python scripts/check-extension-scaffold.py` | `Scaffold gate passed: 7 family template(s) scaffolded, built, tested, conformed, certified, signed, verified (and the negative control refused) — plus the built-in reference extension through the same tooling.` |
| 6 | `uv run ruff check .` / `uv run ruff format --check .` | All checks passed / 5093 files already formatted |

Currency note: the plan was written when the scaffold gate ran 5 family
templates; develop's `c9ab6ac1f` (`#3034`) binds the templates to the landed
provider/connector/tool-Skill SDKs and the gate now runs **7** families plus
the built-in reference extension. The SDK+harness count grew from the plan's
recorded 420 to 445 for the same reason.

## Epic #938 acceptance criteria → executed command → outcome

| Criterion (from #938) | Command(s) | Outcome |
|---|---|---|
| 1. one minimal external package can be built outside the MAIstro repo | battery #4 (clean-venv build + staged tests of `reference-greeter`) and #5 (7 families scaffolded→built→conformed→certified→signed→verified; mutated-artifact negative control refused) | **PASS** |
| 2. manifest is machine-validatable before loading code | battery #1: SDK `tests/test_out_of_tree_validation.py` import-bomb tripwires; harness `tests/test_manifest_contract.py::test_entrypoint_is_lexical_only_and_never_imported` (parsing never resolves the module) | **PASS** (see gap G5 for a validator-parity caveat) |
| 3. public API surface separately versioned from internal modules | battery #1: SDK `tests/test_contract_version.py` (`EXTENSION_CONTRACT_VERSION` is an independent literal; AST proof it never derives from package version) + `tests/test_import_hygiene.py`; policy per `docs/adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md` | **PASS** (surface *growth* governance stays policy-only → gap G3) |
| 4. extension code cannot receive undeclared authority merely by importing SDK objects | battery #1: harness `tests/test_grants_and_context.py` (`resolve_grants`/`GrantPolicy` can only shrink declared authority); battery #2: host `tests/extensions/test_effective_authority.py` | **PASS** |
| 5. conformance tests fail on private-internal dependency or undeclared capability use | battery #1: harness `tests/test_security_scan.py`, `tests/test_certification.py`; battery #3 (`check-extension-imports.py` static public-only gate); battery #5 certify/sign/verify steps | **PASS** |
| 6. SDK examples work from a clean published/installable environment | battery #4 proves the clean environment from **checkout-built** wheels; `.github/workflows/release.yml` `PUBLISH_SET` includes `maistro-ext-sdk` but its gate (`scripts/verify-wheel-imports.py`) only import-checks the published wheel and never runs the shipped example through it | **PARTIAL** — residual gap G2 (slice 3 owns it) |

## Residual gaps (none silently dropped)

| Gap | Status at this head | Feeds |
|---|---|---|
| **G1** contract-version drift: three independent literals — `packages/maistro-ext-sdk/src/maistro_ext_sdk/contract.py:40`, `packages/maistro-ext-harness/src/maistro_ext_harness/contract.py:27`, `packages/maistro-core/src/maistro/extensions/compat.py:137`, all `"1.0.0"` with no cross-package agreement test | **OPEN** | slice 2 `ext-sdk-contract-version-drift-guard` |
| **G2** release-artifact example proof: published-wheel bytes are never asked to validate the shipped `examples/minimal-extension` | **OPEN** | slice 3 `ext-sdk-published-wheel-smoke` |
| **G3** public-surface governance is policy-only: no snapshot test pins `maistro_ext_sdk.__all__` or the manifest schema field set | **OPEN** | slice 4 `ext-sdk-public-surface-snapshot` |
| **G4** no assembled epic-level evidence | **CLOSED by this note** (this table is the assembly; slice 5 `epic-938-closure-proof` re-runs it at closure time) | slice 5 |
| **G5** SDK/harness manifest preflight divergence — **newly discovered here, filed as `engine-116` in `BACKLOG.md`** | **OPEN, FILED** | slices 2–4 (parity belongs with the drift guard) |

### G5 reproduction (head `c9ab6ac1f`, both validators run as preflight — no extension code imported)

Identical `extension.json` (the shipped `examples/minimal-extension`), two verdicts:

- contract range `>=1.1.0,<2.0.0`: SDK `maistro_ext_sdk.validation.manifest_from_dict`
  **rejects** (`contract field: range '>=1.1.0,<2.0.0' does not include the contract
  version this SDK publishes (1.0.0)`); harness
  `maistro_ext_harness.manifest.load_manifest_bytes` **accepts** (it only pins the
  major, cf. its rejection of `>=2.0.0,<3.0.0`).
- extension `version` `1.0.0-rc.1`: SDK **accepts**; harness **rejects**
  (`version '1.0.0-rc.1' must be MAJOR.MINOR.PATCH`) — and
  `docs/extensions/manifest-reference.md` line 22 documents `MAJOR.MINOR.PATCH`
  only, so the SDK side violates the written contract.

An author validating with the SDK CLI and a host preflighting with the harness
can therefore disagree about the same artifact before any code loads.
