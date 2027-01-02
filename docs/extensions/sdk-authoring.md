# SDK authoring: providers, connectors, and tools/Skills (M9-E)

The [authoring guide](authoring-guide.md) covers what every extension package
shares: the manifest, the closed authority vocabulary, the governed install
lifecycle, and the clean-environment build. This page is the per-family
walkthrough for the three M9-E SDKs — the surfaces a third-party author
implements to add model providers, data connectors, or tools and Skills
**without any core edit**:

| Family | SDK surface | Decision record | Shared conformance |
|--------|-------------|-----------------|--------------------|
| model providers | `maistro.capabilities.provider_adapters` | [ADR-105](../adr/ADR-105-provider-adapter-sdk.md), [SPEC-284](../specs/SPEC-284-provider-adapter-sdk.md) | `run_adapter_conformance` |
| data connectors | `maistro.connectors` | [ADR-100526-be49](../adr/ADR-100526-be49-connector-source-sdk.md) | `run_connector_conformance` |
| tools and Skills | `maistro.extensions.tool_skill` | [Tool and Skill contracts](tool-skill-contracts.md) | `run_conformance` |

The worked proof that all three families install, conform, register, and
execute through the canonical seams is
`packages/maistro-core/tests/extensions/test_m9e_family_install.py` — the
external-style packages (`acme.inference`, `acme.repo_feed`, `acme.notary`)
below are lifted from it, so every snippet in this page matches a wired test
flow:

```bash
uv run pytest packages/maistro-core/tests/extensions/test_m9e_family_install.py -q
```

## The rules every M9-E package shares

- **No core edits.** Registration goes through one seam per family; nothing
  under `packages/maistro-core/src/maistro` is edited, patched, or
  monkey-patched. Each SDK exports its whole integration surface from one
  module (`from maistro.connectors import ...`), and underscore-prefixed
  modules are private even inside it.
- **Secrets are declared, never carried.** A package declares *references*
  (`credential_ref`, `SecretRef`, manifest `secrets`); the physical material
  is provisioned by operator configuration through the canonical secret
  authority. A manifest or spec that arrives with credential material in it
  is refused, not redacted.
- **Authority is declared, then enforced by the host.** You declare the
  Workspaces, capabilities, effects, and network you need; the host grants
  exactly that and refuses the rest. The host's classification is computed
  from the union of your declarations, never from your self-description.
- **Conformance is shared.** The same suite the built-in implementations pass
  is the suite your package passes — at registration time, from the operator
  CLI, and inside the install proof. A nonconforming package is refused at
  the gate, not at 3 a.m. inside a Run.

---

## 1. Provider adapters (M9-E1)

A provider package teaches the canonical router about new models. It
implements one protocol and registers through one seam
([ADR-105](../adr/ADR-105-provider-adapter-sdk.md)):

- **Declare** a frozen `ProviderAdapterSpec`: identity (`adapter_id`,
  `display_name`), the endpoint root (`base_url` — guarded by the outbound
  policy seam), auth *style* (`auth_style`/`auth_header_name`), the
  credential *reference* (`credential_provider`, `credential_ref`), a
  timeout, and at least one `AdapterModelSpec` with cost/latency metadata.
  The spec has `extra="forbid"`: an `api_key`-shaped field fails validation
  outright — declaration-only, per the canonical secret authority rule.
- **Implement** the `ProviderAdapter` protocol: `normalize_request`,
  `normalize_response`, `usage_from`, `error_kind_for`, `health_from`.
  Every hook is data-in/data-out over canonical shapes; none of them sees a
  credential or owns a transport. For an OpenAI-compatible upstream,
  `ReferenceChatAdapter` *is* the implementation — the built-in reference
  adapter registers through the same seam your package does.
- **Register** through `register_adapter_models(catalog, registry, adapter)`
  — the one seam. Registration runs `run_adapter_conformance` and refuses a
  nonconforming adapter before any model enters canonical routing
  (`AdapterRegistrationError`). Declared models then route, authorize,
  record, and circuit-break exactly like built-in models.

```python
from maistro.capabilities.provider_adapters import (
    ProviderAdapterSpec,
    ReferenceChatAdapter,
    register_adapter_models,
    run_adapter_conformance,
)

spec = ProviderAdapterSpec.model_validate(
    {
        "adapter_id": "acme.models",
        "display_name": "Acme inference",
        "base_url": "https://api.acme.example/v1",
        "credential_provider": "acme",
        "credential_ref": "acme-primary",
        "models": (
            {
                "name": "acme-mini",
                "cost_per_1k_input": 0.1,
                "cost_per_1k_output": 0.4,
                "latency_p50_ms": 120,
                "tier": "fast",
            },
        ),
    }
)
adapter = ReferenceChatAdapter(spec)  # or your own ProviderAdapter

report = run_adapter_conformance(adapter)  # the shared suite
assert all(check.passed for check in report.checks)

# The one registration seam: models land in the canonical registry.
metadata = await register_adapter_models(catalog, registry, adapter)
```

