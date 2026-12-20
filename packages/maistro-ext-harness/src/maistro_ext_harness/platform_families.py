"""Family plug-ins bridging the M9-E platform-side suites into the harness.

The harness's own family registry pins the `tool` family's handler protocol
(:mod:`maistro_ext_harness.families`); the *platform-side* conformance suites
an M9-E subject actually has to satisfy live in the product:

- provider adapters (M9-E1, ADR-105): ``maistro.capabilities.provider_adapters.run_adapter_conformance``;
- connector/source SDK (M9-E2, ADR-100526-be49): ``maistro.connectors.run_connector_conformance``;
- tool/Skill contracts (M9-E3): ``maistro.extensions.tool_skill`` (contract
  parsing plus the shared :func:`~maistro.extensions.tool_skill.conformance.run_conformance`
  battery).

This module is the production `register_family` plug-in set for those suites
(the gap the epic-#942 slice plan names: only `tool` had pinned harness
cases, so a third party could not conform a provider-adapter or connector
package with the published harness). It wraps each platform suite into
`ConformanceCase`s and registers them through the existing seam — the runner
engine is untouched.

**Where the plug-ins live, and why they are opt-in.** The harness's own
runtime is standard-library only so a third-party CI can install the wheel
without any part of the product. These plug-ins import the product on
purpose — they *are* the bridge to the product's suites — so they live behind
the `platform` extra (`pip install 'maistro-ext-harness[platform]'`) and are
never registered by the harness automatically:

.. code-block:: console

    maistro-ext-harness run --path . --platform-families --report report.json

or, in-process, the documented registration seam:

.. code-block:: python

    from maistro_ext_harness.platform_families import install_platform_families

    install_platform_families()   # idempotent; registers tool/skill/capability-provider

Without the product importable, installation fails closed with the fix in
the message — a suite that cannot run honestly never silently skips.

**Subject shapes.** Subjects stay product-import-free (the gallery posture:
plain data plus pure functions; the *bridge* wraps them into the platform
protocols, never the other way around):

- provider adapter (`capability-provider` family): the entrypoint module
  declares the spec data (`PLUGIN["spec"]` or `SPEC`) and the five pure
  normalization handlers (`normalize_request`, `normalize_response`,
  `usage_from`, `error_kind_for`, `health_from`) — the exact shape
  ``extensions/reference-gallery/packages/gallery-model-adapter`` ships;
- connector source (`tool` family, the connector/tool shape): the module
  declares `build_connector()` (or a `CONNECTOR` instance) building its
  `ConnectorSource`; the harness supplies the in-memory reference
  ingest/checkpoint stores and a minimal secret authority that provisions
  every *declared* ref (dummy values — the suite checks declaration scope,
  never values);
- tool/Skill (`tool` / `skill` families): the manifest must parse as the
  platform `ExtensionContract` and the entrypoint object must satisfy the
  family's entrypoint shape; the platform battery's scenario checks (error,
  cancellation, denial) are opt-in for subjects that can exhibit them via a
  `build_conformance_tool()` factory — the battery fails a subject that
  cannot produce a scenario, so it must never run uninvited over a plain
  data-only handler.

A case whose subject declares none of the family's seams resolves as an
explicit pass whose detail names the seams it looked for — auditable in the
report, never a silent skip. A subject that *declares* a seam and fails it
produces failing case records, not a harness crash (the runner also contains
a raising case as a failed record).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from maistro_ext_harness.families import (
    CaseEnvironment,
    CaseOutcome,
    ConformanceCase,
    FamilyPlugin,
    register_family,
    tool_cases,
)

if TYPE_CHECKING:  # the product types, for the bridge's annotations only
    from maistro.capabilities.provider_adapters import (
        AdapterConformanceReport,
        ProviderAdapter,
        ProviderAdapterSpec,
    )
    from maistro.connectors import StaticSecretAuthority
    from maistro.extensions.tool_skill.conformance import (
        CheckResult,
        ConformanceReport,
        ConformantTool,
    )
    from maistro.extensions.tool_skill.contracts import (
        ExtensionContract,
        ManifestContractError,
        SkillContract,
        ToolEntrypoint,
    )
    from maistro.extensions.tool_skill.execution import ExtensionToolOutcome

__all__ = [
    "PlatformSuitesUnavailable",
    "install_platform_families",
    "platform_families_installed",
]

#: The platform check names ``run_adapter_conformance`` emits, in suite order.
#: One harness case per check, so the report records each platform verdict.
PROVIDER_CHECKS: tuple[str, ...] = (
    "spec_type",
    "no_secret_surface",
    "request_normalization",
    "response_normalization",
    "usage_reporting",
    "error_taxonomy",
    "health_normalization",
)

#: The normalization handlers a provider-adapter subject must declare.
PROVIDER_HANDLERS: tuple[str, ...] = (
    "normalize_request",
    "normalize_response",
    "usage_from",
    "error_kind_for",
    "health_from",
)

#: The workspace the harness runs the connector suite against (the suite
#: default; its undeclared-Workspace probe must stay undeclared).
_CONNECTOR_WORKSPACE = "default"

#: Dummy provisioning value for declared secret refs. The connector suite
#: checks declaration scope (undeclared names refuse, declared ones resolve);
#: the value itself is never asserted and must not look like real material.
_CONNECTOR_DUMMY_SECRET = "<harness-conformance-provisioning>"


class PlatformSuitesUnavailable(Exception):
    """The platform-side suites are not importable in this environment."""


_PLATFORM_INSTALLED = False


def platform_families_installed() -> bool:
    """Whether :func:`install_platform_families` has registered the plug-ins."""
    return _PLATFORM_INSTALLED


def _import_platform_suites() -> dict[str, object]:
    """Import the product's M9-E suites, or fail closed with the fix.

    Function-local by policy: the harness's default runtime must import
    cleanly without the product (the same fail-closed fence the signing
    extra uses; the `platform` extra declares this dependency).
    """
    try:
        from maistro.capabilities.provider_adapters import (
            ProviderAdapterSpec,
            run_adapter_conformance,
        )
        from maistro.connectors import (
            StaticSecretAuthority,
            run_connector_conformance,
        )
        from maistro.extensions.tool_skill.conformance import (
            check_exposure_is_canonical,
            run_conformance,
        )
        from maistro.extensions.tool_skill.contracts import (
            ExtensionContract,
            ManifestContractError,
            SkillContract,
            ToolEntrypoint,
        )
    except ImportError as exc:
        raise PlatformSuitesUnavailable(
            "the M9-E platform-side suites are not importable: "
            f"{exc}. Install the platform extra — pip install "
            "'maistro-ext-harness[platform]' — or run inside an environment "
            "that has the maistro-core distribution; the harness never "
            "silently runs without the suites a plug-in promises."
        ) from exc
    return {
        "spec_cls": ProviderAdapterSpec,
        "run_adapter_conformance": run_adapter_conformance,
        "static_secrets": StaticSecretAuthority,
        "run_connector_conformance": run_connector_conformance,
        "contract_cls": ExtensionContract,
        "contract_error": ManifestContractError,
        "skill_contract_cls": SkillContract,
        "tool_entrypoint_cls": ToolEntrypoint,
        "exposure_check": check_exposure_is_canonical,
        "run_battery": run_conformance,
    }


def install_platform_families() -> tuple[str, ...]:
    """Register the platform-suite family plug-ins through ``register_family``.

    Idempotent: a second call changes nothing. Raises
    :class:`PlatformSuitesUnavailable` when the product's suites are not
    importable — the fix travels in the message, and nothing is registered.
    """

    global _PLATFORM_INSTALLED
    if _PLATFORM_INSTALLED:
        return ("tool", "skill", "capability-provider")
    suites = _import_platform_suites()

    # The engine registers its built-in plug-ins lazily, on the first
    # `family_plugin` call, and `register_family` replaces plug-ins wholesale —
    # so a plug-in set registered before that first call would be clobbered by
    # the built-ins. `available_families()` forces the built-ins to exist
    # first; layering on top of them is then the documented order.
    from maistro_ext_harness.families import available_families

    available_families()

    provider_cases = _ProviderBridge(
        spec_cls=suites["spec_cls"],  # type: ignore[arg-type]
        run_suite=suites["run_adapter_conformance"],  # type: ignore[arg-type]
    ).cases()
    connector_cases = _ConnectorBridge(
        static_secrets=suites["static_secrets"],  # type: ignore[arg-type]
        run_suite=suites["run_connector_conformance"],  # type: ignore[arg-type]
    ).cases()
    toolskill_cases_tool = _ToolSkillBridge(
        family="tool",
        contract_cls=suites["contract_cls"],  # type: ignore[arg-type]
        contract_error=suites["contract_error"],  # type: ignore[arg-type]
        skill_contract_cls=suites["skill_contract_cls"],  # type: ignore[arg-type]
        tool_entrypoint_cls=suites["tool_entrypoint_cls"],  # type: ignore[arg-type]
        exposure_check=suites["exposure_check"],  # type: ignore[arg-type]
        run_battery=suites["run_battery"],  # type: ignore[arg-type]
    ).cases()
    toolskill_cases_skill = _ToolSkillBridge(
        family="skill",
        contract_cls=suites["contract_cls"],  # type: ignore[arg-type]
        contract_error=suites["contract_error"],  # type: ignore[arg-type]
        skill_contract_cls=suites["skill_contract_cls"],  # type: ignore[arg-type]
        tool_entrypoint_cls=suites["tool_entrypoint_cls"],  # type: ignore[arg-type]
        exposure_check=suites["exposure_check"],  # type: ignore[arg-type]
        run_battery=suites["run_battery"],  # type: ignore[arg-type]
    ).cases()

    # `register_family` replaces a plug-in, so the tool family's
    # re-registration must carry the pinned handler cases forward alongside
    # the new suites.
    register_family(
        FamilyPlugin(
            family="tool",
            extra_cases=(*tool_cases(), *connector_cases, *toolskill_cases_tool),
        )
    )
    register_family(FamilyPlugin(family="skill", extra_cases=toolskill_cases_skill))
    register_family(FamilyPlugin(family="capability-provider", extra_cases=provider_cases))
    _PLATFORM_INSTALLED = True
    return ("tool", "skill", "capability-provider")


# ---------------------------------------------------------------------------
# provider adapters (M9-E1) — the capability-provider family plug-in
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ProviderBridge:
    """Wrap a subject's declared adapter into the SDK protocol and run the
    platform suite; one harness case per platform check, in suite order."""

    spec_cls: type[ProviderAdapterSpec]
    run_suite: Callable[[ProviderAdapter], AdapterConformanceReport]

    @staticmethod
    def _declared_spec(module: object) -> Mapping[str, Any] | None:
        """The declared adapter-spec data, from ``PLUGIN["spec"]`` or ``SPEC``."""
        plugin = getattr(module, "PLUGIN", None)
        if isinstance(plugin, Mapping) and isinstance(plugin.get("spec"), Mapping):
            return plugin["spec"]  # type: ignore[no-any-return]
        spec = getattr(module, "SPEC", None)
        if isinstance(spec, Mapping):
            return spec
        return None

    @staticmethod
    def _handler(module: object, name: str) -> Callable[..., object] | None:
        table = getattr(module, "HANDLERS", None)
        if isinstance(table, Mapping) and callable(table.get(name)):
            return table[name]  # type: ignore[no-any-return]
        candidate = getattr(module, name, None)
        return candidate if callable(candidate) else None

    @staticmethod
    def _not_declared() -> CaseOutcome:
        return CaseOutcome(
            False,
            "capability-provider subject declares no provider seam: expected "
            "PLUGIN['spec'] or SPEC (the provider-adapter SDK declaration, "
            "ADR-105) with the normalization handlers "
            f"{', '.join(PROVIDER_HANDLERS)}; conformance cannot honestly pass "
            "a family member that declares nothing",
        )

    def _missing_handlers(self, module: object) -> list[str]:
        return [name for name in PROVIDER_HANDLERS if self._handler(module, name) is None]

    def assemble(self, module: object) -> tuple[ProviderAdapter | None, CaseOutcome | None]:
        """Build the wrapped adapter, or name exactly why the seam refused.

        The subject stays product-import-free; the bridge owns the wrapping
        (the gallery posture: data-in/data-out handlers on one side, the
        canonical protocol on the other, assembled by the host).
        """
        raw_spec = self._declared_spec(module)
        missing = self._missing_handlers(module)
        if raw_spec is None:
            if missing:
                return None, self._not_declared()
            return None, CaseOutcome(
                False,
                "capability-provider subject declares normalization handlers but "
                "no adapter spec: expected PLUGIN['spec'] or SPEC (ADR-105)",
            )
        if missing:
            return None, CaseOutcome(
                False,
                "provider-adapter subject declares a spec but not the handler(s) "
                f"{', '.join(missing)}; the SDK protocol needs all five",
            )
        try:
            spec = self.spec_cls.model_validate(dict(raw_spec))
        except Exception as exc:  # pydantic ValidationError and any subclass
            return None, CaseOutcome(
                False, f"declared spec is not a valid ProviderAdapterSpec: {exc}"
            )

        adapter: ProviderAdapter = _ModuleAdapter(spec=spec, bridge=self, module=module)
        return adapter, None

    def suite_for(
        self, env: CaseEnvironment
    ) -> tuple[AdapterConformanceReport | None, CaseOutcome | None]:
        """The platform suite report for this subject, or the refusal verdict."""
        adapter, failure = self.assemble(env.loaded.module)
        if failure is not None or adapter is None:
            return None, failure
        try:
            return self.run_suite(adapter), None
        except Exception as exc:
            return None, CaseOutcome(
                False, f"the platform adapter suite raised running this subject: {exc}"
            )

    def cases(self) -> tuple[ConformanceCase, ...]:
        descriptions = {
            "spec_type": "the declared spec is a ProviderAdapterSpec (SDK protocol type)",
            "no_secret_surface": "the declared spec carries no secret-shaped field "
            "(credential material never rides the spec, ADR-105 rule 3)",
            "request_normalization": "every declared model's request normalizes to "
            "strict-JSON payloads the approved transport can send",
            "response_normalization": "provider response bodies normalize to the "
            "canonical chat-completions shape",
            "usage_reporting": "usage is reported in canonical (input, output) token pairs",
            "error_taxonomy": "the declared error taxonomy agrees with the canonical "
            "resilience classification per status",
            "health_normalization": "health probes normalize to a canonical boolean",
        }

        def _make(name: str) -> ConformanceCase:
            def run(env: CaseEnvironment) -> CaseOutcome:
                report, failure = self.suite_for(env)
                if failure is not None:
                    return failure
                assert report is not None
                for check in report.checks:
                    if check.name == name:
                        return CaseOutcome(bool(check.passed), check.detail)
                return CaseOutcome(
                    False, f"platform suite emitted no {name!r} check; suite drifted"
                )

            return ConformanceCase(
                case_id=f"provider/{name}", description=descriptions[name], run=run
            )

        return tuple(_make(name) for name in PROVIDER_CHECKS)


class _ModuleAdapter:
    """The subject's data + pure functions, wrapped into the SDK protocol."""

    def __init__(self, spec: ProviderAdapterSpec, bridge: _ProviderBridge, module: object) -> None:
        self._spec = spec
        self._bridge = bridge
        self._module = module

    @property
    def spec(self) -> ProviderAdapterSpec:
        return self._spec

    def _call(self, name: str, *args: object) -> object:
        handler = self._bridge._handler(self._module, name)
        assert handler is not None  # assemble() verified all five
        return handler(*args)

    def normalize_request(self, model: str, request: Any) -> dict[str, object]:
        return self._call("normalize_request", model, request)  # type: ignore[return-value]

    def normalize_response(self, payload: Mapping[str, object]) -> dict[str, object]:
        return self._call("normalize_response", payload)  # type: ignore[return-value]

    def usage_from(self, payload: Mapping[str, object]) -> tuple[int, int] | None:
        return self._call("usage_from", payload)  # type: ignore[return-value]

    def error_kind_for(self, status: int) -> str:
        return self._call("error_kind_for", status)  # type: ignore[return-value]

    def health_from(self, payload: Mapping[str, object]) -> bool:
        return self._call("health_from", payload)  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# connector/source (M9-E2) — the connector/tool shape inside the tool family
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ConnectorBridge:
    """Run the platform connector suite over the subject's declared source,
    with the harness supplying the reference stores and a minimal authority."""

    static_secrets: type[StaticSecretAuthority]
    run_suite: Callable[..., Coroutine[Any, Any, tuple[str, ...]]]

    @staticmethod
    def _source(module: object) -> object:
        """The declared connector source, from ``build_connector()`` or ``CONNECTOR``."""
        factory = getattr(module, "build_connector", None)
        if callable(factory):
            return factory()
        return getattr(module, "CONNECTOR", None)

    def run(self, env: CaseEnvironment) -> CaseOutcome:
        module = env.loaded.module
        if not hasattr(module, "build_connector") and not hasattr(module, "CONNECTOR"):
            return CaseOutcome(
                True,
                "subject declares no connector-source seam (build_connector() or "
                "CONNECTOR); the connector/source suite applies to connector "
                "packages, not to a plain handler tool — explicit "
                "not-applicable, not a silent skip",
            )
        try:
            source = self._source(module)
        except Exception as exc:
            return CaseOutcome(False, f"the declared connector factory raised: {exc}")
        # Structural, capability-aware: a LIST-only source legitimately lacks
        # query_items/fetch_item (the suite gates those checks on the declared
        # capabilities), so requiring every protocol member here would refuse
        # an honest connector. What must exist: the descriptor and at least
        # one declared accessor.
        accessors = (
            callable(getattr(source, "list_items", None)),
            callable(getattr(source, "query_items", None)),
            callable(getattr(source, "fetch_item", None)),
        )
        if source is None or not hasattr(source, "descriptor") or not any(accessors):
            return CaseOutcome(
                False,
                "declared connector seam did not build a ConnectorSource "
                f"(got {type(source).__name__}): a connector carries a descriptor "
                "plus at least one of list_items/query_items/fetch_item; the SDK "
                "protocol is the only accepted shape",
            )
        refs: tuple[Any, ...] = tuple(getattr(source.descriptor, "secret_refs", ()))
        values = {(_CONNECTOR_WORKSPACE, ref.name): _CONNECTOR_DUMMY_SECRET for ref in refs}
        secrets = self.static_secrets(values)
        try:
            violations: tuple[str, ...] = asyncio.run(
                self.run_suite(
                    source,
                    workspace_ids=(_CONNECTOR_WORKSPACE,),
                    secrets=secrets,
                )
            )
        except Exception as exc:
            return CaseOutcome(
                False, f"the platform connector suite raised running this subject: {exc}"
            )
        if violations:
            return CaseOutcome(
                False,
                "connector/source suite reported "
                f"{len(violations)} violation(s): " + "; ".join(violations),
            )
        declared = ", ".join(ref.name for ref in refs) or "none"
        return CaseOutcome(
            True,
            "connector/source suite passed: descriptor well-formed, refresh and "
            "checkpoints provenance-complete and restart-safe, scope and secret "
            "declarations enforced (harness-provisioned declared refs: "
            f"{declared}; undeclared names refuse)",
        )

    def cases(self) -> tuple[ConformanceCase, ...]:
        return (
            ConformanceCase(
                case_id="connector/platform-suite",
                description="the declared ConnectorSource passes the shared M9-E2 "
                "suite over the harness's in-memory reference stores and a minimal "
                "secret authority",
                run=self.run,
            ),
        )


