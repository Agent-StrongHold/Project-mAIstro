"""Data-only tool descriptors (M9 PI-3, issue #3128).

A **data-only tool descriptor** is a versioned artifact that defines a tool
entirely as data: operation IDs, typed inputs and outputs, a fixed HTTP
method per operation, paths relative to one declared transport origin,
bounded pagination, an error mapping onto the canonical execution error
codes, display hints, and the authority each operation requires. Nothing in
the artifact is code — there is no handler, no module, no script — so a
connector package can ship without an entrypoint at all.

Both authoring forms — JSON and *safe* YAML — normalize onto one validated
representation (:class:`ToolDescriptor`) before anything signs or activates
the package:

* JSON is parsed strictly, with duplicate object keys rejected at every
  nesting level (the stdlib silently keeps the last one; here that is a
  rejection, because an ignored key is a permission or a constraint nobody
  read);
* YAML is parsed with ``yaml.SafeLoader`` after a composed-node pre-pass
  that refuses duplicate mapping keys; SafeLoader cannot construct Python
  objects, so an ``!!python/object/apply:`` tag is a rejection, never an
  execution;
* every document scans clean of embedded secret *material* (bearer/Basic
  tokens, provider key shapes, PEM blocks, JWTs): descriptors carry secret
  *references* — env-style names resolved by the host — never values;
* every destination is relative and contained: one ``https`` origin, paths
  without scheme, traversal, backslash, query or fragment; and
* authority stays within what the package already declared: an operation
  naming a capability outside the descriptor's own is privilege escalation,
  and :func:`validate_against_contract` refuses a descriptor that reaches
  beyond the accepted manifest's granted capabilities or undeclared secrets.

Fail-closed discipline mirrors :mod:`maistro.extensions.manifest`: unknown
keys are rejections, never ignored lines; vocabularies are closed; and the
validated snapshot anchors the SHA-256 of the exact bytes it was parsed
from, so what was inspected is provably what was signed.

Classification is host-owned here too: the descriptor's effect floor is
computed from its requested capabilities with the same one table the
manifest contract uses (:func:`maistro.extensions.tool_skill.contracts.capability_effect_floor`),
and a descriptor that speaks HTTP must request ``network.outbound`` — it
cannot declare a transport and classify read-only.

Placement: this is validation and normalization only. Execution of a
validated descriptor rides the existing governed tool surface in a later
slice; nothing here imports or executes extension code.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import SplitResult, urlsplit

import yaml
import yaml.constructor
import yaml.error

from maistro.extensions.tool_skill.contracts import (
    CAPABILITY_VOCABULARY,
    ContractError,
    EffectClass,
    ExtensionContract,
    ExtensionFamily,
    capability_effect_floor,
    to_reversibility,
)
from maistro.extensions.tool_skill.execution import (
    ERROR_CODE_HANDLER_ERROR,
    ERROR_CODE_TIMEOUT,
    ERROR_CODE_UNAVAILABLE,
)
from maistro.tools.reversibility import ToolReversibility

#: The only descriptor envelope this platform accepts. Unknown versions fail
#: closed: a forward-compat guess would authorize a document nobody read.
SUPPORTED_DESCRIPTOR_VERSION = 1

#: The file names a packaged descriptor document may ride under. Certification
#: looks for exactly these; a descriptor shipped under any other name is not
#: a descriptor the host knows how to validate.
DESCRIPTOR_DOCUMENT_NAMES = frozenset(
    {"tool-descriptor.json", "tool-descriptor.yaml", "tool-descriptor.yml"}
)


class DescriptorRejected(ContractError):
    """A tool-descriptor document violates the published descriptor contract.

    Every rejection names the document path and the offending field so an
    author can fix the artifact without reading host code. Validation is
    fail-closed: an unknown key, an unrecognized operation, a duplicate key,
    secret material, an unsafe destination, or an invalid mapping is an
    error — never an ignored line — and nothing reaches activation past it.
    """


#: The closed HTTP-method vocabulary a descriptor operation may fix. Anything
#: else — including lowercase spellings and HEAD/OPTIONS/TRACE/CONNECT — is
#: an unrecognized operation, not a default.
HTTP_METHODS: frozenset[str] = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})

#: Methods whose semantics carry a request body. A body-typed input on any
#: other method is a mapping the transport cannot express.
BODY_METHODS: frozenset[str] = frozenset({"POST", "PUT", "PATCH"})

#: The closed scalar field-type vocabulary. Version 1 types scalars only;
#: collection shape is declared with ``repeated`` on outputs.
FIELD_TYPES: frozenset[str] = frozenset({"string", "integer", "number", "boolean"})

#: Where a typed input rides on the request.
FIELD_LOCATIONS: frozenset[str] = frozenset({"path", "query", "body"})

#: The canonical error codes a status mapping may name. These are the
#: host-owned codes from :mod:`.execution` that an *upstream* response can
#: genuinely stand for. The policy-owned codes — ``policy_denied``,
#: ``approval_required``, ``effect_downgrade_refused``, ``cancelled`` — are
#: deliberately absent: a data document must not be able to claim them.
DESCRIPTOR_ERROR_CODES: frozenset[str] = frozenset(
    {ERROR_CODE_HANDLER_ERROR, ERROR_CODE_UNAVAILABLE, ERROR_CODE_TIMEOUT}
)

#: Pagination bounds. ``max_items`` is mandatory and finite — that is the
#: "bounded" in bounded pagination; the ceiling keeps a typo from declaring
#: an unbounded page under the word "bound".
MAX_PAGINATION_ITEMS = 10_000

_ID_PART = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_OPERATION_ID = re.compile(r"^[a-z][a-z0-9_]*$")
_FIELD_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
_SEMVER = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
_HOSTNAME = re.compile(
    r"^(?:localhost|(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
    r"|(?:\d{1,3}\.){3}\d{1,3})$"
)
_PLACEHOLDER = re.compile(r"^\{([a-z][a-z0-9_]*)\}$")
_PATH_SEGMENT_LITERAL = re.compile(r"^[A-Za-z0-9._~@:!\$&'()*+,;=-]+$")

#: Embedded-secret shapes a descriptor document must never carry. The list is
#: deliberately high-signal: descriptors name secret *references*, so any
#: match is a value that does not belong in the artifact.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk_(?:live|test)_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{15,}\b"),
    re.compile(r"\bnpm_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY(?: BLOCK)?-----"),
)

#: A ``Bearer``/``Basic`` scheme word followed by a credential run. The run
#: must contain a digit or base64 padding so prose ("bearer tokens carry...")
#: stays out of the matches — the other patterns are exact key shapes and
#: need no such filter.
_CREDENTIAL_RUN = re.compile(r"(?i)\b(?:bearer|basic)\s+([A-Za-z0-9._~+/=-]{12,})")

#: Required and optional envelope keys. Extra keys are refused, not ignored.
_REQUIRED_KEYS = (
    "descriptor_version",
    "id",
    "version",
    "title",
    "description",
    "transport",
    "capabilities",
    "operations",
)
_OPTIONAL_KEYS = ("secrets",)
_ALLOWED_KEYS = frozenset({*_REQUIRED_KEYS, *_OPTIONAL_KEYS})


def _reject(source: str, detail: str) -> DescriptorRejected:
    return DescriptorRejected(f"invalid tool descriptor ({source}): {detail}")


def _visible_text(value: object) -> str | None:
    """The value as display text, or ``None`` when it is not clean visible text.

    Display text is 1..128 characters (trimmed length respected), carries no
    control characters, and is not the empty string after stripping.
    """
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    if not stripped or len(stripped) > 128:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    return stripped


# ---------------------------------------------------------------------------
# Strict document loading: JSON and safe YAML, duplicate keys rejected
# ---------------------------------------------------------------------------


class _DuplicateKeyError(ValueError):
    """A JSON document repeated a mapping key."""


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """``object_pairs_hook`` that refuses any repeated key, at any depth."""
    seen: dict[str, Any] = {}
    for key, value in pairs:
        if key in seen:
            raise _DuplicateKeyError(key)
        seen[key] = value
    return seen


def _reject_duplicate_mapping_keys(node: yaml.Node | None, source: str) -> None:
    """Walk the composed node tree and refuse any repeated mapping key.

    The stdlib YAML parser silently keeps the last duplicate — here that is
    a rejection, because an ignored key is a constraint nobody read. Keys
    compare by ``(tag, value)``: ``1`` and ``"1"`` are distinct keys, two
    ``1:`` entries are not. Non-scalar keys construct to unhashable values
    (lists, mappings), which the constructing loader cannot hash, so they
    are rejected here by name.
    """
    if node is None:
        return
    if isinstance(node, yaml.MappingNode):
        seen: set[tuple[str, str]] = set()
        for key_node, value_node in node.value:
            if not isinstance(key_node, yaml.ScalarNode):
                raise _reject(
                    source,
                    f"not safe YAML: found unhashable mapping key {key_node!r}",
                )
            identity = (key_node.tag, key_node.value)
            if identity in seen:
                raise _reject(
                    source,
                    f"not safe YAML: found duplicate key {key_node.value!r}",
                )
            seen.add(identity)
            _reject_duplicate_mapping_keys(value_node, source)
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            _reject_duplicate_mapping_keys(item, source)


def _load_yaml(text: str, source: str) -> Any:
    """Parse safe YAML strictly: duplicate mapping keys are a rejection.

    ``yaml.SafeLoader`` cannot construct Python objects, so an
    ``!!python/object/apply:`` tag is a parse error, never an execution.
    Duplicate keys are refused by walking the composed node tree before the
    constructing load — the same compose-then-load discipline the Workshop
    library uses — rather than silencing a scanner over a loader subclass.
    """
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.error.YAMLError as exc:
        raise _reject(source, f"not safe YAML: {exc}") from exc
    _reject_duplicate_mapping_keys(root, source)
    try:
        return yaml.load(text, Loader=yaml.SafeLoader)
    except yaml.error.YAMLError as exc:
        raise _reject(source, f"not safe YAML: {exc}") from exc


def _load_document(raw: bytes, source: str) -> dict[str, Any]:
    """Decode raw bytes into a document dict: strict JSON first, then safe YAML.

    A document that parses as JSON is JSON; one that does not gets one chance
    as safe YAML. A JSON document with a duplicate key is rejected as such —
    it is never re-interpreted as YAML to rescue it.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise _reject(source, f"not valid UTF-8: {exc}") from exc
    try:
        parsed = json.loads(text, object_pairs_hook=_reject_duplicate_pairs)
    except _DuplicateKeyError as exc:
        raise _reject(source, f"duplicate key in JSON document: {exc!r}") from None
    except json.JSONDecodeError:
        parsed = _load_yaml(text, source)
    if not isinstance(parsed, dict):
        raise _reject(source, "top-level document must be a mapping")
    _scan_for_secret_material(parsed, source)
    return parsed


