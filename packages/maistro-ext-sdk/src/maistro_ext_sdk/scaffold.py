"""The extension project scaffold (M9-H1, #973).

``maistro-ext-sdk new`` — or :func:`scaffold_extension` from any Python
process — writes a complete, valid, buildable extension project:

- an ``extension.json`` the SDK's own validator accepts (the generator
  validates what it wrote, fail-closed: a scaffold that cannot validate is a
  generator bug, never a starting point);
- a ``pyproject.toml`` with real packaging metadata, the SDK distribution
  pin, and the wheel ``force-include`` that ships the discovery manifest
  inside the wheel (the same wiring ``extensions/reference-greeter`` uses);
- a ``src/<publisher>_<name>/`` entrypoint module shaped for the chosen
  family — structurally distinct per family where the contract distinguishes
  them: ``tool`` carries the pinned handler protocol (the reference
  extension's shape); ``skill`` emits the landed skill contract's
  ``SkillEntrypoint`` shape (composed tools plus the handler the host loads);
  ``capability-provider`` and ``provider-adapter`` carry the provider adapter
  SDK's declarative ``ProviderAdapterSpec`` plus pure normalization hooks the
  host binds into its ``ProviderAdapter``; ``mcp-gateway`` and
  ``connector-source`` carry the connector SDK's ``ConnectorSource``
  declaration plus a minimal source implementation the host drives only
  through ``SyncEngine``; ``renderer-plugin`` stays the declarative data-only
  object its contract defines. None of the generated code imports a product
  module: the canonical types live in the host, which binds the generated
  data and functions at load time;
- sample tests that import only the installed package, the public SDK, and
  pytest — never a repo-relative or product-private module;
- a README stating the out-of-tree flow: build → validate → conformance →
  certify.

Everything is generated from templates in this module, so the scaffold has
no data files to drift and no repository-relative reads: the generated
project builds and tests in a clean directory outside the MAIstro
repository, which is the acceptance the gate
(``scripts/check-extension-scaffold.py``) executes.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from maistro_ext_sdk.contract import EXTENSION_CONTRACT_VERSION, parse_contract_version
from maistro_ext_sdk.manifest import _SEMVER_RE, EXTENSION_FAMILIES
from maistro_ext_sdk.validation import validate_extension_dir

__all__ = [
    "SCAFFOLD_FAMILIES",
    "SDK_PACKAGE_PIN",
    "ScaffoldError",
    "scaffold_extension",
]

#: Families the scaffold offers templates for — the manifest's closed family
#: vocabulary, restated here so ``--family`` rejects a typo at the CLI instead
#: of generating a manifest that only fails at validation.
SCAFFOLD_FAMILIES: tuple[str, ...] = tuple(sorted(EXTENSION_FAMILIES))

#: The SDK distribution floor a scaffolded project pins. The SDK's *package*
#: version moves in lockstep with the monorepo (ADR-073126-c4e1) and is at
#: 0.9.x for the M9 releases; contract compatibility itself is enforced at
#: validation time through the manifest's ``contract`` range, so the pin here
#: is the distribution floor, not a second compatibility authority.
SDK_PACKAGE_PIN = ">=0.9"

#: Slug rules for the two halves of the extension id. Same shape the manifest
#: contract enforces (``publisher.name``), applied at generation time so an
#: author learns about a bad name before any file is written.
_SLUG_RE = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")

# Free-text fields (title, description) are written into single-line
# contexts — the README's title line and pyproject.toml's one-line
# ``description = "..."`` basic string, which TOML 1.0 forbids a raw
# control character in — so any C0 control or DEL rejects the scaffold
# before a file exists.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

# The manifest model's free-text length ceilings (ExtensionIdentity's
# ``title``/``description`` fields), restated here so an overlong value is
# rejected before any file is written instead of surfacing as an uncaught
# post-write validator error; a test pins the restatement to the model.
_TITLE_MAX_LENGTH = 200
_DESCRIPTION_MAX_LENGTH = 2000


class ScaffoldError(ValueError):
    """A scaffold request that cannot produce a valid project.

    Raised before any file is written for bad inputs, and — never in
    practice — if the generator's own output failed validation.
    """


@dataclass(frozen=True)
class _FamilyTemplate:
    """What makes one family's generated project structurally distinct."""

    #: The manifest ``family`` value.
    family: str
    #: The module-level entrypoint object's name (manifest ``entrypoint.object``).
    object_name: str
    #: The object's ``kind`` tag — the family identity inside the entrypoint.
    kind: str
    #: One-paragraph statement of what the family's entrypoint carries.
    blurb: str
    #: Which landed protocol shape the entrypoint module emits. One of:
    #: ``tool`` (pinned handler protocol), ``skill`` (``SkillEntrypoint``
    #: shape), ``provider-adapter`` (``ProviderAdapterSpec`` data plus pure
    #: normalization hooks), ``connector-source`` (``ConnectorDescriptor``
    #: declaration plus a minimal structural ``ConnectorSource``), ``data``
    #: (the declarative data-only object, per that family's own contract).
    shape: str
    #: Authority the generated manifest declares (least authority: the sample
    #: code uses nothing the manifest does not declare, and declares nothing
    #: it does not use). Empty capabilities keep the minimal manifest.
    capabilities: tuple[str, ...] = ()
    effects: tuple[str, ...] = ("read-only",)
    #: Outbound hosts the manifest allows (requires ``network.outbound``).
    network_allow: tuple[str, ...] = ()
    #: Named secret references the manifest declares (requires
    #: ``secrets.read``). References only: secret material is provisioned
    #: through the host's canonical secret authority, never package config.
    secrets: tuple[str, ...] = ()

    def entrypoint_source(self, *, ext_id: str, version: str, package: str, host: str) -> str:
        """The family's entrypoint module source, dispatched on its shape.

        Every generated module imports only the standard library: the
        canonical types each family's protocol speaks live in the host, which
        binds the generated data and functions at load time. Restating a
        pinned protocol here as an import would be a second contract
        authority, which the SDK refuses to be.
        """
        if self.shape == "tool":
            return _tool_entrypoint_source(self, ext_id=ext_id, version=version)
        if self.shape == "skill":
            return _skill_entrypoint_source(self, ext_id=ext_id, version=version)
        if self.shape == "provider-adapter":
            return _provider_adapter_entrypoint_source(
                self, ext_id=ext_id, version=version, publisher_host=host
            )
        if self.shape == "connector-source":
            return _connector_source_entrypoint_source(
                self, ext_id=ext_id, version=version, publisher_host=host
            )
        return _data_entrypoint_source(self, ext_id=ext_id, version=version)


