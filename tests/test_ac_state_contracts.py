"""Tests for the per-criterion contract and proof-level extension (#3109).

The `reachable` rung proves a criterion's module is import-reachable and its
marker passes; #3109's defect is that this never proved the marked test
exercised the criterion's *behavior* through a composition that ships. These
tests pin the extension: an `ac-contract` block must name a real shipped door,
the evidence must bind that door, measured skip/xfail/abstention never
discharges, untouched legacy criteria are never re-labeled, and a criterion
that claims more than its evidence reaches fails the mandate.

The failing-before/passing-after fixtures below mirror #3109 AC-5's named
cases: mock-only DI (a test-tree door), wrong entry point (a route the census
does not know), stale SHA (a contract revision that moved), skipped evidence,
and a relabeled criterion — each refused — while legitimate component and
tooling proofs still pass.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMPL = ROOT / "scripts" / "check_ac_state_impl.py"
PLUGIN = ROOT / "scripts" / "ac_outcome_plugin.py"


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_ac_state_impl_contracts", IMPL)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def plugin():
    spec = importlib.util.spec_from_file_location("ac_outcome_plugin_contracts", PLUGIN)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


#: A synthetic shipped-surface census: one live route, one disabled twin, so
#: the resolution tests never depend on the repo's real census drifting.
CENSUS = {
    "backend_surfaces": [
        {
            "source": "packages/hive-conductor/backend/routes/reminders.py",
            "method": "POST",
            "route": "/{workspace_id}/reminders",
            "production_enabled": True,
        },
        {
            "source": "packages/hive-conductor/backend/routes/ghost.py",
            "method": "POST",
            "route": "/{workspace_id}/ghosts",
            "production_enabled": False,
        },
    ]
}


def _contract(**overrides):
    contract = {
        "kind": "product",
        "entry-point": "route:POST /v1/workspaces/{workspace_id}/reminders",
        "outcome": "a reminder row is recorded idempotently",
        "required": "shipped",
        "evidence": ["tests/test_evidence.py::test_remind"],
        "negatives": ["tests/test_evidence.py::test_forged_refused"],
    }
    contract.update(overrides)
    return contract


def _criterion(contract=None, **overrides):
    criterion = {
        "id": "SPEC-T/AC-1",
        "module": "@tool/check_ac_state_impl",
        "covered_by": ["tests/test_evidence.py"],
        "rung": "reachable",
        "contract": contract,
    }
    criterion.update(overrides)
    return criterion


def _evidence(**overrides):
    evidence = {
        "claims": {},
        "outcomes": {
            "tests/test_evidence.py::test_remind": "passed",
            "tests/test_evidence.py::test_forged_refused": "passed",
        },
        "passing": {"SPEC-T/AC-1"},
        "scopes": {},
    }
    evidence.update(overrides)
    return evidence


def _tree_with(
    tmp_path: Path,
    evidence_body: str = "drives the shipped door",
    *,
    bind: bool = True,
) -> Path:
    """A root with the synthetic census and an evidence file binding the door.

    With ``bind=False`` the evidence file omits the door's path — the
    mock-only-DI / wrong-entry-point fixture: passing, isolated, and about
    something other than the declared door.
    """
    (tmp_path / "quality").mkdir(exist_ok=True)
    (tmp_path / "quality" / "shipped-surface-truth.json").write_text(
        json.dumps(CENSUS), encoding="utf-8"
    )
    evidence = tmp_path / "tests" / "test_evidence.py"
    evidence.parent.mkdir(exist_ok=True)
    door_line = (
        '"""POST /v1/workspaces/{workspace_id}/reminders - the declared door.\n\n'
        if bind
        else '"""A hand-built stack, mocks standing in for the store.\n\n'
    )
    evidence.write_text(
        door_line + f"{evidence_body}\n" + '"""\n\n'
        "import pytest\n\n\n"
        '@pytest.mark.ac("SPEC-T/AC-1")\n'
        "def test_remind() -> None:\n"
        "    assert True\n",
        encoding="utf-8",
    )
    return tmp_path


