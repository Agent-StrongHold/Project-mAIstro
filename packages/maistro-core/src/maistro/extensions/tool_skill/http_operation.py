"""Compile one approved generic HTTP operation through governed extension
execution (M9 PI-3, issue #3129).

A *descriptor* is the data-only behavior document of a ``tool``-family
extension package: instead of shipping code, the package ships one JSON
object describing a single HTTP call — method, resource origin, path
template, structured parameters, an optional secret reference, and the
response contract. :func:`compile_http_operation` compiles an **approved**
descriptor — one bound to a manifest that already passed the #964 contract —
into the *existing* registered capability: a normal
``extension.tool:<id>`` registration in the :class:`ExtensionToolCatalog`
whose handler is provided by the host, not imported from the package.

What the host owns here, and what it refuses to let go of:

* **Resource origin and secret reference are bound locally.** The origin is
  validated against the approved manifest's ``network.allow`` hosts at
  compile time and then pinned into the descriptor; the secret reference is
  validated against the manifest's ``secrets`` names. Both ride into the
  canonical Binding's ``config["http_operation"]`` when the compiled tool is
  bound (:meth:`CompiledHttpOperation.binding`), so the durable
  authorization artifact names exactly where the effect may reach and which
  named secret it may resolve. Every dispatch revalidates that the Binding
  handed in still carries exactly that fragment (:class:`BindingAuthorityError`
  otherwise) — the ledger can never record one authority while the handler
  exercised another. Secret **values** are never stored anywhere:
  the host-resolved :class:`SecretSource` supplies the value just in time at
  dispatch, the way the credential pool treats credential references.
* **Structured parameter conversions only.** Every call argument must be a
  parameter the descriptor declared, converted per its declared scalar type
  (``string``/``integer``/``number``/``boolean``) — no expressions, no
  templates, no code. Undeclared argument names are refused before anything
  else happens, so widget or model input can never add a query parameter,
  header, or path segment, change the method, or redirect the origin. The
  authority a call exercises is fixed by the approved descriptor; caller
  input only fills declared holes in it.
* **Effect classification, trust, quotas, deadlines, idempotency,
  cancellation and audit stay in host services.** The compiled handler does
  one thing — validate input, build the declared request, perform the
  transport, validate the declared response — and every admission, ledger and
  audit decision is made by the same canonical seam every other tool crosses
  (:func:`invoke_extension_tool`). The outbound transport is the shared
  guarded client pool, so the one outbound policy guards these calls exactly
  like every other egress in the engine.

Durable-state mapping. The Invocation ledger's vocabulary is
COMPLETED / FAILED / UNKNOWN, where FAILED means "provably no external
effect occurred" (a provider may raise :class:`EffectNotApplied` only then)
and UNKNOWN means "the exchange happened; the remote outcome cannot be
proven absent". The compiled operation raises the typed families below so
the durable row lands honestly:

=====================================  ==============================  ==========
case                                   exception                       ledger row
=====================================  ==============================  ==========
rejected input / unbound secret        ``OperationInputRejected`` /    FAILED
(before any transport)                 ``OperationSecretUnbound``
origin unreachable (nothing sent)      ``OperationUnreachable``        FAILED
throttled on a declared read method    ``OperationThrottled``          FAILED
response invalid or unexpected status  ``OperationResponseInvalid``    UNKNOWN
exchange interrupted mid-flight        ``OperationUnknownOutcome``     UNKNOWN
cancellation / deadline expiry         canonical cancellation mapping  UNKNOWN
=====================================  ==============================  ==========

Throttling on a *read* method (GET/HEAD) is a refusal the server sent before
processing the request, so no read occurred and the row is FAILED — the
retryable state. For a mutating method an error response cannot prove the
remote did not apply the change, so it falls to the response contract
(UNKNOWN). An unexpected status or unparseable body means the exchange
*completed* — the read (or write) landed and only the payload is unusable —
so it is UNKNOWN, matching the shipped convention for remote error
responses (e.g. the discovery-source provider's HTTP error family). Policy
denial never reaches the handler, so a denied call dispatches no transport
at all (AC: denied inputs cause no transport).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable
from urllib.parse import quote, urlencode, urlsplit

import httpx

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.invocation import EffectNotApplied
from maistro.extensions.tool_skill.contracts import (
    ContractError,
    EffectClass,
    ExtensionContract,
    effect_risk,
)
from maistro.extensions.tool_skill.execution import (
    ExtensionToolOutcome,
    invoke_extension_tool,
)
from maistro.extensions.tool_skill.registration import (
    ExtensionToolCatalog,
    RegisteredExtensionTool,
)
from maistro.http import get_shared_client
from maistro.security.outbound import OutboundBlockedError, outbound_origin

#: The descriptor document lives under this key of the package's entrypoint
#: object. One package binds one generic HTTP operation (issue #3129 is the
#: "one operation" slice), so the descriptor is not a list and has no ids.
OPERATION_KEY = "operation"

#: The Binding-config key the compiled operation's authority rides under
#: (see :meth:`CompiledHttpOperation.binding`). Dispatch revalidates that
#: this fragment is present and exactly matches the compiled descriptor
#: before anything is admitted or transported.
OPERATION_CONFIG_KEY = "http_operation"

#: The closed method vocabulary. GET/HEAD are the read methods: the only
#: methods whose refused exchange (throttling) proves no effect occurred.
READ_METHODS = frozenset({"GET", "HEAD"})

_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"})

#: The closed scalar conversions. These are the ONLY conversions a parameter
#: may declare: structured, total, and readable — never code.
PARAMETER_TYPES = frozenset({"string", "integer", "number", "boolean"})

_PARAMETER_LOCATIONS = frozenset({"path", "query"})

_PATH_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: Env-style secret names, exactly as the manifest contract parses them.
_SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")

#: Statuses the transport-level throttle mapping treats as "refused before
#: processing" when the descriptor does not override the set.
DEFAULT_THROTTLED_STATUSES = frozenset({429})

_TRANSPORT_TIMEOUT_S = 10.0


class HttpOperationError(ContractError):
    """The descriptor violates the HTTP-operation compile contract."""


class BindingAuthorityError(ContractError):
    """A dispatch was handed a Binding that does not carry the compiled
    operation's authority.

    The durable authorization artifact must name exactly what will run. A
    Binding whose :data:`OPERATION_CONFIG_KEY` fragment is missing, narrowed,
    or edited beside the compiled descriptor would make the Invocation ledger
    record one authority while the handler exercised another — refused before
    any policy evaluation, Invocation creation, or transport. This is a
    caller error (the Binding passed is not the one the compile step issued
    through :meth:`CompiledHttpOperation.binding`), not a policy decision.
    """


# ---------------------------------------------------------------------------
# Durable-state families. EffectNotApplied subclasses terminalize FAILED
# ("provably no external effect"); the plain RuntimeErrors terminalize
# UNKNOWN ("the exchange happened"). The machine-readable ``http_operation_*``
# prefix follows the shipped convention (discovery_source_http_error et al.)
# so a caller can branch without parsing prose.
# ---------------------------------------------------------------------------


class OperationInputRejected(EffectNotApplied):
    """A call argument failed the declared parameter contract — no transport."""


class OperationSecretUnbound(EffectNotApplied):
    """The locally bound secret reference has no value on this node — no
    transport: an unauthenticated call never leaves the deployment."""


class OperationUnreachable(EffectNotApplied):
    """The origin refused the connection before any request bytes — no effect."""


class OperationThrottled(EffectNotApplied):
    """A declared read was refused before processing (e.g. HTTP 429) — no
    effect occurred, and the row is the retryable FAILED state."""


class OperationResponseInvalid(RuntimeError):
    """The exchange completed but the response broke the declared contract."""


class OperationUnknownOutcome(RuntimeError):
    """The exchange was interrupted after the request was sent."""


# ---------------------------------------------------------------------------
# The two host-injected seams: transport and secret source.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OperationResponse:
    """One completed HTTP exchange, as the transport observed it."""

    status: int
    headers: Mapping[str, str]
    content: bytes


@runtime_checkable
class OperationTransport(Protocol):
    """The host-injected outbound seam for one compiled operation.

    Production installs :class:`SharedClientTransport` (the shared, guarded
    client pool); tests install a recording fake. The transport raises the
    typed families above for reachability/interruption, or returns a
    completed :class:`OperationResponse`.
    """

    async def request(
        self, method: str, url: str, *, headers: Mapping[str, str]
    ) -> OperationResponse: ...


class SharedClientTransport:
    """Production transport over the shared guarded httpx client pool.

    The shared pool applies the one outbound policy to every hop, so an
    extension-declared origin is validated exactly like every other egress —
    no special allowance is carved out here for package-declared hosts.
    """

    async def request(
        self, method: str, url: str, *, headers: Mapping[str, str]
    ) -> OperationResponse:
        client = get_shared_client(timeout=_TRANSPORT_TIMEOUT_S)
        try:
            response = await client.request(method, url, headers=dict(headers))
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise OperationUnreachable(f"http_operation_unreachable {exc}") from exc
        except OutboundBlockedError as exc:
            # The one outbound policy refused the target before the request
            # left the process — provably no effect, the same honest family
            # an unreachable origin gets (see the discovery-source provider).
            raise OperationUnreachable(
                f"http_operation_unreachable refused by the outbound policy: {exc}"
            ) from exc
        except httpx.TransportError as exc:
            raise OperationUnknownOutcome(
                f"http_operation_unknown {type(exc).__name__}: {exc}"
            ) from exc
        return OperationResponse(
            status=response.status_code,
            headers={str(k): str(v) for k, v in response.headers.items()},
            content=response.content,
        )


@runtime_checkable
class SecretSource(Protocol):
    """Resolves a bound secret reference's *value* just in time.

    The reference name travels through descriptors and Binding config; only
    this host-owned source turns it into the material a request header
    carries. Returning ``None`` means the node has not bound a value — the
    call is refused before transport rather than sent unauthenticated.
    """

    def resolve(self, reference: str) -> str | None: ...


class EnvSecretSource:
    """Secret source backed by the process environment.

    Manifests name secret references, never values; the value lives in the
    installing node's environment (or whatever narrower source the host
    injects), which is what makes the same package portable across nodes
    without exporting credentials.
    """

    def resolve(self, reference: str) -> str | None:
        return os.environ.get(reference)


# ---------------------------------------------------------------------------
# The descriptor: fail-closed parsing of the data-only document.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OperationParameter:
    """One declared call parameter: where it goes and how input converts.

    ``required`` is explicit on purpose — a security-relevant contract does
    not guess defaults. ``default`` is permitted only for a non-required
    parameter and is itself converted like call input.
    """

    location: str
    type: str
    required: bool
    default: str | int | float | bool | None


@dataclass(frozen=True)
class HttpOperationDescriptor:
    """The parsed, host-validated descriptor of one generic HTTP operation.

    Every field was validated against the approved manifest before this
    object existed: the origin against ``network.allow``, the secret
    reference against ``secrets``, the method against the declared effects,
    and the parameters against the closed conversion vocabulary. Nothing
    here can be widened by call input.
    """

    method: str
    origin: str
    path: str
    parameters: Mapping[str, OperationParameter]
    query: tuple[tuple[str, str], ...]
    headers: Mapping[str, str]
    secret_ref: str
    secret_header: str
    secret_prefix: str
    success_statuses: tuple[int, ...]
    throttled_statuses: frozenset[int]
    expects_json: bool

    @classmethod
    def from_document(cls, document: Any, contract: ExtensionContract) -> HttpOperationDescriptor:
        """Parse one descriptor document fail-closed against its manifest.

        Every refusal names what the package must fix; nothing is defaulted
        into authority the manifest did not declare.
        """
        if not isinstance(document, Mapping):
            raise HttpOperationError(
                f"{contract.extension_id}: the {OPERATION_KEY!r} document is required "
                "to be an object"
            )
        method = _require_method(document, contract)
        origin = _require_origin(document, contract)
        path, path_params = _require_path(document, contract)
        parameters = _parse_parameters(document, contract, path_params)
        query = _parse_query(document, parameters, contract)
        headers = _parse_static_headers(document, contract)
        secret_ref, secret_header, secret_prefix = _parse_secret(document, contract)
        success, throttled, expects_json = _parse_response(document, contract)
        return cls(
            method=method,
            origin=origin,
            path=path,
            parameters=parameters,
            query=query,
            headers=headers,
            secret_ref=secret_ref,
            secret_header=secret_header,
            secret_prefix=secret_prefix,
            success_statuses=success,
            throttled_statuses=throttled,
            expects_json=expects_json,
        )


def _require_method(document: Mapping[str, Any], contract: ExtensionContract) -> str:
    method = document.get("method")
    if not isinstance(method, str) or method not in _METHODS:
        raise HttpOperationError(
            f"{contract.extension_id}: operation.method {method!r} is not one of {sorted(_METHODS)}"
        )
    if method not in READ_METHODS and not _declares_external_effect(contract):
        raise HttpOperationError(
            f"{contract.extension_id}: a {method} operation contradicts the approved "
            "manifest's declared effects; the manifest must declare "
            "'external-side-effect' or 'irreversible'"
        )
    if not contract.requires("network.outbound"):
        raise HttpOperationError(
            f"{contract.extension_id}: an HTTP operation requires the "
            "'network.outbound' capability, which the approved manifest never asked for"
        )
    return method


def _declares_external_effect(contract: ExtensionContract) -> bool:
    """Whether the manifest itself declared an external-side effect.

    The *floor* already rises to external-side-effect through the
    ``network.outbound`` capability; this check is about the package's own
    declaration: a descriptor that mutates must not hide behind a read-only
    self-description.
    """
    return any(
        effect_risk(effect) >= effect_risk(EffectClass.EXTERNAL_SIDE_EFFECT)
        for effect in contract.effects
    )


def _require_origin(document: Mapping[str, Any], contract: ExtensionContract) -> str:
    raw = document.get("origin")
    if not isinstance(raw, str) or not raw.strip():
        raise HttpOperationError(f"{contract.extension_id}: operation.origin is required")
    parts = urlsplit(raw)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise HttpOperationError(
            f"{contract.extension_id}: operation.origin {raw!r} must be an "
            "http(s) origin with a host"
        )
    if _origin_has_extra_components(parts):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.origin {raw!r} must be a bare origin — "
            "no path, query, fragment, or userinfo (the path template carries the route)"
        )
    origin = outbound_origin(raw)
    allowed = {host.strip().lower() for host in contract.network_allow}
    if not allowed or parts.hostname.lower() not in allowed:
        raise HttpOperationError(
            f"{contract.extension_id}: operation.origin {parts.hostname!r} is not one of "
            f"the approved manifest's network.allow hosts {sorted(allowed) or '[]'}"
        )
    return origin


def _origin_has_extra_components(parts: Any) -> bool:
    return bool(
        parts.username
        or parts.password
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    )


def _require_path(
    document: Mapping[str, Any], contract: ExtensionContract
) -> tuple[str, tuple[str, ...]]:
    path = document.get("path")
    if not isinstance(path, str) or not path.startswith("/"):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.path {path!r} must be an absolute path "
            "starting with '/'"
        )
    _validate_route(path, contract)
    placeholders = tuple(_PATH_PLACEHOLDER.findall(path))
    leftover = _PATH_PLACEHOLDER.sub("", path)
    if "{" in leftover or "}" in leftover:
        raise HttpOperationError(
            f"operation.path {path!r} contains a placeholder that is not a valid "
            "identifier of the form {name}"
        )
    return path, placeholders


def _validate_route(path: str, contract: ExtensionContract) -> None:
    # No URI delimiters, encoded segments or normalization-sensitive routes.
    # Query authority belongs exclusively to the structured query mapping.
    if not re.fullmatch(r"/[A-Za-z0-9_~./{}-]*", path) or "//" in path:
        raise HttpOperationError(f"{contract.extension_id}: operation.path is not a safe route")
    if any(segment in {".", ".."} for segment in path.split("/")):
        raise HttpOperationError(f"{contract.extension_id}: operation.path contains traversal")


def _parse_parameters(
    document: Mapping[str, Any],
    contract: ExtensionContract,
    path_params: tuple[str, ...],
) -> dict[str, OperationParameter]:
    raw = document.get("parameters")
    if not isinstance(raw, Mapping) or not raw:
        raise HttpOperationError(
            f"{contract.extension_id}: operation.parameters must be a non-empty object "
            "(an operation with no parameters is a static fetch, not a bound tool)"
        )
    parameters: dict[str, OperationParameter] = {}
    for name, spec in raw.items():
        if not isinstance(name, str) or not _IDENTIFIER.match(name):
            raise HttpOperationError(
                f"{contract.extension_id}: parameter name {name!r} must be an identifier"
            )
        parameters[name] = _parse_parameter(contract, name, spec)
    _crosscheck_path_parameters(contract, parameters, path_params)
    return parameters


def _parse_parameter(contract: ExtensionContract, name: str, spec: Any) -> OperationParameter:
    if not isinstance(spec, Mapping):
        raise HttpOperationError(f"{contract.extension_id}: parameter {name!r} must be an object")
    location = spec.get("in")
    if location not in _PARAMETER_LOCATIONS:
        raise HttpOperationError(
            f"{contract.extension_id}: parameter {name!r} 'in' {location!r} is not one of "
            f"{sorted(_PARAMETER_LOCATIONS)}"
        )
    type_ = spec.get("type")
    if type_ not in PARAMETER_TYPES:
        raise HttpOperationError(
            f"{contract.extension_id}: parameter {name!r} type {type_!r} is not one of "
            f"{sorted(PARAMETER_TYPES)} — structured conversions only"
        )
    required = spec.get("required")
    if not isinstance(required, bool):
        raise HttpOperationError(
            f"{contract.extension_id}: parameter {name!r} 'required' must be an explicit boolean"
        )
    default = spec.get("default")
    if required and default is not None:
        raise HttpOperationError(
            f"{contract.extension_id}: parameter {name!r} is required and cannot carry a default"
        )
    return OperationParameter(location=location, type=type_, required=required, default=default)


def _crosscheck_path_parameters(
    contract: ExtensionContract,
    parameters: Mapping[str, OperationParameter],
    path_params: tuple[str, ...],
) -> None:
    declared = sorted(name for name, param in parameters.items() if param.location == "path")
    for name in declared:
        if not parameters[name].required:
            raise HttpOperationError(
                f"{contract.extension_id}: path parameter {name!r} must be required — "
                "a path template cannot render without it"
            )
    undeclared = sorted(set(path_params) - set(declared))
    if undeclared:
        raise HttpOperationError(
            f"{contract.extension_id}: operation.path placeholders not declared as path "
            f"parameters: {', '.join(undeclared)}"
        )
    unused = sorted(set(declared) - set(path_params))
    if unused:
        raise HttpOperationError(
            f"{contract.extension_id}: path parameters never used by operation.path: "
            f"{', '.join(unused)}"
        )


def _parse_query(
    document: Mapping[str, Any],
    parameters: Mapping[str, OperationParameter],
    contract: ExtensionContract,
) -> tuple[tuple[str, str], ...]:
    raw = document.get("query")
    if raw is None:
        raw = {}
    if not isinstance(raw, Mapping):
        raise HttpOperationError(f"{contract.extension_id}: operation.query must be an object")
    pairs: list[tuple[str, str]] = []
    for query_name, parameter_name in raw.items():
        _validate_query_pair(query_name, parameter_name, parameters, contract)
        pairs.append((query_name, parameter_name))
    mapped = {parameter_name for _, parameter_name in pairs}
    unmapped = sorted(
        name
        for name, param in parameters.items()
        if param.location == "query" and name not in mapped
    )
    if unmapped:
        raise HttpOperationError(
            f"{contract.extension_id}: declared query parameters never wired into "
            f"operation.query: {', '.join(unmapped)}"
        )
    return tuple(pairs)


def _validate_query_pair(
    query_name: Any,
    parameter_name: Any,
    parameters: Mapping[str, OperationParameter],
    contract: ExtensionContract,
) -> None:
    if not isinstance(query_name, str) or not query_name.strip():
        raise HttpOperationError(
            f"{contract.extension_id}: operation.query names must be non-empty strings"
        )
    param = parameters.get(parameter_name) if isinstance(parameter_name, str) else None
    if param is None or param.location != "query":
        raise HttpOperationError(
            f"{contract.extension_id}: operation.query {query_name!r} maps "
            f"{parameter_name!r}, which is not a declared query parameter"
        )


def _parse_static_headers(
    document: Mapping[str, Any], contract: ExtensionContract
) -> dict[str, str]:
    raw = document.get("headers")
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.headers must be an object of static "
            "string headers — per-call header authority is never granted"
        )
    headers: dict[str, str] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(value, str):
            raise HttpOperationError(
                f"{contract.extension_id}: operation.headers entries must be "
                "non-empty string name/value pairs"
            )
        if name.lower() != "accept" or not _safe_header_value(value):
            raise HttpOperationError(
                f"{contract.extension_id}: only a safe static Accept header is supported"
            )
        headers[name] = value
    return headers


def _safe_header_value(value: str) -> bool:
    return all(32 <= ord(char) < 127 for char in value)


def _parse_secret(document: Mapping[str, Any], contract: ExtensionContract) -> tuple[str, str, str]:
    raw = document.get("secret")
    if raw is None:
        return "", "", ""
    if not isinstance(raw, Mapping):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.secret must be an object with a 'name'"
        )
    name = raw.get("name")
    if not isinstance(name, str) or not _SECRET_NAME.match(name):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.secret.name {name!r} must be an env-style "
            "reference ([A-Z][A-Z0-9_]*); descriptors name secrets, never values"
        )
    if name not in contract.secret_refs:
        raise HttpOperationError(
            f"{contract.extension_id}: operation.secret {name!r} is not one of the approved "
            f"manifest's secret references {list(contract.secret_refs)}"
        )
    header = _secret_header(raw.get("header"), contract)
    prefix = raw.get("prefix", "")
    if not isinstance(prefix, str):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.secret.prefix must be a string"
        )
    if not _safe_header_value(prefix):
        raise HttpOperationError(f"{contract.extension_id}: operation.secret.prefix is not safe")
    return name, header, prefix


def _secret_header(header: Any, contract: ExtensionContract) -> str:
    if not isinstance(header, str) or not header.strip():
        raise HttpOperationError(
            f"{contract.extension_id}: operation.secret.header is required — a bound "
            "secret must name the request header that carries it"
        )
    if header.lower() not in {"authorization", "x-api-key"}:
        raise HttpOperationError(
            f"{contract.extension_id}: operation.secret.header must be Authorization or X-API-Key"
        )
    return header


def _status_codes(raw: Any, field: str, contract: ExtensionContract) -> tuple[int, ...]:
    if not isinstance(raw, list) or any(
        not isinstance(item, int) or isinstance(item, bool) or not 100 <= item <= 599
        for item in raw
    ):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.response.{field} must be a list of HTTP "
            "status codes (100-599)"
        )
    return tuple(raw)


def _parse_response(
    document: Mapping[str, Any], contract: ExtensionContract
) -> tuple[tuple[int, ...], frozenset[int], bool]:
    raw = document.get("response")
    if raw is None:
        return (), DEFAULT_THROTTLED_STATUSES, True
    if not isinstance(raw, Mapping):
        raise HttpOperationError(f"{contract.extension_id}: operation.response must be an object")
    status_raw = _status_codes(raw.get("status", []), "status", contract)
    throttled_raw = _status_codes(raw.get("throttled", [429]), "throttled", contract)
    expects_json = raw.get("json", True)
    if not isinstance(expects_json, bool):
        raise HttpOperationError(
            f"{contract.extension_id}: operation.response.json must be a boolean"
        )
    return tuple(status_raw), frozenset(throttled_raw), expects_json


# ---------------------------------------------------------------------------
# Input conversion: structured, total, and the only conversion there is.
# ---------------------------------------------------------------------------


def _reject_input(parameter: str, why: str) -> OperationInputRejected:
    return OperationInputRejected(f"http_operation_input_rejected parameter={parameter} {why}")


def _convert_argument(name: str, parameter: OperationParameter, raw: Any) -> Any:
    """Convert one call input per its declared scalar type.

    Structured conversions only: each branch is a total, readable mapping
    from the declared type to a value — no expressions, no interpolation.
    """
    if parameter.type == "string":
        if not isinstance(raw, str):
            raise _reject_input(name, f"expected a string, got {type(raw).__name__}")
        return raw
    if parameter.type == "integer":
        return _convert_integer(name, raw)
    if parameter.type == "number":
        return _convert_number(name, raw)
    return _convert_boolean(name, raw)


def _convert_integer(name: str, raw: Any) -> int:
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and re.fullmatch(r"-?\d+", raw.strip()):
        return int(raw.strip())
    raise _reject_input(name, f"expected an integer, got {raw!r}")


def _convert_number(name: str, raw: Any) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        raise _reject_input(name, f"expected a number, got {raw!r}")
    try:
        return float(raw)
    except ValueError as exc:
        raise _reject_input(name, f"expected a number, got {raw!r}") from exc


def _convert_boolean(name: str, raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int) and raw in (0, 1):
        return bool(raw)
    if isinstance(raw, str) and raw.strip().lower() in {"true", "false"}:
        return raw.strip().lower() == "true"
    raise _reject_input(name, f"expected a boolean, got {raw!r}")


def _serialize(value: Any) -> str:
    """The wire form of a converted value in a query string."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _convert_arguments(
    descriptor: HttpOperationDescriptor, arguments: Mapping[str, Any]
) -> dict[str, Any]:
    """Reject everything that is not a declared parameter, then convert.

    Undeclared names are refused first — this is the boundary that keeps
    widget/model input from exercising any authority the descriptor never
    declared.
    """
    undeclared = sorted(set(arguments) - set(descriptor.parameters))
    if undeclared:
        raise _reject_input(
            ", ".join(undeclared), "not declared by the approved operation descriptor"
        )
    converted: dict[str, Any] = {}
    for name, parameter in descriptor.parameters.items():
        if name in arguments:
            converted[name] = _convert_argument(name, parameter, arguments[name])
        elif parameter.required:
            raise _reject_input(name, "is required by the descriptor")
        elif parameter.default is not None:
            converted[name] = _convert_argument(name, parameter, parameter.default)
    return converted


