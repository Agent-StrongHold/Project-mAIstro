"""The scaffold: `maistro-ext-sdk new` (M9-H1, #973).

Acceptance, as executed here:

- every family scaffolds a project whose generated manifest passes the
  SDK's own no-import validation — the same validator any host runs;
- family templates are structurally distinct where the contract
  distinguishes them (object name, kind tag, and the pinned tool handler
  protocol), so a manifest's family claim is checkable at load time;
- generated projects import only the public SDK, the standard library,
  pytest (in tests/), and their own package — the boundary the namespace
  policy and `scripts/check-extension-imports.py` enforce for every
  extension tree, enforced here for the generated one;
- bad inputs are rejected before a single file is written, and an existing
  non-empty target is never clobbered silently.

The physical half — build the scaffolded wheel in a clean venv, run its
sample tests, run conformance and certification against it — is the gate
`scripts/check-extension-scaffold.py`; these tests pin everything static.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import inspect
import json
import sys
import tomllib
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from maistro_ext_sdk import contract_version, validate_extension_dir
from maistro_ext_sdk import scaffold as scaffold_mod
from maistro_ext_sdk.cli import main
from maistro_ext_sdk.scaffold import (
    SCAFFOLD_FAMILIES,
    SDK_PACKAGE_PIN,
    ScaffoldError,
    _FamilyTemplate,
    _manifest_dict,
    _validate_free_text,
    scaffold_extension,
)

#: The scaffold's offerings ARE the manifest contract's closed family
#: vocabulary (sorted), including the two M9-E package families added by the
#: scaffold-templates slice (#3034): provider-adapter (ADR-105) and
#: connector-source (ADR-100526-be49).
EXPECTED_FAMILIES = (
    "capability-provider",
    "connector-source",
    "mcp-gateway",
    "provider-adapter",
    "renderer-plugin",
    "skill",
    "tool",
)
FAMILIES = list(EXPECTED_FAMILIES)


def test_scaffold_offers_exactly_the_closed_family_vocabulary() -> None:
    """The scaffold's --family choices are the manifest vocabulary, restated.

    Pinned as an exact tuple (not a set) so a family cannot silently vanish
    from the scaffold while the vocabulary keeps it: the epic's provider and
    connector packages (#942) must stay startable from ``new``.
    """
    assert SCAFFOLD_FAMILIES == EXPECTED_FAMILIES
    from maistro_ext_sdk.manifest import EXTENSION_FAMILIES

    assert set(SCAFFOLD_FAMILIES) == set(EXTENSION_FAMILIES)


def _scaffold(tmp_path: Path, family: str = "tool", **kwargs: object) -> Path:
    root = tmp_path / "ext"
    scaffold_extension(
        name="widget",
        publisher="acme",
        family=family,
        out_dir=root,
        **kwargs,  # type: ignore[arg-type]
    )
    return root


class TestScaffoldValidates:
    def test_every_family_scaffolds_a_valid_manifest(self, tmp_path: Path) -> None:
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            ext = validate_extension_dir(root)
            assert ext.manifest.id == "acme.widget"
            assert ext.manifest.publisher == "acme"
            assert ext.manifest.family == family

    def test_entrypoint_object_names_are_family_distinct(self, tmp_path: Path) -> None:
        objects = {}
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
            objects[family] = manifest["entrypoint"]["object"]
        assert len(set(objects.values())) == len(FAMILIES), objects

    def test_entrypoint_kind_tags_are_family_distinct(self, tmp_path: Path) -> None:
        kinds = {}
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
            module_name = manifest["entrypoint"]["module"]
            plugin = (root / f"{module_name.replace('.', '/')}.py").read_text(encoding="utf-8")
            for line in plugin.splitlines():
                if '"kind":' in line:
                    kinds[family] = line.split('"')[3]
                    break
        assert len(set(kinds.values())) == len(FAMILIES), kinds
        for family, kind in kinds.items():
            assert kind == family

    def test_only_the_tool_template_claims_the_pinned_handler_protocol(
        self, tmp_path: Path
    ) -> None:
        """The tool family's greet-handler protocol is pinned by the merged
        contract (the reference extension's shape); no other template may
        emit that exact data-only shape. Every other family emits its own
        landed shape — pinned in detail by the shape tests below."""
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
            plugin_path = root / manifest["entrypoint"]["module"].replace(".", "/")
            plugin_path = plugin_path.with_suffix(".py")
            plugin = plugin_path.read_text(encoding="utf-8")
            if family == "tool":
                assert 'handler": "greet"' in plugin
                assert "HANDLERS" in plugin
            else:
                assert 'handler": "greet"' not in plugin

    def test_landed_protocol_shapes_are_family_pinned(self, tmp_path: Path) -> None:
        """Each template emits the landed protocol its family binds (#3034).

        The scaffold's placeholder era is over: skill emits the
        ``SkillEntrypoint`` shape (composed tools + handler),
        capability-provider/provider-adapter emit the provider SDK's
        ``ProviderAdapterSpec`` data plus pure hooks, mcp-gateway/connector-
        source emit the connector SDK's ``ConnectorDescriptor`` declaration
        plus a structural source, and renderer-plugin stays the data-only
        object its own contract defines.
        """
        sources: dict[str, str] = {}
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
            plugin_path = root / manifest["entrypoint"]["module"].replace(".", "/")
            sources[family] = plugin_path.with_suffix(".py").read_text(encoding="utf-8")
        # Skill: composed tools + handler (SkillEntrypoint fields).
        assert '"tools"' in sources["skill"] and '"handler"' in sources["skill"]
        # Provider families: SPEC data + the five adapter hooks.
        for family in ("capability-provider", "provider-adapter"):
            for hook in (
                "normalize_request",
                "normalize_response",
                "usage_from",
                "error_kind_for",
                "health_from",
            ):
                assert f"def {hook}(" in sources[family], family
            assert '"spec": SPEC' in sources[family], family
        # Connector families: declared descriptor + a buildable source.
        for family in ("connector-source", "mcp-gateway"):
            assert '"descriptor": DESCRIPTOR' in sources[family], family
            assert "def build_source()" in sources[family], family
        # Renderer-plugin stays data-only by its own contract.
        assert "HANDLERS" not in sources["renderer-plugin"]
        assert "def " not in sources["renderer-plugin"]

    def test_every_family_declares_only_authority_its_sample_uses(self, tmp_path: Path) -> None:
        """Least authority both ways: a family that ships outbound/secret
        sample behavior declares the capability and its concrete scope; a
        family whose sample is pure declares none."""
        expected: dict[str, dict[str, object]] = {
            "tool": {"capabilities": [], "effects": ["read-only"]},
            "skill": {"capabilities": ["tool.invoke"], "effects": ["mutating"]},
            "mcp-gateway": {
                "capabilities": ["network.outbound", "secrets.read"],
                "effects": ["external-side-effect"],
            },
            "capability-provider": {
                "capabilities": ["network.outbound"],
                "effects": ["external-side-effect"],
            },
            "renderer-plugin": {"capabilities": [], "effects": ["read-only"]},
            "provider-adapter": {
                "capabilities": ["network.outbound"],
                "effects": ["external-side-effect"],
            },
            "connector-source": {
                "capabilities": ["network.outbound", "secrets.read"],
                "effects": ["external-side-effect"],
            },
        }
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
            assert manifest["capabilities"] == expected[family]["capabilities"], family
            assert manifest["effects"] == expected[family]["effects"], family
            network = manifest.get("network")
            if "network.outbound" in manifest["capabilities"]:
                assert network and network["allow"], family
            else:
                assert network is None, family
            secrets = manifest.get("secrets")
            if "secrets.read" in manifest["capabilities"]:
                assert secrets and all(set(entry) == {"name"} for entry in secrets), family
            else:
                assert secrets is None, family

    def test_generated_contract_range_pins_exactly_the_published_major(
        self, tmp_path: Path
    ) -> None:
        root = _scaffold(tmp_path)
        manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
        contract = manifest["contract"]
        assert contract == f">={contract_version()},<2.0.0"

    def test_project_layout_is_complete(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        assert (root / "extension.json").is_file()
        assert (root / "pyproject.toml").is_file()
        assert (root / "README.md").is_file()
        assert (root / "acme_widget" / "__init__.py").is_file()
        assert (root / "acme_widget" / "plugin.py").is_file()
        assert (root / "tests" / "test_acme_widget.py").is_file()

    def test_pyproject_pins_the_sdk_and_ships_the_manifest(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
        assert f'"maistro-ext-sdk{SDK_PACKAGE_PIN}"' in pyproject
        # The discovery manifest rides the wheel (the namespace policy's
        # required artifact), exactly the reference extension's wiring.
        assert '"extension.json" = "acme_widget/extension.json"' in pyproject
        assert 'packages = ["acme_widget"]' in pyproject


class TestGeneratedImportsStayPublic:
    def _import_roots(self, path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                roots.add(node.module.split(".")[0])
        return roots

    def test_shipped_sources_import_only_the_standard_library(self, tmp_path: Path) -> None:
        """Every family's shipped module imports nothing outside the stdlib —
        the data-only shape, and a subset of 'only public SDK imports'."""
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            for path in (root / "acme_widget").glob("*.py"):
                for root_name in self._import_roots(path):
                    assert root_name in sys.stdlib_module_names, (
                        f"{family}: {path.name} imports {root_name!r}"
                    )

    def test_sample_tests_import_only_public_surfaces(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        for path in (root / "tests").glob("*.py"):
            for root_name in self._import_roots(path):
                assert root_name in (
                    {"pytest", "maistro_ext_sdk", "acme_widget"} | sys.stdlib_module_names
                ), f"{path.name} imports {root_name!r}"

    def test_scaffolded_tool_project_runs_harness_conformance(self, tmp_path: Path) -> None:
        """The cross-tooling anchor (#945): a scaffolded project passes the
        harness's conformance suite unmodified. `maistro_ext_harness` is the
        installed distribution here (this suite runs in the environment where
        the monorepo's dev extra installed it); a third party installs the
        same wheel from their own CI — the flow the scaffold's README states."""
        from maistro_ext_harness.runner import RunRequest, run_conformance

        root = _scaffold(tmp_path)
        report = run_conformance(RunRequest(subject=root))
        assert report.failed == [], [f"{case.case_id}: {case.detail}" for case in report.failed]
        assert report.passed_count > 0

    def test_scaffolded_projects_of_every_family_run_harness_conformance(
        self, tmp_path: Path
    ) -> None:
        """The cross-tooling anchor, per family (#3034): a scaffolded project
        of every family — including the two M9-E package families — passes
        the harness's conformance suite unmodified. The harness registers a
        plug-in per family in its own closed vocabulary; a family the
        harness refuses would fail here, not in CI first."""
        from maistro_ext_harness.runner import RunRequest, run_conformance

        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            report = run_conformance(RunRequest(subject=root))
            assert report.failed == [], [
                f"{family}/{case.case_id}: {case.detail}" for case in report.failed
            ]


class TestScaffoldedPackagesBindTheLandedSDKs:
    """Acceptance #3034: every scaffolded family template produces a package

    whose entrypoint object is accepted by the corresponding platform-side
    SDK/conformance suite — not merely inspectable data. These proofs run
    the platform suites the way a host would: the manifest/object through
    the contract parser, the spec through ``ProviderAdapterSpec`` plus the
    shared adapter suite, the source through the shared connector suite.

    The renderer-plugin family has no platform-side SDK yet (ADR-070426-f2a0
    defines the family's contract AS the data-only object), so its shape is
    pinned data-only in the structural tests instead.
    """

    def _scaffolded_module(self, tmp_path: Path, family: str) -> tuple[Path, dict, object]:
        """Scaffold one family and load its entrypoint module by path."""
        root = _scaffold(tmp_path, family)
        manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
        plugin_path = root / (manifest["entrypoint"]["module"].replace(".", "/") + ".py")
        spec = importlib.util.spec_from_file_location(f"scaffolded_{family}", plugin_path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return root, manifest, module

    def test_tool_entrypoint_object_is_accepted_by_the_tool_contract(self, tmp_path: Path) -> None:
        from maistro.extensions.tool_skill.contracts import ExtensionContract, ToolEntrypoint

        _, manifest, module = self._scaffolded_module(tmp_path, "tool")
        contract = ExtensionContract.from_manifest(manifest)
        entry = ToolEntrypoint.from_object(module.PLUGIN, contract)
        assert entry.handler == "greet"
        assert callable(getattr(module, entry.handler))

    def test_skill_entrypoint_object_is_accepted_by_the_skill_contract(
        self, tmp_path: Path
    ) -> None:
        from maistro.extensions.tool_skill.contracts import ExtensionContract, SkillEntrypoint

        _, manifest, module = self._scaffolded_module(tmp_path, "skill")
        contract = ExtensionContract.from_manifest(manifest)
        entry = SkillEntrypoint.from_object(module.SKILL, contract)
        assert entry.tools == ("example.sample-tool",)
        assert entry.handler == "run_skill"
        assert callable(getattr(module, entry.handler))

    @staticmethod
    def _host_adapter(spec: object, module: object) -> object:
        """The host's binding of the scaffold's data + hooks, gallery-style:
        every ``ProviderAdapter`` hook delegates to the shipped function."""
        from maistro.capabilities.provider_adapters import ReferenceChatAdapter

        class _HostAdapter(ReferenceChatAdapter):
            def __init__(self) -> None:
                super().__init__(spec)  # type: ignore[arg-type]

            def normalize_request(self, model: str, request: object) -> dict[str, object]:
                return dict(module.normalize_request(model, request))  # type: ignore[attr-defined]

            def normalize_response(self, payload: object) -> dict[str, object]:
                return dict(module.normalize_response(payload))  # type: ignore[attr-defined]

            def usage_from(self, payload: object) -> tuple[int, int] | None:
                return module.usage_from(payload)  # type: ignore[attr-defined]

            def error_kind_for(self, status: int) -> str:
                return module.error_kind_for(status)  # type: ignore[attr-defined]

            def health_from(self, payload: object) -> bool:
                return bool(module.health_from(payload))  # type: ignore[attr-defined]

        return _HostAdapter()

    @pytest.mark.parametrize("family", ["capability-provider", "provider-adapter"])
    def test_provider_specs_pass_the_shared_adapter_conformance_suite(
        self, tmp_path: Path, family: str
    ) -> None:
        from maistro.capabilities.provider_adapters import (
            ProviderAdapterSpec,
            run_adapter_conformance,
        )

        _, _, module = self._scaffolded_module(tmp_path, family)
        spec = ProviderAdapterSpec.model_validate(module.SPEC)
        report = run_adapter_conformance(self._host_adapter(spec, module))
        assert report.ok, [(c.name, c.detail) for c in report.failures]

    @pytest.mark.parametrize("family", ["connector-source", "mcp-gateway"])
    def test_connector_sources_pass_the_shared_connector_conformance_suite(
        self, tmp_path: Path, family: str
    ) -> None:
        from maistro.connectors import StaticSecretAuthority, run_connector_conformance

        _, manifest, module = self._scaffolded_module(tmp_path, family)
        source = module.build_source()
        secret_name = manifest["secrets"][0]["name"]
        violations = asyncio.run(
            run_connector_conformance(
                source,
                secrets=StaticSecretAuthority({("default", secret_name): "sample-value"}),
            )
        )
        assert violations == (), violations

    def test_connector_descriptors_carry_documented_secret_references_only(
        self, tmp_path: Path
    ) -> None:
        """Declaration-only secrets: the connector families' descriptors name
        their requirements with descriptions (conformance refuses an
        undocumented ref) and never carry material."""
        for family in ("connector-source", "mcp-gateway"):
            _, manifest, module = self._scaffolded_module(tmp_path / family, family)
            descriptor = module.DESCRIPTOR
            refs = descriptor["secret_refs"]
            assert isinstance(refs, list) and refs, family
            for ref in refs:
                assert set(ref) == {"name", "description"}, family
                assert ref["description"], family
            # The manifest declares the same names (the SDK validator paired
            # them with secrets.read at scaffold time).
            declared = {entry["name"] for entry in manifest["secrets"]}
            assert declared == {ref["name"] for ref in refs}, family

    def test_no_template_instructs_secret_material_into_package_config(
        self, tmp_path: Path
    ) -> None:
        """Acceptance #3034, secrets leg: no scaffolded file carries secret
        MATERIAL or instructs putting one in package config. Named
        references (manifest ``secrets`` entries, descriptor refs, the
        adapter spec's ``credential_ref``) are the declaration surface; a
        module-level assignment whose NAME looks like secret storage is a
        violation."""
        forbidden_suffixes = ("_KEY", "_SECRET", "_TOKEN", "_PASSWORD", "API_KEY")
        for family in FAMILIES:
            root = _scaffold(tmp_path / family, family)
            for path in root.rglob("*.py"):
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                for node in ast.walk(tree):
                    targets: list[str] = []
                    if isinstance(node, ast.Assign):
                        targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                        targets = [node.target.id]
                    for target in targets:
                        assert not any(target.endswith(s) for s in forbidden_suffixes), (
                            f"{family}: {path.name} assigns {target!r} — secret material "
                            "is provisioned through the host's secret authority, never "
                            "package config"
                        )


class TestInputValidation:
    def test_bad_publisher_rejected_before_any_write(self, tmp_path: Path) -> None:
        target = tmp_path / "out"
        with pytest.raises(ScaffoldError, match="publisher"):
            scaffold_extension(name="widget", publisher="Acme!", out_dir=target)
        assert not target.exists()

    def test_bad_name_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ScaffoldError, match="name"):
            scaffold_extension(name="my.widget", publisher="acme", out_dir=tmp_path / "o")

    def test_bad_version_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ScaffoldError, match="version"):
            scaffold_extension(
                name="widget", publisher="acme", version="1.0", out_dir=tmp_path / "o"
            )

    def test_leading_zero_version_rejected_before_any_write(self, tmp_path: Path) -> None:
        """Strict SemVer at generation time: a version the manifest validator
        would reject (leading zero) must not create the target tree and fail
        only afterwards with an uncaught post-write error."""
        target = tmp_path / "out"
        with pytest.raises(ScaffoldError, match="version"):
            scaffold_extension(name="widget", publisher="acme", out_dir=target, version="01.0.0")
        assert not target.exists()

    def test_leading_zero_prerelease_rejected_before_any_write(self, tmp_path: Path) -> None:
        target = tmp_path / "out"
        with pytest.raises(ScaffoldError, match="version"):
            scaffold_extension(name="widget", publisher="acme", out_dir=target, version="1.0.0-01")
        assert not target.exists()

    def test_unknown_family_rejected_with_the_closed_vocabulary(self, tmp_path: Path) -> None:
        with pytest.raises(ScaffoldError, match="closed"):
            scaffold_extension(
                name="widget", publisher="acme", family="widgetizer", out_dir=tmp_path / "o"
            )
        assert set(SCAFFOLD_FAMILIES) == set(FAMILIES)

    def test_non_empty_target_refused_without_force(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        with pytest.raises(ScaffoldError, match="not empty"):
            scaffold_extension(name="widget", publisher="acme", out_dir=root)

    def test_force_overwrites_an_existing_target(self, tmp_path: Path) -> None:
        root = _scaffold(tmp_path)
        scaffold_extension(
            name="widget", publisher="acme", out_dir=root, version="2.0.0", force=True
        )
        manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
        assert manifest["version"] == "2.0.0"

    def test_custom_title_and_description_flow_into_the_manifest(self, tmp_path: Path) -> None:
        root = _scaffold(
            tmp_path,
            title="Custom title",
            description="Custom description",
        )
        manifest = json.loads((root / "extension.json").read_text(encoding="utf-8"))
        assert manifest["title"] == "Custom title"
        assert manifest["description"] == "Custom description"


class TestFreeTextTomlSafety:
    """Title and description reach pyproject.toml's ``description = "..."``

    basic string and the README's title line. Anything those single-line
    contexts cannot carry (control characters) or that only the post-write
    manifest validator would reject (overlength) must be refused before a
    file exists, and what is accepted must round-trip through a real TOML
    parse — the failure mode where ``new`` reported success over a
    pyproject no build tool could read is pinned shut here.
    """

    def test_multiline_description_rejected_before_any_write(self, tmp_path: Path) -> None:
        target = tmp_path / "out"
        with pytest.raises(ScaffoldError, match="description"):
            scaffold_extension(
                name="inj",
                publisher="acme",
                out_dir=target,
                description='line one\n[project]\nname = "injected"',
            )
        assert not target.exists()

    def test_multiline_title_rejected_before_any_write(self, tmp_path: Path) -> None:
        target = tmp_path / "out"
        with pytest.raises(ScaffoldError, match="title"):
            scaffold_extension(name="widget", publisher="acme", out_dir=target, title="two\nlines")
        assert not target.exists()

    def test_description_with_quotes_and_backslashes_round_trips_through_tomllib(
        self, tmp_path: Path
    ) -> None:
        description = 'Reads C:\\Users "quoted" notes'
        root = _scaffold(tmp_path, description=description)
        parsed = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        assert parsed["project"]["description"] == description

    def test_overlong_description_rejected_before_any_write(self, tmp_path: Path) -> None:
        target = tmp_path / "out"
        with pytest.raises(ScaffoldError, match="description"):
            scaffold_extension(
                name="widget", publisher="acme", out_dir=target, description="x" * 2001
            )
        assert not target.exists()

    def test_overlong_title_rejected_before_any_write(self, tmp_path: Path) -> None:
        target = tmp_path / "out"
        with pytest.raises(ScaffoldError, match="title"):
            scaffold_extension(name="widget", publisher="acme", out_dir=target, title="t" * 201)
        assert not target.exists()

    def test_restated_length_ceilings_match_the_manifest_model(self) -> None:
        """The scaffold's restated ceilings are the manifest model's, so the
        pre-write rejection and the post-write validator cannot disagree."""
        import annotated_types

        from maistro_ext_sdk.manifest import ExtensionIdentity
        from maistro_ext_sdk.scaffold import _DESCRIPTION_MAX_LENGTH, _TITLE_MAX_LENGTH

        def max_len(field: object) -> int:
            for meta in field.metadata:  # type: ignore[attr-defined]
                if isinstance(meta, annotated_types.MaxLen):
                    return meta.max_length
            raise AssertionError("manifest field carries no MaxLen constraint")

        fields = ExtensionIdentity.model_fields
        assert max_len(fields["title"]) == _TITLE_MAX_LENGTH
        assert max_len(fields["description"]) == _DESCRIPTION_MAX_LENGTH


class TestCliNewCommand:
    def test_new_scaffolds_and_prints_the_summary(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        target = tmp_path / "proj"
        assert main(["new", "widget", "--publisher", "acme", "--out", str(target)]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["id"] == "acme.widget"
        assert Path(payload["scaffolded"]) == target
        assert validate_extension_dir(target).manifest.id == "acme.widget"

    def test_new_rejects_a_duplicate_target_with_exit_1(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        target = tmp_path / "proj"
        assert main(["new", "widget", "--publisher", "acme", "--out", str(target)]) == 0
        capsys.readouterr()
        assert main(["new", "widget", "--publisher", "acme", "--out", str(target)]) == 1
        assert "SCAFFOLD-REJECTED" in capsys.readouterr().err

    def test_new_validates_through_the_cli_validator(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        target = tmp_path / "proj"
        main(["new", "widget", "--publisher", "acme", "--out", str(target)])
        capsys.readouterr()
        assert main(["validate", str(target)]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["entrypoint"] == "acme_widget.plugin:PLUGIN"


def test_scaffold_mutation_contracts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exact contracts for template dataclass, signatures, bounds, contract cap, indent, and TOML guard."""
    tpl = _FamilyTemplate(
        family="".join(["t", "o", "o", "l"]),
        object_name="PLUGIN",
        kind="tool",
        blurb="b",
        shape="tool",
    )
    with pytest.raises(FrozenInstanceError):
        tpl.family = "other"  # type: ignore[misc]
    assert "def greet(" in tpl.entrypoint_source(
        ext_id="acme.t", version="0.1.0", package="acme_t", host="acme-t.invalid"
    )

    tpl_z = _FamilyTemplate(family="zzz", object_name="PLUGIN", kind="zzz", blurb="b", shape="data")
    assert "def greet(" not in tpl_z.entrypoint_source(
        ext_id="acme.z", version="0.1.0", package="acme_z", host="acme-z.invalid"
    )

    kw = inspect.Parameter.KEYWORD_ONLY
    entrypoint_params = inspect.signature(_FamilyTemplate.entrypoint_source).parameters
    assert entrypoint_params["ext_id"].kind is kw
    assert entrypoint_params["version"].kind is kw
    assert entrypoint_params["package"].kind is kw
    assert entrypoint_params["host"].kind is kw
    assert inspect.signature(_validate_free_text).parameters["max_length"].kind is kw

    # Exact max_length boundary accepted (L248 > vs >=)
    assert _validate_free_text("title", "a" * 5, max_length=5) == "a" * 5

    # Contract major + 1 vs << 1 using major=2 (2+1=3 != 2<<1=4) (L281)
    monkeypatch.setattr(scaffold_mod, "EXTENSION_CONTRACT_VERSION", "2.0.0")
    m = _manifest_dict(
        ext_id="acme.w",
        publisher="acme",
        version="0.1.0",
        title="W",
        description="Desc",
        family="tool",
        template=tpl,
        host="acme-w.invalid",
    )
    assert m["contract"] == ">=2.0.0,<3.0.0"
    monkeypatch.undo()

    # Exact 2-space indent in written extension.json (L542)
    out = tmp_path / "indented"
    scaffold_extension(name="widget", publisher="acme", out_dir=out)
    raw_manifest = (out / "extension.json").read_text(encoding="utf-8")
    assert '\n  "id": "acme.widget"' in raw_manifest
    assert '\n   "id":' not in raw_manifest

    # L573: tomllib.TOMLDecodeError wrapped into ScaffoldError
    monkeypatch.setattr(
        scaffold_mod.tomllib,
        "loads",
        lambda _s: (_ for _ in ()).throw(tomllib.TOMLDecodeError("bad toml")),
    )
    with pytest.raises(ScaffoldError):
        scaffold_extension(name="widget2", publisher="acme", out_dir=tmp_path / "bad_toml")