class TestContractParsing:
    @pytest.mark.ac("SPEC-122126-3109/AC-1")
    def test_a_contract_block_parses_into_its_fields(self, check):
        contracts = check.parse_contracts(
            "<!-- ac-contract AC-2\n"
            "kind: tooling\n"
            "entry-point: 'workflow:quality.yml'\n"
            "outcome: the gate runs at this door\n"
            "required: shipped\n"
            "evidence:\n"
            "  - tests/test_a.py::test_x\n"
            "negatives:\n"
            "  - tests/test_a.py::test_y\n"
            "-->"
        )
        assert contracts["AC-2"] == {
            "kind": "tooling",
            "entry-point": "workflow:quality.yml",
            "outcome": "the gate runs at this door",
            "required": "shipped",
            "evidence": ["tests/test_a.py::test_x"],
            "negatives": ["tests/test_a.py::test_y"],
        }

    @pytest.mark.ac("SPEC-122126-3109/AC-1")
    def test_a_malformed_block_is_kept_and_flagged_not_dropped(self, check):
        """A nested map is not a supported shape: silently dropping it would
        grade the criterion as if no contract existed."""
        contracts = check.parse_contracts(
            "<!-- ac-contract AC-1\nkind: product\nextra:\n  nested: value\n-->"
        )
        assert contracts["AC-1"] == {"_malformed": True}

    def test_two_blocks_for_one_criterion_are_ambiguous(self, check):
        contracts = check.parse_contracts(
            "<!-- ac-contract AC-1\nkind: product\nentry-point: route:POST /a\n-->"
            "<!-- ac-contract AC-1\nkind: tooling\nentry-point: workflow:x.yml\n-->"
        )
        assert contracts["AC-1"] == {"_malformed": True, "_duplicate": True}

    def test_a_document_without_blocks_parses_to_empty(self, check):
        assert check.parse_contracts("no contracts here") == {}


class TestContractValidation:
    @pytest.mark.ac("SPEC-122126-3109/AC-1")
    def test_missing_entry_point_outcome_or_required_are_named(self, check):
        issues = check.validate_contract({"kind": "product"})
        joined = "\n".join(issues)
        assert "entry-point" in joined
        assert "outcome" in joined
        assert "required" in joined

    def test_product_kind_rejects_a_component_requirement(self, check):
        """#3109 AC-2: a product behavior criterion cannot demand less than a
        shipped proof from itself."""
        issues = check.validate_contract(_contract(required="component"))
        assert any("below the 'shipped' floor" in issue for issue in issues)

    def test_component_kind_may_require_component(self, check):
        """#3109 scope: a component criterion need not run production E2E."""
        issues = check.validate_contract(
            _contract(kind="component", required="component", **{"entry-point": ""})
        )
        assert not any("below" in issue for issue in issues)
        assert any("entry-point" in issue for issue in issues)


class TestEntryPointResolution:
    def test_a_route_door_resolves_against_the_shipped_census(self, check, tmp_path):
        root = _tree_with(tmp_path)
        ok, reason, tokens = check.resolve_entry_point(
            "route:POST /v1/workspaces/{workspace_id}/reminders", root=root
        )
        assert ok, reason
        assert tokens == ["/v1/workspaces/{workspace_id}/reminders"]

    @pytest.mark.ac("SPEC-122126-3109/AC-5")
    def test_a_route_no_surface_knows_is_refused(self, check, tmp_path):
        """Wrong entry point: the census is the shipped truth, not the prose."""
        root = _tree_with(tmp_path)
        ok, reason, _ = check.resolve_entry_point("route:POST /v1/never/shipped", root=root)
        assert not ok
        assert "no shipped surface" in reason

    def test_a_production_disabled_surface_is_refused(self, check, tmp_path):
        root = _tree_with(tmp_path)
        ok, reason, _ = check.resolve_entry_point(
            "route:POST /v1/workspaces/{workspace_id}/ghosts", root=root
        )
        assert not ok
        assert "production-disabled" in reason

    @pytest.mark.ac("SPEC-122126-3109/AC-2")
    @pytest.mark.ac("SPEC-122126-3109/AC-5")
    def test_a_test_tree_entry_point_is_refused(self, check):
        """Mock-only DI masquerading as execution: a door inside the test tree
        is a test-only alternate composition, not a shipped one."""
        ok, reason, _ = check.resolve_entry_point(
            "module:tests/helpers/fake_stack.py", universe=set()
        )
        assert not ok
        assert "test-only alternate composition" in reason

    def test_a_workflow_door_must_exist(self, check):
        """A tool criterion's real door is the workflow that runs it."""
        ok, reason, tokens = check.resolve_entry_point("workflow:quality.yml", root=ROOT)
        assert ok, reason
        assert tokens == ["quality.yml"]

    def test_a_missing_workflow_door_is_refused(self, check):
        ok, reason, _ = check.resolve_entry_point("workflow:not-a-workflow.yml", root=ROOT)
        assert not ok
        assert "does not exist" in reason

    def test_an_unknown_scheme_is_refused(self, check):
        ok, reason, _ = check.resolve_entry_point("vibes:POST /v1/anything", universe=set())
        assert not ok
        assert "unknown entry-point scheme" in reason