# ---------------------------------------------------------------------------
# Request construction and response mapping.
# ---------------------------------------------------------------------------


def _build_url(descriptor: HttpOperationDescriptor, converted: Mapping[str, Any]) -> str:
    """Render the bound origin + path template + declared query.

    Path values are percent-encoded with no safe characters, and values whose
    segments are ``.`` or ``..`` are refused outright: a descriptor-driven
    tool never renders a traversal sequence into its declared route. The
    final URL's origin is re-checked against the bound origin — defense in
    depth, not the primary control (the descriptor already fixed the origin).
    """
    path = descriptor.path
    for name, parameter in descriptor.parameters.items():
        if parameter.location == "path":
            value = _serialize(converted[name])
            _refuse_traversal(name, value)
            path = path.replace("{" + name + "}", quote(value, safe=""))
    url = descriptor.origin + path
    pairs = [
        (query_name, _serialize(converted[parameter_name]))
        for query_name, parameter_name in descriptor.query
        if parameter_name in converted
    ]
    if pairs:
        url = f"{url}?{urlencode(pairs)}"
    if outbound_origin(url) != descriptor.origin:
        raise _reject_input("path", "rendered URL left the locally bound resource origin")
    return url


def _refuse_traversal(name: str, value: str) -> None:
    """Refuse dot segments in a path value before they are rendered."""
    if any(segment in {".", ".."} for segment in value.split("/")):
        raise _reject_input(name, "path segments '.' and '..' are refused")