def _scan_for_secret_material(node: object, source: str) -> None:
    """Reject any string value shaped like embedded secret material.

    Walks every string in the parsed document — titles, descriptions, paths,
    labels, URLs. Keys are not scanned: a key the schema does not declare is
    already an unknown-key rejection, and operation ids such as
    ``lookup_key`` are legitimate names, not values.
    """
    for value in _string_leaves(node):
        for pattern in _SECRET_PATTERNS:
            if pattern.search(value) is not None:
                raise _reject(
                    source,
                    "embedded secret material in document strings; descriptors carry "
                    f"secret references (env-style names), never values: {value!r}",
                )
        run = _CREDENTIAL_RUN.search(value)
        if run is not None and any(ch.isdigit() or ch == "=" for ch in run.group(1)):
            raise _reject(
                source,
                "embedded secret material in document strings; descriptors carry "
                f"secret references (env-style names), never values: {value!r}",
            )


def _string_leaves(node: object) -> Iterator[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, Mapping):
        for value in node.values():
            yield from _string_leaves(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from _string_leaves(item)


# ---------------------------------------------------------------------------
# Validated representation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DescriptorField:
    """One typed input or output field of a descriptor operation."""

    name: str
    type: str
    description: str = ""
    #: Inputs only: where the value rides (``path`` / ``query`` / ``body``).
    where: str | None = None
    #: Inputs only. ``path`` inputs are always required.
    required: bool = False
    #: Outputs only: the field is an array of the declared scalar type.
    repeated: bool = False


@dataclass(frozen=True, slots=True)
class DescriptorPagination:
    """Bounded pagination: one integer query parameter with a finite ceiling."""

    parameter: str
    max_items: int
    default_items: int


@dataclass(frozen=True, slots=True)
class DescriptorErrorMapping:
    """One upstream HTTP status mapped onto a canonical host error code."""

    status: int
    error: str


@dataclass(frozen=True, slots=True)
class DescriptorDisplay:
    """Model- and operator-facing display hints for one operation."""

    label: str
    group: str = ""


@dataclass(frozen=True, slots=True)
class DescriptorTransport:
    """The one origin every operation path is relative to.

    ``https`` only, no userinfo, no query, no fragment. ``path_prefix`` (may
    be empty) is already validated as contained; the effective destination of
    an operation is ``path_prefix + path``.
    """

    base_url: str
    host: str
    port: int | None
    path_prefix: str


@dataclass(frozen=True, slots=True)
class DescriptorOperation:
    """One operation of a data-only tool, fixed method and all."""

    id: str
    method: str
    path: str
    authority: tuple[str, ...]
    inputs: tuple[DescriptorField, ...]
    outputs: tuple[DescriptorField, ...]
    pagination: DescriptorPagination | None
    errors: tuple[DescriptorErrorMapping, ...]
    display: DescriptorDisplay | None


@dataclass(frozen=True, slots=True)
class ToolDescriptor:
    """The validated representation one JSON or YAML document normalizes onto.

    Two documents that describe the same descriptor — whatever the authoring
    syntax — normalize to descriptors that are :func:`equivalent`. The
    snapshot anchors the SHA-256 of the exact bytes parsed, so what was
    inspected is provably what a certification later covered.
    """

    descriptor_version: int
    extension_id: str
    version: str
    title: str
    description: str
    transport: DescriptorTransport
    capabilities: tuple[str, ...]
    secrets: tuple[str, ...]
    operations: tuple[DescriptorOperation, ...]
    source_sha256: str

    @property
    def effect_floor(self) -> str:
        """The host-computed effect floor, from the one capability table.

        Reuses :func:`.contracts.capability_effect_floor` — classification is
        host-owned and computed from the requested capabilities, exactly as
        for code-entrypoint contracts. A descriptor always declares a
        transport, and a transport requires ``network.outbound``, so the
        floor is never below ``external-side-effect``.
        """
        floor = capability_effect_floor(self.capabilities)
        return floor.value if floor is not None else "read-only"

    @property
    def reversibility(self) -> ToolReversibility:
        """The canonical ADR-050 tier policy acts on for this descriptor."""
        return to_reversibility(EffectClass(self.effect_floor))

    def operation(self, operation_id: str) -> DescriptorOperation | None:
        """The operation with ``operation_id``, or ``None``."""
        for operation in self.operations:
            if operation.id == operation_id:
                return operation
        return None

    def destination(self, operation_id: str) -> str | None:
        """The absolute https URL one operation reaches, or ``None``.

        The composition the descriptor contract promises: the one declared
        origin (``host``, explicit ``port`` when present) with its validated
        ``path_prefix``, then the operation's relative path. Certification
        records these in the signed report; execution rides them later.
        """
        operation = self.operation(operation_id)
        if operation is None:
            return None
        port = "" if self.transport.port is None else f":{self.transport.port}"
        return f"https://{self.transport.host}{port}{self.transport.path_prefix}{operation.path}"

    def canonical_document(self) -> dict[str, Any]:
        """The normalized document this descriptor validates to.

        Deterministic: sorted object keys at serialization, typed values,
        optional sections present only when declared. Two equivalent
        documents produce byte-identical :meth:`to_canonical_bytes`.
        """
        document: dict[str, Any] = {
            "descriptor_version": self.descriptor_version,
            "id": self.extension_id,
            "version": self.version,
            "title": self.title,
            "description": self.description,
            "transport": {"base_url": self.transport.base_url},
            "capabilities": list(self.capabilities),
            "operations": [self._operation_document(op) for op in self.operations],
        }
        if self.secrets:
            document["secrets"] = list(self.secrets)
        return document

    @staticmethod
    def _operation_document(operation: DescriptorOperation) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "id": operation.id,
            "method": operation.method,
            "path": operation.path,
            "authority": list(operation.authority),
            "output": [_field_document(f) for f in operation.outputs],
        }
        if operation.inputs:
            entry["input"] = [_field_document(f) for f in operation.inputs]
        if operation.pagination is not None:
            entry["pagination"] = {
                "parameter": operation.pagination.parameter,
                "max_items": operation.pagination.max_items,
                "default_items": operation.pagination.default_items,
            }
        if operation.errors:
            entry["errors"] = [
                {"status": mapping.status, "error": mapping.error} for mapping in operation.errors
            ]
        if operation.display is not None:
            display: dict[str, Any] = {"label": operation.display.label}
            if operation.display.group:
                display["group"] = operation.display.group
            entry["display"] = display
        return entry

    def to_canonical_bytes(self) -> bytes:
        """The canonical JSON serialization of :meth:`canonical_document`."""
        return canonical_json_bytes(self.canonical_document())


