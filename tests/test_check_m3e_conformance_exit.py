"""Tests for the M3-E conformance exit gate (#2557).

The exit gate is only worth having if it cannot be satisfied by inadequate
evidence: a closure claim carried by mock-only records, skipped scenarios,
token-only screenshots, isolated component results, or specs that do not even
exist in the tree must all fail. Conversely, an honest not-exit-ready ledger
must pass — the gate forbids premature closure, not the open state.
"""

from __future__ import annotations

import importlib.util
import json
import runpy
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-m3e-conformance-exit.py"

APPSHELL = "packages/hive-conductor/frontend/src/components/AppShell.tsx"
E2E = "packages/hive-conductor/frontend/e2e"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_m3e_conformance_exit", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gate_module = _load_gate()


@pytest.fixture(scope="module")
def gate():
    return gate_module


def _write(root: Path, rel: str, text: str = "") -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _browser_run(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "evidence_class": "production-browser-run",
        "ci": {
            "check_run": "hive-conductor-e2e",
            "url": "https://ci.example/run/1",
            "conclusion": "success",
        },
    }
    record.update(overrides)
    return record


def _appshell(*destinations: str) -> str:
    entries = "".join(f'  {{ to: "{dest}", icon: Home, label: "X" }},\n' for dest in destinations)
    return f"const fullNav = [\n{entries}];\n"


def _head_sha(root: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _full_claims(root: Path) -> dict[str, Any]:
    """A complete, admissible claim set over a tree the test builds."""
    journeys = {
        name: {"spec": f"{E2E}/{name}.spec.ts", "evidence": _browser_run()}
        for name in gate_module.JOURNEYS  # type: ignore[attr-defined]
    }
    scenarios = {
        name: {
            "test": f"packages/x/tests/test_{name}.py",
            "evidence": {"evidence_class": "api-conformance-test"},
        }
        for name in gate_module.SCENARIOS  # type: ignore[attr-defined]
    }
    screenshots = {
        axis: {"evidence_class": "gate-log", "paths": [f"docs/shots/{axis}.txt"]}
        for axis in gate_module.SCREENSHOT_MATRIX  # type: ignore[attr-defined]
    }
    return {
        "nav-gate": {
            "approved_utilities": {
                "/settings": {
                    "justification": "account utilities allowed outside Project",
                    "owner": "#2551",
                },
            }
        },
        "owner-html-fixture": {
            "fixture": "docs/fixtures/owner-fixture.json",
            "screenshots": screenshots,
        },
        "browser-journeys": {"journeys": journeys},
        "composition-conformance": {
            "scenarios": scenarios,
            "negative_controls": [
                {"evidence_class": "api-conformance-test", "paths": ["tests/neg.txt"]}
            ],
        },
        "migration-inventory": {
            "inventory": "docs/migration/inventory.md",
            "linked_commits": [_head_sha(root)],
            "ac_links": ["https://example/ac"],
            "preserved_gates": ["scripts/check-workspace-retirement.py"],
        },
        "uat": {"evidence_class": "uat-record", "paths": ["docs/uat/report.md"]},
    }


def _populate_tree(root: Path) -> None:
    _write(root, APPSHELL, _appshell("/home", "/projects", "/settings"))
    _write(
        root,
        "docs/product/reference/rooted-craft-co.html",
        "provenance source https://owner.example/rev",
    )
    _write(root, "docs/fixtures/owner-fixture.json", "{}")
    for axis in gate_module.SCREENSHOT_MATRIX:  # type: ignore[attr-defined]
        _write(root, f"docs/shots/{axis}.txt", "ok")
    for name in gate_module.JOURNEYS:  # type: ignore[attr-defined]
        _write(root, f"{E2E}/{name}.spec.ts", "// journey")
    for name in gate_module.SCENARIOS:  # type: ignore[attr-defined]
        _write(root, f"packages/x/tests/test_{name}.py", "def test_x():\n    pass\n")
    _write(root, "tests/neg.txt", "")
    _write(root, "docs/migration/inventory.md", "# inventory")
    _write(root, "scripts/check-workspace-retirement.py", "")
    _write(root, "docs/uat/report.md", "# UAT")
    # The gate resolves linked commits against this tree's real history, so
    # the fixture needs one: an actual commit whose HEAD SHA is the only
    # linked commit a happy-path claim may cite.
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.name=gate-test",
            "-c",
            "user.email=gate-test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "fixture tree",
        ],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def exit_ready_tree(tmp_path: Path) -> Path:
    _populate_tree(tmp_path)
    return tmp_path


