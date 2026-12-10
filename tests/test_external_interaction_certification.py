"""Tests for the #2724 (A10) external-interaction certification preflight.

A10 certifies a production path that slices A1-A9 must land first, and four
verification rounds on this lane each re-derived that blocker by hand
(``docs/testing/issue-2724-blocked-validation-157f1360d.md``). These tests pin the
reproducible version of that judgment. The properties that matter, and that broke
in earlier rounds of *this* harness's own development, are:

* absence is reported as a blocker, never as a passing negative test;
* shipped composition outranks identifier spelling, and code without a route is
  only ``partial``;
* the adjacent-but-distinct surfaces the repo already ruled out — the
  account-registration invitation (#313) and the member-scoped ``/v1/hitl/*``
  door (#244/#1110) — can never be counted as A1-A9 evidence;
* route evidence alone never says ``CERTIFIED``; executed evidence does.

Everything here is synthetic except the final class of tests, which runs the real
scanner over this repository and asserts structural invariants that stay true
whether or not the prerequisite PRs have landed.
"""

from __future__ import annotations

import ast
import contextlib
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
MODEL_PATH = SCRIPTS / "external_interaction_certification.py"
CLI_PATH = SCRIPTS / "check-external-interaction-certification.py"
LEDGER_PATH = ROOT / "docs" / "testing" / "issue-2724-certification-evidence.json"

#: The one #2724 suite whose entire content is a PostgreSQL leg.
PG_LEG_SUITE = ROOT / "packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py"

#: Routes this repository actually ships today (member HITL door, registration
#: invitations, OAuth login). They are the false-positive corpus: none of them is
#: an external interaction surface.
INTERNAL_ONLY_ROUTES = (
    "/v1/hitl/pending",
    "/v1/hitl/{run_id}/{node_id}",
    "/v1/hitl/{run_id}/{node_id}/answer",
    "/v1/auth/registration/invitations",
    "/v1/auth/oauth/{provider}/callback",
)


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def model() -> ModuleType:
    return _load("external_interaction_certification", MODEL_PATH)


@pytest.fixture(scope="module")
def cli() -> ModuleType:
    return _load("check_external_interaction_certification", CLI_PATH)


@pytest.fixture(scope="module")
def pg_leg_module() -> ModuleType:
    """The multi-replica settlement suite, loaded for its mandatory-leg guard."""
    return _load("pg_external_settlement_replicas_2724", PG_LEG_SUITE)