class TestProofLadder:
    def test_an_unmeasured_run_caps_at_declared(self, check, tmp_path):
        root = _tree_with(tmp_path)
        proof, issues, _ = check.criterion_contract_proof(
            _criterion(_contract()), None, universe=set(), root=root
        )
        assert proof == "declared"
        assert issues == []

    @pytest.mark.ac("SPEC-122126-3109/AC-2")
    @pytest.mark.contract("behavioral")
    def test_passing_evidence_and_negatives_at_a_bound_door_reach_shipped(self, check, tmp_path):
        root = _tree_with(tmp_path)
        proof, issues, _ = check.criterion_contract_proof(
            _criterion(_contract()),
            _evidence(),
            universe=set(),
            root=root,
        )
        assert proof == "shipped", issues
        assert issues == []

    @pytest.mark.ac("SPEC-122126-3109/AC-3")
    @pytest.mark.ac("SPEC-122126-3109/AC-5")
    def test_a_skip_is_recorded_and_never_discharges(self, check, tmp_path):
        """The measured record says `skipped` — an abstention is visible in the
        issues and the proof stays at `declared`."""
        root = _tree_with(tmp_path)
        evidence = _evidence(outcomes={"tests/test_evidence.py::test_remind": "skipped"})
        proof, issues, _ = check.criterion_contract_proof(
            _criterion(_contract()), evidence, universe=set(), root=root
        )
        assert proof == "declared"
        assert any("recorded skipped" in issue for issue in issues)
        assert any("never discharges" in issue for issue in issues)

    @pytest.mark.ac("SPEC-122126-3109/AC-3")
    def test_evidence_that_never_ran_is_named(self, check, tmp_path):
        """A node id the measured session never collected is stale or wrong —
        named, not silently treated as passing."""
        root = _tree_with(tmp_path)
        proof, issues, _ = check.criterion_contract_proof(
            _criterion(_contract()),
            _evidence(outcomes={}),
            universe=set(),
            root=root,
        )
        assert proof == "declared"
        assert any("did not execute in the measured run" in issue for issue in issues)

    @pytest.mark.ac("SPEC-122126-3109/AC-2")
    @pytest.mark.ac("SPEC-122126-3109/AC-5")
    def test_unbound_evidence_cannot_reach_shipped(self, check, tmp_path):
        """#3109 AC-2: an isolated test that never names the door it claims to
        exercise has declared a composition it does not run."""
        root = _tree_with(tmp_path, bind=False)
        proof, issues, _ = check.criterion_contract_proof(
            _criterion(_contract()),
            _evidence(),
            universe=set(),
            root=root,
        )
        assert proof != "shipped"
        assert any("does not bind the declared door" in issue for issue in issues)

    @pytest.mark.ac("SPEC-122126-3109/AC-2")
    def test_a_wrong_door_cannot_reach_shipped(self, check, tmp_path):
        """Wrong entry point: the declared route resolves to nothing, so the
        proof caps below `shipped` even with passing evidence."""
        root = _tree_with(tmp_path)
        proof, issues, _ = check.criterion_contract_proof(
            _criterion(_contract(**{"entry-point": "route:POST /v1/never/shipped"})),
            _evidence(),
            universe=set(),
            root=root,
        )
        assert proof != "shipped"
        assert any("no shipped surface" in issue for issue in issues)

    def test_certification_is_reported_unverified_not_awarded(self, check, tmp_path):
        """Real-provider UAT is owner evidence the gate cannot mint: a
        certification requirement shows as unverified, and the proof level
        stays within what was actually measured."""
        root = _tree_with(tmp_path)
        proof, _issues, unverified = check.criterion_contract_proof(
            _criterion(_contract(required="certification")),
            _evidence(),
            universe=set(),
            root=root,
        )
        assert proof == "shipped"
        assert unverified is True

    def test_an_operational_kind_without_negatives_is_flagged(self, check, tmp_path):
        root = _tree_with(tmp_path)
        _proof, issues, _ = check.criterion_contract_proof(
            _criterion(_contract(negatives=[])),
            _evidence(),
            universe=set(),
            root=root,
        )
        assert any("requires at least one declared negative path" in issue for issue in issues)

    @pytest.mark.ac("SPEC-122126-3109/AC-2")
    @pytest.mark.ac("SPEC-122126-3109/AC-5")
    def test_component_proof_still_passes_without_a_door(self, check):
        """A legitimate component proof: kind `component`, measured passing
        evidence, no production door demanded — and no door-binding issue
        either, because a component requirement does not claim a door."""
        contract = _contract(
            kind="component",
            required="component",
            **{"entry-point": "module:maistro_rsi.work_source"},
            evidence=[],
            negatives=[],
        )
        proof, issues, _ = check.criterion_contract_proof(
            _criterion(contract),
            _evidence(),
            universe={"maistro_rsi.work_source", "@tool/check_ac_state_impl"},
            root=ROOT,
        )
        assert proof == "component", issues
        assert issues == []