def _field_document(field: DescriptorField) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": field.name, "type": field.type}
    if field.where is not None:
        entry["where"] = field.where
        entry["required"] = field.required
    if field.repeated:
        entry["repeated"] = True
    if field.description:
        entry["description"] = field.description
    return entry


def canonical_json_bytes(document: Mapping[str, Any]) -> bytes:
    """Canonical JSON: sorted keys, no whitespace, UTF-8, no escaped ASCII."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def equivalent(left: ToolDescriptor, right: ToolDescriptor) -> bool:
    """Whether two descriptors carry the same validated content.

    Compares the canonical serialization, not the source bytes: the same
    descriptor authored as JSON and as YAML is equivalent (their source
    digests necessarily differ), and a descriptor re-parsed from its own
    canonical bytes is equivalent to the original. The canonical bytes are
    the one content identity — sorted keys, no whitespace — so byte equality
    here is exactly document equality.
    """
    return left.to_canonical_bytes() == right.to_canonical_bytes()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def parse_tool_descriptor(raw: bytes, *, source: str = "tool-descriptor") -> ToolDescriptor:
    """Parse and validate descriptor bytes into the shared representation.

    Accepts strict JSON or safe YAML and normalizes both onto one
    :class:`ToolDescriptor`. Rejects, before anything can activate the
    package: duplicate keys, unknown keys, unsupported envelope versions,
    unrecognized operations (method or shape), arbitrary code (a YAML object
    tag cannot survive the safe loader; there is no code-shaped field to
    smuggle), embedded secret material, unsafe destinations, privilege
    escalation (an operation reaching beyond the descriptor's own declared
    authority), and invalid mappings (unknown canonical error codes, statuses
    outside 400..599, duplicated statuses, path placeholders that do not map
    one-to-one onto declared typed inputs, pagination parameters that are not
    declared integer query inputs).
    """
    document = _load_document(raw, source)
    _validate_envelope_keys(document, source)
    _validate_descriptor_version(document, source)
    extension_id = _validate_identity(document, source)
    version = _validate_version(document, source)
    title = _validate_title(document, source)
    description = _validate_description(document, source)
    transport = _validate_transport(document["transport"], source)
    capabilities = _validate_capabilities(document, source)
    secrets = _validate_secrets(document, source)
    operations = _validate_operations(document, source, capabilities)

    descriptor = ToolDescriptor(
        descriptor_version=SUPPORTED_DESCRIPTOR_VERSION,
        extension_id=extension_id,
        version=version,
        title=title,
        description=description,
        transport=transport,
        capabilities=capabilities,
        secrets=secrets,
        operations=operations,
        source_sha256=hashlib.sha256(raw).hexdigest(),
    )
    return descriptor


def _validate_envelope_keys(document: Mapping[str, Any], source: str) -> None:
    unknown = sorted(set(document) - _ALLOWED_KEYS)
    if unknown:
        raise _reject(source, f"unknown descriptor keys: {unknown}")
    missing = [key for key in _REQUIRED_KEYS if key not in document]
    if missing:
        raise _reject(source, f"missing descriptor keys: {missing}")


def _validate_descriptor_version(document: Mapping[str, Any], source: str) -> None:
    value = document["descriptor_version"]
    if isinstance(value, bool) or not isinstance(value, int):
        raise _reject(source, f"descriptor_version must be an integer, got {value!r}")
    if value != SUPPORTED_DESCRIPTOR_VERSION:
        raise _reject(
            source,
            f"unsupported descriptor_version: {value!r} "
            f"(this host validates version {SUPPORTED_DESCRIPTOR_VERSION})",
        )


def _validate_identity(document: Mapping[str, Any], source: str) -> str:
    value = document["id"]
    if not isinstance(value, str):
        raise _reject(source, f"id must be a string, got {value!r}")
    parts = value.split(".")
    if len(parts) != 2 or any(_ID_PART.match(part) is None for part in parts):
        raise _reject(source, f"id {value!r} must be 'publisher.name' in slug case")
    return value


def _validate_version(document: Mapping[str, Any], source: str) -> str:
    value = document["version"]
    if not isinstance(value, str) or _SEMVER.match(value) is None:
        raise _reject(source, f"version must be semver X.Y.Z, got {value!r}")
    return value


def _validate_title(document: Mapping[str, Any], source: str) -> str:
    value = _visible_text(document["title"])
    if value is None:
        raise _reject(source, "title must be 1-128 characters of visible text")
    return value


def _validate_description(document: Mapping[str, Any], source: str) -> str:
    value = document["description"]
    if not isinstance(value, str):
        raise _reject(source, "description must be a string")
    stripped = value.strip()
    if not stripped or len(stripped) > 512:
        raise _reject(source, "description must be 1-512 characters of visible text")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise _reject(source, "description must not carry control characters")
    return stripped


def _validate_transport(raw: object, source: str) -> DescriptorTransport:
    if not isinstance(raw, dict) or set(raw) != {"base_url"}:
        raise _reject(source, "transport must be an object with exactly base_url")
    base_url = raw["base_url"]
    if not isinstance(base_url, str) or "\\" in base_url:
        raise _reject(source, f"transport.base_url {base_url!r} is not a clean https URL")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in base_url):
        raise _reject(source, "transport.base_url must not carry control characters")
    hostname, port, prefix = _parse_base_url(base_url, source)
    if prefix:
        _validate_relative_path(prefix, source, what="transport.base_url path prefix")
    return DescriptorTransport(base_url=base_url, host=hostname, port=port, path_prefix=prefix)


def _validate_origin_shape(parts: SplitResult, source: str) -> int | None:
    """Reject an origin that is not a clean https endpoint; return its port."""
    if parts.scheme != "https":
        raise _reject(source, f"transport.base_url must use https, got scheme {parts.scheme!r}")
    if parts.username is not None or parts.password is not None:
        raise _reject(source, "transport.base_url must not carry embedded credentials")
    if parts.query or parts.fragment:
        raise _reject(source, "transport.base_url must not carry a query or fragment")
    if parts.port is None:
        return None
    port = parts.port  # urlsplit raises ValueError for out-of-range ports
    if not 1 <= port <= 65535:
        raise _reject(source, f"transport.base_url port {port} is not a real port")
    return port


def _parse_base_url(base_url: str, source: str) -> tuple[str, int | None, str]:
    """Split a validated-origin URL into (hostname, port, path prefix)."""
    try:
        parts = urlsplit(base_url)
        port = _validate_origin_shape(parts, source)
        hostname = (parts.hostname or "").lower()
    except ValueError as exc:
        raise _reject(
            source, f"transport.base_url {base_url!r} is not a valid URL: {exc}"
        ) from None
    if not hostname or _HOSTNAME.match(hostname) is None:
        raise _reject(source, f"transport.base_url host {hostname!r} is not a valid hostname")
    return hostname, port, parts.path


def _validate_capabilities(document: Mapping[str, Any], source: str) -> tuple[str, ...]:
    raw = document["capabilities"]
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise _reject(source, "capabilities must be a list of strings")
    unknown = sorted(set(raw) - CAPABILITY_VOCABULARY)
    if unknown:
        raise _reject(
            source,
            f"unknown capabilities: {', '.join(unknown)} "
            f"(closed vocabulary: {sorted(CAPABILITY_VOCABULARY)})",
        )
    duplicates = sorted({item for item in raw if raw.count(item) > 1})
    if duplicates:
        raise _reject(source, f"duplicate capabilities: {duplicates}")
    if "network.outbound" not in raw:
        raise _reject(
            source,
            "a data-only descriptor declares a transport and therefore reaches "
            "outside the deployment: it must request the 'network.outbound' capability",
        )
    return tuple(raw)


def _validate_secrets(document: Mapping[str, Any], source: str) -> tuple[str, ...]:
    raw = document.get("secrets")
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise _reject(source, "secrets must be a list of env-style names")
    for name in raw:
        if _SECRET_NAME.match(name) is None:
            raise _reject(
                source,
                f"secret reference {name!r} must be an env-style name "
                "([A-Z][A-Z0-9_]*); descriptors name secrets, never values",
            )
    duplicates = sorted({item for item in raw if raw.count(item) > 1})
    if duplicates:
        raise _reject(source, f"duplicate secret references: {duplicates}")
    return tuple(raw)


def _validate_operations(
    document: Mapping[str, Any], source: str, capabilities: tuple[str, ...]
) -> tuple[DescriptorOperation, ...]:
    raw = document["operations"]
    if not isinstance(raw, list) or not raw:
        raise _reject(source, "operations must be a non-empty list")
    seen_ids: set[str] = set()
    operations: list[DescriptorOperation] = []
    for entry in raw:
        operation = _validate_operation(entry, source, capabilities)
        if operation.id in seen_ids:
            raise _reject(source, f"duplicate operation id: {operation.id!r}")
        seen_ids.add(operation.id)
        operations.append(operation)
    return tuple(operations)


_OPERATION_REQUIRED_KEYS = ("id", "method", "path", "output")
_OPERATION_OPTIONAL_KEYS = ("input", "authority", "pagination", "errors", "display")
_OPERATION_ALLOWED_KEYS = frozenset({*_OPERATION_REQUIRED_KEYS, *_OPERATION_OPTIONAL_KEYS})


def _validate_operation(
    raw: object, source: str, capabilities: tuple[str, ...]
) -> DescriptorOperation:
    if not isinstance(raw, dict):
        raise _reject(source, "each operation must be an object")
    unknown = sorted(set(raw) - _OPERATION_ALLOWED_KEYS)
    if unknown:
        raise _reject(source, f"unknown operation keys: {unknown}")
    missing = [key for key in _OPERATION_REQUIRED_KEYS if key not in raw]
    if missing:
        raise _reject(source, f"missing operation keys: {missing}")

    operation_id = raw["id"]
    if not isinstance(operation_id, str) or _OPERATION_ID.match(operation_id) is None:
        raise _reject(source, f"operation id {operation_id!r} must match [a-z][a-z0-9_]*")
    method = raw["method"]
    if method not in HTTP_METHODS:
        raise _reject(
            source,
            f"unrecognized operation method {method!r} (closed vocabulary: {sorted(HTTP_METHODS)})",
        )
    path = raw["path"]
    if not isinstance(path, str):
        raise _reject(source, f"operation path must be a string, got {path!r}")

    authority = _validate_operation_authority(raw, source, capabilities)
    inputs = _validate_input_fields(raw.get("input"), source, method, operation_id)
    outputs = _validate_output_fields(raw["output"], source, operation_id)
    placeholders = _parse_path_placeholders(path, source, operation_id)
    _validate_placeholder_mapping(placeholders, inputs, source, operation_id)
    pagination = _validate_pagination(raw.get("pagination"), source, operation_id, inputs)
    errors = _validate_error_mapping(raw.get("errors"), source, operation_id)
    display = _validate_display(raw.get("display"), source, operation_id)

    return DescriptorOperation(
        id=operation_id,
        method=method,
        path=path,
        authority=authority,
        inputs=inputs,
        outputs=outputs,
        pagination=pagination,
        errors=errors,
        display=display,
    )


def _validate_operation_authority(
    raw: Mapping[str, Any], source: str, capabilities: tuple[str, ...]
) -> tuple[str, ...]:
    declared = raw.get("authority")
    if declared is None:
        return ()
    if not isinstance(declared, list) or not all(isinstance(item, str) for item in declared):
        raise _reject(source, "operation authority must be a list of strings")
    unknown = sorted(set(declared) - CAPABILITY_VOCABULARY)
    if unknown:
        raise _reject(
            source,
            f"unknown capabilities in operation authority: {', '.join(unknown)} "
            f"(closed vocabulary: {sorted(CAPABILITY_VOCABULARY)})",
        )
    undeclared = sorted(set(declared) - set(capabilities))
    if undeclared:
        raise _reject(
            source,
            "privilege escalation: operation authority reaches beyond the "
            f"descriptor's own capabilities: {', '.join(undeclared)}",
        )
    duplicates = sorted({item for item in declared if declared.count(item) > 1})
    if duplicates:
        raise _reject(source, f"duplicate capabilities in operation authority: {duplicates}")
    return tuple(declared)


_INPUT_REQUIRED_KEYS = ("name", "where", "type")
_INPUT_OPTIONAL_KEYS = ("required", "description")
_INPUT_ALLOWED_KEYS = frozenset({*_INPUT_REQUIRED_KEYS, *_INPUT_OPTIONAL_KEYS})

_OUTPUT_REQUIRED_KEYS = ("name", "type")
_OUTPUT_OPTIONAL_KEYS = ("repeated", "description")
_OUTPUT_ALLOWED_KEYS = frozenset({*_OUTPUT_REQUIRED_KEYS, *_OUTPUT_OPTIONAL_KEYS})


def _validate_input_fields(
    raw: object, source: str, method: str, operation_id: str
) -> tuple[DescriptorField, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise _reject(source, f"operation {operation_id!r}: input must be a list")
    fields: list[DescriptorField] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise _reject(source, f"operation {operation_id!r}: each input must be an object")
        _validate_entry_keys(
            entry,
            allowed_keys=_INPUT_ALLOWED_KEYS,
            required_keys=_INPUT_REQUIRED_KEYS,
            what="input",
            source=source,
            operation_id=operation_id,
        )
        field = _validate_input_field(entry, source, method, operation_id)
        if field.name in seen:
            raise _reject(
                source, f"operation {operation_id!r}: duplicate input name {field.name!r}"
            )
        seen.add(field.name)
        fields.append(field)
    return tuple(fields)


def _validate_input_field(
    entry: Mapping[str, Any], source: str, method: str, operation_id: str
) -> DescriptorField:
    """Validate one typed input entry (name/where/type/required)."""
    name = entry["name"]
    if not isinstance(name, str) or _FIELD_NAME.match(name) is None:
        raise _reject(
            source, f"operation {operation_id!r}: input name {name!r} must match [a-z][a-z0-9_]*"
        )
    where = entry["where"]
    if where not in FIELD_LOCATIONS:
        raise _reject(
            source,
            f"operation {operation_id!r}: unrecognized input location {where!r} "
            f"(closed vocabulary: {sorted(FIELD_LOCATIONS)})",
        )
    field_type = entry["type"]
    if field_type not in FIELD_TYPES:
        raise _reject(
            source,
            f"operation {operation_id!r}: unknown input type {field_type!r} "
            f"(closed vocabulary: {sorted(FIELD_TYPES)})",
        )
    required = entry.get("required", False)
    if not isinstance(required, bool):
        raise _reject(
            source, f"operation {operation_id!r}: input {name!r} required must be a boolean"
        )
    if where == "path" and not required:
        raise _reject(source, f"operation {operation_id!r}: path input {name!r} must be required")
    if where == "body" and method not in BODY_METHODS:
        raise _reject(
            source,
            f"operation {operation_id!r}: method {method} carries no request body, "
            f"so input {name!r} cannot declare where 'body'",
        )
    description = _validate_field_description(entry.get("description"), source, operation_id)
    return DescriptorField(
        name=name,
        type=field_type,
        description=description,
        where=where,
        required=required,
    )


def _validate_entry_keys(
    entry: Mapping[str, Any],
    *,
    allowed_keys: frozenset[str],
    required_keys: tuple[str, ...],
    what: str,
    source: str,
    operation_id: str,
) -> None:
    """Unknown keys are rejections, never ignored; required keys must exist."""
    unknown = sorted(set(entry) - allowed_keys)
    if unknown:
        raise _reject(source, f"operation {operation_id!r}: unknown {what} keys: {unknown}")
    missing = [key for key in required_keys if key not in entry]
    if missing:
        raise _reject(source, f"operation {operation_id!r}: missing {what} keys: {missing}")


def _validate_output_fields(
    raw: object, source: str, operation_id: str
) -> tuple[DescriptorField, ...]:
    if not isinstance(raw, list) or not raw:
        raise _reject(
            source,
            f"operation {operation_id!r}: output must be a non-empty list of typed fields",
        )
    fields: list[DescriptorField] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise _reject(source, f"operation {operation_id!r}: each output must be an object")
        field = _validate_output_field(entry, source, operation_id)
        if field.name in seen:
            raise _reject(
                source, f"operation {operation_id!r}: duplicate output name {field.name!r}"
            )
        seen.add(field.name)
        fields.append(field)
    return tuple(fields)


def _validate_output_field(
    entry: Mapping[str, Any], source: str, operation_id: str
) -> DescriptorField:
    """Validate one typed output entry (name/type/repeated/description)."""
    _validate_entry_keys(
        entry,
        allowed_keys=_OUTPUT_ALLOWED_KEYS,
        required_keys=_OUTPUT_REQUIRED_KEYS,
        what="output",
        source=source,
        operation_id=operation_id,
    )
    name = entry["name"]
    if not isinstance(name, str) or _FIELD_NAME.match(name) is None:
        raise _reject(
            source,
            f"operation {operation_id!r}: output name {name!r} must match [a-z][a-z0-9_]*",
        )
    field_type = entry["type"]
    if field_type not in FIELD_TYPES:
        raise _reject(
            source,
            f"operation {operation_id!r}: unknown output type {field_type!r} "
            f"(closed vocabulary: {sorted(FIELD_TYPES)})",
        )
    repeated = entry.get("repeated", False)
    if not isinstance(repeated, bool):
        raise _reject(
            source, f"operation {operation_id!r}: output {name!r} repeated must be a boolean"
        )
    description = _validate_field_description(entry.get("description"), source, operation_id)
    return DescriptorField(name=name, type=field_type, description=description, repeated=repeated)


def _validate_field_description(raw: object, source: str, operation_id: str) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise _reject(source, f"operation {operation_id!r}: field description must be a string")
    stripped = raw.strip()
    if len(stripped) > 256:
        raise _reject(
            source, f"operation {operation_id!r}: field description must be at most 256 characters"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise _reject(
            source,
            f"operation {operation_id!r}: field description must not carry control characters",
        )
    return stripped


def _validate_relative_root(path: str, source: str, operation_id: str) -> None:
    """The operation path is a rooted, relative, plain-ASCII string."""
    if not isinstance(path, str) or not path.startswith("/"):
        raise _reject(
            source, f"operation {operation_id!r}: path {path!r} must be relative (start with '/')"
        )
    if any(ord(ch) < 32 or ord(ch) == 127 or ch == "%" for ch in path):
        raise _reject(
            source,
            f"operation {operation_id!r}: path must be plain visible ASCII "
            "(no control characters, no percent-encoding)",
        )


def _validate_path_segment(segment: str, source: str, operation_id: str) -> str | None:
    """Validate one path segment; return its placeholder name, or ``None``."""
    placeholder = _PLACEHOLDER.match(segment)
    if placeholder is not None:
        return placeholder.group(1)
    if "\\" in segment or any(ch in segment for ch in ("?", "#", "{", "}")):
        raise _reject(
            source,
            f"operation {operation_id!r}: path segment {segment!r} carries a "
            "delimiter (backslash, query, fragment, or stray brace)",
        )
    if segment in (".", ".."):
        raise _reject(
            source,
            f"operation {operation_id!r}: path segment {segment!r} is traversal",
        )
    if _PATH_SEGMENT_LITERAL.match(segment) is None:
        raise _reject(
            source,
            f"operation {operation_id!r}: path segment {segment!r} is not a "
            "literal or a {name} placeholder",
        )
    return None


def _parse_path_placeholders(path: str, source: str, operation_id: str) -> list[str]:
    """Validate the path shape and return its placeholders in order."""
    _validate_relative_root(path, source, operation_id)
    placeholders: list[str] = []
    for segment in path.split("/")[1:]:
        if not segment:
            raise _reject(
                source, f"operation {operation_id!r}: path must not contain empty segments"
            )
        placeholder = _validate_path_segment(segment, source, operation_id)
        if placeholder is not None:
            placeholders.append(placeholder)
    return placeholders


def _validate_placeholder_mapping(
    placeholders: list[str],
    inputs: tuple[DescriptorField, ...],
    source: str,
    operation_id: str,
) -> None:
    """The path's placeholders and the declared path inputs must map exactly."""
    path_inputs = [field.name for field in inputs if field.where == "path"]
    undeclared = sorted(set(placeholders) - set(path_inputs))
    if undeclared:
        raise _reject(
            source,
            f"operation {operation_id!r}: invalid mapping: path placeholders without a "
            f"declared typed path input: {', '.join(undeclared)}",
        )
    unused = sorted(set(path_inputs) - set(placeholders))
    if unused:
        raise _reject(
            source,
            f"operation {operation_id!r}: invalid mapping: declared path inputs the "
            f"path never uses: {', '.join(unused)}",
        )
    repeated = sorted({name for name in placeholders if placeholders.count(name) > 1})
    if repeated:
        raise _reject(
            source,
            f"operation {operation_id!r}: invalid mapping: path repeats placeholders: "
            f"{', '.join(repeated)}",
        )