# ---------------------------------------------------------------------------
# tool/Skill contracts (M9-E3) — the tool and skill family plug-ins
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _ToolSkillBridge:
    """The tool/Skill suite cases for one family, under that family's ids.

    Case ids are family-scoped (`toolskill/...` for tool, `skill/...` for
    skill) so the registry-wide unique-id invariant holds with the plug-ins
    registered. The exposure case is tool-only: reversibility is the tool
    contract's axis; a Skill composes tools and owns no effects of its own.
    """

    family: str
    contract_cls: type[ExtensionContract]
    contract_error: type[ManifestContractError]
    skill_contract_cls: type[SkillContract]
    tool_entrypoint_cls: type[ToolEntrypoint]
    exposure_check: Callable[[ConformantTool], Coroutine[Any, Any, CheckResult]]
    run_battery: Callable[..., Coroutine[Any, Any, ConformanceReport]]

    @property
    def _prefix(self) -> str:
        return "toolskill" if self.family == "tool" else "skill"

    def _parse(
        self, env: CaseEnvironment
    ) -> tuple[tuple[Any, str, dict[str, Any]], None] | tuple[None, CaseOutcome]:
        """Parse the manifest bytes as the platform family contract.

        The harness manifest and the platform contract read the same
        ``extension.json``; parsing it here carries the manifest's own sha256
        so a passing record is attributable to exact bytes.
        """
        manifest_bytes = env.discovered.manifest_path.read_bytes()
        digest = hashlib.sha256(manifest_bytes).hexdigest()
        manifest = json.loads(manifest_bytes)
        try:
            contract = self.contract_cls.from_manifest(manifest, digest=digest)
        except self.contract_error as exc:
            return None, CaseOutcome(False, f"family contract rejected: {exc}")
        return (contract, digest, manifest), None

    def case_contract(self, env: CaseEnvironment) -> CaseOutcome:
        parsed, failure = self._parse(env)
        if failure is not None:
            return failure
        assert parsed is not None
        contract, digest, manifest = parsed
        obj: object = env.loaded.plugin_object
        if not isinstance(obj, Mapping):
            return CaseOutcome(
                False,
                "entrypoint object rejected: the object the manifest names is not "
                f"a mapping (got {type(obj).__name__})",
            )
        try:
            if contract.family == "skill":
                if not (isinstance(obj, Mapping) and "tools" in obj and "handler" in obj):
                    return CaseOutcome(
                        True,
                        "entrypoint object is the inspectable-data placeholder shape "
                        "(no tools/handler declared); the platform Skill contract "
                        "applies to the skill-SDK shape — explicit not-applicable, "
                        "not a silent skip",
                    )
                skill = self.skill_contract_cls.from_manifest(manifest, obj, digest=digest)
                return CaseOutcome(
                    True,
                    f"skill contract parsed from the manifest bytes (digest "
                    f"{digest[:12]}…); composition declares "
                    f"{len(skill.entrypoint.tools)} composed tool(s)",
                )
            self.tool_entrypoint_cls.from_object(obj, contract)
        except self.contract_error as exc:
            return CaseOutcome(False, f"entrypoint object rejected: {exc}")
        return CaseOutcome(
            True,
            f"tool contract parsed from the manifest bytes (digest {digest[:12]}…): "
            f"id/publisher/version well-formed, entrypoint object matches the "
            f"accepted declaration, host classification {contract.reversibility.value}",
        )

    def case_exposure(self, env: CaseEnvironment) -> CaseOutcome:
        parsed, failure = self._parse(env)
        if failure is not None:
            return failure
        assert parsed is not None
        contract, _digest, _manifest = parsed
        try:
            result: CheckResult = asyncio.run(self.exposure_check(_ContractDescribedTool(contract)))
        except Exception as exc:  # pragma: no cover - defensive
            return CaseOutcome(False, f"platform exposure check raised: {exc}")
        if result.passed:
            return CaseOutcome(
                True,
                f"the platform suite's exposure check passed over the "
                f"host-derived classification {contract.reversibility.value!r} "
                f"for {contract.extension_id!r} (never the package's "
                "self-description)",
            )
        return CaseOutcome(False, f"exposure-is-canonical: {result.detail}")

    def case_battery(self, env: CaseEnvironment) -> CaseOutcome:
        factory = getattr(env.loaded.module, "build_conformance_tool", None)
        if not callable(factory):
            return CaseOutcome(
                True,
                "subject declares no build_conformance_tool conformance seam; the "
                "platform battery's scenario checks (error, cancellation, denial) "
                "fail a subject that cannot exhibit them, so they run only for "
                "subjects that opt in — explicit not-applicable, not a silent skip",
            )
        try:
            tool = factory()
            report = asyncio.run(self.run_battery(tool))
        except Exception as exc:
            return CaseOutcome(
                False, f"the platform tool battery raised running this subject: {exc}"
            )
        if report.passed:
            return CaseOutcome(
                True,
                f"platform tool conformance battery passed: "
                f"{len(report.results)} checks over {report.subject!r} "
                "(exposure, canonical result, attributable error, canonical "
                "cancellation, attributable denial)",
            )
        return CaseOutcome(
            False,
            "platform tool conformance battery reported "
            f"{len(report.failures)} failure(s): "
            + "; ".join(f"{r.name}: {r.detail}" for r in report.failures),
        )

    def cases(self) -> tuple[ConformanceCase, ...]:
        contract_case = ConformanceCase(
            case_id=f"{self._prefix}/contract-parses-from-manifest",
            description="the manifest parses as the platform family contract and "
            "the entrypoint object satisfies the family's entrypoint shape",
            run=self.case_contract,
        )
        battery_case = ConformanceCase(
            case_id=f"{self._prefix}/platform-battery",
            description="the shared tool/Skill battery runs over a "
            "build_conformance_tool() subject (opt-in: the scenario checks "
            "require a subject that can exhibit them)",
            run=self.case_battery,
        )
        if self.family == "skill":
            return (contract_case, battery_case)
        return (
            contract_case,
            ConformanceCase(
                case_id="toolskill/exposure-is-canonical",
                description="the host-derived classification maps onto the ADR-050 "
                "reversibility taxonomy (the platform suite's exposure check)",
                run=self.case_exposure,
            ),
            battery_case,
        )


class _ContractDescribedTool:
    """Describe-only view of the subject, built from the parsed contract.

    Feeds the platform suite's own exposure check: the classification the
    host computed from the manifest (never the package's self-description).
    """

    def __init__(self, contract: Any) -> None:
        self._contract = contract

    def describe(self) -> dict[str, str]:
        return {
            "name": self._contract.extension_id,
            "reversibility": self._contract.reversibility.value,
        }

    async def invoke(self, **kwargs: Any) -> ExtensionToolOutcome:  # pragma: no cover
        raise NotImplementedError("describe-only conformance view")