def _request_headers(
    descriptor: HttpOperationDescriptor, secret_source: SecretSource
) -> dict[str, str]:
    """Static declared headers plus the just-in-time secret material.

    The value is resolved at dispatch from the host-injected source and is
    never persisted, logged, or carried anywhere except the request header
    the descriptor named.
    """
    headers = dict(descriptor.headers)
    if descriptor.secret_ref:
        value = secret_source.resolve(descriptor.secret_ref)
        if value is None:
            raise OperationSecretUnbound(
                f"http_operation_secret_unbound reference={descriptor.secret_ref} "
                "no value bound on this node; the call was not sent"
            )
        headers[descriptor.secret_header] = f"{descriptor.secret_prefix}{value}"
    return headers


def _map_response(
    descriptor: HttpOperationDescriptor, response: OperationResponse
) -> dict[str, Any]:
    """Map one completed exchange onto the declared response contract."""
    status = response.status
    if status in descriptor.throttled_statuses and descriptor.method in READ_METHODS:
        raise OperationThrottled(
            f"http_operation_throttled status={status} method={descriptor.method} "
            "refused before processing; no effect occurred"
        )
    expected = descriptor.success_statuses
    if expected and status not in expected:
        raise OperationResponseInvalid(
            f"http_operation_response_invalid status={status} expected={sorted(expected)}"
        )
    if not expected and not 200 <= status < 300:
        raise OperationResponseInvalid(
            f"http_operation_response_invalid status={status} expected=2xx"
        )
    return {"status": status, "body": _response_body(descriptor, response)}