class TestScopeScan:
    def test_scope_markers_are_read_from_decorators_and_pytestmark(self, check, tmp_path):
        (tmp_path / "test_scoped.py").write_text(
            "import pytest\n"
            'pytestmark = pytest.mark.scope("integration")\n\n'
            '@pytest.mark.scope("e2e")\n'
            "def test_a() -> None:\n"
            "    pass\n",
            encoding="utf-8",
        )
        (tmp_path / "test_plain.py").write_text(
            "import pytest\n\ndef test_b() -> None:\n    pass\n",
            encoding="utf-8",
        )
        scopes = check.scan_scope_markers([tmp_path])
        rel = str(tmp_path / "test_scoped.py")
        assert scopes[rel] == {"integration", "e2e"}
        assert scopes[str(tmp_path / "test_plain.py")] == set()

    def test_integration_scope_lifts_component_to_integration(self, check, tmp_path):
        root = _tree_with(tmp_path)
        evidence = _evidence(scopes={"tests/test_evidence.py": {"integration"}})
        proof, _issues, _ = check.criterion_contract_proof(
            _criterion(_contract(negatives=[])),
            evidence,
            universe=set(),
            root=root,
        )
        assert proof == "integration"


class TestContractMandate:
    def _doc(self, criterion):
        return {"id": "SPEC-T", "file": "docs/specs/SPEC-T.md", "criteria": [criterion]}

    @pytest.mark.ac("SPEC-122126-3109/AC-1")
    def test_a_touched_criterion_without_a_contract_is_a_violation(self, check):
        rows = check.contract_mandate([self._doc(_criterion(None))], {"SPEC-T/AC-1"}, {})
        assert [row["id"] for row in rows] == ["SPEC-T/AC-1"]
        assert "no ac-contract block" in rows[0]["reason"]

    @pytest.mark.ac("SPEC-122126-3109/AC-4")
    def test_untouched_legacy_criteria_stay_grandfathered(self, check):
        """#3109 AC-4: unchanged historical debt is inventoried, never
        retro-enforced by the mandate."""
        criterion = _criterion(None)
        criterion["rung"] = "covered"
        rows = check.contract_mandate([self._doc(criterion)], set(), {})
        assert rows == []

    @pytest.mark.ac("SPEC-122126-3109/AC-1")
    def test_a_declared_unproven_reason_still_exempts(self, check):
        """Explicit unproven reasons permit safe partial merges (AC-1)."""
        rows = check.contract_mandate(
            [self._doc(_criterion(None))], {"SPEC-T/AC-1"}, {"SPEC-T": {"AC-1"}}
        )
        assert rows == []

    @pytest.mark.ac("SPEC-122126-3109/AC-4")
    def test_weak_proof_below_the_declared_requirement_fails(self, check, tmp_path):
        """A green isolated test cannot discharge a criterion that declared
        `shipped`: the proof the run measured is compared to the requirement."""
        root = _tree_with(tmp_path, bind=False)
        criterion = _criterion(_contract())
        proof, _issues, _ = check.criterion_contract_proof(
            criterion, _evidence(), universe=set(), root=root
        )
        assert proof != "shipped"
        check.apply_contracts([self._doc(criterion)], _evidence(), universe=set(), root=root)
        rows = check.contract_mandate([self._doc(criterion)], {"SPEC-T/AC-1"}, {})
        assert any("below the declared requirement" in row["reason"] for row in rows)

    @pytest.mark.ac("SPEC-122126-3109/AC-5")
    def test_a_relabeled_criterion_is_touched_again(self, check):
        """Relabeling AC-3 to AC-4 does not carry the old proof over: the new
        id is added, so the mandate demands its evidence fresh — and a removed
        id's orphan markers stay on their own counter, not silently inherited."""
        base = {"SPEC-T/AC-3": True}
        head = {"SPEC-T/AC-4": True}
        touched = check.touched_since(base, head)
        assert touched == {"SPEC-T/AC-4"}
        rows = check.contract_mandate([self._doc(_criterion(None, id="SPEC-T/AC-4"))], touched, {})
        assert [row["id"] for row in rows] == ["SPEC-T/AC-4"]

    @pytest.mark.ac("SPEC-122126-3109/AC-6")
    @pytest.mark.contract("behavioral")
    def test_a_false_complete_claim_is_blocked(self, check, tmp_path):
        """#2703-shaped false complete: a ticked criterion whose evidence never
        bound the door. The mandate refuses even though the rung is `reachable`
        and the marker passed — that is exactly the hole #3109 closes."""
        root = _tree_with(tmp_path, bind=False)
        criterion = _criterion(_contract())
        criterion["claimed"] = True
        check.apply_contracts([self._doc(criterion)], _evidence(), universe=set(), root=root)
        rows = check.contract_mandate([self._doc(criterion)], {"SPEC-T/AC-1"}, {})
        assert rows, "a false-complete claim must produce mandate rows"
        assert any("does not bind the declared door" in row["reason"] for row in rows)


