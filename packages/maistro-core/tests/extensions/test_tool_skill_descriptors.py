"""Data-only tool descriptors: normalization and fail-closed validation (M9 PI-3, #3128).

Each test names the acceptance criterion it pins:

* AC1 (round-trip equivalent documents): JSON and safe YAML normalize onto
  one validated representation; canonical bytes re-parse to an equivalent
  descriptor; equivalence is content-based, not byte-based.
* AC2 (reject before activation): duplicate keys (JSON and YAML),
  unrecognized operations, arbitrary code, embedded secrets, unsafe
  destinations, privilege escalation (in the artifact and against the
  accepted package contract), and invalid mappings all fail closed.
* AC3 (valid historical packages still load): a code-entrypoint package
  registers through the untouched existing flow.
* Descriptor validation runs before signing: the certification check
  validates packaged descriptor bytes and a failing descriptor refuses
  certification.
"""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import pytest
import yaml
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from maistro.extensions import (
    DESCRIPTOR_CHECK_ID,
    CertificationEnvironment,
    CertificationProfile,
    DescriptorDocumentCheck,
    ExtensionBundle,
    UnboundCheckError,
    certify,
    report_digest,
)
from maistro.extensions.tool_skill import (
    EffectClass,
    EntrypointSpec,
    ExtensionContract,
    ExtensionToolCatalog,
    ToolEntrypoint,
)
from maistro.extensions.tool_skill.descriptors import (
    DESCRIPTOR_DOCUMENT_NAMES,
    DescriptorRejected,
    equivalent,
    parse_tool_descriptor,
    validate_against_contract,
)

# ---------------------------------------------------------------------------
# Fixtures: one valid descriptor, authored in JSON and in YAML
# ---------------------------------------------------------------------------


def planet_document() -> dict[str, Any]:
    """A minimal valid data-only tool descriptor; tests overlay violations."""
    return {
        "descriptor_version": 1,
        "id": "acme.planet",
        "version": "1.2.3",
        "title": "Planet lookup",
        "description": "Read-only planet facts fetched over one governed origin.",
        "transport": {"base_url": "https://api.planets.example/v1"},
        "capabilities": ["network.outbound"],
        "operations": [
            {
                "id": "get_planet",
                "method": "GET",
                "path": "/planets/{planet_id}",
                "input": [
                    {"name": "planet_id", "where": "path", "type": "string", "required": True},
                    {"name": "limit", "where": "query", "type": "integer"},
                ],
                "output": [
                    {"name": "name", "type": "string"},
                    {"name": "gravity", "type": "number"},
                    {"name": "tags", "type": "string", "repeated": True},
                ],
                "pagination": {"parameter": "limit", "max_items": 100, "default_items": 20},
                "errors": [
                    {"status": 404, "error": "handler_error"},
                    {"status": 503, "error": "capability_unavailable"},
                ],
                "display": {"label": "Get planet", "group": "Lookup"},
            }
        ],
    }


def as_json(document: dict[str, Any]) -> bytes:
    return json.dumps(document).encode("utf-8")


def as_yaml(document: dict[str, Any]) -> bytes:
    """Serialize to block-style YAML without going through JSON text."""
    return yaml.safe_dump(document, sort_keys=False, default_flow_style=False).encode("utf-8")


def mutate(**changes: Any) -> dict[str, Any]:
    """The valid document with top-level keys replaced."""
    document = copy.deepcopy(planet_document())
    document.update(changes)
    return document


def operation(**changes: Any) -> dict[str, Any]:
    """The valid document with the single operation's fields replaced."""
    document = copy.deepcopy(planet_document())
    document["operations"][0].update(changes)
    return document


def rejects(raw: bytes, *, fragment: str | None = None) -> None:
    """Assert the document fails closed, naming the expected detail."""
    with pytest.raises(DescriptorRejected) as excinfo:
        parse_tool_descriptor(raw)
    message = str(excinfo.value)
    assert "invalid tool descriptor" in message
    if fragment is not None:
        assert fragment in message, f"expected {fragment!r} in: {message}"


# ---------------------------------------------------------------------------
# AC1: round-trip equivalent documents
# ---------------------------------------------------------------------------


