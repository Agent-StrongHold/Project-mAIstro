# Epic #945 decomposition — M9-H extension developer tooling, harnesses, conformance, certification

Status: plan (dispatch lane `auto-945-945-decomposition`). First landed via PR #2578 at head
`4cbbf425fa`; every slice gap and file:line claim below was re-verified against head
`47fe63e702` on 2026-12-11 and all seven slices remain open (harness still absent from
`release.yml`'s `PUBLISH_SET`, manifest docstring reconciliation still unclosed, no
schema/format-tag drift guard, `tool` still the only family with dedicated cases, no
`mcp-gateway` gallery sample, no harness `matrix` subcommand, zero harness/certification
hits in `docs/extensions/authoring-guide.md`). This document decomposes the *remaining* work
of [EPIC M9-H](https://github.com/Agent-StrongHold/Project-mAIstro/issues/945) into 3–7
seedable slices. It does not implement anything; the only diff it introduces is this file
and `epic-945-slices.json`.

Companion machine-readable plan: [`epic-945-slices.json`](epic-945-slices.json)
(array items are exactly `{"slug","title","p"}` with `p` ∈ `P0|P1|P2|P3`).

## Why there is remaining work at all

The epic's three direct children are closed and their core deliverables landed:

- **#973 scaffold** — `maistro-ext-sdk new` emits buildable projects for all five manifest
  families (`packages/maistro-ext-sdk/src/maistro_ext_sdk/scaffold.py`, `_FAMILY_TEMPLATES` over
  the closed vocabulary tool/skill/mcp-gateway/capability-provider/renderer-plugin).
- **#974 harness** — local public-SDK host harness with shared protocol/security cases, pinned
  `tool` cases, `--with-reference`, fail-closed real backends with recorded waivers, and
  machine-readable reports (`packages/maistro-ext-harness/`).
- **#975 certification** — truthful certify/verify flow with claims-only-from-executed-checks
  semantics, strict/standard profiles, Ed25519 sealing, digest binding
  (`packages/maistro-ext-harness/src/maistro_ext_harness/certification.py`), plus the
  platform-side twin consumed as install-time trust evidence
  (`packages/maistro-core/src/maistro/extensions/certification.py`,
  `packages/maistro-core/src/maistro/cli/_extensions.py:504` via
  `certification_as_trust_claim`).
- **Out-of-tree proof** — CI runs `scaffold → build → install → test → conform → certify →
  verify` in a clean venv for every family template and for the built-in reference extension
  through the same installed tooling (`scripts/check-extension-scaffold.py`, wired as
  "Extension scaffold builds, conforms, and certifies out of tree" in
  `.github/workflows/ci.yml`).
- **Golden samples** — `extensions/reference-gallery/` ships one installable package per family
  for tool, skill, capability-provider, renderer-plugin (4 of the 5 vocabulary families).

The tracker was reopened by closeout audit because tracker closure follows the child chain;
the slices below cover acceptance gaps that the closed children did not fully discharge. Each
is grounded in current tree evidence, not scanner output.

## Slices (dependency order)

| # | slug | title | p | depends on |
|---|------|-------|---|------------|
| 1 | `publish-ext-harness` | Publish maistro-ext-harness in the release path | P1 | — |
| 2 | `manifest-schema-single-authority` | Make the SDK manifest schema the single authority | P2 | — |
| 3 | `certification-interop` | Certification report interop with install trust evidence | P2 | — |
| 4 | `family-conformance-suites` | Dedicated conformance suites per extension family | P2 | 1 |
| 5 | `gallery-family-completeness` | Golden sample for the mcp-gateway family | P3 | 4 |
| 6 | `compatibility-matrix-runner` | Harness compatibility-matrix mode over contract majors | P2 | 2, 4 |
| 7 | `ext-dev-docs-ci-recipe` | Third-party CI recipe and author-flow docs | P3 | 1, 3 |

Slices 1–3 are independent of each other and can land in any order or in parallel.

### 1. `publish-ext-harness` (P1)

**Gap.** The release publish set is
`maistro-core maistro-canvas maistro-evolve maistro-rsi maistro-bootstrap maistro-ext-sdk`
(`.github/workflows/release.yml:271`) — `maistro-ext-harness` is not published, and the
harness's own README records this under "Reconciliations": "the harness is not yet in
`release.yml`'s publish set". A third party cannot `pip install maistro-ext-harness`; the
only route today is building the wheel out of the monorepo, which contradicts the epic
acceptance criterion "conformance suites are reusable by third-party CI" as a *self-service*
flow.

**Scope.** Add `maistro-ext-harness` to the release publish set (wheel + sdist, twine check,
clean-install-under-declared-deps gate it already applies per package); confirm versioning
and attestations follow the existing release contract; keep `maistro-ext-sdk` in the set.
No harness runtime-dependency changes (it stays standard-library only, signing stays an
opt-in extra).

**Acceptance.**
- The release workflow builds, twine-checks, and clean-installs both extension author
  distributions (`maistro-ext-sdk`, `maistro-ext-harness`).
- From the published artifacts alone (no repo clone), `maistro-ext-harness run` executes a
  conformance suite over an out-of-tree project — the `check-extension-scaffold.py` fixture
  remains the in-repo proof and gains a published-artifact parity note.
- The harness README's publication reconciliation is removed or rewritten to the landed
  state.

### 2. `manifest-schema-single-authority` (P2)

**Gap.** The harness ships its own statement of the `extension.json` contract
(`packages/maistro-ext-harness/src/maistro_ext_harness/manifest.py`), whose docstring records
the reconciliation: the normative schema is `maistro-ext-sdk` (#949), and "When the SDK
lands, this module becomes its delegation point, not a second schema authority." The SDK has
long since landed and is published, but the harness still validates manifests from its own
parser and no drift guard pins the two statements together. A schema change in the SDK could
silently diverge from what third-party CI actually enforces.

**Scope.** Resolve the recorded reconciliation without breaking the harness's zero-dependency
runtime (the SDK's only runtime dep is pydantic, so literal import delegation is not
available): keep the stdlib parser as the fast path, and add a CI drift guard that validates
the harness parser against the SDK-emitted JSON Schema (`maistro-ext-sdk schema`) for
representative accept/reject fixtures, both directions, plus version-tag equality
(`SUPPORTED_CONTRACT_MAJORS`, `CONTRACT_VERSION` sourced once or drift-guarded). Alternatively
implement direct delegation if a dependency-free mechanism is found; either way the docstring
reconciliation is closed, not restated.

**Acceptance.**
- One normative manifest authority is documented and enforced: a manifest accepted by one
  statement and rejected by the other fails CI.
- The harness still rejects a bad manifest before any extension code executes.
- The harness runtime dependency set stays empty (default install).

### 3. `certification-interop` (P2)

**Gap.** Two certification implementations exist. The harness emits a dict-shaped report
(`certification_schema`, `tooling`, `checks`, `claims`, `not_proven`;
`packages/maistro-ext-harness/src/maistro_ext_harness/certification.py:112`). The platform
consumes a different, dataclass-shaped report (`format_version`, `required_checks`,
`results`, `refusals`; `packages/maistro-core/src/maistro/extensions/certification.py:344`)
via `maistro extensions` and `certification_as_trust_claim`
(`packages/maistro-core/src/maistro/cli/_extensions.py:504`). Both trees duplicate the same
format tags (`maistro-extension-certification:v1` appears as a literal in the harness signing
payload and as `CERTIFICATION_FORMAT` in core) with no cross-package drift guard. As it
stands, a certification produced by the out-of-tree tool an extension author actually uses is
not the document the install lifecycle consumes; install consumes core-produced reports only.

**Scope.** Make one truthful certification story end to end: either the install lifecycle
accepts harness-produced reports as trust evidence (format alignment or a documented,
drift-guarded translation into `TrustClaim`), or the report formats are explicitly declared
distinct artifacts with distinct format tags and the platform documents which one install
weighs. Either resolution must include a shared-or-guarded constant for the certification and
seal format tags so the two implementations cannot silently drift.

**Acceptance.**
- A certification document produced by the out-of-tree `certify` flow is either consumable by
  the install lifecycle as evidence (never authorization) or its distinctness is pinned by
  test and docs.
- The certification/seal format tags exist once (or a CI guard fails when the two trees
  disagree).
- Truthfulness semantics are unchanged: claims only from executed, passing checks;
  `not_proven` names everything else; platform certification is never claimed by a local run.

### 4. `family-conformance-suites` (P2)

**Gap.** The harness registers dedicated extra cases for `tool` only
(`packages/maistro-ext-harness/src/maistro_ext_harness/families.py:168` — `_ensure_builtins`
registers `tool_cases()` for `tool` and empty extras for the other families in
`FAMILIES`: skill, mcp-gateway, capability-provider, renderer-plugin;
`packages/maistro-ext-harness/src/maistro_ext_harness/contract.py:59`). The `register_family`
plug-in mechanism exists precisely so families can add suites, but four of the five
vocabulary families currently run the shared suite only. Epic scope names "protocol
conformance suites by extension family".

**Scope.** Add family-specific conformance cases per family through `register_family`:
skill (declaration + dependency-aware cases exercising the resolution surface the family is
for), mcp-gateway (transport-neutral gateway contract cases), capability-provider (adapter
data-contract and normalization cases mirroring `run_adapter_conformance` semantics),
renderer-plugin (display-projection and binding-allowlist cases). Every family case must run
identically against the matching `extensions/reference-gallery/` package and an out-of-tree
scaffolded project of the same family; extend `scripts/check-extension-scaffold.py` so each
family round trip runs its family suite.

**Acceptance.**
- Every family in the closed vocabulary has cases beyond the shared suite, discoverable via
  `maistro-ext-harness run --family <f>`.
- The same family suite passes for the built-in/gallery sample and an external-style
  scaffolded implementation (epic acceptance: "built-in reference extensions and
  external-style samples use the same tooling").
- Reports name family, cases executed/skipped, and contract version as today.

### 5. `gallery-family-completeness` (P3)

**Gap.** `extensions/reference-gallery/packages/` covers tool, skill, capability-provider,
renderer-plugin. There is no `mcp-gateway` golden sample anywhere (gallery README's family
table; vocabulary in the harness contract).

**Scope.** Add a `gallery-mcp-gateway` package to the gallery (install manifest +
SDK discovery manifest + entrypoint + tests), included in `tools/publish.py`, the gallery
namespace policy, and the `tests/test_reference_gallery.py` identity/agreement pins; it
passes its own family suite from slice 4.

**Acceptance.**
- Every family in the manifest vocabulary has a golden sample; the gallery publish workflow
  builds, binds, and signs it deterministically like the others.
- The new sample conforms through the same installed harness (no special-casing).

### 6. `compatibility-matrix-runner` (P2)

**Gap.** Epic scope lists "compatibility matrix testing" and acceptance requires
"compatibility failures are actionable before install". The host side has the upgrade
preflight matrix (`packages/maistro-core/src/maistro/extensions/preflight.py:421`, M9-C3),
and the SDK/harness pin exactly-one-supported-major per manifest — but the *tooling* has no
mode that exercises an extension across the supported contract majors or produces a
per-cell (extension version × contract major) verdict before anyone attempts an install.

**Scope.** Add a matrix mode to the harness (e.g. `maistro-ext-harness matrix`): run the
extension's conformance once per supported contract major, sourced from a single
drift-guarded `SUPPORTED_CONTRACT_MAJORS` constant shared with the SDK and core compat layer;
emit one machine-readable report with a cell per major (pass/fail/skipped + reason), and an
actionable human summary naming the exact failing cell, the observed vs. supported contract,
and the fix (re-pin, upgrade SDK, or drop the major). Keep fail-closed semantics: a cell that
cannot execute is not a pass.

**Acceptance.**
- An extension author can, in their own CI, produce a compatibility matrix over every
  contract major the platform supports, from published wheels only.
- Matrix failures are actionable: each failing cell names extension version, contract major,
  and the concrete reason/fix.
- The supported-major constant cannot drift between SDK, harness, and core (guard or single
  source).

### 7. `ext-dev-docs-ci-recipe` (P3)

**Gap.** `docs/extensions/authoring-guide.md` never mentions the harness, conformance, or
certification (zero hits for harness/certif/conform), and there is no third-party CI recipe
page under `docs/extensions/`. The harness README covers the flow, but the repo's developer
documentation — the entry point an external author actually reads — stops at build/validate.
Epic scope names "golden sample extensions and docs".

**Scope.** Extend `docs/extensions/` with the full author flow — `new → test → validate →
conform → package → sign → verify` — using published wheels from slices 1/3, including a
copy-paste third-party CI recipe (GitHub Actions or equivalent), the local-result-vs-platform-
certification boundary, and pointers to the reference gallery as copy-from templates.

**Acceptance.**
- An author following only `docs/extensions/` can scaffold, conform, certify, and wire CI
  without reading harness/package source.
- Docs state explicitly that local harness results are not platform certification, and that
  certification is install-time evidence, never authorization.
- `scripts/check-doc-links.py` passes for the new/changed pages.

## Epic acceptance cross-map

| Epic acceptance criterion | Proven by |
|---|---|
| `new → test → validate → package → sign` works without cloning MAIstro core | Landed (`scripts/check-extension-scaffold.py` in CI); slice 1 removes the build-from-source caveat; slice 7 documents it |
| Conformance suites reusable by third-party CI | Landed mechanically, blocked practically by harness publication → slice 1; family completeness → slice 4 |
| Certification report records SDK/extension versions, capabilities, failures | Landed (harness + core reports); slice 3 aligns the two report worlds |
| Certification cannot claim properties it did not execute | Landed (claims/not_proven semantics); slice 3 preserves it across both implementations |
| Built-in reference and external-style samples use the same tooling | Landed for four families (CI fixture + gallery); slices 4/5 extend it to every family |
| Compatibility failures actionable before install | Partially landed (host preflight, strict manifest pinning); slice 6 adds the tooling-side matrix |
| Golden sample extensions and docs | Partially landed (gallery 4/5 families, package READMEs); slices 5/7 complete them |

## Assumptions and ambiguities (recorded, not hidden)

- The native sub-issues API returned an empty list in the dispatch capture; the three
  children (#973, #974, #975) were taken from the epic body's "Direct children" checklist.
  All three read closed in the same capture, while the epic itself is open — consistent with
  the recorded audit rule that a tracker closes only with its child chain; the slices here
  cover residual acceptance gaps rather than re-implementing the children.
- Priorities are slice-local ordering for backlog seeding, not a re-grading of the epic's
  own `priority:P3` label.
- No product code is changed by this lane; any slice that lands later is governed by the
  repo's normal gates (quality ledgers, suite inventory, CI fixtures).