**Secrets and wiring.** The credential is resolved per call by the scoped
credential router; the operator provisions it as *deployment configuration*
through `bootstrap_provider_adapters(config, effects, registry, catalog)`,
which reads `AgentConfig.provider_adapters` entries, registers the adapter's
models, and loads one `model.chat` Binding per entry. Authorization stays
fail-closed: an entry with no provisioned `adapter_key` loads its Binding
but every call refuses at credential acquisition. No configured adapter
authorizes itself.

**Wired flow.** `packages/maistro-core/tests/capabilities/test_provider_adapters.py`
holds the suite the reference adapter passes; registration-time conformance
refusal and the no-secret-surface rule are pinned there and in the family
install proof:

```bash
uv run pytest packages/maistro-core/tests/capabilities/test_provider_adapters.py -q
```

## 2. Connector sources (M9-E2)

A connector package feeds canonical knowledge ingestion from an external
source ([ADR-100526-be49](../adr/ADR-100526-be49-connector-source-sdk.md)).
The whole integration is one protocol, four members:

- `descriptor` — a frozen `ConnectorDescriptor`: namespaced `connector_id`
  (`vendor.feed`), an opaque `version` stamped onto every ingested record,
  declared `capabilities` (`list`/`query`/`fetch`), and declared `SecretRef`s
  — each with a `description`, because conformance refuses a declared secret
  that does not document itself.
- `list_items(ctx)` / `query_items(ctx)` / `fetch_item(ctx, external_id)` —
  pages of `SourceItem`s plus the incremental cursor to resume from. Pages
  must be deterministic functions of their cursor (a crash replays the last
  committed cursor); deletion is an explicit `deleted=True` tombstone —
  silence changes nothing.

The host `SyncEngine` is the only path from connector items to an ingest
store, and the only site that stamps provenance: every item becomes a
`SourceRecord` carrying connector id + version, source/external id, item
version, content hash, and Workspace/config scope. Checkpoints are addressed
by `(workspace_id, connector_id, config_id)` and commit only after their
page's items — restart-safe, idempotent replay. Secret resolution refuses
every name the descriptor does not declare, and an undeclared Workspace
raises `ConnectorScopeError` before your code runs. Raw upstream HTTP
failures are normalized at the engine boundary into canonical
unavailable/rate-limited errors (with parsed `Retry-After`), leaving the
checkpoint untouched.

```python
from maistro.connectors import (
    ConnectorCapability,
    ConnectorDescriptor,
    ConnectorInstance,
    ConnectorSource,
    ConnectorUnavailableError,
    MemoryCheckpointStore,
    MemoryIngestStore,
    SecretRef,
    SourceItem,
    StaticSecretAuthority,
    SyncContext,
    SyncEngine,
    SyncPage,
    run_connector_conformance,
)


class RepoFeedConnector:  # implements ConnectorSource (Protocol)
    @property
    def descriptor(self) -> ConnectorDescriptor:
        return ConnectorDescriptor(
            connector_id="acme.repo-feed",
            version="1.0.0",
            capabilities=frozenset(
                {ConnectorCapability.LIST, ConnectorCapability.QUERY, ConnectorCapability.FETCH}
            ),
            secret_refs=(SecretRef(name="ACME_TOKEN", description="Acme feed token"),),
        )

    async def list_items(self, ctx: SyncContext) -> SyncPage:
        await ctx.session.resolve_secret("ACME_TOKEN")  # declared authority only
        items = (
            SourceItem(source_id="acme", external_id="doc-1", content="...", version="v1"),
            SourceItem(source_id="acme", external_id="doc-2", content="...", version="v1"),
        )
        return SyncPage(items=items, next_cursor=None)

    async def query_items(self, ctx: SyncContext) -> SyncPage:
        return await self.list_items(ctx)  # ctx.query narrows the match

    async def fetch_item(self, ctx: SyncContext, external_id: str) -> SourceItem:
        if external_id not in {"doc-1", "doc-2"}:
            raise ConnectorUnavailableError(  # never a bare KeyError
                f"unknown item {external_id!r}"
            )
        return SourceItem(source_id="acme", external_id=external_id, content="...", version="v1")


source = RepoFeedConnector()
violations = await run_connector_conformance(source)  # shared suite; () = conformant

# Host-driven ingestion with full provenance:
engine = SyncEngine(MemoryIngestStore(), MemoryCheckpointStore())
report = await engine.run(
    source,
    ConnectorInstance(
        descriptor=source.descriptor,
        workspace_ids=frozenset({"ws-primary"}),
        secrets=StaticSecretAuthority({("ws-primary", "ACME_TOKEN"): "token-value"}),
    ),
    workspace_id="ws-primary",
    config_id="main",
)
```

**Operator surface.** Verify any connector — built-in or third-party — from
the CLI before installing it anywhere; it loads the class by module path,
runs the identical shared suite, and exits non-zero on violations. Describe
prints the declaration an installer approves:

