# Epic #942 decomposition — M9-E third-party providers, connectors, tools, and Skills through shared extension contracts

Status: plan (dispatch lane `auto-942-942-decomposition`, head `4cbbf425fa`). This document
decomposes the *remaining* work of [EPIC M9-E](https://github.com/Agent-StrongHold/Project-mAIstro/issues/942)
into 3–7 seedable slices. It does not implement anything; the only diff it introduces is this
file and `epic-942-slices.json`.

Companion machine-readable plan: [`epic-942-slices.json`](epic-942-slices.json)
(array items are exactly `{"slug","title","p"}` with `p` ∈ `P0|P1|P2|P3`).

## Why there is remaining work at all

All four direct children are closed and their core deliverables landed:

- **#961 provider adapter SDK** — `maistro.capabilities.provider_adapters`
  (`packages/maistro-core/src/maistro/capabilities/provider_adapters.py`): declarative
  `ProviderAdapterSpec` + `ProviderAdapter` normalization protocol, one registration seam
  (`register_adapter_models`) into the canonical ADR-079 registry, single-egress transport
  through the approved gateway, secrets-by-declaration with a no-secret-surface rule, pinned
  error taxonomy aligned with the canonical resilience classifier, and
  `run_adapter_conformance` executed at registration
  ([ADR-105](../adr/ADR-105-provider-adapter-sdk.md), Accepted;
  [SPEC-284](../specs/SPEC-284-provider-adapter-sdk.md)).
- **#963 connector/source SDK** — `maistro.connectors`
  (`packages/maistro-core/src/maistro/connectors/`): `ConnectorSource` driven only by the
  host `SyncEngine`, provenance stamped on every ingested `SourceRecord`, per-page
  `(workspace_id, connector_id, config_id)`-addressed checkpoints, explicit
  tombstones/dedup, `ConnectorScopeError` enforcement of declared Workspaces and secrets,
  and `run_connector_conformance` ([ADR-100526-be49](../adr/ADR-100526-be49-connector-source-sdk.md)).
- **#964 tool/Skill contracts** — `maistro.extensions.tool_skill`
  (`packages/maistro-core/src/maistro/extensions/tool_skill/`): contracts parsed from
  installed artifact bytes, host-validated effect/reversibility classification, canonical
  Invocation execution with run/node_run/attempt/workspace/actor attribution, allowlist
  policy, Skill composition over canonical tools with `composition_denials`, and the shared
  `run_conformance` battery ([docs/extensions/tool-skill-contracts.md](../extensions/tool-skill-contracts.md)).
- **#965 shared conformance** — the three platform-side suites above plus the published
  harness (`packages/maistro-ext-harness/`) whose reports name the exact contract version
  and harness version, with a backend registry and recorded waivers.
- **Epic install-independence acceptance** — merged via #2086:
  `packages/maistro-core/tests/extensions/test_m9e_family_install.py` installs an
  external-style provider (`acme.inference`), connector (`acme.repo_feed`), and tool
  (`acme.notary`) through the one governed `ExtensionInstallService` path as artifact bytes,
  each registering through its family seam, plus scope/secret refusals, identity-pin teeth,
  registration isolation, and the identical-suite built-in/external proof.

The epic remains open because its acceptance contract is written against *third-party
reachability*, and several of those properties are currently proven only in-repo or only on
the `tool` family. Each gap below is grounded in current tree evidence:

1. The harness's own family registry states the intent but not the delivery:
   `packages/maistro-ext-harness/src/maistro_ext_harness/families.py` (module docstring)
   says the family-specific cases for the SDK families "are the corresponding SDK slices'
   conformance suites (connector/source M9-E2, provider/tool shared runs M9-E4) and plug in
   through `register_family`" — yet no production module registers those plug-ins
   (`register_family` appears only in harness self-tests), and only the `tool` family has
   pinned harness cases. A third party cannot conform a provider-adapter or connector
   package with the published harness.
2. The three platform-side conformance reports carry no provenance:
   `AdapterConformanceReport` is `adapter_id` + checks
   (`provider_adapters.py:740`), `run_connector_conformance` returns a bare
   `tuple[str, ...]` of violations (`connectors/conformance.py:266-275`), and the tool
   `ConformanceReport` is `subject` + results
   (`extensions/tool_skill/conformance.py:59`). None records the tested contract version or
   backend, which the epic's #965 acceptance ("conformance reports exact tested
   contract/version and backend") requires. The harness report schema already shows the
   shape (`packages/maistro-ext-harness/src/maistro_ext_harness/report.py`: `harness_version`,
   `contract_version`, `supported_contract_majors`, `backend_waivers`).
3. No real-backend leg exists in any M9-E suite (grep for real-backend/waiver across the
   three conformance modules returns nothing), while #965's scope and acceptance require
   "optional real-backend test legs where mocks would not prove the property" and
   "skipped required real-backend legs are fatal rather than passing".
4. The SDK scaffold still emits placeholder objects for the families the SDK slices have
   since landed: `packages/maistro-ext-sdk/src/maistro_ext_sdk/scaffold.py` blurbs say the
   pinned skill/gateway/provider protocols "arrive with the ... SDK slice" (lines 173, 184,
   195) — those slices have arrived, and no template generates a provider-adapter or
   connector-source package against the real SDKs.
5. The epic's install-independence proof runs only as in-repo pytest;
   `scripts/check-extension-scaffold.py` proves the out-of-tree lifecycle in CI for the
   harness families (`FAMILIES` at line 67: tool, skill, mcp-gateway,
   capability-provider, renderer-plugin) but there is no clean-environment CI leg that
   installs an external-style provider/connector/tool package through
   `ExtensionInstallService` from artifact bytes.
6. Authoring docs do not yet cover the three SDKs as author surfaces:
   [docs/extensions/authoring-guide.md](../extensions/authoring-guide.md) covers the
   manifest/lifecycle generally and SPEC-284 documents the provider contract, but there is
   no connector or provider-adapter authoring walkthrough, and
   [ADR-100526-be49](../adr/ADR-100526-be49-connector-source-sdk.md) is still `Proposed`
   while the connector SDK it documents is merged and tested.

## Slices (dependency order)

| # | slug | title | p | depends on |
|---|------|-------|---|------------|
| 1 | `conformance-report-provenance` | Contract version and backend identity on the M9-E conformance reports | P2 | — |
| 2 | `harness-family-plugins-m9e` | Harness family plug-ins for the provider, connector, and tool/Skill suites | P1 | 1 |
| 3 | `real-backend-conformance-legs` | Fail-closed real-backend legs in the shared M9-E suites | P2 | 1, 2 |
| 4 | `scaffold-m9e-sdk-templates` | Scaffold templates bound to the landed provider/connector/tool-Skill SDKs | P2 | — |
| 5 | `out-of-tree-install-proof` | CI proof: external-style M9-E packages install and conform from artifact bytes | P1 | 2, 4 |
| 6 | `sdk-authoring-docs-adr-closeout` | Authoring docs for the three SDKs and connector ADR closeout | P3 | 4, 5 |

Slices 1 and 4 are independent of each other and can land in parallel. Slice 2 builds on 1
(harness cases assert on the platform reports' provenance fields); slice 3 needs both the
provenance fields (what backend was tested) and the harness plug-ins (where a real backend
leg plugs in); slice 5 composes 2 and 4 into the CI flow; slice 6 documents the landed
flows.

### 1. `conformance-report-provenance` (P2)

**Gap.** #965's acceptance says "conformance reports exact tested contract/version and
backend". The harness report does this; the three platform-side suites a third party
actually imports (`run_adapter_conformance`, `run_connector_conformance`,
`tool_skill.run_conformance`) do not: their reports identify the subject but not which
contract version the checks enforce nor any backend identity. A conformance pass today
cannot answer "tested against what contract?".

**Scope.** Add provenance fields to the three report types — a frozen contract-version
constant per SDK (declared once, exported, consumed by the report), plus an optional
backend descriptor (identifier + version) that real-backend legs populate and mock runs
leave explicit (`backend: "mock"` or `None` with the suite stating the default). Keep
reports deterministic (byte-stable for identical inputs), keep existing fields and
check names unchanged, and update the suites' docstrings that promise the contract.
`quality/` ledgers are not touched; no behavior change beyond the added fields.

**Acceptance.**
- Each of the three reports records the SDK contract version it enforces and the backend
  the run exercised (explicit for mock runs).
- Existing consumers (registration-time conformance refusal, family-install tests) pass
  unchanged apart from asserting the new fields.
- A test pins that the reported contract version matches the SDK's declared constant, so
  the report cannot drift from the contract.

### 2. `harness-family-plugins-m9e` (P1)

**Gap.** The published harness (the third-party-facing conformance runner, #974) pins
cases only for the `tool` family
(`packages/maistro-ext-harness/src/maistro_ext_harness/families.py`: "the one family whose
entrypoint protocol is pinned by the merged contract") and its docstring delegates the
provider/connector suites to future `register_family` plug-ins that no production module
ships. #965's acceptance "each supported external provider/connector/tool family runs a
shared conformance suite" is met by the platform-side suites in-repo, but not by the
self-service harness a third party installs.

**Scope.** Ship family plug-ins that bridge the platform-side suites into harness cases:
provider-adapter cases wrapping `run_adapter_conformance` over the package's declared
adapter, connector-source cases wrapping `run_connector_conformance` (with the harness
supplying the in-memory reference ingest/checkpoint stores and a minimal secret
authority), and tool/Skill cases wrapping `tool_skill.run_conformance` for the installed
family contract. Registration goes through the existing `register_family` seam without
engine changes; plug-ins live with the harness (or the SDK) as public, importable modules
so out-of-tree projects register them the documented way.

**Acceptance.**
- `maistro-ext-harness run` over a scaffolded external-style provider, connector, and
  tool/Skill package executes the family's platform-side suite cases inside a harness
  report (machine-readable, case records present).
- The shared harness protocol/security cases still run for these families alongside the
  family-specific ones.
- A lying package (conformance-failing adapter/connector) produces failing case records,
  not a harness crash.

### 3. `real-backend-conformance-legs` (P2)

**Gap.** None of the three M9-E suites has a real-backend leg
(#965 scope: "optional real-backend test legs where mocks would not prove the property";
acceptance: "skipped required real-backend legs are fatal rather than passing"). Today a
conformance claim rests entirely on in-process doubles, and a skipped backend leg has no
way to be fatal.

**Scope.** Add opt-in real-backend legs where mocks cannot prove the property: the
provider egress leg drives an adapter through the real OpenAI-compatible gateway transport
against a live endpoint (the compose LiteLLM service is the in-repo reference backend) and
asserts canonical error/usage mapping on real responses; the connector leg runs a sync
against a real HTTP feed fixture; the tool leg executes through the real Invocation seam
under a real effect context. Skips of a *required* leg fail the run unless a waiver is
recorded; waivers name the backend and reason and surface in the report (reusing the
harness's existing `required_backend`/`backend_waivers` semantics so the two report
families agree). Mock-only runs remain the default for unit suites; the fatal semantics
bind to conformance *claims*, not to every unit test.

**Acceptance.**
- Each family's suite has at least one real-backend leg that mocks cannot substitute, and
  its report names the backend it exercised (slice 1 fields).
- A required-leg skip without a recorded waiver fails the suite; with a waiver it passes
  and the report carries the waiver.
- Plaintext secret material and undeclared direct egress still fail the suites (the
  existing negative checks keep passing against the real legs).

### 4. `scaffold-m9e-sdk-templates` (P2)

**Gap.** `packages/maistro-ext-sdk/src/maistro_ext_sdk/scaffold.py` still emits
placeholder entrypoint objects for families whose SDK slices have since landed: the
`skill` blurb says the pinned skill protocol "arrives with the skill SDK" (line 173), the
`mcp-gateway` blurb likewise (line 184), and `capability-provider` waits for "the provider
SDK slice" (line 195) — all shipped. There is also no template that scaffolds a
provider-adapter or connector-source package against the real `maistro` SDKs, so the
epic's families cannot be started from the scaffold at all.

**Scope.** Rewrite the affected templates to emit entrypoint objects implementing the
landed protocols (`ConformantTool`/`SkillEntrypoint`-shaped skill objects,
`ProviderAdapter`/`ProviderAdapterSpec`, `ConnectorSource`), add provider-adapter and
connector-source templates bound to the real SDKs, and keep the closed manifest vocabulary
closed (new templates must respect the manifest family vocabulary or extend it through the
SDK's own contract module, not by inventing families). The scaffold self-test and
`check-extension-scaffold.py` keep passing for every family.

**Acceptance.**
- Every scaffolded family template produces a package whose entrypoint object is accepted
  by the corresponding platform-side SDK/conformance suite (not merely inspectable data).
- New provider-adapter and connector-source templates exist; `maistro-ext-sdk new` lists
  them; each scaffold passes its family's conformance suite in a fresh venv.
- No template instructs secret material into package config (declaration-only, per the
  canonical secret authority rule).

### 5. `out-of-tree-install-proof` (P1)

**Gap.** The epic's headline acceptance — "one external-style provider, connector and
tool/Skill package can be installed independently" — is proven by
`packages/maistro-core/tests/extensions/test_m9e_family_install.py` as in-repo pytest.
The out-of-tree CI proof (`scripts/check-extension-scaffold.py`, wired into
`.github/workflows/ci.yml`) covers only the harness families; no clean-environment CI leg
walks an external-style M9-E package from artifact bytes through
`ExtensionInstallService` inspect → authorize → install → register → conform → execute.
A regression in the governed-install path for these families would not be caught by CI.

**Scope.** Extend the out-of-tree proof (a new script or a new mode of
`check-extension-scaffold.py`) to install the three M9-E family packages in fresh venvs
from built wheels/artifacts, register them through their family seams, run the family
conformance suites (slice 2 plug-ins), and execute one canonical-path effect per family
(provider model registration, connector sync with provenance, tool invocation through the
Invocation seam). Wire it into CI next to the existing extension gate; keep runtime bounded
(standard-library-only where the harness already manages it).

**Acceptance.**
- CI executes the M9-E out-of-tree install proof for all three families and fails on any
  install/registration/conformance/execution regression.
- The proof loads installed artifact bytes only (no source-tree import), mirroring
  `test_m9e_family_install.py`'s discipline in a clean environment.
- The epic acceptance criterion "installed independently" holds with published-artifact
  parity, not just in-repo tests.

### 6. `sdk-authoring-docs-adr-closeout` (P3)

**Gap.** [docs/extensions/authoring-guide.md](../extensions/authoring-guide.md) covers the
manifest/lifecycle but not the three M9-E SDKs as author surfaces; SPEC-284 documents the
provider contract at spec level without an author walkthrough; there is no connector
authoring doc; and [ADR-100526-be49](../adr/ADR-100526-be49-connector-source-sdk.md) — the
decision record for the merged, tested connector SDK — still carries `status: Proposed`
while [ADR-105](../adr/ADR-105-provider-adapter-sdk.md) (its provider twin) is Accepted.
Third-party authors must reverse-engineer the SDKs from docstrings and tests.

**Scope.** Add authoring-guide chapters (or companion pages) for provider adapters,
connector sources, and tools/Skills: the minimal package, the declaration of
auth/secret references and network/effect requirements, registration, conformance (with
the harness plug-ins from slice 2), and install through the governed lifecycle. Promote
ADR-100526-be49 to Accepted with the implementation evidence recorded (or supersede it if
the landed code diverged — reconcile the ADR text against `maistro.connectors` first). No
product code changes beyond doc-adjacent exports the docs reference.

**Acceptance.**
- An author can build, conform, and install one package per M9-E family following the docs
  alone, with every documented command matching a wired CI or test flow.
- ADR-100526-be49 is Accepted (or explicitly superseded) with status history updated, and
  the ADR index stays green.
- Doc gates (doc links, ADR index, backlog consistency) pass with the new pages.