def _response_body(descriptor: HttpOperationDescriptor, response: OperationResponse) -> Any:
    """Decode the body per the declared ``json`` expectation."""
    if not descriptor.expects_json:
        return response.content.decode("utf-8", errors="replace")
    try:
        return json.loads(response.content)
    except (ValueError, UnicodeDecodeError) as exc:
        raise OperationResponseInvalid(
            f"http_operation_response_invalid status={response.status} "
            f"body is not valid JSON: {exc}"
        ) from exc


def _operation_handler(
    descriptor: HttpOperationDescriptor,
    transport: OperationTransport,
    secret_source: SecretSource,
) -> Callable[..., Coroutine[Any, Any, dict[str, Any]]]:
    """The host-provided handler one compiled descriptor registers.

    Validation happens before any transport: rejected input and an unbound
    secret leave no HTTP trace. The closure fixes every authority-bearing
    fact (method, origin, template, headers, secret reference) — the call
    arguments can only fill the declared parameter holes.
    """

    async def handler(**arguments: Any) -> dict[str, Any]:
        converted = _convert_arguments(descriptor, arguments)
        url = _build_url(descriptor, converted)
        headers = _request_headers(descriptor, secret_source)
        response = await transport.request(descriptor.method, url, headers=headers)
        return _map_response(descriptor, response)

    return handler