```bash
maistro connectors verify acme_connectors.feed:RepoFeedConnector \
  --workspace ws-primary --secret ACME_TOKEN=token-value
maistro connectors describe acme_connectors.feed:RepoFeedConnector
```

**Wired flow.** `packages/maistro-core/tests/connectors/` pins the SDK
surface, checkpoints, scope/errors, and conformance teeth (including the
CLI), and the family install proof ingests through the installed artifact:

```bash
uv run pytest packages/maistro-core/tests/connectors -q
```

## 3. Tools and Skills (M9-E3)

A tool or Skill package is a governed-install extension whose contract is
parsed from installed artifact bytes; the host side that turns the contract
into enforced behavior is documented in
[Tool and Skill contracts](tool-skill-contracts.md). The author-facing
minimum:

- **The manifest is the claim.** Declare `family`, `capabilities`, `effects`,
  and `data.scopes` — the least authority that works. The host computes the
  effect *floor* from the union of your declarations and never lets a call
  claim below it. Scaffold the whole package:
  `maistro extension new my-notary --family tool --publisher you`.
- **The entrypoint stays data-only until the manifest is accepted.** A host
  loads the entrypoint module only after install; the `PLUGIN` object names
  the handler, and a state-changing handler executes through the canonical
  Invocation seam with run/node_run/attempt/workspace/actor attribution.
- **Registration reconciles the contract against the install record.**
  `ExtensionToolCatalog.register(contract, plugin, handler=...,
  granted_permissions=...)` refuses authority beyond the operator-approved
  grant (`PermissionBeyondGrant`) before any Binding can carry it.

Inspect any package's host classification before installing it:

```bash
maistro extensions contract extensions/reference-greeter/extension.json
```

The host-side registration and execution seams your package flows through
(the family install proof exercises exactly this path from installed bytes):

```python
from maistro.extensions.tool_skill import (
    ExtensionContract,
    ExtensionToolCatalog,
    PermissionBeyondGrant,
    invoke_extension_tool,
    run_conformance,
)

contract = ExtensionContract.from_manifest(manifest_json, digest=sha256_hex(manifest_bytes))

try:
    tool = catalog.register(
        contract,
        plugin,
        handler=notarize,
        granted_permissions=record.granted_permissions,  # the operator-approved grant
    )
except PermissionBeyondGrant:
    ...  # authority beyond the grant is refused, fail-closed, before any Binding

outcome = await invoke_extension_tool(
    effects,
    tool,
    binding,
    {"document_id": "doc-9"},
    run_id=run_id,
    node_run_id=node_run_id,
    attempt_id=attempt_id,
    actor_id=actor_id,
)  # one governed dispatch: Capability -> Provider -> Binding -> Invocation
```

**Wired flow.** The extension suites and the family install proof pin the
contract-parse-from-installed-bytes discipline, the grant reconciliation,
and Invocation-attributed execution:

```bash
uv run pytest packages/maistro-core/tests/extensions -q
```

## 4. Install through the governed lifecycle

Every M9-E package travels the one governed install path —
`ExtensionInstallService.inspect → authorize → install` — as **artifact
bytes**, never as source-tree imports:

1. The install envelope (`manifest_version: 1`) presents identity,
   publisher, entry points, and the exact artifact digest (`sha256` +
   `size`); inspect pins those bytes and authorizer approval covers exactly
   what was inspected.
2. Family authority declarations travel *inside* the digest-pinned artifact
   (a tool's `extension.json` contract document rides in the payload), so
   what the host classifies is exactly what was authorized.
3. Install extracts the artifact and the host builds its activation from the
   installed bytes — registration, conformance, and execution all run from
   that activation, so an install that never produced a usable activation
   cannot pass as ACTIVE.
4. Entrypoint identity is pinned to the embedded contract id and version;
   each package installs with its own install id and record, and one
   family's registration refusal leaves the other families' installs intact.

The full walkthrough for all three families — including the scope/secret
refusals and the identical-suite built-in/external proof — is
`packages/maistro-core/tests/extensions/test_m9e_family_install.py` (the
command at the top of this page). The repo-level CI gates for any package
you publish are the boundary gate (`scripts/check-extension-imports.py`),
the clean-environment isolation fixture
(`scripts/check-reference-extension.py`), and the scaffold round trip
(`scripts/check-extension-scaffold.py`) — all wired in CI for the families
the scaffold ships.

## 5. Conformance at a glance

| Family | Suite entry point | When it runs | Failure shape |
|--------|-------------------|--------------|---------------|
| provider adapter | `run_adapter_conformance(adapter)` | registration (`register_adapter_models`), external test suites | `AdapterConformanceReport` checks; registration raises `AdapterRegistrationError` |
| connector source | `run_connector_conformance(source, ...)` | operator CLI (`maistro connectors verify`), external test suites, install proof | violation strings, exit non-zero |
| tool / Skill | `run_conformance(subject)` | external test suites; execution checks in the extension suites | `ConformanceReport` results |

Keep the suites in your package's own test flow: a package that passes its
family's shared suite before publishing is a package the host will not have
to refuse at registration.