def _header(template: _FamilyTemplate, ext_id: str) -> str:
    title = template.kind.replace("-", " ")
    return f'"""The {ext_id!r} {title} entrypoint.\n\n{template.blurb}\n"""\n\n'


def _identity_block(template: _FamilyTemplate, ext_id: str, version: str) -> str:
    """The entrypoint object's identity fields, shared by every shape."""
    return (
        f"{template.object_name}: dict[str, object] = {{\n"
        f'    "kind": "{template.kind}",\n'
        f'    "name": "{ext_id}",\n'
        f'    "version": "{version}",\n'
    )


def _capabilities_line(template: _FamilyTemplate) -> str:
    caps = ", ".join(f'"{cap}"' for cap in template.capabilities)
    return f'    "capabilities": [{caps}],\n'


def _tool_entrypoint_source(template: _FamilyTemplate, *, ext_id: str, version: str) -> str:
    """The pinned tool handler protocol (the reference extension's shape)."""
    return (
        _header(template, ext_id)
        + _identity_block(template, ext_id, version)
        + _capabilities_line(template)
        + '    "handler": "greet",\n'
        + "}\n"
        + "\n"
        + "\n"
        + 'def greet(target: str = "world") -> str:\n'
        + '    """Return a greeting for ``target``.\n'
        + "\n"
        + "    Pure on purpose: the manifest declares the ``read-only``\n"
        + "    effect and nothing else, and the implementation keeps that\n"
        + "    promise. An extension that needs the network declares\n"
        + "    ``network.outbound`` in ``extension.json`` first.\n"
        + '    """\n'
        + '    return f"Hello, {target}!"\n'
        + "\n"
        + "\n"
        + 'HANDLERS: dict[str, object] = {"greet": greet}\n'
    )


def _skill_entrypoint_source(template: _FamilyTemplate, *, ext_id: str, version: str) -> str:
    """The landed skill contract's ``SkillEntrypoint`` shape.

    The object carries the composed canonical tool names (``tools``) and the
    ``handler`` the host loads, exactly the fields
    ``maistro.extensions.tool_skill`` parses and registers. Composition
    authority is granted at registration, never by this object.
    """
    return (
        _header(template, ext_id)
        + "from collections.abc import Callable\n"
        + "\n"
        + _identity_block(template, ext_id, version)
        + _capabilities_line(template)
        + '    "tools": ["example.sample-tool"],\n'
        + '    "handler": "run_skill",\n'
        + "}\n"
        + "\n"
        + "\n"
        + "def run_skill(payload: dict[str, object]) -> dict[str, object]:\n"
        + '    """Compose the skill\'s answer from what the host passes.\n'
        + "\n"
        + '    A Skill composes canonical tools — the names in ``SKILL["tools"]``\n'
        + "    — rather than owning effects of its own: the host executes each\n"
        + "    composed call under its own governed Binding, and this handler\n"
        + "    only reshapes what those calls returned. Replace the sample tool\n"
        + "    name with the canonical tools this skill actually composes; every\n"
        + "    composed name is checked against the Workspace/Agent allowlist at\n"
        + "    registration. Pure on purpose: data in, data out, no I/O.\n"
        + '    """\n'
        + '    notes = payload.get("notes")\n'
        + "    if not isinstance(notes, list):\n"
        + '        return {"summary": "", "count": 0}\n'
        + "    texts = [str(note) for note in notes]\n"
        + '    return {"summary": " ".join(texts), "count": len(texts)}\n'
        + "\n"
        + "\n"
        + 'HANDLERS: dict[str, Callable[..., object]] = {"run_skill": run_skill}\n'
    )


