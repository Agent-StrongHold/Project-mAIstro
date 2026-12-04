#!/usr/bin/env python3
"""Gate the M3-E Project-first conformance exit (#2557).

Issue #2557 is the LAST gate of the Workspace composition chain: it may only
exit on real production evidence, never on mock-only evidence, skipped or
unavailable required scenarios, token-only screenshots, or isolated component
results. The composition work itself belongs to the sibling chain (#2551
contract, #2552 registry, #2553 navigation, #2554 composition runtime, #2555
contextual hosting, #2556 Agent composition, #1048 integrated Home/Project,
#2549 UAT, #2274 retirement); this script owns the exit proof.

How it works
------------
``quality/m3e-conformance-evidence.json`` is the evidence ledger.

* While ``exit_ready`` is ``false`` the gate passes: nothing is being claimed,
  the issue stays open, and the ``waiting_on`` list records which owning issue
  each unmet acceptance criterion waits on. This is the honest state while the
  sibling chain is in flight.
* Flipping ``exit_ready`` to ``true`` is a closure claim. The gate then
  verifies every claim against THIS tree and rejects closure deterministically
  when the evidence is not real:

  - any record whose ``evidence_class`` is mock-only, skipped,
    unavailable-required-scenario, token-only-screenshot or
    isolated-component fails (the forbiddance the issue states verbatim);
  - every named browser journey and composition-conformance scenario must map
    to a spec/test path that exists in the tree and to a production CI run
    recorded with ``conclusion: "success"``;
  - the owner-HTML claim needs the versioned file with provenance, the
    deterministic fixture, and the full screenshot matrix (desktop/mobile,
    light/dark, accessibility);
  - the nav-gate claim is re-checked against ``AppShell.tsx`` itself: only
    ``/home``, ``/projects`` and the explicitly approved utilities may remain,
    so reintroducing a legacy subsystem destination fails even if the ledger
    says otherwise;
  - migration inventory, linked merged commits, preserved M1/M2 gates and the
    integrated UAT record must all be present and resolvable.

The gate is wired into CI as a required step of the ``quality-convergence``
job in ``.github/workflows/quality.yml``: while the ledger honestly records
``exit_ready: false`` the check passes, and a closure claim that fails
verification reds the PR. Naming the script in a workflow step also keeps it
a root of the reachability import graph, so the lane that introduces the gate
does not simultaneously add unreachable debt the two-merge authorization
rule could never approve in the same branch. The browser-evidence journeys
themselves still land with the sibling chain (issue DoD); until then the
gate enforces the honest open state and rejects any premature closure.

Exit codes: 0 = honest-incomplete or exit claim fully substantiated; 1 = the
ledger is malformed, or a closure claim failed verification.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
LEDGER = Path("quality") / "m3e-conformance-evidence.json"

ISSUE = 2557
SCHEMA_VERSION = 1

#: Evidence classes a closure claim may cite.
ADMISSIBLE = frozenset(
    {
        "production-browser-run",
        "visual-diff",
        "api-conformance-test",
        "gate-log",
        "uat-record",
        "merged-commit",
    }
)
#: Evidence classes the issue forbids closure on, verbatim.
FORBIDDEN = frozenset(
    {
        "mock-only",
        "skipped",
        "unavailable-required-scenario",
        "token-only-screenshot",
        "isolated-component",
    }
)

#: Acceptance claims a closure must carry (issue #2557 checklist + DoD UAT).
REQUIRED_CLAIMS = (
    "nav-gate",
    "owner-html-fixture",
    "browser-journeys",
    "composition-conformance",
    "migration-inventory",
    "uat",
)

#: Browser journeys named by the issue, in order.
JOURNEYS = (
    "first-run",
    "create-generic-project",
    "add-pin-resize-remove-widgets",
    "inline-action",
    "expand-editor-and-return",
    "approval-to-canonical-run",
    "quick-full-chat-identity",
    "project-switch-restart",
    "agent-composition",
    "authorized-refusal",
    "real-failure-states",
)

#: Same-resource conformance scenarios named by the issue, in order.
SCENARIOS = (
    "same-resource-no-duplicate-identity",
    "two-instances-same-kind",
    "revision-conflict",
    "cross-project-isolation",
    "stale-streams",
    "hostile-schema-action-payload",
    "pin-immutability",
)

#: Screenshot/visual-diff matrix named by the issue.
SCREENSHOT_MATRIX = ("desktop", "mobile", "light", "dark", "accessibility")

APPSHELL = "packages/hive-conductor/frontend/src/components/AppShell.tsx"
E2E_DIR = "packages/hive-conductor/frontend/e2e"
OWNER_HTML = "docs/product/reference/rooted-craft-co.html"
CANONICAL_NAV = frozenset({"/home", "/projects"})
# TSX allows "/dags", '/dags' and `/dags`; a quoting style must never let a
# legacy destination evade the re-derivation, so all three are matched.
_NAV_DESTINATION = re.compile(r"""\{\s*to:\s*(["'`])([^"'`]+)\1""")
#: Comment / string-literal stripping used by the fail-closed structural
#: checks (a destination that is not a static string literal must be
#: reported, not silently skipped).
_TS_LINE_COMMENT = re.compile(r"//[^\n]*")
_TS_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
# Unambiguous per-quote-type branches: `\\[\s\S]` pairs a backslash with
# the following char and the negated classes exclude backslash, so the
# alternatives are disjoint and matching is linear (no exponential
# backtracking on unterminated literals). Quote chars are not captured:
# the only consumer is .sub('""', ...), which needs no group.
_TS_STRING = re.compile(
    r'"(?:\\[\s\S]|[^"\\])*"'
    r"|'(?:\\[\s\S]|[^'\\])*'"
    r"|`(?:\\[\s\S]|[^`\\])*`"
)
_NAV_OBJECT = re.compile(r"\{[^{}]*\}")
_SHA = re.compile(r"^[0-9a-f]{40}$")


class GateError(Exception):
    """The ledger itself is unusable (distinct from a failed claim)."""


def load_ledger(path: Path) -> dict[str, Any]:
    try:
        ledger = json.loads(path.read_text())
    except FileNotFoundError:
        raise GateError(f"evidence ledger missing: {path}") from None
    except json.JSONDecodeError as exc:
        raise GateError(f"evidence ledger is not valid JSON: {exc}") from None
    if not isinstance(ledger, dict):
        raise GateError("evidence ledger must be an object")
    if ledger.get("schema_version") != SCHEMA_VERSION:
        raise GateError(f"schema_version must be {SCHEMA_VERSION}")
    if ledger.get("issue") != ISSUE:
        raise GateError(f"ledger must record issue #{ISSUE}")
    if not isinstance(ledger.get("exit_ready"), bool):
        raise GateError("exit_ready must be a boolean")
    return ledger


def _record_findings(
    where: str,
    record: Any,
    root: Path,
    *,
    browser_journey: bool = False,
    require_artifacts: bool = False,
) -> list[str]:
    """Validate one evidence record: class admissible, artifacts real.

    Browser journeys must cite a ``production-browser-run`` whose CI check
    succeeded: weaker admissible classes (gate-log, api-conformance-test,
    ...) cannot substitute for a real production run. The CI requirement is
    enforced for every journey record regardless of the class it declares,
    so a mislabelled record still cannot dodge the CI check.

    Records validated with ``require_artifacts`` (screenshot matrix, UAT)
    must cite at least one artifact: the evidence itself is the artifact,
    so an admissible class label with no paths would otherwise satisfy the
    claim while verifying nothing.
    """
    if not isinstance(record, dict):
        return [f"{where}: evidence record must be an object"]
    findings: list[str] = []
    evidence_class = record.get("evidence_class")
    if evidence_class in FORBIDDEN:
        findings.append(f"{where}: closure on {evidence_class!r} evidence is forbidden by #2557")
    elif evidence_class not in ADMISSIBLE:
        findings.append(f"{where}: evidence_class {evidence_class!r} not in {sorted(ADMISSIBLE)}")
    paths = record.get("paths")
    if paths is None:
        paths = []
    if require_artifacts and (not isinstance(paths, list) or not paths):
        findings.append(
            f"{where}: evidence_class {evidence_class!r} requires at least one artifact path"
        )
    for rel in paths:
        if not isinstance(rel, str) or not (root / rel).exists():
            findings.append(f"{where}: evidence path does not exist: {rel!r}")
    if browser_journey and evidence_class != "production-browser-run":
        findings.append(
            f"{where}: browser journey evidence must be 'production-browser-run', "
            f"got {evidence_class!r}"
        )
    if evidence_class == "production-browser-run" or browser_journey:
        findings.extend(_ci_findings(where, record.get("ci")))
    return findings


def _ci_findings(where: str, ci: Any) -> list[str]:
    """A production browser run must cite a successful CI check run."""
    if not isinstance(ci, dict):
        return [f"{where}: production-browser-run requires a ci record"]
    findings = [
        f"{where}: ci record missing {field!r}"
        for field in ("check_run", "url")
        if not ci.get(field)
    ]
    if ci.get("conclusion") != "success":
        findings.append(f"{where}: ci conclusion must be 'success', got {ci.get('conclusion')!r}")
    return findings


def _nav_structure_findings(body: str, literal_count: int) -> list[str]:
    """Fail closed on fullNav entries the literal matcher cannot see.

    A destination built from a variable, a parenthesised expression or a
    concatenation contains no quoted literal, and entries spread into the
    rail from elsewhere carry no ``to:`` text at all — either can hide a
    legacy subsystem reintroduction from the re-derivation. The gate must
    reject closure whenever the rail cannot be fully re-derived, mirroring
    the quoting-style hardening on the same fail-open class.

    An entry may also *start* with an allowed literal and continue as an
    expression: ``to: "/home" + "/../dags"`` records only the literal
    prefix yet resolves to a legacy route, and ``to: X, ...overrides`` can
    spread a different destination on top of an allowed ``to:``. Both
    markers survive string-stripping (``+``, ``...``) and a template
    literal with ``${...}`` interpolation strips to a plain ``""``, so
    each is detected explicitly and rejected.
    """
    findings: list[str] = []
    if re.search(r"`(?:\\[\s\S]|[^`\\])*?\$\{", body):
        findings.append(
            "nav-gate: fullNav contains a template-literal with ${...} "
            "interpolation; a computed destination cannot be re-derived"
        )
    stripped = _TS_STRING.sub('""', body)
    # After stripping, a declarative rail holds only keys, identifiers and
    # punctuation — any `+` (concatenation: the recorded literal is only a
    # destination prefix) or `...` (spread: can override an allowed `to:`)
    # means the entry cannot be fully re-derived and must fail closed.
    for marker, what in (("...", "spread"), ("+", "concatenation")):
        if marker in stripped:
            findings.append(
                f"nav-gate: fullNav contains {what} ({marker!r}) next to an "
                "allowed destination literal; the entry cannot be re-derived"
            )
    code_tos = len(re.findall(r"\bto\s*:", stripped))
    if code_tos != literal_count:
        findings.append(
            f"nav-gate: fullNav carries {code_tos} 'to:' entries but only "
            f"{literal_count} static string-literal destinations; a non-literal "
            "destination cannot be re-derived"
        )
    remainder = stripped
    while True:
        collapsed = _NAV_OBJECT.sub("", remainder)
        if collapsed == remainder:
            break
        remainder = collapsed
    residue = remainder.replace(",", "").strip()
    if residue:
        findings.append(
            f"nav-gate: fullNav contains a non-object entry {residue!r} (cannot be re-derived)"
        )
    return findings


def _nav_findings(claim: dict[str, Any], root: Path) -> list[str]:
    """Re-derive the nav gate from AppShell.tsx, not from the ledger's word."""
    shell = root / APPSHELL
    if not shell.exists():
        return [f"nav-gate: {APPSHELL} not found in tree"]
    text = shell.read_text()
    match = re.search(r"const fullNav = \[(.*?)\n\];", text, re.S)
    if match is None:
        return [f"nav-gate: could not parse fullNav from {APPSHELL}"]
    body = _TS_BLOCK_COMMENT.sub("", _TS_LINE_COMMENT.sub("", match.group(1)))
    destinations = [m.group(2) for m in _NAV_DESTINATION.finditer(body)]
    findings = _nav_structure_findings(body, len(destinations))
    approved = claim.get("approved_utilities")
    if not isinstance(approved, dict) or not approved:
        return ["nav-gate: approved_utilities must map destination -> justification"]
    allowed = CANONICAL_NAV | frozenset(approved)
    if "/projects" not in destinations:
        findings.append("nav-gate: no Projects entry in fullNav")
    for destination in destinations:
        if destination in allowed:
            continue
        findings.append(
            f"nav-gate: legacy subsystem destination {destination!r} still in fullNav"
            " (reintroduction rejected)"
        )
    for destination, entry in approved.items():
        findings.extend(_approved_utility_findings(destination, entry))
    return findings


def _approved_utility_findings(destination: str, entry: Any) -> list[str]:
    """Every approved utility must be justified and owned by an issue."""
    if destination in CANONICAL_NAV:
        return [f"nav-gate: {destination!r} is canonical, not a utility"]
    findings: list[str] = []
    if not isinstance(entry, dict) or not entry.get("justification"):
        findings.append(f"nav-gate: approved utility {destination!r} needs justification")
    if not isinstance(entry, dict) or not entry.get("owner"):
        findings.append(f"nav-gate: approved utility {destination!r} needs owner issue")
    return findings


def _owner_html_findings(claim: dict[str, Any], root: Path) -> list[str]:
    html = root / OWNER_HTML
    if not html.exists():
        return [f"owner-html-fixture: {OWNER_HTML} not found in tree"]
    text = html.read_text()
    findings: list[str] = []
    if "provenance" not in text.lower():
        findings.append(f"owner-html-fixture: {OWNER_HTML} carries no provenance marker")
    if "source" not in text.lower():
        findings.append(f"owner-html-fixture: {OWNER_HTML} records no source URL")
    fixture = claim.get("fixture")
    if not isinstance(fixture, str) or not (root / fixture).exists():
        findings.append(f"owner-html-fixture: deterministic fixture missing: {fixture!r}")
    screenshots = claim.get("screenshots")
    if not isinstance(screenshots, dict):
        return [*findings, "owner-html-fixture: screenshots matrix missing"]
    for axis in SCREENSHOT_MATRIX:
        record = screenshots.get(axis)
        if record is None:
            findings.append(f"owner-html-fixture: screenshot matrix missing {axis!r}")
        else:
            findings.extend(
                _record_findings(
                    f"owner-html-fixture[{axis}]", record, root, require_artifacts=True
                )
            )
    return findings


def _journeys_findings(claim: dict[str, Any], root: Path) -> list[str]:
    journeys = claim.get("journeys")
    if not isinstance(journeys, dict):
        return ["browser-journeys: journeys map missing"]
    findings: list[str] = []
    for name in JOURNEYS:
        entry = journeys.get(name)
        if not isinstance(entry, dict):
            findings.append(f"browser-journeys: journey {name!r} has no evidence entry")
            continue
        spec = entry.get("spec")
        if not isinstance(spec, str) or not spec.endswith(".spec.ts"):
            findings.append(f"browser-journeys[{name}]: spec must be a .spec.ts path")
        elif not spec.startswith(E2E_DIR) or not (root / spec).exists():
            findings.append(f"browser-journeys[{name}]: spec not found under {E2E_DIR}: {spec!r}")
        findings.extend(
            _record_findings(
                f"browser-journeys[{name}]", entry.get("evidence"), root, browser_journey=True
            )
        )
    return findings


def _conformance_findings(claim: dict[str, Any], root: Path) -> list[str]:
    scenarios = claim.get("scenarios")
    if not isinstance(scenarios, dict):
        return ["composition-conformance: scenarios map missing"]
    findings: list[str] = []
    for name in SCENARIOS:
        entry = scenarios.get(name)
        if not isinstance(entry, dict):
            findings.append(f"composition-conformance: scenario {name!r} has no test entry")
            continue
        test = entry.get("test")
        if not isinstance(test, str) or not (root / test).exists():
            findings.append(f"composition-conformance[{name}]: test path missing: {test!r}")
        elif not (test.startswith("packages/") or test.startswith("tests/")):
            findings.append(
                f"composition-conformance[{name}]: test must live in the suite: {test!r}"
            )
        findings.extend(
            _record_findings(f"composition-conformance[{name}]", entry.get("evidence"), root)
        )
    controls = claim.get("negative_controls")
    if not isinstance(controls, list) or not controls:
        return [*findings, "composition-conformance: negative_controls list missing"]
    for index, control in enumerate(controls):
        findings.extend(
            _record_findings(f"composition-conformance[control {index}]", control, root)
        )
    return findings


def _git_ok(root: Path, *args: str) -> bool:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True).returncode == 0


def _linked_commit_findings(commits: list[Any], root: Path) -> list[str]:
    """Each linked commit must resolve to a real commit in this tree's history.

    A well-formed 40-hex string proves nothing: a typo'd, deleted or never
    created SHA (forty zeroes included) must fail the closure claim, not
    silently substantiate the migration evidence.
    """

    findings: list[str] = []
    for sha in commits:
        if not isinstance(sha, str) or not _SHA.match(sha):
            findings.append(f"migration-inventory: linked commit is not a full sha: {sha!r}")
        elif not _git_ok(root, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"):
            findings.append(
                f"migration-inventory: linked commit does not resolve to a commit: {sha!r}"
            )
        elif not _git_ok(root, "merge-base", "--is-ancestor", sha, "HEAD"):
            findings.append(
                f"migration-inventory: linked commit is not reachable from this tree's history:"
                f" {sha!r}"
            )
    return findings


def _migration_findings(claim: dict[str, Any], root: Path) -> list[str]:
    findings: list[str] = []
    inventory = claim.get("inventory")
    if not isinstance(inventory, str) or not (root / inventory).exists():
        findings.append(f"migration-inventory: inventory document missing: {inventory!r}")
    commits = claim.get("linked_commits")
    if not isinstance(commits, list) or not commits:
        findings.append("migration-inventory: linked_commits missing")
    else:
        findings.extend(_linked_commit_findings(commits, root))
    if not claim.get("ac_links"):
        findings.append("migration-inventory: ac_links (merged commit/AC/test paths) missing")
    gates = claim.get("preserved_gates")
    if not isinstance(gates, list) or not gates:
        findings.append("migration-inventory: preserved_gates (M1/M2 gates) missing")
    else:
        for gate in gates:
            if not isinstance(gate, str) or not (root / gate).exists():
                findings.append(f"migration-inventory: preserved gate missing: {gate!r}")
    return findings


def validate(ledger: dict[str, Any], root: Path) -> list[str]:
    """Return the findings that block a closure claim ([] = gate passes)."""
    if not ledger["exit_ready"]:
        return []
    claims = ledger.get("claims")
    if not isinstance(claims, dict):
        return ["exit_ready=true but claims object missing"]
    findings: list[str] = []
    for required in REQUIRED_CLAIMS:
        if required not in claims:
            findings.append(f"exit claim missing required acceptance claim: {required!r}")
        elif not isinstance(claims[required], dict):
            findings.append(f"exit claim {required!r} must be an object")
    _CHECKS = {
        "nav-gate": _nav_findings,
        "owner-html-fixture": _owner_html_findings,
        "browser-journeys": _journeys_findings,
        "composition-conformance": _conformance_findings,
        "migration-inventory": _migration_findings,
    }
    for name, check in _CHECKS.items():
        claim = claims.get(name)
        if isinstance(claim, dict):
            findings.extend(check(claim, root))
    findings.extend(_record_findings("uat", claims.get("uat"), root, require_artifacts=True))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ledger", type=Path, default=LEDGER, help="evidence ledger path")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    args = parser.parse_args(argv)

    try:
        ledger = load_ledger(args.ledger)
    except GateError as exc:
        print(f"FAIL: {exc}")
        return 1

    if not ledger["exit_ready"]:
        print("M3-E conformance exit (#2557): NOT exit-ready — issue must remain open.")
        waiting = ledger.get("waiting_on", [])
        if not isinstance(waiting, list):
            print("FAIL: waiting_on must be a list")
            return 1
        for entry in waiting:
            if not isinstance(entry, dict) or "ac" not in entry or "issue" not in entry:
                print("FAIL: each waiting_on entry needs 'ac' and 'issue'")
                return 1
            print(f"  waiting: {entry['ac']} -> #{entry['issue']}: {entry.get('note', '')}")
        print(
            "  flipping exit_ready=true requires admissible production evidence for:"
            f" {', '.join(REQUIRED_CLAIMS)}"
        )
        return 0

    findings = validate(ledger, args.root)
    if findings:
        print(f"M3-E conformance exit (#2557): CLOSURE CLAIM REJECTED ({len(findings)} findings):")
        for finding in findings:
            print(f"  - {finding}")
        return 1
    print("M3-E conformance exit (#2557): closure claim substantiated by real evidence.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