@pytest.fixture
def fake_cli(cli: ModuleType, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    """The CLI with every evidence source stubbed out.

    Unit tests of the report path must not import the product apps: the
    composition probe is exercised on its parsing rules instead, and the real
    repository is inspected by ``TestRealRepository`` through the unstubbed
    ``cli`` fixture.
    """
    monkeypatch.setattr(cli, "resolve_composition", lambda _root=(): ((), []))
    monkeypatch.setattr(cli, "inventory_routes", lambda _root=(): ((), []))
    monkeypatch.setattr(cli, "scan_sources", lambda _root=(): ())
    monkeypatch.setattr(cli, "git_history", lambda _root=(): _in_history)
    return cli


def _source(model: ModuleType, path: str, body: str) -> object:
    return model.SourceFile(path=path, text=body)


def _contract_file(model: ModuleType, path: str, marker: str) -> object:
    """A file that implements ``marker`` against the A1 interaction contract."""
    body = f"EXTERNAL_INTERACTION_CONTRACT = 'external_interaction'\n# {marker}\n"
    return _source(model, path, body)


def _in_history(_candidate: str, _tree: str) -> str:
    """A ``history`` probe that places every candidate in the tree's past.

    The ledger-contract tests below are about evidence classes, SHAs inside the
    claims and coverage nodes, not about git, so they answer the one question
    this probe owns with the relation a honest ledger always has. The probe's
    own refusals are tested by ``TestCandidateHistory`` and, through real git,
    by ``TestGitHistoryProbe``.
    """
    return "ancestor"


def landed_corpus(model: ModuleType) -> tuple[tuple[str, ...], tuple[object, ...]]:
    """The route set and source files an A1-A9-complete implementation produces."""
    routes = (
        "/v1/interactions/{token}",
        "/v1/interactions/{token}/invitation",
        "/v1/interactions/{token}/respond",
    )
    files = (
        _contract_file(
            model,
            "packages/maistro-core/src/maistro/graph/nodes/interaction.py",
            "class InteractionKind",
        ),
        _contract_file(
            model,
            "packages/maistro-core/src/maistro/auth/external_principal.py",
            "ExternalPrincipal",
        ),
        _contract_file(
            model, "packages/maistro-core/src/maistro/security/assurance.py", "assurance_policy"
        ),
        _contract_file(
            model, "packages/maistro-core/src/maistro/interactions/tokens.py", "interaction_token"
        ),
        _contract_file(
            model, "packages/maistro-core/src/maistro/communications/email_outbox.py", "aiosmtplib"
        ),
        _contract_file(
            model,
            "packages/maistro-server/src/maistro_server/api/interactions.py",
            "interaction_gateway",
        ),
        _contract_file(
            model, "packages/maistro-server/frontend/src/InteractionForm.tsx", "InteractionForm"
        ),
        _contract_file(
            model,
            "packages/maistro-core/src/maistro/interactions/settlement.py",
            "interaction_settlement",
        ),
        _contract_file(
            model,
            "packages/hive-conductor/backend/services/interaction_module.py",
            "WorkspaceInteraction",
        ),
    )
    return routes, files


def report_for(model: ModuleType, *, routes=(), files=(), evidence=None, limitations=()):
    return model.build_report(
        sha="0" * 40,
        routes=tuple(routes),
        files=tuple(files),
        evidence=evidence,
        limitations=tuple(limitations),
    )


class TestPrerequisiteTable:
    """The table is the single place A1-A9 detection is encoded; keep it honest."""

    def test_names_the_nine_dependencies_of_the_issue(self, model):
        assert {prereq.key for prereq in model.PREREQUISITES} == {
            f"A{index}" for index in range(1, 10)
        }
        assert {prereq.issue for prereq in model.PREREQUISITES} == {
            2705,
            2706,
            2707,
            2712,
            2713,
            2719,
            2720,
            2721,
            2722,
        }

    def test_every_prerequisite_declares_a_detector_and_criteria(self, model):
        criteria = {criterion.id for criterion in model.ACCEPTANCE_CRITERIA}
        for prereq in model.PREREQUISITES:
            assert prereq.source_markers or prereq.route_markers, prereq.key
            assert set(prereq.criteria) <= criteria, prereq.key
            assert prereq.title and prereq.note, prereq.key

    def test_every_criterion_names_known_prerequisites(self, model):
        known = {prereq.key for prereq in model.PREREQUISITES}
        for criterion in model.ACCEPTANCE_CRITERIA:
            assert set(criterion.requires) <= known, criterion.id

    def test_rejects_duplicate_keys_and_issue_numbers(self, model):
        prereq = model.PREREQUISITES[0]
        with pytest.raises(ValueError, match="duplicate"):
            model.build_report(sha="x", routes=(), files=(), prerequisites=(prereq, prereq))

    def test_rejects_a_prerequisite_with_no_detector(self, model):
        silent = model.Prerequisite(
            key="A9", issue=9999, title="silent", criteria=("AC1",), source_markers=()
        )
        with pytest.raises(ValueError, match="no detector"):
            model.build_report(sha="x", routes=(), files=(), prerequisites=(silent,))

    def test_rejects_evidence_for_an_unknown_criterion(self, model):
        with pytest.raises(KeyError, match="AC9"):
            report_for(model, evidence={"AC9": ["ran something"]})


class TestEmptyTreeIsBlocked:
    """The current SHA's real condition, stated as a property rather than a grep."""

    def test_verdict_is_blocked_and_nothing_is_verified(self, model):
        report = report_for(model)
        assert report.verdict == "BLOCKED"
        assert not report.admissible and not report.certified
        assert {finding.state for finding in report.findings} == {"absent"}
        assert all(criterion.status != "VERIFIED" for criterion in report.criteria)

    def test_internal_routes_alone_are_not_external_surface(self, model):
        routes, files = landed_corpus(model)
        external = set(routes)
        for finding in report_for(model, routes=INTERNAL_ONLY_ROUTES, files=files).findings:
            assert finding.route_evidence == () or finding.key not in {
                "A4",
                "A6",
                "A7",
                "A8",
            }  # The same corpus with the real routes lands the HTTP slices; that contrast
        # is what proves INTERNAL_ONLY_ROUTES was refused for a reason.
        landed = {f.key: f.state for f in report_for(model, routes=routes, files=files).findings}
        assert external and landed["A6"] == "landed"

    def test_registration_invitation_is_not_interaction_evidence(self, model):
        """#313's account-registration invitation must never land A4 (#2713)."""
        lookalike = _source(
            model,
            "packages/hive-conductor/backend/services/registration_policy.py",
            "external_interaction token redemption: redeem_invitation(token)\n",
        )
        findings = {f.key: f for f in report_for(model, files=(lookalike,)).findings}
        assert findings["A4"].source_evidence == ()
        assert findings["A4"].state == "absent"

    def test_a_route_never_becomes_evidence_by_being_named_in_a_source_path(self, model):
        """A file named ``routes/interactions.py`` is not a shipped route."""
        files = (
            _source(
                model,
                "packages/maistro-server/src/maistro_server/routes/interactions.py",
                "router = APIRouter()\n",
            ),
        )
        findings = {f.key: f for f in report_for(model, routes=(), files=files).findings}
        assert findings["A6"].state == "absent"
        assert findings["A6"].route_evidence == ()


class TestCompositionOutranksNaming:
    """The lane's own correction: reachability comes from composition, not spelling."""

    def test_shipped_interaction_route_lands_a_slice_without_markers(self, model):
        routes, _files = landed_corpus(model)
        findings = {
            finding.key: finding for finding in report_for(model, routes=routes, files=()).findings
        }
        assert findings["A6"].state == "landed"
        assert "/v1/interactions/{token}" in findings["A6"].route_evidence
        assert findings["A6"].source_evidence == ()

    def test_contractless_markers_do_not_land_downstream_slices(self, model):
        """Slice vocabulary without A1's contract is a second contract, not progress."""
        files = (
            _source(
                model,
                "packages/maistro-core/src/maistro/auth/principals.py",
                "class ExternalPrincipal:  # no interaction contract referenced\n    pass\n",
            ),
        )
        findings = {finding.key: finding for finding in report_for(model, files=files).findings}
        assert findings["A2"].state == "absent"
        assert "#2705" in findings["A2"].reason

    def test_code_without_a_shipped_route_is_partial(self, model):
        routes, files = landed_corpus(model)
        gateway_only = (
            *[file for file in files if "api/interactions.py" in file.path],
            _contract_file(model, "packages/maistro-core/src/maistro/graph/gateway.py", "x"),
        )
        findings = {
            finding.key: finding
            for finding in report_for(
                model,
                routes=("/v1/hitl/pending",),
                files=gateway_only,
            ).findings
        }
        assert findings["A6"].state == "partial"
        assert "no shipped route" in findings["A6"].reason
        assert routes  # the landed corpus is what this variant withheld


class TestAdjacentProductionSources:
    """Real adjacent source must not masquerade as the absent external path."""

    @pytest.mark.parametrize(
        "path",
        [
            "packages/maistro-core/src/maistro/interactions/__init__.py",
            "packages/maistro-core/src/maistro/interactions/gateway.py",
            "packages/maistro-core/src/maistro/interactions/model.py",
            "packages/maistro-core/src/maistro/interactions/principal.py",
            "packages/maistro-server/src/maistro_server/api/interactions.py",
            "packages/maistro-server/src/maistro_server/main.py",
        ],
    )
    def test_non_member_gateway_is_not_federated_identity_evidence(self, model, path):
        # These are the five actual A2 citations at 361c12e9e4 — plus, since
        # #2724's repair, the verified-principal seam itself. The door now
        # delegates to a composed verifier instead of comparing a contact
        # string, and the seam module defines the protocol; delegation and
        # protocol are not federated verification, which still lives in the
        # product's OIDC login service. Consuming or defining the A2 seam must
        # not count as implementing it.
        source = _source(model, path, (ROOT / path).read_text(encoding="utf-8"))
        assert model.contract_landed((source,))
        report = report_for(model, files=(source,))
        finding = next(f for f in report.findings if f.key == "A2")
        assert finding.state == "absent"
        assert finding.source_evidence == ()
        for criterion in report.criteria:
            if criterion.id in {"AC1", "AC2", "DOD"}:
                assert criterion.status == "BLOCKED"
                assert "A2 (#2706) is not landed" in criterion.reason

    @pytest.mark.parametrize("name", ["__init__.py", "service.py", "types.py"])
    def test_optional_adoption_is_not_the_canonical_interaction_contract(self, model, name):
        path = f"packages/maistro-core/src/maistro/adoption/{name}"
        source = _source(model, path, (ROOT / path).read_text(encoding="utf-8"))
        report = report_for(model, files=(source,))
        assert not model.contract_landed((source,))
        assert next(f for f in report.findings if f.key == "A1").state == "absent"

    @pytest.mark.parametrize(
        ("path", "slice_key"),
        [
            ("packages/hive-conductor/backend/routes/composition.py", "A2"),
            ("packages/hive-conductor/backend/routes/auth.py", "A4"),
            ("packages/hive-conductor/backend/middleware/security_headers.py", "A4"),
        ],
    )
    def test_contract_elsewhere_does_not_promote_unrelated_source(self, model, path, slice_key):
        # Even after A1 lands, generic membership and registration vocabulary
        # must not become proof of non-member verification or interaction tokens.
        contract = _contract_file(model, "packages/example/src/interaction.py", "InteractionKind")
        source = _source(model, path, (ROOT / path).read_text(encoding="utf-8"))
        report = report_for(model, files=(contract, source))
        finding = next(f for f in report.findings if f.key == slice_key)
        assert finding.state == "absent"
        assert finding.source_evidence == ()


class TestEvidenceDecidesCertification:
    def test_recorded_evidence_cannot_override_missing_prerequisites(self, model):
        evidence = {criterion.id: ("claimed execution",) for criterion in model.ACCEPTANCE_CRITERIA}
        report = report_for(model, evidence=evidence)
        assert report.verdict == "BLOCKED"
        assert not report.certified
        for criterion in report.criteria:
            if criterion.requires:
                assert criterion.status == "BLOCKED"
                assert criterion.evidence == ("claimed execution",)

    def test_admissible_is_not_certified(self, model):
        routes, files = landed_corpus(model)
        report = report_for(model, routes=routes, files=files)
        assert report.admissible and report.verdict == "ADMISSIBLE"
        assert not report.certified
        assert {criterion.status for criterion in report.criteria} == {"EXECUTABLE"}

    def test_executed_evidence_certifies_every_criterion(self, model):
        routes, files = landed_corpus(model)
        evidence = {
            criterion.id: (f"uv run pytest {criterion.id.lower()}_certification -q",)
            for criterion in model.ACCEPTANCE_CRITERIA
        }
        report = report_for(model, routes=routes, files=files, evidence=evidence)
        assert report.certified and report.verdict == "CERTIFIED"
        for criterion in report.criteria:
            assert criterion.evidence and criterion.status == "VERIFIED"

    def test_partial_evidence_leaves_the_other_criteria_blocked(self, model):
        report = report_for(model, evidence={"AC3": ("234 passed, 5 skipped",)})
        statuses = {criterion.id: criterion.status for criterion in report.criteria}
        assert statuses["AC3"] == "VERIFIED"
        assert statuses["AC1"] == "BLOCKED"
        assert not report.certified

    def test_criterion_status_vocabulary_is_closed(self, model):
        routes, files = landed_corpus(model)
        for report in (
            report_for(model),
            report_for(model, routes=routes, files=files),
            report_for(model, routes=routes, files=files, evidence={"AC1": ("x",)}),
        ):
            for criterion in report.criteria:
                assert criterion.status in model.CRITERION_STATUSES


class TestReportShape:
    def test_report_is_deterministic(self, model):
        routes, files = landed_corpus(model)
        first = report_for(model, routes=routes, files=files).to_json()
        second = report_for(model, routes=sorted(routes, reverse=True), files=files).to_json()
        assert first == second

    def test_json_payload_keys_are_stable(self, model):
        payload = report_for(model).to_dict()
        assert set(payload) == {
            "issue",
            "epic",
            "sha",
            "verdict",
            "admissible",
            "certified",
            "counts",
            "missing",
            "prerequisites",
            "criteria",
            "limitations",
            "generated_by",
        }
        assert payload["issue"] == model.ISSUE
        assert payload["counts"]["absent"] == len(model.PREREQUISITES)

    def test_every_evidence_string_traces_to_supplied_input(self, model):
        """No finding may cite evidence that was not in the corpus it was given."""
        routes, files = landed_corpus(model)
        paths = {file.path for file in files}
        for finding in report_for(model, routes=routes, files=files).findings:
            assert set(finding.route_evidence) <= set(routes)
            for citation in finding.source_evidence:
                assert citation.split(":")[0] in paths

    def test_markdown_names_every_slice_and_criterion(self, model):
        text = model.render_markdown(report_for(model))
        for prereq in model.PREREQUISITES:
            assert f"| {prereq.key} | #{prereq.issue} |" in text
        for criterion in model.ACCEPTANCE_CRITERIA:
            assert f"| {criterion.id} |" in text
        assert "**BLOCKED**" in text

    def test_summary_line_names_sha_and_missing_slices(self, model):
        summary = model.summarize(report_for(model))
        assert "#2724 BLOCKED" in summary
        assert "missing=A1,A2,A3,A4,A5,A6,A7,A8,A9" in summary


#: The vector two fixture families cite while they test something else (Python
#: scope, expected-failure marks). ``test_vector`` names no vector, and since a
#: closure claim must cite a node that states its vector, the fixtures have to
#: spell one out to keep the rule under test isolated.
VECTOR_NODE = "test_internal_hitl_regression"


def _state_the_vector(source: str, node: str) -> tuple[str, str]:
    """Rewrite a fixture's placeholder node onto the vector the claim cites."""
    return source.replace("test_vector", VECTOR_NODE), node.replace("test_vector", VECTOR_NODE)


class TestCoverageNodeResolution:
    """Coverage references must name a test at its actual Python scope.

    This is structural validation, not evidence that pytest executed the node.
    """

    @pytest.mark.parametrize(
        ("source", "node", "valid"),
        [
            ("def test_vector(): pass", "test_vector", True),
            ("async def test_vector(): pass", "test_vector", True),
            ("class TestDoor:\n    def test_vector(self): pass", "TestDoor::test_vector", True),
            (
                "class TestDoor:\n    async def test_vector(self): pass",
                "TestDoor::test_vector[reveal]",
                True,
            ),
            (
                "class TestDoor:\n    def test_vector(self): pass",
                "TestDoor::test_vector[left::right]",
                True,
            ),
            (
                "class TestDoor:\n    class TestNested:\n        def test_vector(self): pass",
                "TestDoor::TestNested::test_vector",
                True,
            ),
            ("def test_vector(): pass", "", False),
            ("def helper(): pass", "helper", False),
            ("# def test_vector(): pass", "test_vector", False),
            ('EXAMPLE = "def test_vector(): pass"', "test_vector", False),
            ("class TestOther:\n    def test_vector(self): pass", "TestDoor::test_vector", False),
            ("class TestDoor:\n    def test_vector(self): pass", "test_vector", False),
            ("def helper():\n    def test_vector(): pass", "test_vector", False),
            ("def test_vector(:", "test_vector", False),
        ],
        ids=[
            "module",
            "async-module",
            "class",
            "async-parametrized",
            "parameter-separator",
            "nested-class",
            "file-only",
            "helper",
            "comment",
            "string",
            "wrong-class",
            "missing-class",
            "nested-function",
            "invalid-python",
        ],
    )
    def test_coverage_reference_resolves_the_named_test(self, model, source, node, valid):
        """Scope resolution only: the fixture node is renamed to state its vector.

        These cases isolate *where* a node is defined (module, class, nested class,
        parametr id, comment, string). The vector-naming binding has its own cases
        below, so the synthetic node is renamed onto the vector it cites to keep
        those two rules from answering each other.
        """
        source, node = _state_the_vector(source, node)
        target = "tests/test_vectors.py" + (f"::{node}" if node else "")
        problems = model._covers_problems(
            "AC3",
            {"covers": {"internal_hitl_regression": target}},
            exists=lambda path: path == "tests/test_vectors.py",
            read=lambda _path: source,
        )
        assert (problems == []) is valid, problems

    def test_shipped_class_node_is_usable_as_a_coverage_reference(self, model):
        path = "tests/test_external_interaction_production_vectors_2724.py"
        target = (
            f"{path}::TestAC3InternalHitlBoundary"
            "::test_internal_hitl_regression_stays_out_of_reach_of_the_external_door"
        )
        assert (
            model._covers_problems(
                "AC3",
                {"covers": {"internal_hitl_regression": target}},
                exists=lambda name: (ROOT / name).is_file(),
                read=lambda name: (ROOT / name).read_text(encoding="utf-8"),
            )
            == []
        )

    @pytest.mark.parametrize(
        ("source", "node", "refused"),
        [
            (
                "import pytest\n\n\n@pytest.mark.xfail(strict=True, raises=AssertionError)\n"
                "def test_vector(): pass",
                "test_vector",
                True,
            ),
            (
                "import pytest\n\n\n@pytest.mark.xfail\ndef test_vector(): pass",
                "test_vector",
                True,
            ),
            (
                "from pytest import xfail\n\n\n@xfail(reason='gap')\ndef test_vector(): pass",
                "test_vector",
                True,
            ),
            (
                "import pytest\n\n\n@pytest.mark.parametrize('case', ["
                "pytest.param('a', marks=pytest.mark.xfail(strict=True))])\n"
                "def test_vector(case): pass",
                "test_vector",
                True,
            ),
            (
                "import pytest\n\n\n@pytest.mark.skip(reason='no provider bed')\n"
                "def test_vector(): pass",
                "test_vector",
                True,
            ),
            (
                "import pytest\n\n\n@pytest.mark.xfail(reason='class gap')\nclass TestDoor:\n"
                "    def test_vector(self): pass",
                "TestDoor::test_vector",
                True,
            ),
            (
                "import pytest\n\n\nclass TestDoor:\n"
                "    pytestmark = pytest.mark.skip(reason='class gap')\n\n"
                "    def test_vector(self): pass",
                "TestDoor::test_vector",
                True,
            ),
            (
                "import pytest\n\n\npytestmark = [pytest.mark.xfail(reason='module gap')]\n"
                "def test_vector(): pass",
                "test_vector",
                True,
            ),
            (
                'import pytest\n\npytest.skip("module gap", allow_module_level=True)\n'
                "def test_vector(): pass",
                "test_vector",
                True,
            ),
            (
                "import pytest\n\n\ndef test_vector():\n    pytest.skip('no deployed bed')\n",
                "test_vector",
                True,
            ),
            (
                "import pytest\n\nfrom pytest import skip\n\n\ndef test_vector():\n"
                "    skip('no deployed bed')\n    assert False\n",
                "test_vector",
                True,
            ),
            (
                "import os\n\nimport pytest\n\n\ndef test_vector():\n"
                "    if 'BED' not in os.environ:\n        pytest.skip('no bed')\n    assert True\n",
                "test_vector",
                False,
            ),
            (
                "import pytest\n\n\ndef test_vector(helper):\n"
                "    helper.configure(skips=pytest.skip)\n    assert helper.skips\n",
                "test_vector",
                False,
            ),
            (
                "import os\n\nimport pytest\n\n\n@pytest.mark.skipif(\n"
                "    'MAISTRO_TEST_PG_DSN' not in os.environ, reason='needs pg'\n"
                ")\ndef test_vector(): pass",
                "test_vector",
                False,
            ),
            (
                "import pytest\n\n\n@pytest.mark.parametrize('name', ['xfail', 'skip'])\n"
                "def test_vector(name): pass",
                "test_vector",
                False,
            ),
        ],
        ids=[
            "function-xfail-call",
            "function-xfail-bare",
            "imported-xfail-name",
            "param-level-marks",
            "function-skip",
            "class-decorator",
            "class-pytestmark",
            "module-pytestmark",
            "module-level-skip-call",
            "bare-body-skip-call",
            "bare-body-skip-imported-name",
            "conditional-body-skip-still-runs",
            "skip-name-as-an-argument",
            "skipif-still-runs",
            "mark-name-inside-a-string",
        ],
    )
    def test_expected_failure_marks_decide_whether_a_node_is_coverage(
        self, model, source, node, refused
    ):
        """An xfail or skip node is an expected non-result, never coverage.

        Only the mark *name* counts, wherever pytest accepts it: on the function,
        on its class, in a class or module ``pytestmark``, on a ``pytest.param``
        and as a module-level ``pytest.skip()``. A bare ``pytest.skip(...)`` statement
        at the top of the test's own body is the mark by another spelling - the
        test never runs - and is refused the same way, imported name included. A
        ``skipif`` node, a ``pytest.skip(...)`` guarded by an ``if`` and a ``skip``
        that is merely an argument all do or may run, and a parametrize value spelled
        "xfail" or "skip" is data, so none of those is refused. The fixture node is
        renamed to state its vector, so a refusal here can only be about the mark.
        """
        source, node = _state_the_vector(source, node)
        target = f"tests/test_vectors.py::{node}"
        problems = model._covers_problems(
            "AC3",
            {"covers": {"internal_hitl_regression": target}},
            exists=lambda path: path == "tests/test_vectors.py",
            read=lambda _path: source,
        )
        if refused:
            assert len(problems) == 1, problems
            assert target in problems[0] and "is marked xfail/skip" in problems[0]
        else:
            assert problems == [], problems

    def test_shipped_strict_xfail_nodes_are_refused_as_coverage(self, model):
        """This lane's own expected failures reproduce blockers; citing them is not proof.

        The reconstruction probe still exists in the tree and fails under
        ``--runxfail`` on the shipped composition, so before this check a closure
        claim could name it for ``restart`` and the gate would accept it. Its
        sibling impersonation probes are deliberately on the other side of the
        rule since #2724's repair wired verified identity: the same rule must
        ACCEPT them now that they pass, which the accepted-coverage assertion
        below pins so the flip cannot silently drift back.
        """
        path = "tests/test_external_interaction_production_vectors_2724.py"
        covers = {
            "restart": (
                f"{path}::TestInviteReconstructionBoundary"
                "::test_restart_store_reconstruction_preserves_outstanding_invite"
            ),
        }
        problems = model._covers_problems(
            "AC1",
            {"covers": covers},
            exists=lambda name: (ROOT / name).is_file(),
            read=lambda name: (ROOT / name).read_text(encoding="utf-8"),
        )
        refused = [problem for problem in problems if "names no test" not in problem]
        assert len(refused) == 1, problems
        for problem in refused:
            assert "is marked xfail/skip" in problem
        assert any("restart" in problem for problem in refused)

        # The mirror: the repaired impersonation node is real coverage now. A
        # regression that re-marked it xfail would flip this assertion.
        accepted_node = (
            f"{path}::TestUnverifiedContactBoundary"
            "::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]"
        )
        accepted_problems = model._covers_problems(
            "AC1",
            {"covers": {"forwarded_link": accepted_node}},
            exists=lambda name: (ROOT / name).is_file(),
            read=lambda name: (ROOT / name).read_text(encoding="utf-8"),
        )
        assert not [problem for problem in accepted_problems if accepted_node in problem], (
            accepted_problems
        )

    def test_real_pg_suite_stays_citable_under_the_body_skip_rule(self, model):
        """The body-skip rule must not make the one real-PostgreSQL suite uncitable.

        ``test_pg_external_settlement_replicas.py`` skips without a DSN, but from
        a fixture and only when ``pg_pool is None`` - a conditional skip, the
        in-body spelling of ``skipif``. Every one of its test definitions (ten at
        this tree, collecting to twelve nodes because one is parametrized three
        ways) must therefore still resolve to coverage rather than to an expected
        non-result; if a future edit moves that guard into a test body as a bare
        statement, this fails and the guard belongs back in the fixture or under a
        condition.
        """
        path = "packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py"
        source = (ROOT / path).read_text(encoding="utf-8")
        module = ast.parse(source)
        tests = [
            node.name
            for node in module.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
        ]
        assert len(tests) >= 10, tests
        fixtures = [
            node.name
            for node in module.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(
                (isinstance(dec, ast.Attribute) and dec.attr == "fixture")
                or (
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and dec.func.attr == "fixture"
                )
                for dec in node.decorator_list
            )
        ]
        assert "replicas" in fixtures, fixtures
        assert 'pytest.skip("MAISTRO_TEST_PG_DSN is not set")' in source
        for name in tests:
            function, scopes = model._locate_test_function(source, name)
            assert function is not None, name
            assert not model._marked_expected_failure(function, scopes), name
            assert not model._skips_before_running(function), name

    @pytest.mark.parametrize(
        ("source", "node", "vector", "refused"),
        [
            (
                "class TestDoor:\n    def test_cross_tenant_tokens_stay_put(self): pass",
                "TestDoor::test_cross_tenant_tokens_stay_put",
                "cross_tenant",
                False,
            ),
            (
                "def test_malicious_inputs_are_inert():\n    assert True",
                "test_malicious_inputs_are_inert",
                "malicious_input",
                False,
            ),
            (
                'def test_two_replicas_one_token():\n    """A concurrent race settles the '
                'NodeRun exactly once."""\n    assert True',
                "test_two_replicas_one_token",
                "race",
                False,
            ),
            (
                "class TestRestartDurability:\n    def test_after_the_store_is_rebuilt(self): pass",
                "TestRestartDurability::test_after_the_store_is_rebuilt",
                "restart",
                False,
            ),
            (
                "def test_revoked_link_fails_closed():\n    assert True",
                "test_revoked_link_fails_closed",
                "replay",
                True,
            ),
            (
                "def test_embrace_the_door():\n    assert True",
                "test_embrace_the_door",
                "race",
                True,
            ),
            (
                '"""Covers cross_tenant, replay and race."""\n\ndef test_smoke():\n    assert True',
                "test_smoke",
                "cross_tenant",
                True,
            ),
            (
                'class TestDoor:\n    """cross tenant isolation."""\n'
                "    def test_other(self): pass",
                "TestDoor::test_other",
                "cross_tenant",
                True,
            ),
        ],
        ids=[
            "name-states-it",
            "plural-folded",
            "docstring-states-it",
            "class-name-states-it",
            "sibling-vector-refused",
            "substring-not-a-word",
            "module-docstring-ignored",
            "class-docstring-ignored",
        ],
    )
    def test_a_cited_node_must_name_the_vector_it_covers(
        self, model, source, node, vector, refused
    ):
        """Coverage is per vector, not per repository.

        A token of the vector slug must appear in the node's own name, one of its
        class names, or the node's docstring. Word boundaries are what makes
        ``test_embrace_the_door`` fail the ``race`` vector, and ignoring module and
        class text is what stops a suite that documents every vector from letting any
        of its tests stand behind all of them.
        """
        target = f"tests/test_vectors.py::{node}"
        criterion = next(
            key for key, vectors in model.REQUIRED_COVERAGE.items() if vector in vectors
        )
        problems = model._covers_problems(
            criterion,
            {"covers": {vector: target}},
            exists=lambda path: path == "tests/test_vectors.py",
            read=lambda _path: source,
        )
        # The criterion's other vectors are deliberately left uncited here, so only a
        # refusal about *this* node and *this* vector is this case's subject.
        naming = [problem for problem in problems if target in problem and vector in problem]
        if refused:
            assert len(naming) == 1, problems
            assert "does not name the vector" in naming[0], naming
        else:
            assert naming == [], problems

    def test_one_passing_test_cannot_cover_the_whole_table(self, model):
        """The real tree, the real table: no single node answers all eighteen vectors.

        Before the naming binding, this exact citation —
        ``TestCli::test_report_mode_exits_zero_even_when_blocked``, a smoke test of
        the gate's own output — satisfied ``_covers_problems`` for every vector of
        every criterion, including ``restart``, ``weak_factor`` and ``cancellation``,
        which this lane records as unmet prerequisites.
        """
        node = (
            "tests/test_external_interaction_certification.py"
            "::TestCli::test_report_mode_exits_zero_even_when_blocked"
        )
        total = 0
        for criterion_id, vectors in model.REQUIRED_COVERAGE.items():
            problems = model._covers_problems(
                criterion_id,
                {"covers": dict.fromkeys(vectors, node)},
                exists=lambda name: (ROOT / name).is_file(),
                read=lambda name: (ROOT / name).read_text(encoding="utf-8"),
            )
            total += len(vectors)
            assert len(problems) == len(vectors), (criterion_id, problems)
            assert all("does not name the vector" in problem for problem in problems), problems
        assert total == sum(len(v) for v in model.REQUIRED_COVERAGE.values()) >= 18


class TestRequiredPgLegFailsLoud:
    """A promised PostgreSQL leg that cannot run is an error, never a silent skip.

    #2724's battery cites ``test_pg_external_settlement_replicas.py`` as the real
    PG half of its evidence (the cross-replica ``race`` shape and the
    cancellation typed-contract refusal). The round recorded in
    ``docs/testing/issue-2724-current-attempt.md`` found that running it with
    ``MAISTRO_REQUIRE_PG_LEGS=1`` and no ``MAISTRO_TEST_PG_DSN`` reported
    ``12 skipped`` at **exit 0** — a certification round could bank an unexecuted
    leg as a pass. The repository's own convention for that hazard is
    ``MAISTRO_REQUIRE_PG_LEGS`` (see ``tests/…/events/test_durable_store_conformance.py``);
    these tests pin that this suite honors it.
    """

    def test_a_required_pg_leg_that_cannot_run_errors(self, pg_leg_module, monkeypatch):
        monkeypatch.setenv("MAISTRO_REQUIRE_PG_LEGS", "1")
        monkeypatch.delenv("MAISTRO_TEST_PG_DSN", raising=False)
        with pytest.raises(RuntimeError) as caught:
            pg_leg_module._require_pg_leg(None)
        text = str(caught.value)
        assert "MAISTRO_REQUIRE_PG_LEGS" in text and "MAISTRO_TEST_PG_DSN" in text, text

    def test_an_optional_pg_leg_still_skips_without_a_server(self, pg_leg_module, monkeypatch):
        """A laptop or the service-less `test` job keeps skipping; only a promise is fatal."""
        monkeypatch.delenv("MAISTRO_REQUIRE_PG_LEGS", raising=False)
        with pytest.raises(pytest.skip.Exception) as caught:
            pg_leg_module._require_pg_leg(None)
        assert "MAISTRO_TEST_PG_DSN" in str(caught.value)

    def test_a_reachable_pg_leg_is_returned_untouched(self, pg_leg_module):
        pool = object()
        assert pg_leg_module._require_pg_leg(pool) is pool

    def test_the_guard_is_wired_into_the_replicas_fixture(self, model):
        """The helper alone proves nothing: the fixture has to call it.

        Kept as a structural check rather than a source substring, and it also
        pins the skip staying *conditional* — a bare ``pytest.skip()`` moved into a
        test body would make every node of this suite uncitable coverage by the
        rule ``_covers_problems`` enforces.
        """
        source = PG_LEG_SUITE.read_text(encoding="utf-8")
        module = ast.parse(source)
        functions = {
            node.name: node
            for node in module.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        guard = functions["_require_pg_leg"]
        calls = [node for node in ast.walk(guard) if isinstance(node, ast.Call)]
        assert any("MAISTRO_REQUIRE_PG_LEGS" in ast.dump(call) for call in calls), (
            "the guard stopped reading the mandatory-leg flag"
        )
        assert any(
            isinstance(call.func, ast.Attribute) and call.func.attr == "skip" for call in calls
        ), "the guard stopped offering the ordinary skip"
        fixture = functions["replicas"]
        assert any(
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id == "_require_pg_leg"
            for call in ast.walk(fixture)
        ), "replicas() no longer routes pg_pool through the mandatory-leg guard"
        for name, function in functions.items():
            if name.startswith("test_"):
                assert not model._skips_before_running(function), name


class TestLedgerContract:
    """The closure claim (the #2557 ledger shape) is validated, never trusted."""

    def _waiting(self, model, **overrides):
        rows = [
            {"ac": criterion.id, "issues": [2705], "note": "prerequisite not landed"}
            for criterion in model.ACCEPTANCE_CRITERIA
        ]
        payload = {
            "schema_version": model.LEDGER_SCHEMA_VERSION,
            "issue": model.ISSUE,
            "epic": model.EPIC_ISSUE,
            "exit_ready": False,
            "candidate_sha": None,
            "waiting_on": rows,
            "claims": {},
        }
        payload.update(overrides)
        return payload

    def test_loaded_ledger_keeps_the_claim_state(self, model):
        ledger = model.load_ledger(self._waiting(model))
        assert ledger.exit_ready is False
        assert ledger.issue == model.ISSUE and ledger.epic == model.EPIC_ISSUE
        assert len(ledger.waiting_on) == len(model.ACCEPTANCE_CRITERIA)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("schema_version", 99),
            ("issue", 1),
            ("exit_ready", "yes"),
            ("waiting_on", ["AC1"]),
            ("claims", ["AC1"]),
            ("candidate_sha", 7),
        ],
    )
    def test_malformed_ledger_is_refused_not_interpreted(self, model, field, value):
        broken = self._waiting(model)
        broken[field] = value
        with pytest.raises(ValueError):
            model.load_ledger(broken)

    def test_honest_blocked_ledger_raises_no_problems(self, model):
        ledger = model.load_ledger(self._waiting(model))
        problems = model.verify_ledger(
            ledger,
            report_for(model),
            exists=lambda _path: False,
            read=lambda _path: "",
            history=_in_history,
        )
        assert problems == []

    def test_silent_blocker_is_a_problem(self, model):
        ledger = model.load_ledger(self._waiting(model, waiting_on=[]))
        problems = model.verify_ledger(
            ledger,
            report_for(model),
            exists=lambda _path: False,
            read=lambda _path: "",
            history=_in_history,
        )
        assert any("requires a waiting_on row" in problem for problem in problems)

    def test_claims_cannot_hide_behind_exit_ready_false(self, model):
        claim = {"AC1": {"evidence_class": "shipped-composition-postgres", "sha": "a" * 40}}
        ledger = model.load_ledger(self._waiting(model, claims=claim))
        problems = model.verify_ledger(
            ledger,
            report_for(model),
            exists=lambda _path: False,
            read=lambda _path: "",
            history=_in_history,
        )
        assert any("must not carry claims" in problem for problem in problems)

    def test_ready_without_claims_names_every_criterion(self, model):
        routes, files = landed_corpus(model)
        ledger = model.load_ledger(self._waiting(model, exit_ready=True, candidate_sha="a" * 40))
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _path: False,
            read=lambda _path: "",
            history=_in_history,
        )
        assert {problem.split(":")[0] for problem in problems} >= {
            criterion.id for criterion in model.ACCEPTANCE_CRITERIA
        }

    def test_mock_only_evidence_never_certifies(self, model):
        routes, files = landed_corpus(model)
        sha = "a" * 40
        claims = {
            criterion.id: {
                "evidence_class": "in-memory-store",
                "sha": sha,
                "command": "uv run pytest -q",
            }
            for criterion in model.ACCEPTANCE_CRITERIA
        }
        ledger = model.load_ledger(
            self._waiting(model, exit_ready=True, candidate_sha=sha, claims=claims)
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _path: True,
            read=lambda _path: "",
            history=_in_history,
        )
        assert any("cannot certify a production lifecycle" in problem for problem in problems)

    def test_vectors_must_point_at_an_existing_test(self, model):
        routes, files = landed_corpus(model)
        sha = "a" * 40
        claims = _complete_claims(model, sha)
        claims["AC2"]["covers"]["cross_tenant"] = "tests/no_such_file.py::test_absent"
        ledger = model.load_ledger(
            self._waiting(model, exit_ready=True, candidate_sha=sha, claims=claims)
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda path: path != "tests/no_such_file.py",
            read=lambda _path: "def unrelated():\n    return 1\n",
            history=_in_history,
        )
        assert any("cross_tenant" in problem for problem in problems)

    def test_claim_sha_must_be_the_candidate_sha(self, model):
        routes, files = landed_corpus(model)
        claims = _complete_claims(model, "b" * 40)
        ledger = model.load_ledger(
            self._waiting(model, exit_ready=True, candidate_sha="a" * 40, claims=claims)
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _path: True,
            read=lambda _p: _vector_nodes(model),
            history=_in_history,
        )
        assert any("is not the candidate" in problem for problem in problems)

    def test_complete_claims_certify_and_clear_the_problems(self, model):
        routes, files = landed_corpus(model)
        sha = "a" * 40
        ledger = model.load_ledger(
            self._waiting(
                model,
                exit_ready=True,
                candidate_sha=sha,
                claims=_complete_claims(model, sha),
                waiting_on=[],
            )
        )
        report = report_for(
            model,
            routes=routes,
            files=files,
            evidence=model.evidence_from_ledger(ledger),
        )
        assert report.certified and report.verdict == "CERTIFIED"
        problems = model.verify_ledger(
            ledger,
            report,
            exists=lambda _path: True,
            read=lambda _p: _vector_nodes(model),
            history=_in_history,
        )
        assert problems == []

    def test_every_criterion_declares_vectors_to_cover(self, model):
        assert set(model.REQUIRED_COVERAGE) == {
            criterion.id for criterion in model.ACCEPTANCE_CRITERIA
        }
        for vectors in model.REQUIRED_COVERAGE.values():
            assert vectors and len(vectors) == len(set(vectors))

    def test_worn_out_ledger_rows_are_each_named(self, model):
        """Every way a waiting_on row can stop meaning anything is refused."""
        rows = [{"ac": "AC9"}, {"ac": "AC1", "note": ""}, {"ac": "AC2", "note": " waits "}]
        ledger = model.load_ledger(
            {
                "schema_version": model.LEDGER_SCHEMA_VERSION,
                "issue": model.ISSUE,
                "epic": 1,
                "exit_ready": False,
                "waiting_on": rows,
            }
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model),
            exists=lambda _p: False,
            read=lambda _p: "",
            history=_in_history,
        )
        joined = "\n".join(problems)
        assert f"ledger must name #{model.ISSUE}" in joined
        assert "unknown criterion 'AC9'" in joined
        assert "AC1] must say why it waits" in joined
        assert "AC2] must name the owning prerequisite issue" in joined
        assert "waiting_on omits unverified criterion" in joined

    def test_claim_without_a_command_is_refused(self, model):
        routes, files = landed_corpus(model)
        sha = "a" * 40
        claims = _complete_claims(model, sha)
        del claims["AC1"]["command"]
        ledger = model.load_ledger(
            {
                "schema_version": model.LEDGER_SCHEMA_VERSION,
                "issue": model.ISSUE,
                "epic": model.EPIC_ISSUE,
                "exit_ready": True,
                "candidate_sha": sha,
                "waiting_on": [],
                "claims": claims,
            }
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _p: True,
            read=lambda _p: _vector_nodes(model),
            history=_in_history,
        )
        assert any("must record the command" in problem for problem in problems)

    def test_covers_must_be_an_object(self, model):
        routes, files = landed_corpus(model)
        sha = "a" * 40
        claims = _complete_claims(model, sha)
        claims["AC3"]["covers"] = ["not", "a", "mapping"]
        ledger = model.load_ledger(
            {
                "schema_version": model.LEDGER_SCHEMA_VERSION,
                "issue": model.ISSUE,
                "epic": model.EPIC_ISSUE,
                "exit_ready": True,
                "candidate_sha": sha,
                "waiting_on": [],
                "claims": claims,
            }
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _p: True,
            read=lambda _p: _vector_nodes(model),
            history=_in_history,
        )
        assert any("map every required vector" in problem for problem in problems)

    def test_ready_ledger_without_a_real_sha_is_refused(self, model):
        routes, files = landed_corpus(model)
        ledger = model.load_ledger(
            {
                "schema_version": model.LEDGER_SCHEMA_VERSION,
                "issue": model.ISSUE,
                "epic": model.EPIC_ISSUE,
                "exit_ready": True,
                "candidate_sha": "not-a-sha",
                "waiting_on": [],
                "claims": _complete_claims(model, "not-a-sha"),
            }
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _p: True,
            read=lambda _p: _vector_nodes(model),
            history=_in_history,
        )
        joined = "\n".join(problems)
        assert "needs a hex candidate_sha" in joined
        assert "needs the exact tested sha" in joined

    def test_unrecognised_evidence_class_is_refused(self, model):
        routes, files = landed_corpus(model)
        sha = "a" * 40
        claims = _complete_claims(model, sha)
        claims["AC1"]["evidence_class"] = "vibes"
        ledger = model.load_ledger(
            {
                "schema_version": model.LEDGER_SCHEMA_VERSION,
                "issue": model.ISSUE,
                "epic": model.EPIC_ISSUE,
                "exit_ready": True,
                "candidate_sha": sha,
                "waiting_on": [],
                "claims": claims,
            }
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _p: True,
            read=lambda _p: _vector_nodes(model),
            history=_in_history,
        )
        assert any("is not one of" in problem for problem in problems)

    def test_a_missing_vector_names_the_vector(self, model):
        routes, files = landed_corpus(model)
        sha = "a" * 40
        claims = _complete_claims(model, sha)
        del claims["AC2"]["covers"]["cross_tenant"]
        ledger = model.load_ledger(
            {
                "schema_version": model.LEDGER_SCHEMA_VERSION,
                "issue": model.ISSUE,
                "epic": model.EPIC_ISSUE,
                "exit_ready": True,
                "candidate_sha": sha,
                "waiting_on": [],
                "claims": claims,
            }
        )
        problems = model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _p: True,
            read=lambda _p: _vector_nodes(model),
            history=_in_history,
        )
        assert any("cross_tenant" in problem and "names no test" in problem for problem in problems)