def _ledger(**overrides: Any) -> dict[str, Any]:
    ledger: dict[str, Any] = {
        "schema_version": 1,
        "issue": 2557,
        "exit_ready": True,
        "claims": {},
    }
    ledger.update(overrides)
    return ledger


# --- the ledger itself must be intact ---------------------------------------


def test_missing_ledger_fails(gate, tmp_path):
    with pytest.raises(gate.GateError, match="missing"):
        gate.load_ledger(tmp_path / "absent.json")


def test_wrong_issue_fails(gate, tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"schema_version": 1, "issue": 1048, "exit_ready": False}))
    with pytest.raises(gate.GateError, match="issue"):
        gate.load_ledger(path)


def test_non_boolean_exit_ready_fails(gate, tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"schema_version": 1, "issue": 2557, "exit_ready": "yes"}))
    with pytest.raises(gate.GateError, match="boolean"):
        gate.load_ledger(path)


# --- honest incomplete state passes, forbids nothing ------------------------


def test_honest_incomplete_passes(gate, tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text(
        json.dumps({**_ledger(exit_ready=False), "waiting_on": [{"ac": "nav-gate", "issue": 2553}]})
    )
    assert gate.validate(gate.load_ledger(path), tmp_path) == []


def test_incomplete_with_bad_waiting_on_shape_fails_in_main(gate, tmp_path, capsys):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({**_ledger(exit_ready=False), "waiting_on": [{"ac": "nav-gate"}]}))
    assert gate.main(["--ledger", str(path), "--root", str(tmp_path)]) == 1
    assert "waiting_on" in capsys.readouterr().out


# --- closure forbiddance: the issue's evidence classes, verbatim -------------


@pytest.mark.parametrize(
    "evidence_class",
    [
        "mock-only",
        "skipped",
        "unavailable-required-scenario",
        "token-only-screenshot",
        "isolated-component",
    ],
)
def test_forbidden_evidence_class_rejects_closure(gate, exit_ready_tree, evidence_class):
    claims = _full_claims(exit_ready_tree)
    claims["uat"]["evidence_class"] = evidence_class
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any(evidence_class in finding and "forbidden" in finding for finding in findings)


def test_unknown_evidence_class_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["uat"]["evidence_class"] = "vibes"
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("'vibes'" in finding for finding in findings)


# --- a closure claim must cover every acceptance criterion -------------------


def test_empty_claims_lists_every_requirement(gate, exit_ready_tree):
    findings = gate.validate(_ledger(claims={}), exit_ready_tree)
    for required in gate_module.REQUIRED_CLAIMS:  # type: ignore[attr-defined]
        assert any(required in finding for finding in findings), required


@pytest.mark.parametrize("claim_name", gate_module.REQUIRED_CLAIMS)
@pytest.mark.parametrize("malformed", [None, [], "", 0, False])
def test_non_object_required_claim_rejects_closure_in_cli(
    gate, exit_ready_tree, tmp_path, capsys, claim_name, malformed
):
    # Start with otherwise complete claims so unrelated missing evidence cannot
    # hide the bypass: key presence alone must not skip a required validator.
    claims = _full_claims(exit_ready_tree)
    claims[claim_name] = malformed
    path = tmp_path / "malformed-claim.json"
    path.write_text(json.dumps(_ledger(claims=claims)))

    assert gate.main(["--ledger", str(path), "--root", str(exit_ready_tree)]) == 1
    output = capsys.readouterr().out
    assert f"exit claim {claim_name!r} must be an object" in output
    assert "closure claim substantiated" not in output


def test_missing_ci_conclusion_rejects_journey(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["browser-journeys"]["journeys"]["first-run"]["evidence"]["ci"]["conclusion"] = "skipped"
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("first-run" in finding and "conclusion" in finding for finding in findings)


def test_journey_gate_log_without_production_run_rejected(gate, exit_ready_tree):
    # A weaker admissible class must not substitute for a production browser
    # run: relabelling every journey gate-log (with or without CI metadata)
    # cannot substantiate closure.
    claims = _full_claims(exit_ready_tree)
    for journey in claims["browser-journeys"]["journeys"].values():
        journey["evidence"] = {"evidence_class": "gate-log"}
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("must be 'production-browser-run'" in finding for finding in findings)
    assert any("production-browser-run requires a ci record" in finding for finding in findings)

    # Even with a valid CI record attached, the weaker class is rejected.
    for journey in claims["browser-journeys"]["journeys"].values():
        journey["evidence"]["ci"] = {
            "check_run": "hive-conductor-e2e",
            "url": "https://ci.example/run/1",
            "conclusion": "success",
        }
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("must be 'production-browser-run'" in finding for finding in findings)


def test_journey_spec_absent_from_tree_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / E2E / "first-run.spec.ts").unlink()
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("first-run" in finding and "not found" in finding for finding in findings)