# ---------------------------------------------------------------------------
# Compilation into the existing registered capability.
# ---------------------------------------------------------------------------


def _operation_authority(descriptor: HttpOperationDescriptor) -> dict[str, Any]:
    """The canonical authority fragment one compiled operation binds locally.

    Written into ``config[OPERATION_CONFIG_KEY]`` by
    :meth:`CompiledHttpOperation.binding` and re-validated against the
    compiled descriptor at dispatch by :func:`_binding_authority_validator` —
    one source of truth, so the durable artifact and the runtime check can
    never drift apart.
    """
    return {
        "origin": descriptor.origin,
        "method": descriptor.method,
        "path": descriptor.path,
        "secret_ref": descriptor.secret_ref,
        "secret_header": descriptor.secret_header,
        "query": dict(descriptor.query),
        "success_statuses": list(descriptor.success_statuses),
        "throttled_statuses": sorted(descriptor.throttled_statuses),
        "expects_json": descriptor.expects_json,
    }


def _authority_mismatch(expected: Mapping[str, Any], carried: Any) -> str:
    """The first difference between the compiled authority and a Binding's
    carried fragment, or "" when the fragment carries exactly the authority."""
    if not isinstance(carried, Mapping):
        return f"the Binding carries no {OPERATION_CONFIG_KEY!r} authority fragment"
    for key in sorted(expected):
        if key not in carried:
            return f"the Binding's authority fragment is missing {key!r}"
        if carried[key] != expected[key]:
            return f"the Binding's authority fragment narrows or edits {key!r}"
    undeclared = sorted(set(carried) - set(expected))
    if undeclared:
        return f"the Binding's authority fragment carries undeclared {undeclared[0]!r}"
    return ""