class TestCandidateHistory:
    """AC4 is "publish the exact SHA": a claim is about *this* tree or about nothing.

    Before this class the closure-claim check asked only whether ``candidate_sha``
    was 7-40 hex characters. Through the wired ``--gate`` run at ``e2807790b5`` a
    ledger naming ``"a" * 40`` — no commit in any repository — therefore reached
    ``CERTIFIED``, with the report attributing it to ``HEAD``. The relation the
    ``history`` probe reports is now part of what a claim must survive.
    """

    def _ready(self, model: ModuleType, sha: str = "a" * 40) -> object:
        return model.load_ledger(
            dict(_READY_LEDGER, candidate_sha=sha, claims=_complete_claims(model, sha))
        )

    def _verify(self, model: ModuleType, ledger: object, history) -> list[str]:
        routes, files = landed_corpus(model)
        return model.verify_ledger(
            ledger,
            report_for(model, routes=routes, files=files),
            exists=lambda _p: True,
            read=lambda _p: _vector_nodes(model),
            history=history,
        )

    def test_vocabulary_is_exactly_the_four_relations(self, model):
        assert {"tree", "ancestor", "unresolved", "unrelated"} == set(model.CANDIDATE_RELATIONS)

    def test_candidate_that_is_no_commit_cannot_certify(self, model):
        problems = self._verify(model, self._ready(model), lambda _c, _t: "unresolved")
        assert any(
            f"candidate_sha '{'a' * 40}' is not a commit in this repository" in problem
            for problem in problems
        ), problems

    def test_candidate_from_a_branch_this_tree_does_not_descend_from_cannot_certify(self, model):
        problems = self._verify(model, self._ready(model), lambda _c, _t: "unrelated")
        assert any(
            f"'{('a' * 40)}' is neither the tree under test" in problem for problem in problems
        ), problems
        assert any("cannot certify another branch's tree" in problem for problem in problems)

    @pytest.mark.parametrize("relation", ["tree", "ancestor"])
    def test_only_this_tree_or_its_past_can_carry_the_claim(self, model, relation):
        problems = self._verify(model, self._ready(model), lambda _c, _t: relation)
        assert not any("candidate_sha" in problem for problem in problems), problems

    def test_probe_answer_outside_its_vocabulary_is_refused(self, model):
        problems = self._verify(model, self._ready(model), lambda _c, _t: "probably")
        assert any("history probe answered 'probably'" in problem for problem in problems), problems

    def test_probe_is_asked_about_the_claimed_sha_and_the_tree_under_test(self, model):
        asked: list[tuple[str, str]] = []

        def history(candidate: str, tree: str) -> str:
            asked.append((candidate, tree))
            return "ancestor"

        self._verify(model, self._ready(model), history)
        assert asked == [("a" * 40, "0" * 40)]

    def test_history_is_a_required_answer_not_a_default(self, model):
        """No probe, no verdict: the signature itself refuses to certify by omission."""
        routes, files = landed_corpus(model)
        with pytest.raises(TypeError, match="history"):
            model.verify_ledger(
                self._ready(model),
                report_for(model, routes=routes, files=files),
                exists=lambda _p: True,
                read=lambda _p: _vector_nodes(model),
            )