def test_json_and_yaml_normalize_to_equivalent_descriptors() -> None:
    """The same descriptor authored as JSON and as YAML is one artifact."""
    from_json = parse_tool_descriptor(as_json(planet_document()))
    from_yaml = parse_tool_descriptor(as_yaml(planet_document()))
    assert equivalent(from_json, from_yaml)
    # Content equivalence, not byte equivalence: the snapshots anchor their
    # own distinct source bytes.
    assert from_json.source_sha256 != from_yaml.source_sha256


def test_canonical_bytes_round_trip_to_an_equivalent_descriptor() -> None:
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    canonical = descriptor.to_canonical_bytes()
    reparsed = parse_tool_descriptor(canonical)
    assert equivalent(descriptor, reparsed)
    assert reparsed.to_canonical_bytes() == canonical


def test_canonical_bytes_are_deterministic_and_key_sorted() -> None:
    document = planet_document()
    reversed_document = copy.deepcopy(document)
    reversed_document["operations"][0]["output"].reverse()
    reversed_document["capabilities"] = list(reversed(reversed_document["capabilities"]))
    first = parse_tool_descriptor(as_json(document))
    second = parse_tool_descriptor(as_json(reversed_document))
    # Object keys sort; value-list order is authored content and preserved.
    assert first.to_canonical_bytes().startswith(b'{"capabilities":[')
    assert first.to_canonical_bytes() == first.to_canonical_bytes()
    assert not equivalent(first, second)  # a different document is not equivalent


def test_yaml_with_comment_after_flow_document_still_parses() -> None:
    """A flow-style YAML document with trailing prose is YAML, not JSON."""
    text = b'{"descriptor_version": 1} # trailing comment makes this YAML\n'
    with pytest.raises(DescriptorRejected) as excinfo:
        parse_tool_descriptor(text)
    assert "missing descriptor keys" in str(excinfo.value)


def test_descriptor_effect_floor_comes_from_the_host_capability_table() -> None:
    """Host-owned classification: a transport descriptor is external-side-effect."""
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    assert descriptor.effect_floor == "external-side-effect"
    assert descriptor.reversibility.value == "reversible"


# ---------------------------------------------------------------------------
# AC2: duplicate keys
# ---------------------------------------------------------------------------


def test_json_duplicate_keys_are_rejected() -> None:
    """stdlib json silently keeps the last key; the descriptor must not."""
    raw = b'{"descriptor_version": 1, "descriptor_version": 2}'
    rejects(raw, fragment="duplicate key")


def test_json_duplicate_keys_are_rejected_at_depth() -> None:
    document = planet_document()
    raw = as_json(document).replace(
        b'"path": "/planets/{planet_id}"',
        b'"path": "/planets/{planet_id}", "path": "/planets/{planet_id}"',
    )
    rejects(raw, fragment="duplicate key")


def test_yaml_duplicate_keys_are_rejected() -> None:
    raw = b"""transport:
  base_url: https://api.planets.example
transport:
  base_url: https://evil.example
"""
    rejects(raw, fragment="duplicate key")


# ---------------------------------------------------------------------------
# AC2: unrecognized operations / unknown keys / envelope discipline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["TRACE", "HEAD", "get", "PUSH", "GET ", 42, None])
def test_unrecognized_operation_methods_fail_closed(method: Any) -> None:
    rejects(as_json(operation(method=method)), fragment="unrecognized operation method")


def test_unknown_envelope_keys_fail_closed() -> None:
    rejects(as_json(mutate(entrypoint={"module": "acme.planet.plugin"})), fragment="unknown")
    rejects(as_json(mutate(handler="os.system")), fragment="unknown")


def test_unknown_operation_keys_fail_closed() -> None:
    """There is no code-shaped field to smuggle: a handler key is an unknown key."""
    rejects(
        as_json(operation(handler="os.system")),
        fragment="unknown operation keys: ['handler']",
    )
    rejects(as_json(operation(code="eval('1+1')")), fragment="unknown operation keys: ['code']")


def test_missing_required_keys_fail_closed() -> None:
    document = planet_document()
    del document["transport"]
    rejects(as_json(document), fragment="missing descriptor keys")