class TestEvidenceBinding:
    @pytest.mark.ac("SPEC-122126-3109/AC-3")
    @pytest.mark.ac("SPEC-122126-3109/AC-5")
    def test_the_revision_moves_with_the_contract(self, check):
        """Stale SHA: evidence bound to one revision names a revision nothing
        declares after the contract is edited."""
        first = check.contract_revision("SPEC-T/AC-1", _contract())
        second = check.contract_revision("SPEC-T/AC-1", _contract(required="certification"))
        assert first != second
        assert first.startswith("sha256:")

    def test_the_revision_is_whitespace_order_insensitive(self, check):
        a = check.contract_revision("SPEC-T/AC-1", {"kind": "product", "required": "shipped"})
        b = check.contract_revision("SPEC-T/AC-1", {"required": "shipped", "kind": "product"})
        assert a == b

    @pytest.mark.ac("SPEC-122126-3109/AC-3")
    def test_bindings_record_each_declared_test_outcome(self, check):
        evidence = _evidence(
            outcomes={
                "tests/test_evidence.py::test_remind": "passed",
                "tests/test_evidence.py::test_forged_refused": "skipped",
            }
        )
        doc = {"criteria": [_criterion(_contract())]}
        bindings = check.evidence_bindings([doc], evidence)
        binding = bindings["SPEC-T/AC-1"]
        assert binding["tests"]["tests/test_evidence.py::test_forged_refused"] == "skipped"
        assert binding["tests"]["tests/test_evidence.py::test_remind"] == "passed"

    def test_bindings_are_empty_for_criteria_without_contracts(self, check):
        doc = {"criteria": [_criterion(None)]}
        assert check.evidence_bindings([doc], _evidence()) == {}

    @pytest.mark.ac("SPEC-122126-3109/AC-3")
    def test_head_tree_names_a_commit(self, check):
        tree = check.head_tree()
        assert tree is None or re.fullmatch(r"[0-9a-f]{40}", tree)