_READY_LEDGER = {
    "schema_version": 1,
    "issue": 2724,
    "epic": 2703,
    "exit_ready": True,
    "candidate_sha": "a" * 40,
    "waiting_on": [],
}


def _vector_nodes(model: ModuleType) -> str:
    """Synthetic test source with one plain node per vector slug in the table.

    The ledger-contract cases below stub ``read`` rather than parsing a real file,
    because they isolate other refusals (evidence class, sha mismatch, missing
    command). Since a closure claim must cite a node that *names* its vector, the
    stub has to define those names or every case would report a naming refusal.
    """
    return "".join(
        f"def test_{vector}():\n    assert True\n\n"
        for vector in sorted({v for vals in model.REQUIRED_COVERAGE.values() for v in vals})
    )


def _complete_claims(model: ModuleType, sha: str) -> dict:
    """A claim per criterion covering every vector the issue names."""
    return {
        criterion.id: {
            "evidence_class": "shipped-composition-postgres",
            "sha": sha,
            "command": f"uv run pytest -q #{criterion.id}",
            "covers": {
                vector: (f"tests/test_certification_{criterion.id.lower()}.py::test_{vector}")
                for vector in model.REQUIRED_COVERAGE[criterion.id]
            },
        }
        for criterion in model.ACCEPTANCE_CRITERIA
    }