@pytest.mark.parametrize("version", [0, 2, "1", True, None, 1.0])
def test_unsupported_descriptor_versions_fail_closed(version: Any) -> None:
    rejects(as_json(mutate(descriptor_version=version)), fragment="descriptor_version")


def test_empty_operation_list_fails_closed() -> None:
    rejects(as_json(mutate(operations=[])), fragment="non-empty")


def test_duplicate_operation_ids_fail_closed() -> None:
    document = planet_document()
    document["operations"].append(copy.deepcopy(document["operations"][0]))
    rejects(as_json(document), fragment="duplicate operation id")


# ---------------------------------------------------------------------------
# AC2: arbitrary code cannot parse (safe YAML) or hide (no code fields)
# ---------------------------------------------------------------------------


def test_yaml_python_object_tag_is_refused_not_executed() -> None:
    raw = b"!!python/object/apply:os.system ['echo pwned']\n"
    rejects(raw, fragment="not safe YAML")


def test_yaml_binary_value_is_refused() -> None:
    """SafeLoader decodes !!binary to bytes; typed validation refuses them."""
    raw = (
        b"description: !!binary aGVsbG8=\n"
        b"descriptor_version: 1\n"
        b"id: acme.planet\n"
        b"version: 1.0.0\n"
        b"title: T\n"
        b"transport:\n  base_url: https://api.planets.example\n"
        b"capabilities: [network.outbound]\n"
        b"operations:\n"
        b"  - id: op\n    method: GET\n    path: /x\n"
        b"    output:\n      - {name: a, type: string}\n"
    )
    rejects(raw)


# ---------------------------------------------------------------------------
# AC2: embedded secrets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("description", "Authenticate with Bearer eyJhbGciOiJIUzI1Ni9w 4421 at the gateway."),
        ("description", "Deploy key: ghp_AbcdefGHJKLMNOpqrstUVwxyz0123456789ABCD."),
        ("description", "-----BEGIN RSA PRIVATE KEY-----"),
        ("title", "sk-proj-abcdefghijklmnop1234"),
        ("description", "AKIAIOSFODNN7EXAMPLE is the sample AWS key."),
    ],
)
def test_embedded_secret_material_fails_closed(field: str, value: str) -> None:
    document = mutate(**{field: value})
    rejects(as_json(document), fragment="embedded secret material")


def test_credential_scheme_with_token_fails_closed() -> None:
    document = mutate(description="send 'Basic dXNlcjpwYXNzd29yZA==' in the header")
    rejects(as_json(document), fragment="embedded secret material")


def test_prose_mentioning_bearer_is_not_a_false_positive() -> None:
    """'Bearer tokens carry...' carries no credential run and must parse."""
    document = mutate(description="Bearer tokens carry the gateway credential.")
    parse_tool_descriptor(as_json(document))


def test_base_url_with_embedded_credentials_fails_closed() -> None:
    rejects(
        as_json(mutate(transport={"base_url": "https://user:hunter2@api.planets.example"})),
        fragment="embedded credentials",
    )


def test_secret_references_are_names_and_parse() -> None:
    document = mutate(secrets=["PLANET_API_KEY", "PLANET_REGION_KEY"])
    descriptor = parse_tool_descriptor(as_json(document))
    assert descriptor.secrets == ("PLANET_API_KEY", "PLANET_REGION_KEY")


def test_secret_reference_shaped_like_a_value_fails_closed() -> None:
    rejects(
        as_json(mutate(secrets=["sk-proj-abcdefghijklmnop1234"])),
        fragment="env-style name",
    )


def test_duplicate_secret_references_fail_closed() -> None:
    rejects(as_json(mutate(secrets=["PLANET_API_KEY", "PLANET_API_KEY"])), fragment="duplicate")


# ---------------------------------------------------------------------------
# AC2: unsafe destinations
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "planets/1",  # not relative-rooted
        "/../etc/passwd",  # traversal
        "/planets/../users",  # traversal mid-path
        "/%2e%2e/etc",  # encoded traversal
        "/planets/1?expand=1",  # query
        "/planets/1#frag",  # fragment
        "/..%2fetc",  # encoded traversal characters
        "/planets/1\\extra",  # backslash
        "https://evil.example/steal",  # absolute URL
        "//evil.example/steal",  # protocol-relative
        "/planets//1",  # empty segment
        "/planets/1/",  # trailing empty segment
        "/planets/{undeclared}",  # placeholder without a typed input
        "/planets/{planet_id",  # stray brace
        "/planet s/1",  # whitespace
    ],
)
def test_unsafe_operation_paths_fail_closed(path: str) -> None:
    rejects(as_json(operation(path=path)))