def test_missing_screenshot_matrix_axis_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["owner-html-fixture"]["screenshots"]["dark"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("'dark'" in finding for finding in findings)


@pytest.mark.parametrize("paths", [None, []])
def test_screenshot_record_without_artifact_rejected(gate, exit_ready_tree, paths):
    # A class label alone cannot satisfy the screenshot matrix: every axis
    # record must cite at least one artifact path, or dropping "paths" would
    # skip artifact verification entirely while the matrix still "passes".
    claims = _full_claims(exit_ready_tree)
    record = {"evidence_class": "visual-diff"}
    if paths is not None:
        record["paths"] = paths
    for axis in gate_module.SCREENSHOT_MATRIX:  # type: ignore[attr-defined]
        claims["owner-html-fixture"]["screenshots"][axis] = dict(record)
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("requires at least one artifact path" in finding for finding in findings)


def test_uat_record_without_artifact_rejected(gate, exit_ready_tree):
    # Same fail-closed rule for UAT: an admissible class with no report path
    # verifies nothing and must not substantiate the uat claim.
    claims = _full_claims(exit_ready_tree)
    claims["uat"] = {"evidence_class": "uat-record"}
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any(
        "uat" in finding and "requires at least one artifact path" in finding
        for finding in findings
    )


def test_screenshot_and_uat_records_with_real_paths_still_pass(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    for axis in gate_module.SCREENSHOT_MATRIX:  # type: ignore[attr-defined]
        claims["owner-html-fixture"]["screenshots"][axis] = {
            "evidence_class": "visual-diff",
            "paths": [f"docs/shots/{axis}.txt"],
        }
    claims["uat"] = {"evidence_class": "uat-record", "paths": ["docs/uat/report.md"]}
    assert gate.validate(_ledger(claims=claims), exit_ready_tree) == []


def test_owner_html_without_provenance_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / "docs/product/reference/rooted-craft-co.html").write_text("<html></html>")
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("provenance" in finding for finding in findings)


def test_migration_inventory_gates_must_exist(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["migration-inventory"]["preserved_gates"] = ["scripts/gate-that-never-existed.py"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("preserved gate missing" in finding for finding in findings)


def test_linked_commit_forty_zeroes_rejected(gate, exit_ready_tree):
    # A nonexistent but well-formed SHA (the reviewer's probe: the fixture's
    # linked commit replaced with forty zeroes) must not substantiate the
    # migration evidence — the gate has to resolve every linked commit.
    claims = _full_claims(exit_ready_tree)
    claims["migration-inventory"]["linked_commits"] = ["0" * 40]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("does not resolve to a commit" in finding for finding in findings)


def test_linked_commit_not_in_tree_history_rejected(gate, exit_ready_tree):
    # Resolvability alone is not enough: a real commit object with no parent
    # and no ref (an orphan, merged nowhere, absent from the reviewed tree's
    # history) must also be rejected, so only commits reachable from HEAD
    # count as evidence.
    orphan_sha = subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
        input="tree 4b825dc642cb6eb9a060e54bf8d69288fbee4904\n"
        "author t <t@example.invalid> 0 +0000\n"
        "committer t <t@example.invalid> 0 +0000\n\n"
        "orphan\n",
        cwd=exit_ready_tree,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    claims = _full_claims(exit_ready_tree)
    claims["migration-inventory"]["linked_commits"] = [orphan_sha]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("not reachable from this tree's history" in finding for finding in findings)


# --- the nav claim is re-derived from the tree, not taken on faith -----------


def test_nav_claim_with_legacy_destination_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).write_text(_appshell("/home", "/projects", "/settings", "/dags"))
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("/dags" in finding and "legacy subsystem" in finding for finding in findings)


@pytest.mark.parametrize("quote", ["'", "`"])
def test_nav_legacy_destination_hidden_by_quoting_style_rejected(gate, exit_ready_tree, quote):
    # TSX accepts '/dags' and `/dags`; a quoting style must not evade the
    # re-derivation of the rail from AppShell.tsx (regression: only "/dags"
    # was matched, so a single-quoted or template-literal legacy destination
    # silently passed the nav claim).
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).write_text(
        "const fullNav = [\n"
        f"  {{ to: {quote}/dags{quote}, icon: Home, label: 'DAG' }},\n"
        '  { to: "/home", icon: Home, label: "Home" },\n'
        "];\n"
    )
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("/dags" in finding and "legacy subsystem" in finding for finding in findings)


def test_nav_canonical_entries_in_alternate_quoting_still_accepted(gate, exit_ready_tree):
    # The widened matcher must not break legitimate rails: canonical
    # destinations written as '/home' and `/projects` remain acceptable.
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).write_text(
        "const fullNav = [\n"
        "  { to: '/home', icon: Home, label: 'Home' },\n"
        "  { to: `/projects`, icon: Home, label: 'Projects' },\n"
        "];\n"
    )
    assert gate.validate(_ledger(claims=claims), exit_ready_tree) == []