def _binding_authority_validator(
    extension_id: str, descriptor: HttpOperationDescriptor
) -> Callable[[Binding], None]:
    """The registration's binding-authority contract for one compiled operation.

    The canonical seam invokes this on every dispatch, for every entry point
    (:meth:`CompiledHttpOperation.invoke`, the name-based runner, and any
    future graph/chat caller): a Binding that does not carry exactly the
    compiled authority is refused before policy, ledger, or transport.
    """
    expected = _operation_authority(descriptor)

    def validate(binding: Binding) -> None:
        mismatch = _authority_mismatch(expected, binding.config.get(OPERATION_CONFIG_KEY))
        if mismatch:
            raise BindingAuthorityError(
                f"{extension_id}: {mismatch}; the compiled operation dispatches only "
                "under the Binding its compile step issued"
            )

    return validate


@dataclass(frozen=True)
class CompiledHttpOperation:
    """The compiled descriptor and its registration in the host catalog.

    ``binding()`` is how the resource origin and secret reference are bound
    locally: the canonical Binding carries the compiled operation's facts in
    ``config["http_operation"]`` beside the manifest permissions, so every
    downstream policy evaluator and audit reader reasons from the durable
    authorization artifact rather than from call-time input.
    """

    tool: RegisteredExtensionTool
    descriptor: HttpOperationDescriptor
    catalog: ExtensionToolCatalog

    @property
    def tool_id(self) -> str:
        return self.tool.tool_id

    def binding(
        self,
        *,
        workspace_id: str,
        project_id: str,
        node_id: str = "",
        policy_refs: tuple[str, ...] = (),
    ) -> Binding:
        base = self.catalog.tool_binding(
            self.tool,
            workspace_id=workspace_id,
            project_id=project_id,
            node_id=node_id,
            policy_refs=policy_refs,
        )
        config = dict(base.config)
        config[OPERATION_CONFIG_KEY] = _operation_authority(self.descriptor)
        return base.model_copy(update={"config": config})

    async def invoke(
        self,
        effects: CapabilityEffectContext,
        binding: Binding,
        arguments: Mapping[str, Any],
        *,
        run_id: str,
        node_run_id: str,
        attempt_id: str,
        actor_id: str = "",
        timeout_s: float | None = None,
        effect_claim: EffectClass | None = None,
        effect_scope: str | None = None,
    ) -> ExtensionToolOutcome:
        """Run one call through the canonical governed seam.

        This is deliberately a thin delegation: mapping, policy, idempotency,
        deadlines, cancellation and audit all belong to
        :func:`invoke_extension_tool` — the compiled operation adds no second
        dispatch path.
        """
        return await invoke_extension_tool(
            effects,
            self.tool,
            binding,
            arguments,
            run_id=run_id,
            node_run_id=node_run_id,
            attempt_id=attempt_id,
            actor_id=actor_id,
            timeout_s=timeout_s,
            effect_claim=effect_claim,
            effect_scope=effect_scope,
        )