class TestOutcomePluginRecords:
    """AC-3's raw material: per-node outcomes, with skip and error distinct."""

    def _report(self, when, outcome, nodeid):
        class Report:
            def __init__(self):
                self.when = when
                self.outcome = outcome
                self.nodeid = nodeid
                self.passed = outcome == "passed"
                self.failed = outcome == "failed"

            def __repr__(self):
                return f"<report {nodeid} {when}>"

        return Report()

    def test_outcomes_are_recorded_per_node_with_skip_and_error(self, plugin):
        plugin._claims.clear()
        plugin._passing.clear()
        plugin._outcomes.clear()
        plugin._claims["t.py::test_ok"] = ["SPEC-1/AC-1"]
        plugin._claims["t.py::test_skip"] = ["SPEC-1/AC-2"]
        plugin._claims["t.py::test_err"] = ["SPEC-1/AC-3"]
        plugin.pytest_runtest_logreport(self._report("call", "passed", "t.py::test_ok"))
        plugin.pytest_runtest_logreport(self._report("call", "skipped", "t.py::test_skip"))
        plugin.pytest_runtest_logreport(self._report("setup", "failed", "t.py::test_err"))
        assert plugin._outcomes == {
            "t.py::test_ok": "passed",
            "t.py::test_skip": "skipped",
            "t.py::test_err": "error",
        }
        # A skip and an errored fixture both sink the criterion: neither is a
        # pass, which is the property the passing rung has always enforced.
        assert plugin._passing == {
            "SPEC-1/AC-1": True,
            "SPEC-1/AC-2": False,
            "SPEC-1/AC-3": False,
        }

    def test_the_worst_phase_wins(self, plugin):
        """A call-phase pass after an errored teardown must not read as passed."""
        plugin._claims.clear()
        plugin._passing.clear()
        plugin._outcomes.clear()
        plugin._claims["t.py::test_x"] = ["SPEC-1/AC-1"]
        plugin.pytest_runtest_logreport(self._report("call", "passed", "t.py::test_x"))
        plugin.pytest_runtest_logreport(self._report("teardown", "failed", "t.py::test_x"))
        assert plugin._outcomes["t.py::test_x"] == "error"

    def test_a_failed_call_sinks_the_criterion_once_and_for_all(self, plugin):
        plugin._claims.clear()
        plugin._passing.clear()
        plugin._outcomes.clear()
        plugin._claims["t.py::test_x"] = ["SPEC-1/AC-1"]
        plugin.pytest_runtest_logreport(self._report("call", "failed", "t.py::test_x"))
        plugin.pytest_runtest_logreport(self._report("call", "passed", "t.py::test_x"))
        assert plugin._passing["SPEC-1/AC-1"] is False


class TestPilot2703:
    """#3109 AC-6's pilot, without activating deferred functionality.

    The #2703 interaction contract's shipped door is the workspace interaction
    remind route; the census already carries it. Nothing here edits the
    pending ADR-120826-b7f4 or enables any deferred surface — the pilot maps
    the contract shape onto real evidence and shows the gate's verdicts.
    """

    PILOT_DOOR = "route:POST /v1/workspaces/{workspace_id}/interactions/{run_id}/{node_id}/remind"

    @pytest.mark.ac("SPEC-122126-3109/AC-6")
    def test_the_pilot_door_is_a_real_shipped_surface(self, check):
        ok, reason, tokens = check.resolve_entry_point(self.PILOT_DOOR, root=ROOT)
        assert ok, reason
        assert tokens and "remind" in tokens[0]

    @pytest.mark.ac("SPEC-122126-3109/AC-6")
    def test_unresolved_real_provider_uat_reads_as_unverified(self, check):
        """The pilot's provider slice cannot certify a real email delivery
        from a unit run: the gate must say `unverified`, never green."""
        contract = _contract(
            kind="provider",
            **{"entry-point": self.PILOT_DOOR},
            required="certification",
            outcome="an external participant is reminded through the shipped door",
        )
        assert check.validate_contract(contract) == []
        proof, _issues, unverified = check.criterion_contract_proof(
            _criterion(contract),
            _evidence(),
            universe={"@tool/check_ac_state_impl"},
            root=ROOT,
        )
        assert proof != "certification"
        assert unverified is True

    @pytest.mark.ac("SPEC-122126-3109/AC-4")
    def test_the_legacy_ladder_is_untouched_by_the_extension(self, check):
        """AC-4's comparability guarantee: the rung computation the ratchet
        folds is the same function it always was, and the proof extension adds
        no ratcheted counter a baseline could be fabricated into."""
        assert check.mandate_violations.__doc__ is not None
        assert not any("contract" in name for name in check.RATCHETED)
        # The old ladder answers exactly as before for a criterion with no
        # contract attached.
        c = check.Criterion(
            ac_id="SPEC-000/AC-1",
            covered_by=["t.py"],
            module="maistro.live",
            passing=True,
        )
        assert c.rung(set()) == "reachable"
        dead = check.Criterion(
            ac_id="SPEC-000/AC-2",
            covered_by=["t.py"],
            module="maistro.dead",
            passing=True,
        )
        assert dead.rung({"maistro.dead"}) == "passing"