def _provider_adapter_entrypoint_source(
    template: _FamilyTemplate, *, ext_id: str, version: str, publisher_host: str
) -> str:
    """The provider adapter SDK's binding, as data plus pure hooks.

    ``SPEC`` is exactly the field set ``ProviderAdapterSpec`` (``extra=
    "forbid"``) accepts — it names *how* the resolved credential is
    presented, and has no field that could carry one. The hooks implement
    the ``ProviderAdapter`` normalization contract as pure functions; the
    host validates the spec, binds them into its own adapter object, and
    runs the shared ``run_adapter_conformance`` suite at registration.
    """
    publisher = ext_id.split(".")[0]
    name = ext_id.split(".")[1]
    return f'''{_header(template, ext_id)}from collections.abc import Callable, Mapping
from typing import Any

#: Error-kind constants, mirrored from the SDK's ``AdapterErrorKind``. String
#: constants on purpose: the adapter stays dependency-free and the taxonomy
#: comparison stays a string equality either side of the seam.
AUTH = "auth"
RATE_LIMITED = "rate_limited"
RETRYABLE = "retryable"
PERMANENT = "permanent"

#: The adapter's declarative spec, exactly the fields
#: ``ProviderAdapterSpec`` (``extra="forbid"``) accepts. No secret-shaped key
#: exists in it and none may be added: credential material is resolved per
#: call by the host's scoped credential pool, and the spec only declares
#: *how* the resolved secret is presented (``auth_style``). The version/
#: publisher/digest attribution fields stay undeclared: that identity is the
#: HOST's snapshot of the install record (M9-I1, #976), not package config.
SPEC: dict[str, object] = {{
    "adapter_id": "{ext_id}",
    "display_name": "{ext_id} provider adapter",
    "base_url": "https://{publisher_host}/v1",
    "protocol": "openai-chat-completions",
    "auth_style": "bearer",
    "credential_provider": "{publisher}",
    "credential_ref": "{publisher}-primary",
    "timeout_s": 30.0,
    "capabilities": {{"streaming": False, "tools": True, "structured_output": False}},
    "models": [
        {{
            "name": "{name}-chat",
            "cost_per_1k_input": 0.1,
            "cost_per_1k_output": 0.4,
            "latency_p50_ms": 600,
            "tier": "fast",
        }},
    ],
    "health_path": "/health",
}}

#: The object the manifest's entry point names.
{template.object_name}: dict[str, object] = {{
    "kind": "{template.kind}",
    "name": "{ext_id}",
    "version": "{version}",
    "capabilities": [{", ".join(f'"{cap}"' for cap in template.capabilities)}],
    "spec": SPEC,
    "handlers": [
        "normalize_request",
        "normalize_response",
        "usage_from",
        "error_kind_for",
        "health_from",
    ],
}}


def normalize_request(model: str, request: Any) -> dict[str, object]:
    """Canonical chat request -> this provider's JSON payload.

    ``request`` is the host's canonical request value (attributes ``model``,
    ``messages``, ``temperature``, ``max_tokens``, ``tools``,
    ``tool_choice``, ``response_format``). ``None`` sampling fields stay
    absent, preserving callers that intentionally leave sampling to the
    provider. Pure: the payload is data, the transport is the host's.
    """
    payload: dict[str, object] = {{
        "model": model,
        "messages": [dict(message) for message in request.messages],
        "stream": False,
    }}
    if request.temperature is not None:
        payload["temperature"] = request.temperature
    if request.max_tokens is not None:
        payload["max_tokens"] = request.max_tokens
    if request.tools:
        payload["tools"] = [dict(tool) for tool in request.tools]
    if request.tool_choice:
        payload["tool_choice"] = request.tool_choice
    if request.response_format is not None:
        payload["response_format"] = dict(request.response_format)
    return payload


def normalize_response(payload: Mapping[str, object]) -> dict[str, object]:
    """Provider response body -> the canonical chat-completions body.

    The upstream speaks the canonical shape already, so normalization is a
    copy — the honest behavior for an OpenAI-compatible provider, and the
    same shape the built-in reference adapter normalizes to.
    """
    return dict(payload)


def usage_from(payload: Mapping[str, object]) -> tuple[int, int] | None:
    """(input_tokens, output_tokens) the provider reported, or ``None``."""
    usage = payload.get("usage")
    if not isinstance(usage, Mapping):
        return None
    try:
        return (
            int(usage.get("prompt_tokens", 0) or 0),
            int(usage.get("completion_tokens", 0) or 0),
        )
    except (TypeError, ValueError):
        return None


def error_kind_for(status: int) -> str:
    """Map one HTTP status into the canonical error taxonomy.

    Pinned to the classification the platform's resilience layer infers from
    the same status: 401/403 auth, 429 rate-limited, 5xx retryable, other
    4xx permanent. An adapter that contradicted the canonical reading of a
    status would be refused at registration.
    """
    if status in (401, 403):
        return AUTH
    if status == 429:
        return RATE_LIMITED
    if status >= 500:
        return RETRYABLE
    return PERMANENT


def health_from(payload: Mapping[str, object]) -> bool:
    """Whether an (unauthenticated, by declaration) health probe reports healthy."""
    return payload.get("status") in (None, "ok", "healthy")


#: Exported for hosts that enumerate what an entry point object offers.
HANDLERS: dict[str, Callable[..., object]] = {{
    "normalize_request": normalize_request,
    "normalize_response": normalize_response,
    "usage_from": usage_from,
    "error_kind_for": error_kind_for,
    "health_from": health_from,
}}
'''