@pytest.mark.parametrize(
    ("name", "legacy_entry"),
    [
        (
            "variable",
            '  { to: LEGACY_DAGS, icon: Workflow, label: "DAG" },\n',
        ),
        (
            "parenthesised",
            '  { to: ("/dags"), icon: Workflow, label: "DAG" },\n',
        ),
        (
            "spread",
            "  ...legacyRailEntries,\n",
        ),
        (
            "concatenated-after-literal",
            '  { to: "/home" + "/../dags", icon: Workflow, label: "DAG" },\n',
        ),
        (
            "spread-after-literal",
            '  { to: "/projects", ...legacyOverrides },\n',
        ),
        (
            "interpolated-template",
            '  { to: `/home${suffix}`, icon: Workflow, label: "DAG" },\n',
        ),
    ],
)
def test_nav_entry_that_evades_literal_extraction_rejected(
    gate, exit_ready_tree, name, legacy_entry
):
    # A destination with no quoted literal (variable, parenthesised
    # expression) or an entry spread into the rail from elsewhere carries
    # nothing the destination matcher can see, so it silently passed the
    # nav claim — the same fail-open class as the quoting-style hole. The
    # gate must fail closed: a rail it cannot fully re-derive rejects
    # closure instead of skipping what it cannot parse. Entries that begin
    # with an allowed literal but continue as an expression (concatenation,
    # spread override, template interpolation) also fail closed: the
    # matcher must never treat a matching literal prefix as the final
    # destination.
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).write_text(
        "const fullNav = [\n"
        '  { to: "/home", icon: Home, label: "Home" },\n'
        '  { to: "/projects", icon: Home, label: "Projects" },\n'
        f"{legacy_entry}"
        "];\n"
    )
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert findings, f"{name} entry must not evade the nav re-derivation"
    assert any("cannot be re-derived" in finding for finding in findings)


def test_nav_comments_and_realistic_rail_fully_re_derived(gate, exit_ready_tree):
    # A realistic rail carries comments (with quotes/backticks/apostrophes)
    # between entries; comment text must not perturb the structural count
    # and every literal destination in it must still be re-derived.
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).write_text(
        "const fullNav = [\n"
        "  // #1048: Home is the default Workspace landing (owner's `scope`\n"
        "  // note keeps the rail honest; isn't this a comment?).\n"
        '  { to: "/home", icon: Home, label: "Home" },\n'
        '  { to: "/projects", icon: Home, label: "Projects" },\n'
        "  /* block comment with 'quotes' and \"double\" */\n"
        '  { to: "/settings", icon: Home, label: "Settings" },\n'
        "];\n"
    )
    assert gate.validate(_ledger(claims=claims), exit_ready_tree) == []


def test_nav_claim_without_projects_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).write_text(_appshell("/home", "/settings"))
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("no Projects entry" in finding for finding in findings)


