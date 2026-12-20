"""The M9-E platform-suite family plug-ins (`platform_families`, #942 slice).

These tests pin the slice's acceptance against *reachable* behavior: a
fabricated external-style provider, connector, and tool/Skill package — the
same `extension.json` + `src/` shape the manifest contract pins — runs
`maistro-ext-harness` and executes the family's platform-side suite cases
inside a machine-readable harness report, alongside the shared
protocol/security suite. A lying package (a conformance-failing adapter or
connector) produces failing case records, never a harness crash; the
platform bridge fails closed when the product's suites are not importable.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from maistro_ext_harness import platform_families as pf
from maistro_ext_harness.cli import main
from maistro_ext_harness.contract import FAMILIES
from maistro_ext_harness.runner import RunRequest, run_conformance

# ---------------------------------------------------------------------------
# fabricated subjects — the shapes an out-of-tree M9-E package ships
# ---------------------------------------------------------------------------

PROVIDER_MANIFEST: dict[str, Any] = {
    "id": "acme.models",
    "publisher": "acme",
    "version": "1.0.0",
    "title": "Acme models",
    "description": "An external-style provider adapter package (ADR-105 shape).",
    "contract": ">=1.0.0,<2.0.0",
    "family": "capability-provider",
    "capabilities": ["network.outbound"],
    "effects": ["external-side-effect"],
    "data": {"scopes": []},
    "entrypoint": {"module": "acme_models.plugin", "object": "PLUGIN"},
}

PROVIDER_PLUGIN = '''"""An external-style provider adapter: plain data plus pure functions."""

SPEC: dict[str, object] = {
    "adapter_id": "acme.models",
    "display_name": "Acme models",
    "base_url": "https://api.acme.example/v1",
    "protocol": "openai-chat-completions",
    "auth_style": "bearer",
    "credential_provider": "acme",
    "credential_ref": "acme-primary",
    "timeout_s": 30.0,
    "capabilities": {"streaming": False, "tools": True, "structured_output": False},
    "models": [
        {
            "name": "acme-mini",
            "cost_per_1k_input": 0.1,
            "cost_per_1k_output": 0.4,
            "latency_p50_ms": 120,
            "tier": "fast",
        },
        {
            "name": "acme-large",
            "cost_per_1k_input": 0.5,
            "cost_per_1k_output": 1.5,
            "latency_p50_ms": 900,
            "tier": "balanced",
        },
    ],
    "health_path": "/health",
}

PLUGIN: dict[str, object] = {
    "kind": "capability-provider",
    "name": "acme.models",
    "version": "1.0.0",
    "capabilities": ["network.outbound"],
    "spec": SPEC,
    "handlers": [
        "normalize_request",
        "normalize_response",
        "usage_from",
        "error_kind_for",
        "health_from",
    ],
}


def normalize_request(model, request):
    payload = {
        "model": model,
        "messages": [dict(message) for message in request.messages],
        "stream": False,
    }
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


def normalize_response(payload):
    return dict(payload)


def usage_from(payload):
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return None
    try:
        return (
            int(usage.get("prompt_tokens", 0) or 0),
            int(usage.get("completion_tokens", 0) or 0),
        )
    except (TypeError, ValueError):
        return None


def error_kind_for(status):
    if status in (401, 403):
        return "auth"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "retryable"
    return "permanent"


def health_from(payload):
    return payload.get("status") in (None, "ok", "healthy")


HANDLERS = {
    "normalize_request": normalize_request,
    "normalize_response": normalize_response,
    "usage_from": usage_from,
    "error_kind_for": error_kind_for,
    "health_from": health_from,
}
'''

#: The lying adapter: its spec is honest, but it contradicts the canonical
#: reading of HTTP 500 — exactly the declaration registration must refuse.
LYING_PROVIDER_PLUGIN = PROVIDER_PLUGIN.replace(
    '''    if status >= 500:
        return "retryable"''',
    '''    if status >= 500:
        return "permanent"''',
)

CONNECTOR_MANIFEST: dict[str, Any] = {
    "id": "acme.repo-feed",
    "publisher": "acme",
    "version": "1.0.0",
    "title": "Acme repo feed",
    "description": "An external-style connector/source package (M9-E2 shape).",
    "contract": ">=1.0.0,<2.0.0",
    "family": "tool",
    "capabilities": ["tool.invoke"],
    "effects": ["read-only"],
    "data": {"scopes": []},
    "entrypoint": {"module": "acme_repofeed.plugin", "object": "PLUGIN"},
}

CONNECTOR_PLUGIN = '''"""An external-style connector/source package: data plus one ConnectorSource."""

PLUGIN: dict[str, object] = {
    "kind": "tool",
    "name": "acme.repo-feed",
    "version": "1.0.0",
    "capabilities": ["tool.invoke"],
    "handler": "current_brief",
}

_DOCUMENTS = (("doc-1", "feed document one"), ("doc-2", "feed document two"))


def current_brief() -> str:
    return "acme.repo-feed: 2 documents"


def build_connector():
    """Build the connector exactly as an out-of-tree connector package would."""
    from maistro.connectors import (
        ConnectorCapability,
        ConnectorDescriptor,
        SecretRef,
        SourceItem,
        SyncContext,
        SyncPage,
    )

    class RepoFeed:
        def __init__(self) -> None:
            self._descriptor = ConnectorDescriptor(
                connector_id="acme.repo-feed",
                version="1.0.0",
                capabilities=frozenset({ConnectorCapability.LIST}),
                secret_refs=(SecretRef(name="ACME_TOKEN", description="Acme feed token"),),
            )

        @property
        def descriptor(self):
            return self._descriptor

        async def list_items(self, ctx: SyncContext) -> SyncPage:
            # Declared secret, resolved through the session: the harness's
            # minimal authority must provision it for the suite to run.
            await ctx.session.resolve_secret("ACME_TOKEN")
            return SyncPage(
                items=tuple(
                    SourceItem(source_id="acme", external_id=eid, content=content, version="v1")
                    for eid, content in _DOCUMENTS
                ),
                next_cursor=None,
            )

    return RepoFeed()
'''

#: The lying connector: its descriptor is missing the namespaced id the
#: engine silently relies on — a declaration failure the suite must name.
LYING_CONNECTOR_PLUGIN = CONNECTOR_PLUGIN.replace(
    'connector_id="acme.repo-feed",',
    'connector_id="acme",',
)

SKILL_MANIFEST: dict[str, Any] = {
    "id": "acme.units",
    "publisher": "acme",
    "version": "1.0.0",
    "title": "Acme units",
    "description": "An external-style Skill package composing canonical tools.",
    "contract": ">=1.0.0,<2.0.0",
    "family": "skill",
    "capabilities": [],
    "effects": [],
    "data": {"scopes": []},
    "entrypoint": {"module": "acme_units.plugin", "object": "SKILL"},
}

SKILL_PLUGIN = '''"""An external-style Skill in the skill-SDK shape."""

SKILL: dict[str, object] = {
    "kind": "skill",
    "name": "acme.units",
    "version": "1.0.0",
    "capabilities": [],
    "tools": ["acme.convert"],
    "handler": "convert",
}


def convert() -> dict[str, object]:
    return {"ok": True}
'''

#: The lying tool: the entrypoint object claims an identity the accepted
#: manifest does not back — the platform contract reconciles the two, the
#: harness's shared suite alone does not.
LYING_TOOL_PLUGIN = CONNECTOR_PLUGIN.replace(
    '"name": "acme.repo-feed",',
    '"name": "wrong.name",',
)


# ---------------------------------------------------------------------------
# registry isolation — the platform plug-ins replace global family plug-ins
# ---------------------------------------------------------------------------


@pytest.fixture
def platform_families() -> None:
    """Install the platform plug-ins, then restore the registry exactly."""
    from maistro_ext_harness.families import FamilyPlugin, family_plugin, register_family

    saved = {family: family_plugin(family).extra_cases for family in FAMILIES}
    saved_flag = pf.platform_families_installed()
    pf.install_platform_families()
    try:
        yield
    finally:
        for family in FAMILIES:
            register_family(FamilyPlugin(family=family, extra_cases=saved[family]))
        pf._PLATFORM_INSTALLED = saved_flag


def _run(root: Path) -> Any:
    return run_conformance(RunRequest(subject=root))


def _case_ids(report: Any) -> set[str]:
    return {record.case_id for record in report.cases}


def _record(report: Any, case_id: str) -> Any:
    matches = [record for record in report.cases if record.case_id == case_id]
    assert len(matches) == 1, f"expected exactly one {case_id!r} record, got {matches}"
    return matches[0]


def _make(
    make_extension: Callable[..., Path],
    *,
    manifest: dict[str, Any],
    package: str,
    plugin_source: str,
) -> Path:
    return make_extension(manifest=manifest, package=package, plugin_source=plugin_source)


# ---------------------------------------------------------------------------
# provider adapters (capability-provider family)
# ---------------------------------------------------------------------------


def test_provider_package_runs_the_platform_adapter_suite_inside_a_harness_report(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """AC1 (provider): every platform adapter check executes as its own case
    record, next to the shared protocol/security suite."""
    root = _make(
        make_extension,
        manifest=PROVIDER_MANIFEST,
        package="acme_models",
        plugin_source=PROVIDER_PLUGIN,
    )
    report = _run(root)
    ids = _case_ids(report)
    assert report.failed == [], f"conforming provider must pass: {report.failed}"
    for name in pf.PROVIDER_CHECKS:
        assert f"provider/{name}" in ids
    # AC2: the shared suite runs alongside the family-specific cases.
    for shared in (
        "protocol/manifest-revalidates-from-disk",
        "protocol/entrypoint-in-own-namespace",
        "protocol/entrypoint-object-resolves",
        "security/context-exposes-only-granted-capabilities",
        "security/undeclared-authority-invisible",
        "harness/failure-containment",
        "harness/cancellation-refuses-invoke",
    ):
        assert shared in ids
    no_secret = _record(report, "provider/no_secret_surface")
    assert no_secret.status.value == "passed"
    taxonomy = _record(report, "provider/error_taxonomy")
    assert taxonomy.status.value == "passed"
    assert "pinned statuses map canonically" in taxonomy.detail


def test_lying_provider_produces_failing_records_not_a_crash(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """AC3: a taxonomy-lying adapter fails its named case, and the rest of
    the report stays well-formed."""
    root = _make(
        make_extension,
        manifest=PROVIDER_MANIFEST,
        package="acme_models",
        plugin_source=LYING_PROVIDER_PLUGIN,
    )
    report = _run(root)
    taxonomy = _record(report, "provider/error_taxonomy")
    assert taxonomy.status.value == "failed"
    assert "HTTP 500 must map to 'retryable'" in taxonomy.detail
    # The other six checks still ran and recorded their own verdicts.
    assert len(_case_ids(report) & {f"provider/{n}" for n in pf.PROVIDER_CHECKS}) == 7
    assert report.passed_count + len(report.failed) == len(report.cases)


def test_spec_lying_provider_fails_every_adapter_case_with_the_root_cause(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """A spec that smuggles a secret-shaped field is rejected at parse time;
    each adapter case records the same root cause instead of crashing."""
    manifest = dict(PROVIDER_MANIFEST)
    root = _make(
        make_extension,
        manifest=manifest,
        package="acme_models",
        plugin_source=PROVIDER_PLUGIN.replace(
            '    "adapter_id": "acme.models",',
            '    "adapter_id": "acme.models",\n    "api_key": "sk-do-not-ship",',
        ),
    )
    report = _run(root)
    for name in pf.PROVIDER_CHECKS:
        record = _record(report, f"provider/{name}")
        assert record.status.value == "failed"
        assert "not a valid ProviderAdapterSpec" in record.detail


def test_capability_provider_subject_without_a_seam_is_refused_not_waved_through(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """A family member that declares nothing cannot quietly pass: the cases
    fail, naming the seams they looked for."""
    manifest = dict(PROVIDER_MANIFEST)
    root = _make(
        make_extension,
        manifest=manifest,
        package="acme_models",
        plugin_source=(
            'PLUGIN: dict[str, object] = {"kind": "capability-provider", '
            '"name": "acme.models", "version": "1.0.0", "capabilities": []}\n'
        ),
    )
    report = _run(root)
    record = _record(report, "provider/spec_type")
    assert record.status.value == "failed"
    assert "declares no provider seam" in record.detail
    assert "PLUGIN['spec'] or SPEC" in record.detail


# ---------------------------------------------------------------------------
# connector/source (tool family, connector/tool shape)
# ---------------------------------------------------------------------------


def test_connector_package_runs_the_platform_connector_suite(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """AC1 (connector): the shared M9-E2 suite runs inside the harness report
    over the harness's in-memory stores and minimal secret authority."""
    root = _make(
        make_extension,
        manifest=CONNECTOR_MANIFEST,
        package="acme_repofeed",
        plugin_source=CONNECTOR_PLUGIN,
    )
    report = _run(root)
    assert report.failed == [], f"conforming connector must pass: {report.failed}"
    record = _record(report, "connector/platform-suite")
    assert record.status.value == "passed"
    assert "provenance-complete and restart-safe" in record.detail
    assert "ACME_TOKEN" in record.detail
    # AC2: shared suite and pinned tool handler cases still ran for this family.
    ids = _case_ids(report)
    assert "protocol/manifest-revalidates-from-disk" in ids
    assert "tool/handler-invocation-succeeds" in ids
    assert "toolskill/contract-parses-from-manifest" in ids