def _connector_source_entrypoint_source(
    template: _FamilyTemplate, *, ext_id: str, version: str, publisher_host: str
) -> str:
    """The connector SDK's binding: a declared descriptor plus a source.

    ``DESCRIPTOR`` is exactly the field set the connector SDK's
    ``ConnectorDescriptor`` carries — identity, capabilities, and named
    secret references (references only: the material is resolved per call
    through the host's canonical secret authority). ``SampleSource``
    implements the ``ConnectorSource`` protocol structurally; the host
    binds the class as-is and drives it only through ``SyncEngine``.
    """
    if template.family == "mcp-gateway":
        imports_block = "import json\n"
        records_block = f'''#: The upstream MCP servers the gateway surfaces, one sample upstream.
#: Reaching an upstream is the host's approved transport under the declared
#: network authority (``network.outbound`` + ``network.allow``); the sync
#: engine stamps provenance onto whatever the source yields.
_SOURCE_RECORDS: tuple[dict[str, object], ...] = (
    {{
        "name": "docs-server",
        "transport": "streamable-http",
        "host": "{publisher_host}",
        "port": 443,
    }},
)'''
        records_doc = """            upstream = self._records[index]
            item = _Item(
                source_id=str(DESCRIPTOR["connector_id"]),
                external_id=str(upstream["name"]),
                content=json.dumps(upstream, sort_keys=True),
                version="v1",
            )"""
    else:
        imports_block = ""
        records_block = """#: The sample records the source yields. Replace these with the real
#: upstream reads, which belong to the declared network authority
#: (``network.outbound`` + ``network.allow``) — the sync engine stamps
#: provenance onto whatever the source yields.
_SOURCE_RECORDS: tuple[dict[str, str], ...] = (
    {"external_id": "record-1", "content": "first sample record", "version": "v1"},
    {"external_id": "record-2", "content": "second sample record", "version": "v1"},
)"""
        records_doc = """            record = self._records[index]
            item = _Item(
                source_id=str(DESCRIPTOR["connector_id"]),
                external_id=record["external_id"],
                content=record["content"],
                version=record["version"],
            )"""
    return f'''{_header(template, ext_id)}{imports_block}from dataclasses import dataclass
from typing import Any

#: The connector's declaration, exactly the fields the connector SDK's
#: ``ConnectorDescriptor`` carries: a namespaced ``connector_id``, a version
#: stamped into every ingested record's provenance, the capabilities the
#: engine may drive (list/query/fetch), and the named secret references the
#: host must provision. Names only — the material itself is resolved per
#: call through the host's canonical secret authority, never package config.
DESCRIPTOR: dict[str, object] = {{
    "connector_id": "{ext_id}",
    "version": "{version}",
    "capabilities": ["list"],
    "secret_refs": [
        {{
            "name": "{template.secrets[0]}",
            "description": "Credential the upstream source requires for listing.",
        }},
    ],
}}

#: The object the manifest's entry point names.
{template.object_name}: dict[str, object] = {{
    "kind": "{template.kind}",
    "name": "{ext_id}",
    "version": "{version}",
    "capabilities": [{", ".join(f'"{cap}"' for cap in template.capabilities)}],
    "descriptor": DESCRIPTOR,
    "source": "build_source",
}}

{records_block}


@dataclass(frozen=True)
class _SecretRef:
    """The canonical ``SecretRef`` fields, declared locally (stdlib only)."""

    name: str
    description: str


@dataclass(frozen=True)
class _Descriptor:
    """The canonical ``ConnectorDescriptor`` fields, declared locally."""

    connector_id: str
    version: str
    capabilities: frozenset[str]
    secret_refs: tuple[_SecretRef, ...]


@dataclass(frozen=True)
class _Item:
    """The canonical ``SourceItem`` fields: identity, content, freshness."""

    source_id: str
    external_id: str
    content: str
    version: str
    deleted: bool = False
    updated_at: str | None = None


@dataclass(frozen=True)
class _Page:
    """The canonical ``SyncPage`` fields: items plus the resume cursor."""

    items: tuple[_Item, ...]
    next_cursor: str | None = None


class SampleSource:
    """A minimal ``ConnectorSource`` implementation (the sample LIST source).

    Implements the connector SDK's one port structurally: the canonical
    protocol and the data shapes it exchanges live in the host
    (``maistro.connectors``), so this module stays dependency-free and a
    host binds the class as-is — the shared conformance suite
    (``run_connector_conformance``) accepts it unchanged. The host drives it
    only through ``SyncEngine``: provenance stamping, checkpoint scoping,
    and secret gating are the engine's, never the connector's.
    """

    def __init__(self) -> None:
        self._records = _SOURCE_RECORDS

    @property
    def descriptor(self) -> _Descriptor:
        """The declared descriptor — built from DECLARATION, never restated."""
        capabilities = DESCRIPTOR["capabilities"]
        refs = DESCRIPTOR["secret_refs"]
        if not isinstance(capabilities, list) or not isinstance(refs, list):
            raise TypeError("DESCRIPTOR must declare 'capabilities' and 'secret_refs' lists")
        return _Descriptor(
            connector_id=str(DESCRIPTOR["connector_id"]),
            version=str(DESCRIPTOR["version"]),
            capabilities=frozenset(str(capability) for capability in capabilities),
            secret_refs=tuple(
                _SecretRef(name=str(ref["name"]), description=str(ref["description"]))
                for ref in refs
                if isinstance(ref, dict)
            ),
        )

    async def list_items(self, ctx: Any) -> _Page:
        """Return one deterministic page, resuming from ``ctx.cursor``.

        Deterministic on purpose: the engine replays the final cursor after
        a crash, and replay is only safe when a page is a pure function of
        its cursor. The resolved name is the declared secret reference —
        resolution refuses every name the descriptor does not declare.
        """
        await ctx.session.resolve_secret("{template.secrets[0]}")
        items: list[_Item] = []
        for index in range(len(self._records)):
{records_doc}
            items.append(item)
        return _Page(items=tuple(items), next_cursor=None)


def build_source() -> SampleSource:
    """Build the source the way a host binds an installed connector package."""
    return SampleSource()
'''