def _validate_pagination_parameter(
    parameter: object,
    source: str,
    operation_id: str,
    inputs: tuple[DescriptorField, ...],
) -> str:
    """The pagination parameter must be a declared integer query input."""
    if not isinstance(parameter, str) or _FIELD_NAME.match(parameter) is None:
        raise _reject(
            source, f"operation {operation_id!r}: pagination parameter {parameter!r} is not a name"
        )
    matching = [
        field
        for field in inputs
        if field.name == parameter and field.where == "query" and field.type == "integer"
    ]
    if not matching:
        raise _reject(
            source,
            f"operation {operation_id!r}: invalid mapping: pagination parameter "
            f"{parameter!r} is not a declared integer query input",
        )
    return parameter


def _validate_pagination_max(value: object, source: str, operation_id: str) -> int:
    """The page ceiling is mandatory and finite; booleans are not integers."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise _reject(
            source, f"operation {operation_id!r}: pagination max_items must be an integer"
        )
    if not 1 <= value <= MAX_PAGINATION_ITEMS:
        raise _reject(
            source,
            f"operation {operation_id!r}: pagination max_items {value} is unbounded "
            f"(must be 1..{MAX_PAGINATION_ITEMS})",
        )
    return value


def _validate_pagination_default(
    value: object, max_items: int, source: str, operation_id: str
) -> int:
    """The default page size sits within the declared ceiling."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise _reject(
            source, f"operation {operation_id!r}: pagination default_items must be an integer"
        )
    if not 1 <= value <= max_items:
        raise _reject(
            source,
            f"operation {operation_id!r}: pagination default_items {value} must be "
            f"within 1..max_items ({max_items})",
        )
    return value