class TestCli:
    def test_report_mode_exits_zero_even_when_blocked(self, fake_cli, capsys):
        args = ["--no-composition", "--no-ledger", "--sha", "abc123"]
        assert fake_cli.main(args, repo_root=Path("/nowhere")) == 0
        printed = capsys.readouterr().out
        assert "Verdict: **BLOCKED**" in printed

    def test_require_admissible_exits_one_while_blocked(self, fake_cli):
        assert fake_cli.main(["--require-admissible"], repo_root=Path("/nowhere")) == 1

    def test_gate_exits_one_until_certified(self, fake_cli):
        assert fake_cli.main(["--gate"], repo_root=Path("/nowhere")) == 1

    def test_json_mode_and_output_file_agree(self, fake_cli, tmp_path, capsys):
        target = tmp_path / "report.json"
        assert fake_cli.main(["--json", "--output", str(target)], repo_root=Path("/nowhere")) == 0
        printed = json.loads(capsys.readouterr().out)
        assert printed == json.loads(target.read_text(encoding="utf-8"))
        assert printed["verdict"] == "BLOCKED"

    def test_evidence_promotes_a_criterion_in_the_report(self, fake_cli, capsys):
        code = fake_cli.main(
            ["--json", "--evidence", "AC3=234 passed, 5 skipped"],
            repo_root=Path("/nowhere"),
        )
        payload = json.loads(capsys.readouterr().out)
        assert code == 0
        statuses = {item["id"]: item["status"] for item in payload["criteria"]}
        assert statuses["AC3"] == "VERIFIED"

    def test_evidence_file_is_accepted_and_validated(self, fake_cli, tmp_path, capsys):
        path = tmp_path / "evidence.json"
        path.write_text(json.dumps({"AC1": ["certification run 200 passed"]}), encoding="utf-8")
        assert (
            fake_cli.main(["--json", "--evidence-file", str(path)], repo_root=Path("/nowhere")) == 0
        )
        payload = json.loads(capsys.readouterr().out)
        assert next(item for item in payload["criteria"] if item["id"] == "AC1")["evidence"] == [
            "certification run 200 passed"
        ]

    def test_unknown_evidence_criterion_is_refused(self, fake_cli):
        with pytest.raises(SystemExit, match="unknown criterion"):
            fake_cli.main(["--evidence", "AC7=nothing"], repo_root=Path("/nowhere"))

    def test_evidence_file_must_be_an_object(self, fake_cli, tmp_path):
        path = tmp_path / "evidence.json"
        path.write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(SystemExit, match="must hold an object"):
            fake_cli.main(["--evidence-file", str(path)], repo_root=Path("/nowhere"))

    def test_limitations_record_what_was_not_proved(self, fake_cli, capsys):
        assert fake_cli.main(["--json", "--no-composition"], repo_root=Path("/nowhere")) == 0
        payload = json.loads(capsys.readouterr().out)
        joined = " ".join(payload["limitations"])
        assert "--no-composition" in joined
        assert "not a deployed-system" in joined