def test_operation_path_is_relative_to_the_declared_origin() -> None:
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    assert descriptor.transport.host == "api.planets.example"
    assert descriptor.transport.path_prefix == "/v1"
    assert descriptor.operations[0].path == "/planets/{planet_id}"


def test_destination_composes_origin_prefix_and_relative_path() -> None:
    """The effective destination is the one origin + prefix + relative path."""
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    assert descriptor.destination("get_planet") == (
        "https://api.planets.example/v1/planets/{planet_id}"
    )


def test_destination_renders_an_explicit_port() -> None:
    descriptor = parse_tool_descriptor(
        as_json(mutate(transport={"base_url": "https://api.planets.example:8443/v1"}))
    )
    assert descriptor.destination("get_planet") == (
        "https://api.planets.example:8443/v1/planets/{planet_id}"
    )


def test_destination_is_none_for_an_unknown_operation() -> None:
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    assert descriptor.destination("no_such_operation") is None


@pytest.mark.parametrize(
    "base_url",
    [
        "http://api.planets.example",  # plaintext
        "https://api.planets.example/?a=b",  # query
        "https://api.planets.example/#frag",  # fragment
        "https://under_score.example",  # invalid hostname
        "https://api..planets.example",  # empty label
        "https://api.planets.example:99999",  # out-of-range port
        "https://api.planets.example:0",  # invalid port
        "file:///etc/passwd",  # not https
        "https://.",  # no host to speak of
    ],
)
def test_unsafe_transport_origins_fail_closed(base_url: str) -> None:
    rejects(as_json(mutate(transport={"base_url": base_url})))


def test_transport_prefix_must_not_traverse() -> None:
    rejects(
        as_json(mutate(transport={"base_url": "https://api.planets.example/v1/../admin"})),
        fragment="traverse",
    )


# ---------------------------------------------------------------------------
# AC2: privilege escalation
# ---------------------------------------------------------------------------


def test_operation_authority_beyond_the_descriptor_fails_closed() -> None:
    rejects(
        as_json(operation(authority=["filesystem.write"])),
        fragment="privilege escalation",
    )


def test_operation_authority_within_the_descriptor_parses() -> None:
    document = mutate(capabilities=["network.outbound", "memory.read"])
    document["operations"][0]["authority"] = ["network.outbound"]
    descriptor = parse_tool_descriptor(as_json(document))
    assert descriptor.operations[0].authority == ("network.outbound",)


def test_descriptor_capabilities_outside_the_package_manifest_fail_closed() -> None:
    """The cross-document gate: a descriptor cannot mint authority."""
    descriptor = parse_tool_descriptor(
        as_json(mutate(capabilities=["network.outbound", "filesystem.write"]))
    )
    contract = _contract(capabilities=["network.outbound"])
    with pytest.raises(DescriptorRejected, match="privilege escalation"):
        validate_against_contract(descriptor, contract)


def test_descriptor_undeclared_secrets_fail_closed() -> None:
    descriptor = parse_tool_descriptor(as_json(mutate(secrets=["PLANET_API_KEY"])))
    contract = _contract(secret_refs=())
    with pytest.raises(DescriptorRejected, match="never declared"):
        validate_against_contract(descriptor, contract)


def test_descriptor_identity_drift_fail_closed() -> None:
    """The #3016 discipline: one package version, one descriptor for it."""
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    with pytest.raises(DescriptorRejected, match="descriptor id"):
        validate_against_contract(descriptor, _contract(extension_id="acme.orbit"))
    with pytest.raises(DescriptorRejected, match="version"):
        validate_against_contract(descriptor, _contract(version="9.9.9"))


def test_descriptor_only_attaches_to_the_tool_family() -> None:
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    contract = _contract(family="skill")
    with pytest.raises(DescriptorRejected, match="tool"):
        validate_against_contract(descriptor, contract)