def _validate_pagination(
    raw: object,
    source: str,
    operation_id: str,
    inputs: tuple[DescriptorField, ...],
) -> DescriptorPagination | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"parameter", "max_items", "default_items"}:
        raise _reject(
            source,
            f"operation {operation_id!r}: pagination must be an object with exactly "
            "parameter, max_items, default_items",
        )
    parameter = _validate_pagination_parameter(raw["parameter"], source, operation_id, inputs)
    max_items = _validate_pagination_max(raw["max_items"], source, operation_id)
    default_items = _validate_pagination_default(
        raw["default_items"], max_items, source, operation_id
    )
    return DescriptorPagination(
        parameter=parameter, max_items=max_items, default_items=default_items
    )


def _validate_error_entry(
    entry: object, source: str, operation_id: str, seen_statuses: set[int]
) -> DescriptorErrorMapping:
    """One status→canonical-code mapping, deduplicated by status."""
    if not isinstance(entry, dict) or set(entry) != {"status", "error"}:
        raise _reject(
            source,
            f"operation {operation_id!r}: each error mapping must be an object "
            "with exactly status and error",
        )
    status = entry["status"]
    if isinstance(status, bool) or not isinstance(status, int) or not 400 <= status <= 599:
        raise _reject(
            source,
            f"operation {operation_id!r}: invalid mapping: status {status!r} must be "
            "an HTTP error status (400..599)",
        )
    if status in seen_statuses:
        raise _reject(
            source,
            f"operation {operation_id!r}: invalid mapping: status {status} mapped twice",
        )
    seen_statuses.add(status)
    error = entry["error"]
    if error not in DESCRIPTOR_ERROR_CODES:
        raise _reject(
            source,
            f"operation {operation_id!r}: invalid mapping: {error!r} is not a "
            f"canonical error code (closed vocabulary: {sorted(DESCRIPTOR_ERROR_CODES)})",
        )
    return DescriptorErrorMapping(status=status, error=error)