def _data_entrypoint_source(template: _FamilyTemplate, *, ext_id: str, version: str) -> str:
    """The declarative data-only object, per that family's own contract."""
    return (
        _header(template, ext_id)
        + _identity_block(template, ext_id, version)
        + _capabilities_line(template)
        + "}\n"
    )


#: One template per manifest family, keyed by family. The object names and
#: kinds differ on purpose: two families sharing an entrypoint shape would
#: make a manifest's family claim unenforceable at load time. Every family's
#: ``shape`` names the landed protocol its entrypoint emits; ``network_allow``
#'s ``{host}`` placeholder is substituted with the scaffold-derived sample
#: host (``<publisher>-<name>.invalid``, unresolvable by construction) at
#: generation time.
_FAMILY_TEMPLATES: dict[str, _FamilyTemplate] = {
    "tool": _FamilyTemplate(
        family="tool",
        object_name="PLUGIN",
        kind="tool",
        shape="tool",
        blurb=(
            "A tool family extension: the entrypoint object names a handler\n"
            "the host may call after the manifest is accepted — the pinned\n"
            "data-only protocol the reference extension (reference.greeter)\n"
            "also uses."
        ),
    ),
    "skill": _FamilyTemplate(
        family="skill",
        object_name="SKILL",
        kind="skill",
        shape="skill",
        capabilities=("tool.invoke",),
        effects=("mutating",),
        blurb=(
            "A skill family extension: the entrypoint object is the landed\n"
            "skill contract's ``SkillEntrypoint`` shape — it declares the\n"
            "canonical tools the skill composes (``tools``) and the\n"
            "``handler`` the host loads. Composition authority is checked\n"
            "against the Workspace/Agent allowlists at registration, never\n"
            "granted by this object."
        ),
    ),
    "mcp-gateway": _FamilyTemplate(
        family="mcp-gateway",
        object_name="GATEWAY",
        kind="mcp-gateway",
        shape="connector-source",
        capabilities=("network.outbound", "secrets.read"),
        effects=("external-side-effect",),
        network_allow=("{host}",),
        secrets=("SOURCE_TOKEN",),
        blurb=(
            "An MCP-gateway family extension: the entrypoint carries the\n"
            "connector SDK's ``ConnectorSource`` declaration — a\n"
            "``ConnectorDescriptor``-shaped ``descriptor`` naming the\n"
            "gateway's identity, capabilities and secret references — plus a\n"
            "minimal source implementation the host binds and drives only\n"
            "through ``SyncEngine``. Reaching the upstream MCP servers is the\n"
            "host's approved transport under the declared network authority."
        ),
    ),
    "capability-provider": _FamilyTemplate(
        family="capability-provider",
        object_name="PROVIDER",
        kind="capability-provider",
        shape="provider-adapter",
        capabilities=("network.outbound",),
        effects=("external-side-effect",),
        network_allow=("{host}",),
        blurb=(
            "A capability-provider family extension: the entrypoint carries\n"
            "the provider adapter SDK's declarative ``ProviderAdapterSpec``\n"
            "(as ``spec``) plus pure normalization hooks implementing the\n"
            "``ProviderAdapter`` contract. The host validates the spec, binds\n"
            "the hooks, and runs the shared ``run_adapter_conformance``\n"
            "suite at registration. The adapter never owns a transport and\n"
            "never holds a credential."
        ),
    ),
    "renderer-plugin": _FamilyTemplate(
        family="renderer-plugin",
        object_name="RENDERER",
        kind="renderer-plugin",
        shape="data",
        blurb=(
            "A renderer-plugin family extension: a declarative object the\n"
            "host inspects to learn what renders. Data-only by contract."
        ),
    ),
    "provider-adapter": _FamilyTemplate(
        family="provider-adapter",
        object_name="ADAPTER",
        kind="provider-adapter",
        shape="provider-adapter",
        capabilities=("network.outbound",),
        effects=("external-side-effect",),
        network_allow=("{host}",),
        blurb=(
            "A provider-adapter family extension (ADR-105, the third-party\n"
            "provider SDK): ``ProviderAdapterSpec`` data plus pure\n"
            "normalization hooks — the package shape a third-party model\n"
            "provider registers through ``register_adapter_models``, the one\n"
            "seam that joins canonical routing. Registration runs the shared\n"
            "conformance suite and refuses a malformed adapter at wiring\n"
            "time, never mid-call."
        ),
    ),
    "connector-source": _FamilyTemplate(
        family="connector-source",
        object_name="SOURCE",
        kind="connector-source",
        shape="connector-source",
        capabilities=("network.outbound", "secrets.read"),
        effects=("external-side-effect",),
        network_allow=("{host}",),
        secrets=("SOURCE_TOKEN",),
        blurb=(
            "A connector-source family extension (ADR-100526-be49, the\n"
            "connector SDK): a ``ConnectorDescriptor``-shaped declaration\n"
            "plus a minimal ``ConnectorSource`` implementation. The host\n"
            "drives it only through ``SyncEngine``; every ingested record\n"
            "carries canonical provenance, and the shared conformance suite\n"
            "accepts the skeleton unchanged."
        ),
    ),
}