def _contract(
    *,
    extension_id: str = "acme.planet",
    version: str = "1.2.3",
    family: str = "tool",
    capabilities: list[str] | None = None,
    secret_refs: tuple[str, ...] = ("PLANET_API_KEY",),
) -> ExtensionContract:
    """A manifest contract as the accepted package would have produced it."""
    return ExtensionContract(
        extension_id=extension_id,
        publisher="acme",
        version=version,
        title="Planet lookup",
        description="Planet facts.",
        contract_range=">=1.0.0,<2.0.0",
        family=family,
        capabilities=tuple(capabilities if capabilities is not None else ["network.outbound"]),
        effects=(EffectClass.EXTERNAL_SIDE_EFFECT,),
        data_scopes=(),
        entrypoint=EntrypointSpec(module="acme_planet.plugin", object="PLUGIN"),
        network_allow=("api.planets.example",),
        network_ports=(443,),
        secret_refs=secret_refs,
        manifest_sha256="deadbeef",
    )


# ---------------------------------------------------------------------------
# AC2: invalid mappings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "errors",
    [
        [{"status": 200, "error": "handler_error"}],  # a success is not an error
        [{"status": 399, "error": "handler_error"}],  # below the error range
        [{"status": 600, "error": "handler_error"}],  # above the error range
        [{"status": "404", "error": "handler_error"}],  # not an integer
        [{"status": 404, "error": "policy_denied"}],  # host-owned, not mappable
        [{"status": 404, "error": "banana"}],  # not a canonical code at all
        [
            {"status": 404, "error": "handler_error"},
            {"status": 404, "error": "deadline_exceeded"},
        ],  # duplicated status
    ],
)
def test_invalid_error_mappings_fail_closed(errors: list[dict[str, Any]]) -> None:
    rejects(as_json(operation(errors=errors)), fragment="invalid mapping")


def test_canonical_error_mappings_parse() -> None:
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    mappings = descriptor.operations[0].errors
    assert [(m.status, m.error) for m in mappings] == [
        (404, "handler_error"),
        (503, "capability_unavailable"),
    ]


def test_error_mapping_entries_carry_no_extra_keys() -> None:
    rejects(
        as_json(operation(errors=[{"status": 404, "error": "handler_error", "retry": True}])),
        fragment="exactly status and error",
    )


@pytest.mark.parametrize(
    "path",
    [
        "/orders/{order_id}",  # placeholder without a declared input
        "/planets",  # declared path input the path never uses
        "/planets/{planet_id}/{planet_id}",  # repeated placeholder
    ],
)
def test_invalid_placeholder_mappings_fail_closed(path: str) -> None:
    rejects(as_json(operation(path=path)), fragment="invalid mapping")


@pytest.mark.parametrize(
    "pagination",
    [
        {"parameter": "missing", "max_items": 100, "default_items": 20},
        {"parameter": "planet_id", "max_items": 100, "default_items": 20},  # not a query input
        {"parameter": "limit", "max_items": 0, "default_items": 20},
        {"parameter": "limit", "max_items": 10001, "default_items": 20},
        {"parameter": "limit", "max_items": 100, "default_items": 0},
        {"parameter": "limit", "max_items": 100, "default_items": 101},
        {"parameter": "limit", "max_items": "100", "default_items": 20},
        {"parameter": "limit", "max_items": True, "default_items": 20},
        {"parameter": "limit", "max_items": 100},  # default_items missing
    ],
)
def test_unbounded_or_invalid_pagination_fails_closed(pagination: dict[str, Any]) -> None:
    rejects(as_json(operation(pagination=pagination)))


def test_pagination_parameter_must_be_a_declared_integer_query_input() -> None:
    document = planet_document()
    document["operations"][0]["input"][1]["type"] = "string"
    rejects(as_json(document), fragment="invalid mapping")


def test_bounded_pagination_parses() -> None:
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    pagination = descriptor.operations[0].pagination
    assert pagination is not None
    assert pagination.max_items == 100
    assert pagination.default_items == 20


# ---------------------------------------------------------------------------
# AC2: typed inputs and outputs
# ---------------------------------------------------------------------------


def test_body_input_on_a_bodyless_method_fails_closed() -> None:
    rejects(
        as_json(operation(input=[{"name": "payload", "where": "body", "type": "string"}])),
        fragment="carries no request body",
    )