def _validate_error_mapping(
    raw: object, source: str, operation_id: str
) -> tuple[DescriptorErrorMapping, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise _reject(source, f"operation {operation_id!r}: errors must be a list")
    mappings: list[DescriptorErrorMapping] = []
    seen_statuses: set[int] = set()
    for entry in raw:
        mappings.append(_validate_error_entry(entry, source, operation_id, seen_statuses))
    return tuple(mappings)


def _validate_display(raw: object, source: str, operation_id: str) -> DescriptorDisplay | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or not set(raw) <= {"label", "group"} or "label" not in raw:
        raise _reject(source, f"operation {operation_id!r}: display must be an object with a label")
    label = _visible_text(raw["label"])
    if label is None:
        raise _reject(
            source,
            f"operation {operation_id!r}: display label must be 1-128 characters of visible text",
        )
    group = ""
    group_raw = raw.get("group")
    if group_raw is not None:
        cleaned = _visible_text(group_raw)
        if cleaned is None:
            raise _reject(
                source,
                f"operation {operation_id!r}: display group must be 1-128 characters of "
                "visible text",
            )
        group = cleaned
    return DescriptorDisplay(label=label, group=group)


def _validate_relative_path(path: str, source: str, *, what: str) -> None:
    """Validate a relative path fragment (transport prefix) for containment."""
    if any(ord(ch) < 32 or ord(ch) == 127 or ch == "%" for ch in path):
        raise _reject(
            source, f"{what} must be plain visible ASCII (no control characters, no encoding)"
        )
    if "\\" in path:
        raise _reject(source, f"{what} must not carry backslashes")
    segments = path.split("/")[1:]
    for segment in segments:
        if segment in (".", ".."):
            raise _reject(source, f"{what} must not traverse ({segment!r} segment)")
        if _PATH_SEGMENT_LITERAL.match(segment) is None:
            raise _reject(source, f"{what} segment {segment!r} is not a plain literal")


# ---------------------------------------------------------------------------
# Cross-validation against the accepted package contract
# ---------------------------------------------------------------------------


def validate_against_contract(descriptor: ToolDescriptor, contract: ExtensionContract) -> None:
    """Refuse a descriptor that reaches beyond its accepted package contract.

    This is the privilege-escalation gate that spans documents: the
    descriptor was validated on its own at parse time; here the host checks
    it against the *manifest contract it ships with* before activation —

    * same identity: the descriptor cannot wear another package's id or
      version (contract drift, in the discipline of the #3016 drift guard);
    * the ``tool`` family (a skill is not a data-only HTTP tool);
    * every capability the descriptor requests is one the manifest
      requested, and every secret it names is one the manifest declared —
      a data document cannot mint authority the package was never granted.
    """
    if contract.family != ExtensionFamily.TOOL:
        raise DescriptorRejected(
            f"{descriptor.extension_id}: a data-only tool descriptor attaches to a "
            f"'tool'-family package, not {contract.family!r}"
        )
    if descriptor.extension_id != contract.extension_id:
        raise DescriptorRejected(
            f"{descriptor.extension_id}: descriptor id does not match the package "
            f"contract id {contract.extension_id!r}"
        )
    if descriptor.version != contract.version:
        raise DescriptorRejected(
            f"{descriptor.extension_id}: descriptor version {descriptor.version!r} does not "
            f"match the package version {contract.version!r}"
        )
    beyond = sorted(set(descriptor.capabilities) - set(contract.capabilities))
    if beyond:
        raise DescriptorRejected(
            f"{descriptor.extension_id}: privilege escalation: descriptor requests "
            f"authority the package manifest never declared: {', '.join(beyond)}"
        )
    undeclared = sorted(set(descriptor.secrets) - set(contract.secret_refs))
    if undeclared:
        raise DescriptorRejected(
            f"{descriptor.extension_id}: descriptor names secrets the package manifest "
            f"never declared: {', '.join(undeclared)}"
        )