def test_lying_connector_produces_a_failing_record_with_the_violations(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """AC3: a non-conforming connector fails its case with the suite's named
    violations — the harness must not crash and must not skip."""
    root = _make(
        make_extension,
        manifest=CONNECTOR_MANIFEST,
        package="acme_repofeed",
        plugin_source=LYING_CONNECTOR_PLUGIN,
    )
    report = _run(root)
    record = _record(report, "connector/platform-suite")
    assert record.status.value == "failed"
    assert "connector_id must be namespaced as 'vendor.connector'" in record.detail


def test_plain_tool_subject_records_the_connector_case_as_explicitly_not_applicable(
    conforming_extension: Path, platform_families: None
) -> None:
    """A plain handler tool has no connector seam; the case passes with a
    detail that names the seam it looked for — auditable, not a silent skip."""
    report = _run(conforming_extension)
    record = _record(report, "connector/platform-suite")
    assert record.status.value == "passed"
    assert "declares no connector-source seam" in record.detail


# ---------------------------------------------------------------------------
# tool/Skill contracts (tool and skill families)
# ---------------------------------------------------------------------------


def test_tool_contract_parses_and_exposure_maps_the_host_classification(
    conforming_extension: Path, platform_families: None
) -> None:
    """The manifest parses as the platform family contract from its own bytes,
    and the exposure case runs the platform suite's own check."""
    report = _run(conforming_extension)
    contract = _record(report, "toolskill/contract-parses-from-manifest")
    assert contract.status.value == "passed"
    assert "digest" in contract.detail
    exposure = _record(report, "toolskill/exposure-is-canonical")
    assert exposure.status.value == "passed"
    # The subject is read-only: the host classification maps onto ADR-050.
    assert "host-derived classification" in exposure.detail
    assert "internal" in exposure.detail


def test_skill_contract_parses_from_the_skill_sdk_shape(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """AC1 (tool/Skill): a skill-SDK-shaped package parses as a SkillContract
    with its composed tools named."""
    root = _make(
        make_extension,
        manifest=SKILL_MANIFEST,
        package="acme_units",
        plugin_source=SKILL_PLUGIN,
    )
    report = _run(root)
    assert report.failed == [], f"conforming skill must pass: {report.failed}"
    record = _record(report, "skill/contract-parses-from-manifest")
    assert record.status.value == "passed"
    assert "1 composed tool(s)" in record.detail


def test_placeholder_skill_object_is_explicitly_not_applicable(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """The scaffold's inspectable-data placeholder shape is not the skill-SDK
    shape; the case says so explicitly instead of failing or lying."""
    placeholder = SKILL_PLUGIN.replace(
        """    "tools": ["acme.convert"],
    "handler": "convert",
""",
        "",
    )
    root = _make(
        make_extension,
        manifest=SKILL_MANIFEST,
        package="acme_units",
        plugin_source=placeholder,
    )
    report = _run(root)
    record = _record(report, "skill/contract-parses-from-manifest")
    assert record.status.value == "passed"
    assert "explicit not-applicable" in record.detail


def test_lying_tool_entrypoint_identity_is_rejected_with_the_platform_error(
    make_extension: Callable[..., Path], platform_families: None
) -> None:
    """An entrypoint object whose claimed identity disagrees with the accepted
    manifest fails the contract case with the platform's own rejection."""
    root = _make(
        make_extension,
        manifest=CONNECTOR_MANIFEST,
        package="acme_repofeed",
        plugin_source=LYING_TOOL_PLUGIN,
    )
    report = _run(root)
    record = _record(report, "toolskill/contract-parses-from-manifest")
    assert record.status.value == "failed"
    assert "entrypoint object rejected" in record.detail
    assert "does not match the manifest id" in record.detail


def test_platform_battery_is_opt_in_and_records_what_ran(
    conforming_extension: Path, platform_families: None
) -> None:
    """A subject without a build_conformance_tool seam records the battery as
    explicitly not-applicable; a subject that opts in runs the full battery."""
    report = _run(conforming_extension)
    record = _record(report, "toolskill/platform-battery")
    assert record.status.value == "passed"
    assert "declares no build_conformance_tool" in record.detail


# ---------------------------------------------------------------------------
# the bridge itself: fail-closed install, idempotence, CLI wiring
# ---------------------------------------------------------------------------


def test_install_fails_closed_without_the_product_importable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the product's suites, installation refuses with the fix in the
    message and registers nothing — the default harness runtime stays
    standard-library only."""
    from maistro_ext_harness.families import FamilyPlugin, family_plugin, register_family

    saved = {family: family_plugin(family).extra_cases for family in FAMILIES}
    saved_flag = pf._PLATFORM_INSTALLED
    for name in (
        "maistro.capabilities.provider_adapters",
        "maistro.connectors",
        "maistro.extensions.tool_skill.conformance",
        "maistro.extensions.tool_skill.contracts",
    ):
        monkeypatch.setitem(sys.modules, name, None)
    with pytest.raises(pf.PlatformSuitesUnavailable) as excinfo:
        pf.install_platform_families()
    assert "maistro-ext-harness[platform]" in str(excinfo.value)
    assert pf.platform_families_installed() is False
    for family in FAMILIES:
        assert family_plugin(family).extra_cases == saved[family]
    # restore (no platform install happened, but keep the fixture contract)
    for family in FAMILIES:
        register_family(FamilyPlugin(family=family, extra_cases=saved[family]))
    pf._PLATFORM_INSTALLED = saved_flag


def test_install_is_idempotent_and_case_lists_do_not_grow(platform_families: None) -> None:
    from maistro_ext_harness.families import family_cases

    before = {family: tuple(c.case_id for c in family_cases(family)) for family in FAMILIES}
    assert pf.install_platform_families() == ("tool", "skill", "capability-provider")
    after = {family: tuple(c.case_id for c in family_cases(family)) for family in FAMILIES}
    assert before == after


def test_plugins_registered_before_the_builtins_are_not_clobbered() -> None:
    """Regression: the engine registers its built-in plug-ins lazily, on the
    first ``family_plugin`` call, and ``register_family`` replaces plug-ins
    wholesale — so the CLI's path (--platform-families before any suite read)
    registered the platform plug-ins first and had them silently replaced by
    the built-ins. The install must layer on top of ensured built-ins."""
    from maistro_ext_harness import families as fam

    saved_registry = dict(fam._REGISTRY)
    saved_builtins_flag = fam._BUILTINS_REGISTERED
    saved_pf_flag = pf._PLATFORM_INSTALLED
    fam._REGISTRY.clear()
    fam._BUILTINS_REGISTERED = False
    pf._PLATFORM_INSTALLED = False
    try:
        pf.install_platform_families()  # before ANY family_plugin call
        provider_ids = {c.case_id for c in fam.family_cases("capability-provider")}
        assert "provider/spec_type" in provider_ids
        assert "protocol/manifest-revalidates-from-disk" in provider_ids
        tool_ids = {c.case_id for c in fam.family_cases("tool")}
        assert "tool/handler-invocation-succeeds" in tool_ids
        assert "connector/platform-suite" in tool_ids
        assert "toolskill/contract-parses-from-manifest" in tool_ids
        skill_ids = {c.case_id for c in fam.family_cases("skill")}
        assert "skill/contract-parses-from-manifest" in skill_ids
    finally:
        fam._REGISTRY.clear()
        fam._REGISTRY.update(saved_registry)
        fam._BUILTINS_REGISTERED = saved_builtins_flag
        pf._PLATFORM_INSTALLED = saved_pf_flag


def test_builtin_case_ids_stay_unique_across_families(platform_families: None) -> None:
    """The registry-wide uniqueness invariant holds with the plug-ins
    registered (a duplicated id would make reports ambiguous)."""
    from maistro_ext_harness.families import builtin_cases

    ids = [case.case_id for case in builtin_cases()]
    assert len(ids) == len(set(ids))


def test_cli_run_with_platform_families_writes_a_machine_readable_report(
    make_extension: Callable[..., Path],
    platform_families: None,
    tmp_path: Path,
) -> None:
    """AC1 end-to-end through the console script: a fabricated external-style
    provider package conforms with exit 0 and a JSON report carrying every
    platform case record."""
    root = _make(
        make_extension,
        manifest=PROVIDER_MANIFEST,
        package="acme_models",
        plugin_source=PROVIDER_PLUGIN,
    )
    report_path = tmp_path / "report.json"
    exit_code = main(
        ["run", "--path", str(root), "--platform-families", "--report", str(report_path)]
    )
    assert exit_code == 0
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    recorded = {case["case_id"]: case for case in payload["cases"]}
    for name in pf.PROVIDER_CHECKS:
        assert recorded[f"provider/{name}"]["status"] == "passed"
    assert payload["summary"]["passed"] == payload["summary"]["total"]
    assert payload["contract_version"] == "1.0.0"


def test_cli_run_without_the_platform_flag_keeps_the_default_suite(
    make_extension: Callable[..., Path], tmp_path: Path
) -> None:
    """Without --platform-families the capability-provider family runs only
    the shared suite — the opt-in bridge never rides along silently."""
    root = _make(
        make_extension,
        manifest=PROVIDER_MANIFEST,
        package="acme_models",
        plugin_source=PROVIDER_PLUGIN,
    )
    report = _run(root)
    ids = _case_ids(report)
    assert "provider/spec_type" not in ids
    assert "protocol/manifest-revalidates-from-disk" in ids
    assert report.failed == []


def test_cli_platform_families_without_the_product_exits_2(
    make_extension: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A --platform-families request the environment cannot honor fails closed
    with exit 2 (could not run) and the fix on stderr — never a degraded run."""
    root = _make(
        make_extension,
        manifest=PROVIDER_MANIFEST,
        package="acme_models",
        plugin_source=PROVIDER_PLUGIN,
    )
    saved_flag = pf._PLATFORM_INSTALLED
    pf._PLATFORM_INSTALLED = False
    for name in ("maistro.capabilities.provider_adapters", "maistro.connectors"):
        monkeypatch.setitem(sys.modules, name, None)
    try:
        exit_code = main(["run", "--path", str(root), "--platform-families"])
    finally:
        pf._PLATFORM_INSTALLED = saved_flag
    assert exit_code == 2