class TestCompositionProbeParsing:
    """The subprocess contract: a half-broken probe degrades to a limitation."""

    @pytest.mark.parametrize(
        ("stdout", "expected"),
        [
            ('{"maistro-server": {"paths": ["/v1/x"]}}', ("maistro-server",)),
            ('{"hive-conductor": {"error": "ModuleNotFoundError: no app"}}', ()),
        ],
    )
    def test_probe_payload_is_read_per_app(self, cli, stdout, expected):
        completed = subprocess.CompletedProcess(
            args=["python", "-c", "probe"],
            returncode=0,
            stdout="@@MAISTRO@@\n" + stdout + "\n",
            stderr="",
        )
        payload = cli._probe_payload(completed)
        assert payload is not None and set(payload) >= set(expected)

    def test_probe_output_without_marker_is_not_guessed(self, cli):
        completed = subprocess.CompletedProcess(
            args=["python"], returncode=0, stdout="some log noise\n", stderr=""
        )
        assert cli._probe_payload(completed) is None

    def test_probe_malformed_json_is_not_guessed(self, cli):
        completed = subprocess.CompletedProcess(
            args=["python"], returncode=0, stdout="@@MAISTRO@@\n{not json\n", stderr=""
        )
        assert cli._probe_payload(completed) is None


class TestEndToEndAgainstAFabricatedProduct:
    """The harness must flip to ADMISSIBLE when a real composition ships the path.

    Without this, ``BLOCKED`` could be an artifact of the harness rather than of the
    repository. The fabricated app is assembled by an actual FastAPI router and read
    through the same subprocess composition probe the real repository uses, so the
    positive branch of the verdict is executed, not asserted. The second half of the
    class drives that same tree through a *closure claim*, with real git history and
    real test files rather than stubs, because a gate whose positive branch only
    passes against stubs has never been shown to be satisfiable.
    """

    PYPROJECT = '[tool.pytest.ini_options]\npythonpath = ["app"]\n'

    APP_WITH_GATEWAY = """
from fastapi import APIRouter, FastAPI

app = FastAPI()
router = APIRouter(prefix="/v1/interactions")


@router.get("/{token}")
async def read_interaction(token: str) -> dict:
    return {"token": token}


@router.get("/{token}/invitation")
async def redeem_invitation(token: str) -> dict:
    return {"token": token}


@router.post("/{token}/respond")
async def respond(token: str) -> dict:
    return {"settled": True}


app.include_router(router)
"""

    APP_WITHOUT_GATEWAY = "from fastapi import FastAPI\n\napp = FastAPI()\n"

    SOURCE = '''
"""external_interaction contract consumers for the fabricated product."""

from maistro.graph import InteractionKind, external_interaction  # noqa: F401

EXTERNAL_PRINCIPAL = "external_principal"
ASSURANCE_POLICY = "assurance_policy"
INVITATION = "interaction_token redemption"
EMAIL_OUTBOX = "aiosmtplib"
GATEWAY = "interaction_gateway"
SURFACE = "InteractionForm"
SETTLEMENT = "interaction_settlement"
MODULE = "WorkspaceInteraction"
'''

    def _fabricate(self, tmp_path: Path, app_source: str) -> Path:
        (tmp_path / "app").mkdir(parents=True, exist_ok=True)
        (tmp_path / "app" / "main.py").write_text(app_source, encoding="utf-8")
        (tmp_path / "pyproject.toml").write_text(self.PYPROJECT, encoding="utf-8")
        source_dir = tmp_path / "packages" / "fake" / "src" / "fake"
        source_dir.mkdir(parents=True, exist_ok=True)
        (source_dir / "interactions.py").write_text(self.SOURCE, encoding="utf-8")
        return tmp_path

    def _payload(self, cli: ModuleType, repo: Path, argv: list[str]) -> tuple[int, dict]:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(["--json", *argv], repo_root=repo)
        return code, json.loads(buffer.getvalue())

    def _add_vector_nodes(
        self, repo: Path, model: ModuleType, blocked: tuple[str, ...] = ()
    ) -> tuple[str, str]:
        """Write a fabricated coverage module and return its path and one unrelated node.

        One node per vector, each named after its vector, because that is what the
        gate now demands of a citation. ``blocked`` marks those nodes as strict
        expected failures, which reproduces this lane's real situation: the node
        exists, its name says exactly the right thing, and it is still not evidence.
        """
        names = sorted({vector for vals in model.REQUIRED_COVERAGE.values() for vector in vals})
        chunks = ['"""Synthetic A10 coverage nodes: harness fixture, never product tests."""\n\n']
        if blocked:
            chunks.append("import pytest\n\n")
        chunks.append("def test_unrelated_harness_probe():\n    assert True\n")
        for name in names:
            if name in blocked:
                chunks.append(
                    "\n\n@pytest.mark.xfail(strict=True, reason='fabricated blocker')\n"
                    f"def test_{name}_xfail():\n    assert True\n"
                )
            else:
                chunks.append(f"\n\ndef test_{name}():\n    assert True\n")
        tests = repo / "tests"
        tests.mkdir(parents=True, exist_ok=True)
        relative = "tests/certification_vectors.py"
        (repo / relative).write_text("".join(chunks), encoding="utf-8")
        return relative, f"{relative}::test_unrelated_harness_probe"

    def _commit(self, repo: Path) -> str:
        """Make the fabricated tree a real candidate the git-history probe can read."""
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "fabricated landed path")
        return _git(repo, "rev-parse", "HEAD")

    def _ready_ledger(self, tmp_path: Path, payload: dict) -> Path:
        path = tmp_path / "ledger.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _claims(
        self, model: ModuleType, sha: str, relative: str, blocked: tuple[str, ...] = ()
    ) -> dict:
        """A claim per criterion whose every vector cites the node that names it."""
        return {
            criterion.id: {
                "evidence_class": "shipped-composition-postgres",
                "sha": sha,
                "command": f"uv run pytest {relative} -q",
                "covers": {
                    vector: f"{relative}::test_{vector}_xfail"
                    if vector in blocked
                    else f"{relative}::test_{vector}"
                    for vector in model.REQUIRED_COVERAGE[criterion.id]
                },
            }
            for criterion in model.ACCEPTANCE_CRITERIA
        }

    def _ready(self, model: ModuleType, sha: str, claims: dict) -> dict:
        return {
            "schema_version": model.LEDGER_SCHEMA_VERSION,
            "issue": model.ISSUE,
            "epic": model.EPIC_ISSUE,
            "exit_ready": True,
            "candidate_sha": sha,
            "waiting_on": [],
            "claims": claims,
        }

    def test_shipped_gateway_makes_the_candidate_admissible(self, cli, tmp_path, capsys):
        repo = self._fabricate(tmp_path, self.APP_WITH_GATEWAY)
        code, payload = self._payload(cli, repo, [])
        assert code == 0
        assert payload["verdict"] == "ADMISSIBLE", payload["prerequisites"]
        findings = {item["key"]: item for item in payload["prerequisites"]}
        assert all(findings[key]["state"] == "landed" for key in ("A4", "A6", "A7", "A8"))
        assert "/v1/interactions/{token}/respond" in findings["A8"]["route_evidence"]
        assert all(
            item["status"] == "EXECUTABLE" and not item["evidence"] for item in payload["criteria"]
        )
        del capsys

    def test_landing_never_self_certifies(self, cli, tmp_path):
        repo = self._fabricate(tmp_path, self.APP_WITH_GATEWAY)
        assert self._payload(cli, repo, ["--require-admissible"])[0] == 0
        assert self._payload(cli, repo, ["--gate"])[0] == 1

    def test_code_without_a_shipped_route_stays_inadmissible(self, cli, tmp_path):
        repo = self._fabricate(tmp_path, self.APP_WITHOUT_GATEWAY)
        code, payload = self._payload(cli, repo, [])
        assert code == 0
        assert payload["verdict"] == "BLOCKED"
        findings = {item["key"]: item for item in payload["prerequisites"]}
        assert {findings[key]["state"] for key in ("A6", "A7", "A8")} == {"partial"}
        assert findings["A1"]["state"] == "landed"
        assert self._payload(cli, repo, ["--require-admissible"])[0] == 1

    def test_a_vector_named_claim_over_a_landed_tree_certifies(self, cli, model, tmp_path, capsys):
        """The positive branch, unstubbed: real git, real files, real verdict.

        Nothing here is monkeypatched. The candidate SHA is a commit in the tree
        under test, every vector is cited by a node that names it, and the composed
        app ships the routes, so this is the shape an honest #2724 closure claim has
        to have when it eventually lands.
        """
        repo = self._fabricate(tmp_path, self.APP_WITH_GATEWAY)
        relative, _unrelated = self._add_vector_nodes(repo, model)
        sha = self._commit(repo)
        ledger = self._ready(model, sha, self._claims(model, sha, relative))
        path = self._ready_ledger(tmp_path, ledger)
        code, payload = self._payload(cli, repo, ["--gate", "--ledger", str(path)])
        assert code == 0, capsys.readouterr().err
        assert payload["verdict"] == "CERTIFIED"
        assert {item["status"] for item in payload["criteria"]} == {"VERIFIED"}

    def test_one_node_stretched_over_every_vector_is_refused(self, cli, model, tmp_path, capsys):
        """The hole this round closed, run through the wired gate.

        Until the naming binding landed, this ledger shape certified: an allowed
        evidence class, the candidate's own SHA, and every one of the eighteen
        vectors cited to a single passing test in the same repository. At
        ``35eeb45957`` the equivalent claim over
        ``TestCli::test_report_mode_exits_zero_even_when_blocked`` produced zero
        refusals, so a claim asserting "cross-tenant, weak factor, payload change,
        wrong identity, scanner GET, malicious inputs and cancellation tested" would
        have been true as far as the gate could see.
        """
        repo = self._fabricate(tmp_path, self.APP_WITH_GATEWAY)
        relative, unrelated = self._add_vector_nodes(repo, model)
        sha = self._commit(repo)
        claims = {
            criterion.id: {
                "evidence_class": "shipped-composition-postgres",
                "sha": sha,
                "command": f"uv run pytest {relative} -q",
                "covers": dict.fromkeys(model.REQUIRED_COVERAGE[criterion.id], unrelated),
            }
            for criterion in model.ACCEPTANCE_CRITERIA
        }
        path = self._ready_ledger(tmp_path, self._ready(model, sha, claims))
        code, payload = self._payload(cli, repo, ["--gate", "--ledger", str(path)])
        err = capsys.readouterr().err
        assert code == 1, (payload["verdict"], err)
        assert err.count("does not name the vector") == sum(
            len(vectors) for vectors in model.REQUIRED_COVERAGE.values()
        )
        for vector in ("cross_tenant", "forwarded_link", "weak_factor", "uat_evidence"):
            assert f"does not name the vector '{vector}'" in err

    def test_expected_failure_node_is_refused_through_the_gate(self, cli, model, tmp_path, capsys):
        """A node that names its vector and is marked xfail is still not coverage."""
        repo = self._fabricate(tmp_path, self.APP_WITH_GATEWAY)
        relative, _unrelated = self._add_vector_nodes(repo, model, blocked=("forwarded_link",))
        sha = self._commit(repo)
        claims = self._claims(model, sha, relative, blocked=("forwarded_link",))
        path = self._ready_ledger(tmp_path, self._ready(model, sha, claims))
        code, payload = self._payload(cli, repo, ["--gate", "--ledger", str(path)])
        err = capsys.readouterr().err
        assert code == 1, payload["verdict"]
        assert "is marked xfail/skip" in err
        assert "forwarded_link" in err

    def test_a_claim_about_another_commit_is_refused_in_this_tree(
        self, cli, model, tmp_path, capsys
    ):
        """Everything valid except the candidate: real git answers, not a stub."""
        repo = self._fabricate(tmp_path, self.APP_WITH_GATEWAY)
        relative, _unrelated = self._add_vector_nodes(repo, model)
        self._commit(repo)
        claims = self._claims(model, "f" * 40, relative)
        for claim in claims.values():
            claim["sha"] = "f" * 40
        path = self._ready_ledger(tmp_path, self._ready(model, "f" * 40, claims))
        code, _payload = self._payload(cli, repo, ["--gate", "--ledger", str(path)])
        assert code == 1
        assert "is not a commit in this repository" in capsys.readouterr().err


