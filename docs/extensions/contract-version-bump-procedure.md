# Extension contract version — bump procedure

The extension contract version is **one contract stated three times**: the
manifest schema, the authority vocabulary, and the contract-range grammar an
extension codes against. It versions on its own semantic axis, never from a
package version — that policy is
[ADR-100526-9c55](../adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md).
This page is the operational half: who bumps which literal, in which order,
what else moves with a bump, and which test refuses a bump that was not
carried through all three statements.

| Party | File | Constant | What it decides |
|---|---|---|---|
| SDK (author side) | `packages/maistro-ext-sdk/src/maistro_ext_sdk/contract.py` | `EXTENSION_CONTRACT_VERSION` | what a manifest is validated against at authoring time; the scaffold's default `contract` range; the published JSON Schema `$id` (`…-v<major>.json`) |
| Host | `packages/maistro-core/src/maistro/extensions/compat.py` | `CONTRACT_VERSION` | what a running MAIstro negotiates an installed extension's `contract` range against (`maistro.extensions.compat.negotiate`) |
| Harness | `packages/maistro-ext-harness/src/maistro_ext_harness/contract.py` | `CONTRACT_VERSION` | the contract major the conformance harness enforces before certification |

The SDK also spells the same value as `CONTRACT_VERSION`; it is an **alias**
(`CONTRACT_VERSION = EXTENSION_CONTRACT_VERSION`), not a fourth literal, and
the guard keeps it that way.

## The rule

**The three literals are equal, exactly — not "same major", not "close
enough".** They move together, in one change.

Why exact equality rather than a looser "same major" rule:

- A host left behind on a minor bump refuses the manifests the SDK just
  started writing. A manifest that uses a field introduced in 1.1 declares
  `>=1.1.0,<2.0.0`; against a host still stating 1.0.0 that is a
  `same-major floor this host does not implement` incompatibility — the
  SDK's own scaffold would produce manifests the product rejects.
- A harness left behind certifies against a schema the SDK no longer
  publishes, so a certification report names a contract the install
  lifecycle cannot reconcile with the host's negotiation.
- A patch that disagrees is still a disagreement: the contract version is
  what rejection and certification messages *name*, and two names for one
  contract is the ambiguity the version exists to remove.

If a future change genuinely needs the parties to move independently (a host
that deliberately supports several minors at once, say), that is a **policy
change**: write the ADR that supersedes the lockstep rule, then change the
guard's policy in the same change. Never let a drift slip past the guard — a
guard that can be walked around is not one.

## The procedure

Do all of this in **one change** (one PR). The guard compares the literals
as they are in the tree, so an intermediate commit that moves only one of
them fails CI on its own.

### 1. Decide the bump class