def _validate_slug(kind: str, value: str) -> str:
    if not _SLUG_RE.match(value):
        raise ScaffoldError(
            f"{kind} {value!r} must be a slug: lowercase letters, digits, and "
            "dashes, starting and ending with a letter or digit"
        )
    return value


def _validate_version(version: str) -> str:
    # Strict SemVer is the manifest contract's own pattern (imported above
    # rather than restated): a looser scaffold-local copy accepted ``01.0.0``
    # and let the rejection surface only as a post-write validation error
    # over a partial tree.
    if not _SEMVER_RE.match(version):
        raise ScaffoldError(
            f"version {version!r} must be strict MAJOR.MINOR.PATCH (no leading "
            "zeros; optionally with a pre-release/build suffix), e.g. 0.1.0"
        )
    return version


def _validate_free_text(kind: str, value: str, *, max_length: int) -> str:
    """Reject free text the generated artifacts cannot carry, before a write.

    Title and description land in single-line contexts — the README title
    line and pyproject.toml's ``description = "..."`` basic string, which
    TOML 1.0 may not carry a raw control character in — and both must fit
    the manifest model's length ceiling, or validation would only fail
    after the tree already exists.
    """
    if _CONTROL_CHARS_RE.search(value):
        raise ScaffoldError(
            f"{kind} must be single-line text without control characters "
            "(newlines included): they cannot be embedded in the generated "
            f"pyproject.toml description or the manifest summary; got {value!r}"
        )
    if len(value) > max_length:
        raise ScaffoldError(
            f"{kind} is {len(value)} characters; the manifest ceiling is {max_length}"
        )
    return value


def _package_segment(publisher: str, name: str) -> str:
    """The Python package segment: ``<publisher>_<name>`` with dashes folded.

    Folded to underscores so the generated import path is a valid identifier
    and never an underscore-private module (the namespace policy's private
    seam rule): slugs cannot begin with ``_`` by construction.
    """
    return f"{publisher}_{name}".replace("-", "_")


def _manifest_dict(
    *,
    ext_id: str,
    publisher: str,
    version: str,
    title: str,
    description: str,
    family: str,
    template: _FamilyTemplate,
    host: str,
) -> dict[str, Any]:
    contract = parse_contract_version(EXTENSION_CONTRACT_VERSION)
    manifest: dict[str, Any] = {
        "id": ext_id,
        "publisher": publisher,
        "version": version,
        "title": title,
        "description": description,
        "contract": f">={EXTENSION_CONTRACT_VERSION},<{contract.major + 1}.0.0",
        "family": family,
        "capabilities": list(template.capabilities),
        "effects": list(template.effects),
        "data": {"scopes": []},
        "entrypoint": {"module": None, "object": None},  # filled below
    }
    if template.network_allow:
        # Authority with its concrete scope, and nothing more (least
        # authority both ways): the sample host is this scaffold's derived
        # unresolvable ``.invalid`` name — replace it with the real
        # upstream's host when the sample becomes real.
        manifest["network"] = {
            "allow": [allow.replace("{host}", host) for allow in template.network_allow],
            "allowed_ports": [443],
        }
    if template.secrets:
        # Named references only — the SDK's validator pairs them with the
        # ``secrets.read`` capability, and no secret VALUE appears anywhere:
        # material is provisioned through the host's canonical secret
        # authority, never package config.
        manifest["secrets"] = [{"name": name} for name in template.secrets]
    return manifest