class TestLedgerGateRuns:
    """The wired CI behaviour: honest silence, dishonest claim refused."""

    def _write(self, tmp_path: Path, payload: dict) -> Path:
        path = tmp_path / "ledger.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def _blanket_claim(self, model: ModuleType) -> dict:
        """Every vector cited to one real, unrelated test: the shape that must fail.

        The node exists, is not an expected failure, and passes today. It simply has
        nothing to do with external interactions, which is exactly what the
        vector-naming binding in ``_covers_problems`` now refuses. A claim built the
        same way but naming each vector certifies; see
        ``TestEndToEndAgainstAFabricatedProduct`` for that positive branch.
        """
        node = (
            "tests/test_external_interaction_certification.py"
            "::TestCli::test_report_mode_exits_zero_even_when_blocked"
        )
        return {
            criterion.id: {
                "evidence_class": "shipped-composition-postgres",
                "sha": "a" * 40,
                "command": "uv run pytest tests/test_external_interaction_certification.py -q",
                "covers": dict.fromkeys(model.REQUIRED_COVERAGE[criterion.id], node),
            }
            for criterion in model.ACCEPTANCE_CRITERIA
        }

    def test_missing_ledger_is_reported_not_swallowed(self, fake_cli, tmp_path, capsys):
        code = fake_cli.main(
            ["--no-composition", "--ledger", str(tmp_path / "absent.json")],
            repo_root=Path("/nowhere"),
        )
        assert code == 1
        assert "certification ledger absent" in capsys.readouterr().err

    def test_unusable_ledger_is_reported(self, fake_cli, tmp_path, capsys):
        path = tmp_path / "ledger.json"
        path.write_text("{not json", encoding="utf-8")
        code = fake_cli.main(
            ["--no-composition", "--ledger", str(path)], repo_root=Path("/nowhere")
        )
        assert code == 1
        assert "is unusable" in capsys.readouterr().err

    def test_honest_blocked_ledger_passes_ci(self, fake_cli):
        # The state this repository is in: exit 0, verdict BLOCKED, no claim made.
        assert fake_cli.main(["--no-composition"], repo_root=Path("/nowhere")) == 0

    def test_dishonest_ready_ledger_fails_closed(self, fake_cli, tmp_path, capsys):
        path = self._write(tmp_path, dict(_READY_LEDGER, claims={}))
        code = fake_cli.main(
            ["--no-composition", "--ledger", str(path)], repo_root=Path("/nowhere")
        )
        assert code == 1
        err = capsys.readouterr().err
        assert "needs a claim for" in err

    def test_one_unrelated_node_cannot_certify_through_the_wired_gate(
        self, fake_cli, model, tmp_path, monkeypatch, capsys
    ):
        """The gate run refuses a claim whose citations do not name their vectors.

        This is the exact ledger that reached ``CERTIFIED`` before the naming binding
        landed: allowed evidence class, the candidate's own SHA, an admissible
        composition, and all eighteen vectors cited to one CLI smoke test of the
        harness itself. The vectors this lane records as unmet blockers
        (``restart``, ``weak_factor``, ``cancellation``) were citable this way too.
        """
        routes, files = landed_corpus(model)
        monkeypatch.setattr(fake_cli, "resolve_composition", lambda _root=(): (routes, []))
        monkeypatch.setattr(fake_cli, "scan_sources", lambda _root=(): files)
        path = self._write(tmp_path, dict(_READY_LEDGER, claims=self._blanket_claim(model)))
        assert fake_cli.main(["--gate", "--ledger", str(path)], repo_root=ROOT) == 1
        err = capsys.readouterr().err
        assert err.count("does not name the vector") == sum(
            len(vectors) for vectors in model.REQUIRED_COVERAGE.values()
        )
        assert "restart" in err and "race" in err

    @pytest.mark.parametrize(
        ("relation", "refusal"),
        [
            ("unresolved", "is not a commit in this repository"),
            ("unrelated", "neither the tree under test"),
        ],
    )
    def test_gate_run_refuses_a_candidate_outside_this_history(
        self, fake_cli, model, tmp_path, monkeypatch, capsys, relation, refusal
    ):
        """The hole closed this round: ``"a" * 40`` used to certify through ``--gate``.

        Everything else about this ledger is the one that certifies above; only
        the relation of its candidate SHA to the tree changes, and with it the
        exit code of the step CI runs.
        """
        routes, files = landed_corpus(model)
        monkeypatch.setattr(fake_cli, "resolve_composition", lambda _root=(): (routes, []))
        monkeypatch.setattr(fake_cli, "scan_sources", lambda _root=(): files)
        monkeypatch.setattr(fake_cli, "git_history", lambda _root=(): lambda _c, _t: relation)
        path = self._write(tmp_path, dict(_READY_LEDGER, claims=self._blanket_claim(model)))
        assert fake_cli.main(["--gate", "--ledger", str(path)], repo_root=ROOT) == 1
        assert refusal in capsys.readouterr().err
        # The blanket citation is refused on its own merits too; what this case pins
        # is that a wrong *candidate* survives as a separate, named refusal.

    def test_claim_citing_an_expected_failure_cannot_certify(
        self, fake_cli, model, tmp_path, monkeypatch, capsys
    ):
        """The gate run refuses a vector whose cited test is expected to fail.

        The reconstruction probe is the shipped strict-xfail node since #2724's
        repair turned its impersonation siblings into real coverage: a claim may
        no longer lean on the xfail it retired, but the restart vector still has
        no passing node, and citing the probe for it must be refused.
        """
        routes, files = landed_corpus(model)
        monkeypatch.setattr(fake_cli, "resolve_composition", lambda _root=(): (routes, []))
        monkeypatch.setattr(fake_cli, "scan_sources", lambda _root=(): files)
        claims = self._blanket_claim(model)
        claims["AC1"]["covers"]["restart"] = (
            "tests/test_external_interaction_production_vectors_2724.py"
            "::TestInviteReconstructionBoundary"
            "::test_restart_store_reconstruction_preserves_outstanding_invite"
        )
        path = self._write(tmp_path, dict(_READY_LEDGER, claims=claims))
        assert fake_cli.main(["--gate", "--ledger", str(path)], repo_root=ROOT) == 1
        err = capsys.readouterr().err
        assert "is marked xfail/skip" in err
        assert "restart" in err

    def test_ready_ledger_over_an_unreachable_path_fails(
        self, fake_cli, model, tmp_path, monkeypatch
    ):
        """Claims cannot certify a surface the composition does not reach."""
        _routes, files = landed_corpus(model)
        monkeypatch.setattr(fake_cli, "scan_sources", lambda _root=(): files)
        payload = dict(_READY_LEDGER, claims=self._blanket_claim(model))
        path = self._write(tmp_path, payload)
        assert fake_cli.main(["--json", "--ledger", str(path)], repo_root=ROOT) == 1