def test_approved_utility_needs_justification_and_owner(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["nav-gate"]["approved_utilities"] = {"/settings": {"justification": ""}}
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("needs justification" in finding for finding in findings)
    assert any("needs owner issue" in finding for finding in findings)


# --- a fully substantiated claim passes --------------------------------------


def test_complete_admissible_claim_passes(gate, exit_ready_tree):
    assert gate.validate(_ledger(claims=_full_claims(exit_ready_tree)), exit_ready_tree) == []


def test_main_exit_codes(gate, tmp_path, exit_ready_tree, capsys):
    honest = tmp_path / "honest.json"
    honest.write_text(json.dumps(_ledger(exit_ready=False, waiting_on=[])))
    assert gate.main(["--ledger", str(honest), "--root", str(tmp_path)]) == 0

    unsubstantiated = tmp_path / "claimed.json"
    unsubstantiated.write_text(json.dumps(_ledger(claims={})))
    assert gate.main(["--ledger", str(unsubstantiated), "--root", str(exit_ready_tree)]) == 1
    assert "REJECTED" in capsys.readouterr().out

    substantiated = tmp_path / "proven.json"
    substantiated.write_text(json.dumps(_ledger(claims=_full_claims(exit_ready_tree))))
    assert gate.main(["--ledger", str(substantiated), "--root", str(exit_ready_tree)]) == 0
    assert "substantiated" in capsys.readouterr().out


# --- every rejection branch of every validator is reachable ------------------
# The earlier tests pin what the gate rejects; these pin that it rejects for
# the *named* reason. Each drives one specific finding branch — a validator
# that silently skipped a malformed shape, or stopped emitting its finding,
# fails here by name.


def test_ledger_invalid_json_rejected(gate, tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text("{oops")
    with pytest.raises(gate.GateError, match="not valid JSON"):
        gate.load_ledger(path)


def test_ledger_non_object_rejected(gate, tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text("[1, 2]")
    with pytest.raises(gate.GateError, match="must be an object"):
        gate.load_ledger(path)


def test_ledger_wrong_schema_version_rejected(gate, tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"schema_version": 2, "issue": 2557, "exit_ready": False}))
    with pytest.raises(gate.GateError, match="schema_version must be 1"):
        gate.load_ledger(path)


def test_evidence_path_that_does_not_exist_rejected(gate, exit_ready_tree):
    # An admissible class citing a path absent from the tree verifies nothing.
    claims = _full_claims(exit_ready_tree)
    claims["uat"]["paths"] = ["docs/uat/absent-report.md"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("evidence path does not exist" in finding for finding in findings)


def test_nav_claim_without_appshell_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).unlink()
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("not found in tree" in finding for finding in findings)


def test_nav_claim_unparsable_fullnav_rejected(gate, exit_ready_tree):
    # The shell existing is not enough: text without a parseable fullNav block
    # must be named, not silently treated as a compliant rail.
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / APPSHELL).write_text("export const navItems = [];\n")
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("could not parse fullNav" in finding for finding in findings)