Per [ADR-100526-9c55](../adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md)
and the [manifest reference](manifest-reference.md#contract-versioning-and-deprecation):

- **Major** — a breaking change: a manifest field removed or redefined, an
  authority name whose meaning changes, a change to the range grammar. Lands
  behind a supported-majors gate, never as a silent reinterpretation of old
  documents. A major bump gets its own ADR.
- **Minor** — additive with defaults: a new optional field, a new capability
  or feature name, a new family. Old manifests keep validating.
- **Patch** — the contract's text or error wording changes with no change to
  what a manifest may say. Rare; do not use it to "version" implementation
  fixes that do not touch the contract.

### 2. Bump the SDK literal first

`EXTENSION_CONTRACT_VERSION` in
`packages/maistro-ext-sdk/src/maistro_ext_sdk/contract.py`. The short spelling
`CONTRACT_VERSION` follows automatically — leave it as the alias it is. For a
**major**, also extend `SUPPORTED_CONTRACT_MAJORS` in that module (to
`(1, 2)` if 1.x manifests must keep validating, to `(2,)` if they must not)
and add the corresponding rows to `HOST_FEATURES` / feature `since` versions
in the host module as the new vocabulary requires.

### 3. Bump the host literal

`CONTRACT_VERSION` in `packages/maistro-core/src/maistro/extensions/compat.py`.
For a **major**, extend `SUPPORTED_CONTRACT_MAJORS` there to the same set as
the SDK's — the host's supported majors and the SDK's supported majors are two
statements of one fact, and `HostContractMetadata.current()` reads this one.

Then update the host suite's value pin, which is deliberately explicit:
`packages/maistro-core/tests/extensions/test_compat.py::test_host_contract_version_is_independent_of_any_package_or_app_version`
asserts the literal's value. A pin that moves only when you edit it is the
point — it makes the bump show up in the diff of the suite that proves the
policy.

### 4. Bump the harness literal

`CONTRACT_VERSION` in `packages/maistro-ext-harness/src/maistro_ext_harness/contract.py`.
For a **major**, extend its `SUPPORTED_CONTRACT_MAJORS` to the same set. The
harness is stdlib-only and may not import the SDK, so this literal cannot be
derived — it is the harness's own statement, and it is the third party the
guard holds together.

### 5. Move whatever else pins the old version

- For a **major**: every in-repo manifest that pins the old ceiling —
  `extensions/reference-greeter/extension.json` and the four
  `extensions/reference-gallery/packages/*/extension.json` files all declare
  `>=1.0.0,<2.0.0` today — and the worked examples in
  [manifest reference](manifest-reference.md#contract-versioning-and-deprecation)
  and [authoring guide](authoring-guide.md). The reference extension's own
  tests assert its range pins exactly one major; the isolation fixture
  (`scripts/check-reference-extension.py`) runs them from a clean venv.
- The published JSON Schema `$id` (`extension-manifest-v<major>.json`) and the
  scaffold's default `contract` range derive from the SDK literal; nothing to
  edit, but `uv run pytest packages/maistro-ext-sdk/tests` proves they moved.
- The `maistro extension-conformance` contract version in
  `packages/maistro-core/src/maistro/conformance/contract.py` is a
  **different** contract (the shared family check suite, `CONTRACT_ID =
  "maistro.extension-conformance"`). It does not move with this one.

### 6. Run the evidence

```bash
# The guard (fast; fails naming file:line of every disagreeing literal)
uv run pytest packages/maistro-ext-harness/tests/test_contract_version_drift.py
# The three suites that must stay green
uv run pytest packages/maistro-ext-sdk/tests
uv run pytest packages/maistro-core/tests/extensions
uv run pytest packages/maistro-ext-harness/tests
# The physical gates (scaffold → build → conform → certify → sign → verify)
uv run python scripts/check-extension-imports.py
uv run python scripts/check-reference-extension.py
uv run python scripts/check-extension-scaffold.py
```

### 7. Record it

Link ADR-100526-9c55 in the PR (`Refs #938` for the slice; never close the
epic from a bump). A major bump carries its own ADR under `docs/adr/` and a
row in `docs/adr/ADR-INDEX.md`. Release notes name the new contract version
and the migration path for any removed vocabulary.

## What the guard checks

`packages/maistro-ext-harness/tests/test_contract_version_drift.py`
(the harness suite is the natural home: it is the one suite that already
anchors the repository's shipped extension artifacts, and it runs with the
product installed but not the SDK, which is exactly why the scan is static).

| Check | Fails when |
|---|---|
| the three literals agree | any two differ — the odd statement(s) are named with `file:line`, the other values, and the party |
| each statement is one unconditional string literal | the constant is missing, bound twice, nested in a conditional, derived, or an alias to another name |
| the SDK short spelling stays an alias | `CONTRACT_VERSION` in the SDK becomes its own literal (the SDK could split from itself unseen) |
| no fourth literal hides in the three trees | any module under the SDK, `maistro/extensions/`, or the harness binds a string to a `*CONTRACT_VERSION*` name other than the three above |
| the procedure names its guard | this file stops naming the test, a literal's file, or its constant |
| the scanned file is the file Python executes | the module Python imports is not the file that was scanned (a stale install, a moved file) |
| negative controls | the comparison passes a coordinated bump, and reports the drifted party — and only that party when the other two agree — for one-sided, laggard, and three-way splits |

To see the guard fail on purpose, bump one literal (say the harness's `CONTRACT_VERSION` to
`"1.0.1"`) and run it: the failure names the harness's `contract.py` and the
line, the value, the two statements it disagrees with, and this page. Revert
the edit — the guard is doing its job.