def test_body_input_on_a_post_method_parses() -> None:
    document = operation(
        method="POST",
        input=[
            {"name": "planet_id", "where": "path", "type": "string", "required": True},
            {"name": "note", "where": "body", "type": "string"},
        ],
    )
    del document["operations"][0]["pagination"]
    descriptor = parse_tool_descriptor(as_json(document))
    assert descriptor.operations[0].inputs[1].where == "body"


def test_path_input_must_be_required() -> None:
    document = planet_document()
    document["operations"][0]["input"][0]["required"] = False
    rejects(as_json(document), fragment="path input")


def test_unknown_field_types_fail_closed() -> None:
    rejects(as_json(operation(output=[{"name": "a", "type": "function"}])), fragment="unknown")


def test_output_must_be_non_empty_and_typed() -> None:
    rejects(as_json(operation(output=[])), fragment="non-empty")
    rejects(
        as_json(operation(output=[{"name": "a"}])),
        fragment="missing output keys",
    )


def test_duplicate_field_names_fail_closed() -> None:
    rejects(
        as_json(
            operation(
                input=[
                    {"name": "planet_id", "where": "path", "type": "string", "required": True},
                    {"name": "planet_id", "where": "query", "type": "string"},
                ]
            )
        ),
        fragment="duplicate input name",
    )
    rejects(
        as_json(
            operation(output=[{"name": "a", "type": "string"}, {"name": "a", "type": "number"}])
        ),
        fragment="duplicate output name",
    )


def test_input_locations_are_closed() -> None:
    rejects(
        as_json(operation(input=[{"name": "x", "where": "header", "type": "string"}])),
        fragment="unrecognized input location",
    )


def test_display_hints_parse_and_control_characters_fail_closed() -> None:
    descriptor = parse_tool_descriptor(as_json(planet_document()))
    display = descriptor.operations[0].display
    assert display is not None
    assert display.label == "Get planet"
    rejects(as_json(operation(display={"label": "bad\x07bell"})), fragment="visible text")


def test_unknown_capabilities_fail_closed() -> None:
    rejects(as_json(mutate(capabilities=["network.megaphone"])), fragment="unknown capabilities")


def test_transport_requires_network_outbound() -> None:
    """A descriptor that speaks HTTP cannot classify read-only."""
    rejects(
        as_json(mutate(capabilities=["memory.read"])),
        fragment="network.outbound",
    )


# ---------------------------------------------------------------------------
# AC3: valid historical packages still load
# ---------------------------------------------------------------------------


def test_code_entrypoint_packages_still_register_through_the_existing_flow() -> None:
    """The descriptor landing is additive: code-entrypoint packages are intact."""
    manifest = {
        "id": "acme.greeter",
        "publisher": "acme",
        "version": "1.2.3",
        "title": "Greeter",
        "description": "Greets, touching nothing.",
        "contract": ">=1.0.0,<2.0.0",
        "family": "tool",
        "capabilities": [],
        "effects": ["read-only"],
        "data": {"scopes": []},
        "entrypoint": {"module": "acme_greeter.plugin", "object": "PLUGIN"},
    }
    contract = ExtensionContract.from_manifest(manifest)
    entrypoint_object = {
        "kind": "tool",
        "name": "acme.greeter",
        "version": "1.2.3",
        "capabilities": [],
        "handler": "greet",
    }
    catalog = ExtensionToolCatalog()
    registered = catalog.register(contract, entrypoint_object, handler=lambda **_: None)
    assert registered.tool_id == "acme.greeter"
    assert catalog.get("acme.greeter") is registered
    assert ToolEntrypoint.from_object(entrypoint_object, contract).handler == "greet"


# ---------------------------------------------------------------------------
# Validation runs before signing: the certification check
# ---------------------------------------------------------------------------


def descriptor_bundle(raw: bytes) -> ExtensionBundle:
    payload = b"extension-payload-v1"
    return ExtensionBundle(
        manifest_bytes=manifest_only(payload),
        payload=payload,
        sources=(("tool-descriptor.json", raw),),
    )