def _toml_basic_string(value: str) -> str:
    """Encode *value* as the body of a single-line TOML basic string.

    Escapes exactly what a basic string cannot carry raw — backslash and
    double quote. Control characters never reach here:
    :func:`_validate_free_text` rejects them before any file is written.
    """
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _pyproject_source(
    *,
    dist_name: str,
    version: str,
    summary: str,
    package: str,
) -> str:
    return f'''[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "{dist_name}"
version = "{version}"
description = "{summary}"
readme = "README.md"
requires-python = ">=3.12"
license = {{ text = "Apache-2.0" }}
# The public extension SDK is the dependency: the pin is the SDK
# distribution's floor (contract compatibility is enforced separately, at
# validation time, through extension.json's contract range).
dependencies = ["maistro-ext-sdk{SDK_PACKAGE_PIN}"]

[tool.hatch.build.targets.wheel]
packages = ["{package}"]

# A host discovers an extension through the ``extension.json`` its wheel
# ships; packaging that drops it installs but can never be discovered.
[tool.hatch.build.targets.wheel.force-include]
"extension.json" = "{package}/extension.json"

[tool.pytest.ini_options]
# importlib mode keeps pytest from inserting the project root on sys.path:
# the tests import the installed package or they fail — never a
# checkout-relative rescue.
addopts = "--import-mode=importlib --strict-markers"
testpaths = ["tests"]
'''


def _init_source(package: str, ext_id: str, version: str) -> str:
    return f'''"""{ext_id} — a MAIstro extension built on the public extension SDK."""

__version__ = "{version}"

#: The package the manifest's entrypoint points into (``{package}.plugin``).
__all__ = ["__version__"]
'''


def _test_source(package: str, module: str, object_name: str, ext_id: str) -> str:
    return f'''"""Sample self-contract tests for {ext_id}.

These import only the installed package, the public extension SDK, and
pytest — the same boundary the namespace policy enforces for every
extension. They run anywhere the project is installed: from a source
checkout (the project-root manifest is read directly) or from a staged
sandbox holding only what the wheel ships (the manifest is read back out
of the installed distribution via importlib.resources — the same
artifact a host discovers). Nothing here reads the MAIstro repository.
"""

from __future__ import annotations

import json
from importlib.resources import files as resource_files
from pathlib import Path

from maistro_ext_sdk import manifest_from_json, validate_extension_dir

import {package}


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _shipped_manifest_text() -> str:
    """The manifest the wheel ships, or the checkout's copy when editable."""
    try:
        return (
            resource_files("{package}")
            .joinpath("extension.json")
            .read_text(encoding="utf-8")
        )
    except FileNotFoundError:
        # An editable install maps only the package directory; the manifest
        # lives at the project root and the wheel's force-include has not
        # materialized it into the package. The checkout's copy is the same
        # file the wheel would carry.
        return (PROJECT_ROOT / "extension.json").read_text(encoding="utf-8")


def _manifest() -> dict[str, object]:
    return json.loads(_shipped_manifest_text())


def _validated_manifest() -> object:
    """The manifest through the SDK's public validation, in either context."""
    if (PROJECT_ROOT / "extension.json").is_file():
        return validate_extension_dir(PROJECT_ROOT).manifest
    return manifest_from_json(_shipped_manifest_text())


def test_manifest_validates_against_the_public_schema() -> None:
    """The generated manifest passes the SDK's no-import validation."""
    ext = _validated_manifest()
    assert ext.id == "{ext_id}"


def test_pinned_contract_major_matches_this_sdk() -> None:
    """The manifest pins exactly one contract major and this SDK publishes it."""
    from maistro_ext_sdk import contract_version

    manifest = _manifest()
    pinned_major = int(str(manifest["contract"]).split(".")[0].lstrip(">="))
    published_major = int(contract_version().split(".")[0])
    assert pinned_major == published_major


def test_entrypoint_object_resolves() -> None:
    """The manifest's entrypoint names a real object in the installed package."""
    manifest = _manifest()
    module = __import__(f"{package}.plugin", fromlist=[str(manifest["entrypoint"]["object"])])
    obj = getattr(module, str(manifest["entrypoint"]["object"]))
    assert isinstance(obj, dict)
    assert obj["name"] == "{ext_id}"


def test_package_version_matches_the_manifest() -> None:
    manifest = _manifest()
    assert {package}.__version__ == manifest["version"]
'''


def _readme_source(*, ext_id: str, dist_name: str, title: str, family: str) -> str:
    return f"""# {title}

A MAIstro extension ({family} family) scaffolded by
[`maistro-ext-sdk new`](https://github.com/Agent-StrongHold/Project-mAIstro) —
identity `{ext_id}`. Built entirely on the public extension SDK; nothing here
imports a MAIstro product module or repairs a repository-relative path.

## The out-of-tree flow

```bash
pip install -e .            # or build the wheel: python -m build --wheel
maistro-ext-sdk validate .                    # manifest schema validation
pytest                                        # the sample self-contract tests
maistro-ext-harness run --path . --report conformance-report.json
maistro-ext-harness certify --path . --artifact dist/*.whl --report certification.json
```

No step clones or imports the MAIstro core repository: validation speaks the
public manifest schema, and the harness/certification runner is a separate
distribution (`maistro-ext-harness`) whose report states exactly what ran.

## What is here

| Path | Meaning |
|---|---|
| `extension.json` | the discovery manifest (validated before any code loads) |
| `src/` | the entrypoint module the manifest names |
| `tests/` | self-contract tests over the public SDK only |
"""