def _git(repo: Path, *args: str) -> str:
    """Run ``git`` in a throwaway repository with no dependence on user config."""
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=probe",
            "-c",
            "user.email=probe@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        text=True,
        stderr=subprocess.DEVNULL,
    ).strip()


class TestGitHistoryProbe:
    """The real probe, against a repository built to contain each relation.

    The unit tests above stub the probe; this one proves the stub's vocabulary
    is what git actually answers, so a refusal in CI means what the tests say it
    means.
    """

    @pytest.fixture(scope="module")
    def repo_history(self, cli, tmp_path_factory):
        repo = tmp_path_factory.mktemp("history-probe")
        _git(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text("base\n", encoding="utf-8")
        _git(repo, "add", "f")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        _git(repo, "checkout", "-q", "-b", "side")
        (repo / "f").write_text("side\n", encoding="utf-8")
        _git(repo, "commit", "-q", "-am", "side")
        side = _git(repo, "rev-parse", "HEAD")
        _git(repo, "checkout", "-q", "main")
        (repo / "f").write_text("main\n", encoding="utf-8")
        _git(repo, "commit", "-q", "-am", "main")
        return cli.git_history(repo), base, side, _git(repo, "rev-parse", "HEAD")

    def test_tree_ancestor_unrelated_and_unresolved_are_told_apart(self, repo_history):
        relation, base, side, tip = repo_history
        assert relation(tip, "main") == "tree"
        assert relation(tip[:7], "main") == "tree", "an abbreviation still resolves"
        assert relation(base, "main") == "ancestor"
        assert relation(side, "main") == "unrelated", "a real commit on another branch"
        assert relation("a" * 40, "main") == "unresolved"

    def test_a_tree_that_is_no_commit_anchors_nothing(self, repo_history):
        relation, _base, _side, tip = repo_history
        assert relation(tip, "not-a-commit") == "unrelated"
        assert relation("a" * 40, "not-a-commit") == "unresolved"

    def test_the_checkout_running_the_gate_can_answer_for_itself(self, cli):
        relation = cli.git_history(ROOT)
        assert relation("HEAD", "HEAD") == "tree"
        assert relation("a" * 40, "HEAD") == "unresolved"


class TestEvidenceSourceFailures:
    """Each evidence source degrades to a limitation, never to a silent absence."""

    def test_composition_without_pyproject_is_a_limitation(self, cli, tmp_path):
        routes, limitations = cli.resolve_composition(tmp_path)
        assert routes == ()
        assert any("pythonpath" in note for note in limitations)

    def test_unparseable_composition_output_is_a_limitation(self, cli, monkeypatch):
        def fake_run(*_args, **_kwargs):
            return subprocess.CompletedProcess(
                args=["python"], returncode=1, stdout="", stderr="boom"
            )

        monkeypatch.setattr(cli.subprocess, "run", fake_run)
        routes, limitations = cli.resolve_composition(ROOT)
        assert routes == ()
        assert any("no parseable result" in note for note in limitations)

    def test_probe_failure_without_output_is_not_guessed(self, cli):
        completed = subprocess.CompletedProcess(args=["python"], returncode=1, stdout="", stderr="")
        assert cli._probe_payload(completed) is None

    def test_broken_surface_root_is_a_limitation(self, cli, tmp_path, monkeypatch):
        (tmp_path / "quality").mkdir()
        (tmp_path / "quality" / "shipped-surface-truth.json").write_text(
            json.dumps({"schema_version": 2, "backend_roots": ["nope"], "backend_surfaces": []}),
            encoding="utf-8",
        )
        routes, limitations = cli.inventory_routes(tmp_path)
        assert routes == ()
        assert any("static surface discovery failed" in note for note in limitations)

    def test_missing_matrix_is_a_limitation(self, cli, tmp_path):
        routes, limitations = cli.inventory_routes(tmp_path)
        assert routes == ()
        assert any("matrix missing" in note for note in limitations)

    def test_scanner_skips_non_source_and_test_trees(self, cli, tmp_path):
        keep = tmp_path / "packages" / "p" / "src" / "p" / "m.py"
        keep.parent.mkdir(parents=True)
        keep.write_text("external_interaction = 1\n", encoding="utf-8")
        (tmp_path / "packages" / "p" / "src" / "p" / "note.md").write_text("x", encoding="utf-8")
        ignored = tmp_path / "packages" / "p" / "src" / "p" / "tests" / "t.py"
        ignored.parent.mkdir(parents=True)
        ignored.write_text("external_interaction = 2", encoding="utf-8")
        found = cli.scan_sources(tmp_path)
        assert [item.path for item in found] == ["packages/p/src/p/m.py"]

    def test_scanner_returns_nothing_without_packages(self, cli, tmp_path):
        assert cli.scan_sources(tmp_path) == ()


class TestRealRepository:
    """The scanner against this checkout: invariants that survive A1-A9 landing."""

    def test_scanner_finds_first_party_source_only(self, cli):
        files = cli.scan_sources(ROOT)
        assert files, "the monorepo must yield shipped source to scan"
        assert all(not file.path.split("/")[1].endswith("tests") for file in files)
        for file in files:
            assert file.path.startswith("packages/")
            assert "/tests/" not in f"/{file.path}"
            assert not any(part in cli.EXCLUDED_DIR_NAMES for part in Path(file.path).parts)

    def test_inventory_routes_are_all_route_strings(self, cli):
        routes, limitations = cli.inventory_routes(ROOT)
        assert routes, "the shipped-surface inventory must yield routes to inspect"
        assert all(route.startswith("/") or route == "" for route in routes), routes[:5]
        assert all("packages/" not in route for route in routes)
        for limitation in limitations:  # pragma: no cover - only present when discovery broke
            pytest.fail(f"inventory discovery reported: {limitation}")

    def test_real_report_evidence_is_traceable_and_self_consistent(self, cli, model):
        routes, _ = cli.inventory_routes(ROOT)
        files = cli.scan_sources(ROOT)
        report = model.build_report(sha="real", routes=routes, files=files)
        assert report.verdict in {"BLOCKED", "ADMISSIBLE", "CERTIFIED"}
        assert report.admissible == (report.counts()["landed"] == len(report.findings))
        assert report.missing == tuple(
            finding.key for finding in report.findings if finding.state != "landed"
        )
        for finding in report.findings:
            assert set(finding.route_evidence) <= set(routes)

    def test_the_gate_is_executed_by_ci_not_only_by_agents(self, cli):
        """Unwired tooling is unreachable debt, so the wiring is part of the change.

        ``scripts/check-reachability.py`` roots tooling at the workflow steps that
        execute it; a gate no workflow names is code that nothing runs.
        """
        named = [
            path.relative_to(ROOT).as_posix()
            for path in sorted((ROOT / ".github" / "workflows").glob("*.yml"))
            if CLI_PATH.name in path.read_text(encoding="utf-8", errors="replace")
        ]
        assert named, f"{CLI_PATH.name} is not executed by any workflow"

    def test_shipped_ledger_matches_the_shipped_tree(self, cli, model):
        """The repo's own claim is honest: blocked, declared per criterion, no claims."""
        ledger = model.load_ledger(json.loads(LEDGER_PATH.read_text(encoding="utf-8")))
        routes, _ = cli.inventory_routes(ROOT)
        report = model.build_report(
            sha="real",
            routes=routes,
            files=cli.scan_sources(ROOT),
            evidence=model.evidence_from_ledger(ledger),
        )
        assert ledger.exit_ready is False
        assert ledger.candidate_sha == ""
        assert ledger.claims == {}
        assert not report.certified
        assert ledger.waiting_on, "a blocker must be stated per criterion"
        for row in ledger.waiting_on:
            assert str(row.get("note", "")).strip()
            assert row.get("issue") or row.get("issues")
        problems = model.verify_ledger(
            ledger,
            report,
            exists=lambda relative: (ROOT / relative).is_file(),
            read=lambda relative: (ROOT / relative).read_text(encoding="utf-8", errors="replace"),
            history=cli.git_history(ROOT),
        )
        assert problems == []