def manifest_only(payload: bytes) -> bytes:
    document = {
        "manifest_version": 1,
        "id": "acme.planet",
        "name": "Planet Tools",
        "version": "1.2.3",
        "publisher": "acme",
        "api_version": "1.0.0",
        "permissions": [],
        "entry_points": [{"name": "main", "module": "acme_planet.main", "attribute": "activate"}],
        "artifact": {"sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)},
    }
    return json.dumps(document).encode("utf-8")


def environment() -> CertificationEnvironment:
    return CertificationEnvironment(
        sdk_name="test",
        sdk_version="0.0.0",
        certifier_version="0.0.0",
        host="test",
        backend="local",
        python_version="3.12.0",
        platform="test",
        executed_at=datetime(2026, 12, 20, tzinfo=UTC),
    )


def test_descriptor_document_names_cover_the_authored_forms() -> None:
    assert {
        "tool-descriptor.json",
        "tool-descriptor.yaml",
        "tool-descriptor.yml",
    } == DESCRIPTOR_DOCUMENT_NAMES


def test_descriptor_check_is_not_applicable_without_a_descriptor() -> None:
    payload = b"payload"
    bundle = ExtensionBundle(
        manifest_bytes=manifest_only(payload), payload=payload, sources=(("main.py", b"x = 1\n"),)
    )
    result = DescriptorDocumentCheck(bundle).run()
    assert result.outcome.value == "not_applicable"


def test_descriptor_check_passes_a_valid_descriptor_and_earns_the_claim() -> None:
    result = DescriptorDocumentCheck(descriptor_bundle(as_json(planet_document()))).run()
    assert result.outcome.value == "passed"
    assert result.earned_claims == ("descriptor.validated",)
    assert "acme.planet@1.2.3" in result.detail
    # The signed report names the exact destinations the validated artifact reaches.
    assert "https://api.planets.example/v1/planets/{planet_id}" in result.detail


def test_descriptor_check_validates_yaml_descriptors_too() -> None:
    result = DescriptorDocumentCheck(descriptor_bundle(as_yaml(planet_document()))).run()
    assert result.outcome.value == "passed"


def test_descriptor_check_fails_an_invalid_descriptor() -> None:
    document = planet_document()
    document["operations"][0]["path"] = "/../../admin"
    result = DescriptorDocumentCheck(descriptor_bundle(as_json(document))).run()
    assert result.outcome.value == "failed"
    assert "invalid tool descriptor" in result.detail
    assert result.earned_claims == ()


def test_descriptor_check_is_bound_to_its_bundle() -> None:
    check = DescriptorDocumentCheck(descriptor_bundle(as_json(planet_document())))
    other = descriptor_bundle(b"other payload")
    with pytest.raises(UnboundCheckError):
        certify(
            other,
            profile=CertificationProfile(name="descriptor", required_checks=(DESCRIPTOR_CHECK_ID,)),
            environment=environment(),
            checks=[check],
        )


def test_a_failing_descriptor_refuses_certification() -> None:
    """Validation before signing: the run produces a truthful refusal, no claim."""
    document = planet_document()
    document["operations"][0]["errors"] = [{"status": 404, "error": "policy_denied"}]
    bundle = descriptor_bundle(as_json(document))
    signer = Ed25519PrivateKey.generate()
    report, seal = certify(
        bundle,
        profile=CertificationProfile(name="descriptor", required_checks=(DESCRIPTOR_CHECK_ID,)),
        environment=environment(),
        checks=[DescriptorDocumentCheck(bundle)],
        signer=signer,
    )
    assert report.certified is False
    assert any("descriptor-documents" in refusal for refusal in report.refusals)
    assert "descriptor.validated" not in report.certified_claims
    # The report is still sealed — truthfully, as a refusal.
    assert seal.report_sha256 == report_digest(report)


def test_a_valid_descriptor_certifies_and_earns_the_claim() -> None:
    bundle = descriptor_bundle(as_json(planet_document()))
    report, _ = certify(
        bundle,
        profile=CertificationProfile(name="descriptor", required_checks=(DESCRIPTOR_CHECK_ID,)),
        environment=environment(),
        checks=[DescriptorDocumentCheck(bundle)],
    )
    assert report.certified is True
    assert report.certified_claims == ("descriptor.validated",)