def compile_http_operation(
    contract: ExtensionContract,
    entrypoint_object: Mapping[str, Any],
    *,
    catalog: ExtensionToolCatalog,
    transport: OperationTransport,
    secret_source: SecretSource,
    granted_permissions: Any = None,
    attribution: Any = None,
) -> CompiledHttpOperation:
    """Compile an approved descriptor into the existing registered capability.

    ``contract`` must be the manifest contract the descriptor was approved
    with (the descriptor is compiled *under* the manifest's authority, never
    beside it); ``entrypoint_object`` is the package's data-only entrypoint
    object carrying the descriptor under ``"operation"``. The registration,
    allowlist exposure, Binding shape, policy and ledger all stay exactly
    the #964 machinery's — the compile step adds the handler and the
    descriptor validation, nothing else.
    """
    document = entrypoint_object.get(OPERATION_KEY)
    descriptor = HttpOperationDescriptor.from_document(document, contract)
    handler = _operation_handler(descriptor, transport, secret_source)
    tool = catalog.register(
        contract,
        entrypoint_object,
        handler=handler,
        validate_binding=_binding_authority_validator(contract.extension_id, descriptor),
        granted_permissions=granted_permissions,
        attribution=attribution,
    )
    return CompiledHttpOperation(tool=tool, descriptor=descriptor, catalog=catalog)