def scaffold_extension(
    *,
    name: str,
    publisher: str,
    family: str = "tool",
    out_dir: str | Path | None = None,
    version: str = "0.1.0",
    title: str | None = None,
    description: str | None = None,
    force: bool = False,
) -> Path:
    """Write a complete extension project and return its root directory.

    Validates every input *before* touching the filesystem, writes the
    project, then validates the result — the manifest through the SDK's
    own :func:`validate_extension_dir`, and the generated ``pyproject.toml``
    through a full TOML re-parse — fail-closed: the function returns only
    a directory whose manifest passes public schema validation and whose
    packaging metadata parses.

    Raises :class:`ScaffoldError` for a bad name/publisher/family/version, an
    unsupported family, a title or description that is not single-line text
    or exceeds the manifest's length ceilings, or a non-empty target
    directory (unless ``force``).
    """
    _validate_slug("publisher", publisher)
    _validate_slug("name", name)
    _validate_version(version)
    if family not in _FAMILY_TEMPLATES:
        raise ScaffoldError(
            f"family {family!r} is not one of the scaffoldable families "
            f"{sorted(_FAMILY_TEMPLATES)}; the manifest vocabulary is closed"
        )
    template = _FAMILY_TEMPLATES[family]

    ext_id = f"{publisher}.{name}"
    dist_name = f"{publisher}-{name}"
    package = _package_segment(publisher, name)
    module = f"{package}.plugin"
    # The sample outbound host: the extension's own id as an unresolvable
    # RFC 2606 ``.invalid`` name (publisher/name are validated slugs, so the
    # derived host is a well-formed DNS label). Samples declare it, samples
    # name it, and no sample traffic can ever resolve.
    host = f"{dist_name}.invalid"
    title = title or f"{name.replace('-', ' ').title()} ({family} extension)"
    description = description or (
        f"{title} scaffolded by maistro-ext-sdk new against extension "
        f"contract {EXTENSION_CONTRACT_VERSION}."
    )
    # Last pre-write gates: the free-text fields must survive every context
    # they are written into (a newline here used to emit a pyproject.toml
    # no TOML parser could read, with the command still reporting success).
    _validate_free_text("title", title, max_length=_TITLE_MAX_LENGTH)
    _validate_free_text("description", description, max_length=_DESCRIPTION_MAX_LENGTH)

    root = Path(out_dir) if out_dir is not None else Path(dist_name)
    if root.exists() and any(root.iterdir()) and not force:
        raise ScaffoldError(
            f"target directory {str(root)!r} already exists and is not empty; "
            "pass force=True (--force) to write into it anyway"
        )

    manifest = _manifest_dict(
        ext_id=ext_id,
        publisher=publisher,
        version=version,
        title=title,
        description=description,
        family=family,
        template=template,
        host=host,
    )
    manifest["entrypoint"] = {"module": module, "object": template.object_name}

    # Flat layout — the extension package sits at the project root next to
    # extension.json, exactly the SDK example's shape, so the SDK's
    # directory validator (which resolves the entrypoint from the root)
    # accepts the tree as shipped.
    pkg = root / package
    tests = root / "tests"
    pkg.mkdir(parents=True, exist_ok=True)
    tests.mkdir(parents=True, exist_ok=True)

    (root / "extension.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (root / "pyproject.toml").write_text(
        _pyproject_source(
            dist_name=dist_name,
            version=version,
            summary=_toml_basic_string(description),
            package=package,
        ),
        encoding="utf-8",
    )
    (root / "README.md").write_text(
        _readme_source(ext_id=ext_id, dist_name=dist_name, title=title, family=family),
        encoding="utf-8",
    )
    (pkg / "__init__.py").write_text(_init_source(package, ext_id, version), encoding="utf-8")
    (pkg / "plugin.py").write_text(
        template.entrypoint_source(ext_id=ext_id, version=version, package=package, host=host),
        encoding="utf-8",
    )
    (tests / f"test_{package}.py").write_text(
        _test_source(package, module, template.object_name, ext_id),
        encoding="utf-8",
    )

    # Fail-closed generator: what it wrote must validate. The manifest goes
    # through the same public validator any host uses; the pyproject goes
    # through a full re-parse, so a value the template cannot embed can
    # never end in a success report over a project no build tool can read.
    # A scaffold that cannot validate is a generator bug and stops here.
    try:
        tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:  # pragma: no cover - generator bug
        raise ScaffoldError(
            f"the generated pyproject.toml does not parse ({exc}); this is "
            "a generator bug, not a usable project"
        ) from exc
    validate_extension_dir(root)
    return root