def test_nav_approved_utilities_non_map_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["nav-gate"]["approved_utilities"] = ["/settings"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any(
        "approved_utilities must map destination -> justification" in finding
        for finding in findings
    )


def test_nav_canonical_destination_cannot_be_an_approved_utility(gate, exit_ready_tree):
    # /home and /projects are canonical: approving one as a "utility" would
    # let a justification-less entry slip past the utility checks.
    claims = _full_claims(exit_ready_tree)
    claims["nav-gate"]["approved_utilities"] = {
        "/home": {"justification": "redundant with canonical", "owner": "#2551"},
    }
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("is canonical, not a utility" in finding for finding in findings)


def test_owner_html_absent_from_tree_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    (exit_ready_tree / "docs/product/reference/rooted-craft-co.html").unlink()
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("not found in tree" in finding for finding in findings)


def test_owner_html_fixture_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["owner-html-fixture"]["fixture"] = "docs/fixtures/absent-fixture.json"
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("deterministic fixture missing" in finding for finding in findings)


def test_owner_html_screenshots_matrix_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["owner-html-fixture"]["screenshots"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("screenshots matrix missing" in finding for finding in findings)


def test_journeys_map_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["browser-journeys"]["journeys"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("journeys map missing" in finding for finding in findings)


def test_journey_without_evidence_entry_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["browser-journeys"]["journeys"]["approval-to-canonical-run"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any(
        "journey 'approval-to-canonical-run' has no evidence entry" in finding
        for finding in findings
    )


def test_journey_spec_not_a_spec_ts_path_rejected(gate, exit_ready_tree):
    # A journey pointing at a plain .ts helper fails the suffix rule before
    # the e2e-directory rule can apply.
    claims = _full_claims(exit_ready_tree)
    claims["browser-journeys"]["journeys"]["first-run"]["spec"] = f"{E2E}/helpers/first-run.ts"
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("spec must be a .spec.ts path" in finding for finding in findings)


def test_scenarios_map_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["composition-conformance"]["scenarios"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("scenarios map missing" in finding for finding in findings)


def test_scenario_without_test_entry_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["composition-conformance"]["scenarios"]["revision-conflict"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("scenario 'revision-conflict' has no test entry" in finding for finding in findings)


def test_scenario_test_path_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    name = gate_module.SCENARIOS[0]  # type: ignore[attr-defined]
    claims["composition-conformance"]["scenarios"][name]["test"] = "packages/x/tests/test_absent.py"
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any(name in finding and "test path missing" in finding for finding in findings)


def test_scenario_test_outside_the_suite_rejected(gate, exit_ready_tree):
    # A conformance case may not live outside the suite: a path that exists
    # but is not under packages/ or tests/ is rejected even though it resolves.
    claims = _full_claims(exit_ready_tree)
    name = gate_module.SCENARIOS[0]  # type: ignore[attr-defined]
    (exit_ready_tree / "docs").mkdir(exist_ok=True)
    (exit_ready_tree / "docs" / "loose_case.py").write_text("def test_x():\n    pass\n")
    claims["composition-conformance"]["scenarios"][name]["test"] = "docs/loose_case.py"
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any(name in finding and "test must live in the suite" in finding for finding in findings)


def test_negative_controls_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["composition-conformance"]["negative_controls"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("negative_controls list missing" in finding for finding in findings)


def test_linked_commit_wrong_shape_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["migration-inventory"]["linked_commits"] = ["abc123"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("not a full sha" in finding for finding in findings)


def test_migration_inventory_document_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["migration-inventory"]["inventory"] = "docs/migration/absent.md"
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("inventory document missing" in finding for finding in findings)


def test_migration_linked_commits_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    del claims["migration-inventory"]["linked_commits"]
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("linked_commits missing" in finding for finding in findings)


def test_migration_ac_links_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["migration-inventory"]["ac_links"] = []
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("ac_links" in finding and "missing" in finding for finding in findings)


def test_migration_preserved_gates_missing_rejected(gate, exit_ready_tree):
    claims = _full_claims(exit_ready_tree)
    claims["migration-inventory"]["preserved_gates"] = []
    findings = gate.validate(_ledger(claims=claims), exit_ready_tree)
    assert any("preserved_gates" in finding and "missing" in finding for finding in findings)


def test_exit_claim_with_no_claims_object_rejected(gate, exit_ready_tree):
    ledger = _ledger()
    del ledger["claims"]
    assert gate.validate(ledger, exit_ready_tree) == ["exit_ready=true but claims object missing"]


def test_main_unreadable_ledger_prints_fail_and_exits_one(gate, tmp_path, capsys):
    path = tmp_path / "broken.json"
    path.write_text("{oops")
    assert gate.main(["--ledger", str(path), "--root", str(tmp_path)]) == 1
    assert "FAIL" in capsys.readouterr().out


def test_main_waiting_on_not_a_list_fails(gate, tmp_path, capsys):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({**_ledger(exit_ready=False), "waiting_on": "nav-gate"}))
    assert gate.main(["--ledger", str(path), "--root", str(tmp_path)]) == 1
    assert "waiting_on must be a list" in capsys.readouterr().out


def test_main_honest_state_prints_each_waiting_entry(gate, tmp_path, capsys):
    path = tmp_path / "ledger.json"
    path.write_text(
        json.dumps(
            {
                **_ledger(exit_ready=False),
                "waiting_on": [
                    {"ac": "browser-journeys", "issue": 2549, "note": "UAT pending"},
                ],
            }
        )
    )
    assert gate.main(["--ledger", str(path), "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "NOT exit-ready" in out
    assert "browser-journeys -> #2549: UAT pending" in out


def test_dunder_main_tail_exits_zero_on_honest_ledger(gate, tmp_path, monkeypatch, capsys):
    # The `if __name__ == "__main__": sys.exit(main())` tail only runs when the
    # script is executed as a script — the importlib loading above never
    # reaches it. Execute the file the way a shell does and observe the exit.
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(_ledger(exit_ready=False, waiting_on=[])))
    monkeypatch.setattr(
        sys,
        "argv",
        ["check-m3e-conformance-exit.py", "--ledger", str(path), "--root", str(tmp_path)],
    )
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert excinfo.value.code == 0
    assert "NOT exit-ready" in capsys.readouterr().out
