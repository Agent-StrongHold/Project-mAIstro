"""#344: the JavaScript dependency gate fails closed, and the inventory is real.

The gate (``scripts/js_dependency_gate.py``) is the single verdict for the JS
supply chain, the role ``pip_audit_gate.py`` plays for Python. These tests pin
its fail-closed properties — the issue's acceptance, not incidental behavior:

* a package.json or lockfile the gate does not know about fails CI (adding a
  workspace without coverage is non-passing);
* a registered surface without a lockfile fails;
* lock drift, non-https or integrity-less resolutions, unapproved licenses,
  typosquat shapes, and unreviewed install scripts fail;
* a missing or unparseable scanner report is exit 3 (unavailable scanner is
  non-passing), never a silent pass;
* a failed GuardDog scan attempt is retried a bounded number of times before
  it is recorded (a transient slow scan must not fail a merge queue on its
  own), and exhausted retries still record the last error;
* every exception is owned (a reason), expiring (an ISO date the gate checks),
  and version-specific (a version list the gate binds through the lockfiles);
* the real repo's inventory is complete, Dependabot covers every surface, and
  the builds reconcile to the audited lockfiles (``npm ci``, never
  ``npm install``).
"""

from __future__ import annotations

import importlib.util
import json
import runpy
import sys
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
GATE_SCRIPT = ROOT / "scripts" / "js_dependency_gate.py"
SCAN_SCRIPT = ROOT / "scripts" / "js_guarddog_scan.py"
GUARDDOG_FIXTURES = ROOT / "tests" / "fixtures" / "guarddog"
DEPENDABOT = ROOT / ".github" / "dependabot.yml"
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
SECURITY_WORKFLOW = ROOT / ".github" / "workflows" / "security.yml"
HIVE_DOCKERFILE = ROOT / "packages" / "hive-conductor" / "Dockerfile"


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate() -> Any:
    return _load("_js_dependency_gate", GATE_SCRIPT)


@pytest.fixture(scope="module")
def scanner() -> Any:
    return _load("_js_guarddog_scan", SCAN_SCRIPT)


def _lock_entry(**kwargs: Any) -> dict[str, Any]:
    return {
        "version": "1.0.0",
        "resolved": "https://registry.npmjs.org/x/-/x-1.0.0.tgz",
        "integrity": "sha512-" + "a" * 64,
        **kwargs,
    }


class TestTyposquatPolicy:
    def test_near_miss_of_popular_package_is_flagged(self, gate: Any) -> None:
        assert gate.typosquat_hits("reqeust") == ["request"]
        assert gate.typosquat_hits("reactt") == ["react"]

    def test_popular_and_legitimate_names_pass(self, gate: Any) -> None:
        assert gate.typosquat_hits("react") == []
        assert gate.typosquat_hits("react-dom") == []
        assert gate.typosquat_hits("source-map-js") == []
        assert gate.typosquat_hits("zod") == []  # short names: distance is noise

    def test_scoped_packages_are_exempt(self, gate: Any) -> None:
        assert gate.typosquat_hits("@evil/reqeust") == []

    def test_real_trees_have_no_typosquat_shapes(self, gate: Any) -> None:
        for surface in gate.SURFACES:
            lock = json.loads((ROOT / surface / "package-lock.json").read_text(encoding="utf-8"))
            assert gate.check_typosquats(surface, lock) == []


class TestLocalPolicies:
    def test_provenance_requires_https_and_sha512(self, gate: Any) -> None:
        lock = {
            "packages": {
                "": {},
                "node_modules/good": _lock_entry(),
                "node_modules/no-resolved": _lock_entry(resolved=None),
                "node_modules/no-integrity": {"version": "1", "resolved": "https://r/x"},
                "node_modules/neither": {"version": "1"},
                "node_modules/http": _lock_entry(resolved="http://r/x"),
                "node_modules/weak-hash": _lock_entry(integrity="sha1-abc"),
                "node_modules/link": {"link": True},
            }
        }
        findings = gate.check_provenance("s", lock)
        # "neither" is flagged twice: once for the missing URL, once for the hash
        assert len(findings) == 6
        assert any("no-resolved" in f for f in findings)
        assert any("no-integrity" in f for f in findings)
        assert sum("neither" in f for f in findings) == 2
        assert any("http" in f for f in findings)
        assert any("weak-hash" in f for f in findings)

    def test_license_policy(self, gate: Any, monkeypatch: pytest.MonkeyPatch) -> None:
        lock = {
            "packages": {
                "": {},
                "node_modules/mit": _lock_entry(license="MIT"),
                "node_modules/gpl": _lock_entry(license="GPL-3.0"),
                "node_modules/unlicensed": _lock_entry(license="UNLICENSED"),
                "node_modules/quiet": _lock_entry(),  # no data: counted, not failed
            }
        }
        findings, missing = gate.check_licenses("s", lock)
        assert {f.split("'")[1] for f in findings} == {"gpl", "unlicensed"}
        assert missing == 1

        gate.LICENSE_EXCEPTIONS[("gpl", "GPL-3.0")] = gate.Exception(
            reason="triaged", expires="2999-01-01"
        )
        try:
            findings, _ = gate.check_licenses("s", lock)
            assert {f.split("'")[1] for f in findings} == {"unlicensed"}
        finally:
            del gate.LICENSE_EXCEPTIONS[("gpl", "GPL-3.0")]

    def test_expired_license_exception_fails(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate.LICENSE_EXCEPTIONS[("gpl", "GPL-3.0")] = gate.Exception(
            reason="stale", expires="2000-01-01"
        )
        try:
            lock = {"packages": {"": {}, "node_modules/gpl": _lock_entry(license="GPL-3.0")}}
            findings, _ = gate.check_licenses("s", lock)
            assert findings
        finally:
            del gate.LICENSE_EXCEPTIONS[("gpl", "GPL-3.0")]

    def test_lock_drift_in_every_direction(self, gate: Any) -> None:
        package_json = {
            "dependencies": {"kept": "^1.0.0", "changed": "^1.0.0"},
            "devDependencies": {"dropped": "^2.0.0"},
        }
        lock = {
            "packages": {
                "": {
                    "dependencies": {"kept": "^1.0.0", "changed": "^2.0.0", "extra": "^3.0.0"},
                }
            }
        }
        findings = gate.check_lock_drift("s", package_json, lock)
        assert any("changed" in f and "drifted" in f for f in findings)
        assert any("dropped" in f and "not in the lockfile" in f for f in findings)
        assert any("extra" in f and "does not declare" in f for f in findings)

    def test_install_script_review_is_version_specific(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            gate,
            "INSTALL_SCRIPT_EXCEPTIONS",
            {
                "tool": gate.Exception(
                    reason="reviewed", expires="2999-01-01", versions=("1.0.0",)
                ),
            },
        )
        reviewed = {
            "packages": {
                "": {},
                "node_modules/tool": _lock_entry(version="1.0.0", hasInstallScript=True),
            }
        }
        assert gate.check_install_scripts("s", reviewed) == []

        drifted = {
            "packages": {
                "": {},
                "node_modules/tool": _lock_entry(version="9.9.9", hasInstallScript=True),
            }
        }
        findings = gate.check_install_scripts("s", drifted)
        assert any("new version needs a new review" in f for f in findings)

        unknown = {
            "packages": {"": {}, "node_modules/stranger": _lock_entry(hasInstallScript=True)}
        }
        assert gate.check_install_scripts("s", unknown)


class TestScannerReports:
    def _audit(
        self,
        name: str = "pkg",
        advisory: str = "GHSA-x",
        via_url: str = "https://osv.dev/vulnerability/GHSA-x",
    ) -> dict[str, Any]:
        return {
            "vulnerabilities": {
                name: {
                    "severity": "high",
                    "via": [{"name": name, "url": via_url, "severity": "high"}],
                }
            }
        }

    def test_advisory_without_exception_fails(self, gate: Any) -> None:
        findings = gate.check_audit_report("s", self._audit(), {"pkg": {"1.0.0"}})
        assert findings and "no exception" in findings[0]

    def test_excepted_advisory_passes_and_version_binds(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate.VULNERABILITY_EXCEPTIONS[("pkg", "GHSA-x")] = gate.Exception(
            reason="triaged", expires="2999-01-01", versions=("1.0.0",)
        )
        try:
            assert gate.check_audit_report("s", self._audit(), {"pkg": {"1.0.0"}}) == []
            findings = gate.check_audit_report("s", self._audit(), {"pkg": {"2.0.0"}})
            assert findings and "new version is a new finding" in findings[0]
        finally:
            del gate.VULNERABILITY_EXCEPTIONS[("pkg", "GHSA-x")]

    def test_via_chain_entries_are_not_separate_findings(self, gate: Any) -> None:
        report = {
            "vulnerabilities": {
                "downstream": {
                    "severity": "moderate",
                    "via": ["root-cause-pkg"],
                }
            }
        }
        assert gate.check_audit_report("s", report, {}) == []

    def test_guarddog_threat_rules_fail_and_capabilities_do_not(self, gate: Any) -> None:
        report = {
            "benign": {"results": {"capability-network-outbound": [{"message": "x"}]}},
            "suspect": {"results": {"typosquatting": [{"message": "x"}]}},
        }
        findings = gate.check_guarddog_report("s", report, {"suspect": {"1.0.0"}})
        assert len(findings) == 1 and "suspect" in findings[0]

    def test_guarddog_unusable_scan_is_never_a_pass(self, gate: Any) -> None:
        report = {"broken": None, "errored": {"errors": {"scan": "download failed"}}}
        findings = gate.check_guarddog_report("s", report, {})
        assert len(findings) == 2
        assert any("no usable scan" in f for f in findings)
        assert any("could not scan" in f for f in findings)

    def test_whois_rule_timeout_does_not_fail_the_gate(self, gate: Any) -> None:
        """A timed-out maintainer-domain WHOIS lookup is not a supply-chain verdict."""
        report = {
            "react": {
                "errors": {
                    "unclaimed_maintainer_email_domain": (
                        "failed to run rule unclaimed_maintainer_email_domain: timed out"
                    ),
                    "potentially_compromised_email_domain": (
                        "failed to run rule potentially_compromised_email_domain: timed out"
                    ),
                },
                "results": {},
            }
        }
        assert gate.check_guarddog_report("s", report, {"react": {"19.0.0"}}) == []

    def test_other_guarddog_rule_errors_still_fail_the_gate(self, gate: Any) -> None:
        report = {
            "react": {
                "errors": {
                    "repository_integrity_mismatch": (
                        "failed to run rule repository_integrity_mismatch: timed out"
                    )
                }
            }
        }
        findings = gate.check_guarddog_report("s", report, {"react": {"19.0.0"}})
        assert len(findings) == 1 and "could not scan" in findings[0]

    def test_whois_timeout_does_not_hide_a_real_finding(self, gate: Any) -> None:
        report = {
            "suspect": {
                "errors": {
                    "unclaimed_maintainer_email_domain": (
                        "failed to run rule unclaimed_maintainer_email_domain: timed out"
                    )
                },
                "results": {"typosquatting": [{"message": "x"}]},
            }
        }
        findings = gate.check_guarddog_report("s", report, {"suspect": {"1.0.0"}})
        assert len(findings) == 1 and "typosquatting" in findings[0]

    def test_guarddog_exception_version_binds(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate.GUARDDOG_EXCEPTIONS[("pkg", "typosquatting")] = gate.Exception(
            reason="triaged", expires="2999-01-01", versions=("1.0.0",)
        )
        report = {"pkg": {"results": {"typosquatting": [{"message": "x"}]}}}
        try:
            assert gate.check_guarddog_report("s", report, {"pkg": {"1.0.0"}}) == []
            findings = gate.check_guarddog_report("s", report, {"pkg": {"2.0.0"}})
            assert findings and "new version is a new finding" in findings[0]
        finally:
            del gate.GUARDDOG_EXCEPTIONS[("pkg", "typosquatting")]


class TestExceptionsAreOwnedExpiringAndVersionSpecific:
    """The AC's exception contract, held structurally over every ledger."""

    @pytest.mark.parametrize(
        "ledger_name",
        [
            "VULNERABILITY_EXCEPTIONS",
            "GUARDDOG_EXCEPTIONS",
            "LICENSE_EXCEPTIONS",
        ],
    )
    def test_every_exception_expires_and_says_why(self, gate: Any, ledger_name: str) -> None:
        for key, exception in getattr(gate, ledger_name).items():
            assert exception.reason.strip(), f"{ledger_name}[{key}] has no reason"
            # A parsable ISO date, in the future: expiry is the re-review cadence.
            year = int(exception.expires[:4])
            assert 2026 <= year <= 2100, (
                f"{ledger_name}[{key}] expiry {exception.expires} is not sane"
            )

    def test_install_script_exceptions_carry_versions(self, gate: Any) -> None:
        for name, exception in gate.INSTALL_SCRIPT_EXCEPTIONS.items():
            assert exception.versions, (
                f"install-script exception for {name} is not version-specific"
            )


class TestLicenseExceptionsBindToRealLockfiles:
    """LICENSE_EXCEPTIONS versions are the versions the triage reviewed, and
    the lockfiles are where "installed" is defined — so the ledger and the
    real lockfiles must agree in both directions (#2445's repair made this
    ledger non-empty for the first time, which is what needs pinning).

    Forward: every real-lockfile (package, license) pair an exception covers
    must list its INSTALLED version — an exception keyed without the version
    actually present would approve a version nobody triaged.
    Backward: every reviewed version in the ledger must still be locked in
    some real surface — a version no lockfile installs is a stale row whose
    stated rationale no longer describes the tree.
    """

    def _declared_license_versions(self, gate: Any) -> dict[tuple[str, str], set[str]]:
        """(package, declared license) -> versions actually locked, all surfaces."""
        declared: dict[tuple[str, str], set[str]] = {}
        for surface in gate.SURFACES:
            lock = json.loads((ROOT / surface / "package-lock.json").read_text(encoding="utf-8"))
            for key, entry in (lock.get("packages") or {}).items():
                if not key or not isinstance(entry, dict) or entry.get("link"):
                    continue
                license_value = entry.get("license")
                if not license_value:
                    continue
                declared.setdefault((gate._entry_name(key), license_value), set()).add(
                    entry["version"]
                )
        return declared

    def test_excepted_license_pairs_list_the_installed_versions(self, gate: Any) -> None:
        declared = self._declared_license_versions(gate)
        checked = 0
        for (name, license_value), versions in declared.items():
            if license_value in gate.APPROVED_LICENSES:
                continue
            exception = gate.LICENSE_EXCEPTIONS.get((name, license_value))
            if exception is None:
                continue  # unapproved and unexcepted: check_licenses fails it
            installed = versions
            reviewed = set(exception.versions)
            assert installed <= reviewed, (
                f"LICENSE_EXCEPTIONS[({name!r}, {license_value!r})] reviews "
                f"{sorted(reviewed)} but lockfiles install {sorted(installed)}; "
                "a newly installed version is a version nobody triaged"
            )
            checked += 1
        # The fixture the repair added must keep this test meaningful: if the
        # MPL-2.0 rows ever vanish (e.g. npm stops recording licenses), the
        # assertion above loops over nothing and this pin must fail instead.
        assert any(
            name == "axe-core" and license_value == "MPL-2.0" for name, license_value in declared
        ), "the axe-core MPL-2.0 lockfile rows this ledger triages are gone"
        assert checked >= 2, (
            "no real lockfile row is both unapproved and excepted — the "
            "forward direction exercised nothing"
        )

    def test_every_reviewed_version_is_actually_locked_somewhere(self, gate: Any) -> None:
        declared = self._declared_license_versions(gate)
        for (name, license_value), exception in gate.LICENSE_EXCEPTIONS.items():
            assert exception.versions, f"license exception for {name!r} is not version-specific"
            locked = declared.get((name, license_value), set())
            stale = set(exception.versions) - locked
            assert not stale, (
                f"LICENSE_EXCEPTIONS[({name!r}, {license_value!r})] reviews "
                f"{sorted(stale)} but no lockfile installs those versions; "
                "the row's rationale no longer describes the tree"
            )


class TestVitestGuarddogExceptionBindsToRealLockfiles:
    """#2692's regression: a dependabot patch bump of vitest drifted past the
    reviewed versions in GUARDDOG_EXCEPTIONS and turned the JS supply-chain
    gate red ("a new version is a new finding"). The threat-filesystem-read
    rule fires deterministically on vitest's dist literals on every release,
    so the standing exception must cover every version the real lockfiles
    install — the same forward binding the license ledger already has.

    Scoped to vitest on purpose: other GuardDog exceptions are conditional
    (e.g. vite's risky_new_dependency only fires on vite@7's optional chain),
    so a blanket forward binding over the whole ledger would be wrong.
    """

    def test_vitest_filesystem_read_exception_covers_locked_versions(self, gate: Any) -> None:
        locked: set[str] = set()
        for surface in gate.SURFACES:
            lock = json.loads((ROOT / surface / "package-lock.json").read_text(encoding="utf-8"))
            entry = (lock.get("packages") or {}).get("node_modules/vitest")
            if isinstance(entry, dict) and entry.get("version"):
                locked.add(entry["version"])
        # If vitest ever leaves every surface, this pin must fail rather than
        # silently exercise nothing (the license ledger's degenerate-path rule).
        assert locked, "vitest is no longer locked on any surface — re-scope this pin"
        exception = gate.GUARDDOG_EXCEPTIONS[("vitest", "threat-filesystem-read")]
        reviewed = set(exception.versions)
        assert locked <= reviewed, (
            f"GUARDDOG_EXCEPTIONS[('vitest', 'threat-filesystem-read')] reviews "
            f"{sorted(reviewed)} but lockfiles install {sorted(locked)}; "
            "a newly locked version is a version nobody triaged"
        )


class TestGuardDogExceptionsBindToScanEvidence:
    """GUARDDOG_EXCEPTIONS versions must be versions a scan actually measured.

    #2696 is the regression this pins: the vite 8.3.8 -> 8.4.0 bump turned the
    JS supply-chain job red on six ``vite`` rows whose ``versions`` tuples still
    listed only pre-bump releases. The gate's binding is right — a new version
    is a new finding — but the ledger is a hand-written list and nothing local
    proved the re-review had happened: only CI, running a live GuardDog scan,
    could tell whether the versions a row lists are versions the rule fires on.
    Now the review that extends a tuple ships with the report it was read out
    of: ``tests/fixtures/guarddog/`` holds verbatim GuardDog 3.2.0 reports (the
    ephemeral download path redacted) for each recorded version, and these node
    IDs replay the gate over them offline.

    #2692 is the same failure in the same ledger — vitest 5.1.1 -> 5.1.2 in
    ``packages/maistro-canvas/frontend`` went red on the
    ``("vitest", "threat-filesystem-read")`` row — so its 5.1.1/5.1.2 pair joins
    the table and these checks run per recorded package, not for vite alone.

    * the recorded newest scan, replayed at the version the real lockfile now
      resolves, produces no finding (CI's exact failing check, made local);
    * every threat rule that fired on a recorded version is approved by a row
      listing that version, and for the bumped version the approval set equals
      the fired set — a bump may not be papered over by widening rows whose
      rule never fired (``threat-runtime-environment-read`` and
      ``risky_new_dependency`` do not fire on vite 8.4.0, and no second rule
      fires on vitest 5.1.2, so neither row may list it);
    * the bumped version fires no threat rule the reviewed version did not, at
      the same hit counts, so a ``versions`` extension acknowledges the same
      heuristic shape rather than new behavior;
    * the table and the committed reports agree in both directions, so evidence
      cannot be dropped while the assertions keep passing;
    * the binding bites: replaying the recorded scan against a ledger without
      the bumped version yields CI's finding, proving these node IDs are red
      against the regression they name;
    * no row may name a package no tracked surface installs (ledger rot).
    """

    #: Versions with a committed GuardDog report: what the tree resolved before
    #: the bump and what it resolves now (oldest first).
    RECORDED: ClassVar[dict[str, tuple[str, ...]]] = {
        "vite": ("8.3.8", "8.4.0"),  # #2696, packages/hive-conductor/frontend
        "vitest": ("5.1.1", "5.1.2"),  # #2692, packages/maistro-canvas/frontend
    }

    #: Surface whose lockfile resolves the recorded package's newest version.
    RECORDED_SURFACE: ClassVar[dict[str, str]] = {
        "vite": "packages/hive-conductor/frontend",
        "vitest": "packages/maistro-canvas/frontend",
    }

    def _scan(self, package: str, version: str) -> dict[str, Any]:
        """The merged per-surface report shape CI hands the gate, one package."""
        report = json.loads(
            (GUARDDOG_FIXTURES / f"{package}-{version}.json").read_text(encoding="utf-8")
        )
        assert set(report) == {package}, f"{package}-{version}.json is not a {package!r} report"
        scan = report[package]
        assert scan["package_version"] == version, "the fixture does not match its file name"
        assert not scan.get("errors"), f"the recorded {version} scan is unusable"
        return scan

    def _fired_threat_hits(self, package: str, version: str) -> dict[str, int]:
        """threat-* rules that fired in the recorded report, with hit counts.

        ``capability-*`` rules are descriptive (the gate never fails on them),
        so they are excluded exactly as ``check_guarddog_report`` excludes them.
        """
        return {
            rule: len(hits)
            for rule, hits in self._scan(package, version)["results"].items()
            if rule.startswith("threat-") and hits
        }

    def _approved_rules(self, gate: Any, package: str, version: str) -> set[str]:
        return {
            rule
            for (pkg, rule), exception in gate.GUARDDOG_EXCEPTIONS.items()
            if pkg == package and version in exception.versions
        }

    def test_recorded_bump_replays_clean_through_the_gate(self, gate: Any) -> None:
        """Re-run CI's failing check in-process against the committed scan."""
        for package, versions in self.RECORDED.items():
            surface = self.RECORDED_SURFACE[package]
            current = versions[-1]
            lock = json.loads((ROOT / surface / "package-lock.json").read_text(encoding="utf-8"))
            locked = gate._locked_versions(lock).get(package, set())
            assert locked == {current}, (
                f"{surface} resolves {package} {sorted(locked)}: the committed GuardDog "
                "evidence no longer describes the lockfile this test pins"
            )
            findings = gate.check_guarddog_report(
                surface, {package: self._scan(package, current)}, {package: locked}
            )
            assert findings == [], f"{package}@{current}: {findings}"

    def test_every_recorded_firing_is_approved_by_a_row_listing_that_version(
        self, gate: Any
    ) -> None:
        for package, versions in self.RECORDED.items():
            for version in versions:
                fired = set(self._fired_threat_hits(package, version))
                assert fired, f"the recorded {package}@{version} report fired no threat rule at all"
                unapproved = fired - self._approved_rules(gate, package, version)
                assert not unapproved, (
                    f"{package}@{version} fires {sorted(unapproved)} with no GuardDog "
                    "exception listing that version — the same finding CI reports"
                )

    def test_bump_widens_no_row_without_evidence(self, gate: Any) -> None:
        """For the version under review, approval and evidence must be equal."""
        for package, versions in self.RECORDED.items():
            current = versions[-1]
            fired = set(self._fired_threat_hits(package, current))
            approved = self._approved_rules(gate, package, current)
            assert approved == fired, (
                f"GUARDDOG_EXCEPTIONS lists {current} for {sorted(approved - fired)}, which "
                f"the recorded {package}@{current} scan does not fire, and omits "
                f"{sorted(fired - approved)}, which it does"
            )

    def test_bump_adds_no_new_threat_shape(self) -> None:
        """The reviewed shape is unchanged: same rules, same hit counts."""
        for package, versions in self.RECORDED.items():
            assert len(versions) == 2, f"{package}: expected one reviewed/one bumped version"
            before, after = versions[0], versions[-1]
            fired_before = self._fired_threat_hits(package, before)
            fired_after = self._fired_threat_hits(package, after)
            assert fired_after == fired_before, (
                f"{package}@{after} does not fire the same threat rules with the same hit "
                f"counts as the reviewed {before}: {fired_before} != {fired_after} — a changed "
                "shape is a new finding needing its own rationale, not a version append"
            )

    def test_table_and_committed_reports_agree(self) -> None:
        """Evidence cannot be dropped or orphaned: the table and the files match.

        Without this, deleting ``vitest-5.1.2.json`` while leaving the table
        entry would make every assertion above loop over a missing file — or,
        worse if the table were trimmed too, silently exercise nothing.
        """
        on_disk: dict[str, set[str]] = {}
        for path in sorted(GUARDDOG_FIXTURES.glob("*.json")):
            package, version = path.stem.rsplit("-", 1)
            on_disk.setdefault(package, set()).add(version)
            assert self._scan(package, version)["package"] == package
        expected = {package: set(versions) for package, versions in self.RECORDED.items()}
        assert on_disk == expected, (
            f"tests/fixtures/guarddog/ holds {on_disk} but the evidence table records "
            f"{expected}: every version appended to a GUARDDOG_EXCEPTIONS row ships its "
            "scan, and no committed scan goes unclaimed"
        )

    def test_version_append_without_evidence_is_a_finding(
        self, gate: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The binding bites: this is #2692's red gate, reproduced from the ledger.

        Replaying the committed vitest@5.1.2 scan against the row as it stood
        before the repair (no ``5.1.2``) must produce CI's exact finding, so a
        passing suite here means the append was measured and not guessed.
        """
        key = ("vitest", "threat-filesystem-read")
        reviewed = gate.GUARDDOG_EXCEPTIONS[key]
        monkeypatch.setitem(
            gate.GUARDDOG_EXCEPTIONS,
            key,
            gate.Exception(
                reason=reviewed.reason,
                expires=reviewed.expires,
                versions=tuple(v for v in reviewed.versions if v != "5.1.2"),
            ),
        )
        findings = gate.check_guarddog_report(
            self.RECORDED_SURFACE["vitest"],
            {"vitest": self._scan("vitest", "5.1.2")},
            {"vitest": {"5.1.2"}},
        )
        assert len(findings) == 1, findings
        assert "a new version is a new finding" in findings[0], findings[0]
        assert "'5.1.2'" in findings[0], findings[0]

    def test_no_row_names_a_package_no_surface_installs(self, gate: Any) -> None:
        installed: set[str] = set()
        for surface in gate.SURFACES:
            lock = json.loads((ROOT / surface / "package-lock.json").read_text(encoding="utf-8"))
            installed |= set(gate._locked_versions(lock))
        stale = sorted({package for package, _rule in gate.GUARDDOG_EXCEPTIONS} - installed)
        assert not stale, (
            f"GUARDDOG_EXCEPTIONS still triages {stale}, which no tracked lockfile "
            "installs: a row nobody scans is a rationale nobody re-reads"
        )


class TestFailClosed:
    def _surface_tree(self, tmp_path: Path, *, with_lockfile: bool = True) -> Path:
        surface = tmp_path / "packages" / "demo" / "frontend"
        surface.mkdir(parents=True)
        (surface / "package.json").write_text(
            json.dumps({"name": "demo", "dependencies": {"react": "^19.0.0"}}),
            encoding="utf-8",
        )
        if with_lockfile:
            (surface / "package-lock.json").write_text(
                json.dumps(
                    {
                        "lockfileVersion": 3,
                        "packages": {
                            "": {"dependencies": {"react": "^19.0.0"}},
                            "node_modules/react": _lock_entry(version="19.0.0", license="MIT"),
                        },
                    }
                ),
                encoding="utf-8",
            )
        return tmp_path

    def test_unclassified_surface_fails_closed(self, gate: Any, tmp_path: Path) -> None:
        self._surface_tree(tmp_path)
        findings = gate.check_inventory(tmp_path)
        assert any("unclassified dependency surface" in f for f in findings)

    def test_missing_lockfile_fails_closed(
        self, gate: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._surface_tree(tmp_path, with_lockfile=False)
        monkeypatch.setattr(
            gate,
            "SURFACES",
            {
                "packages/demo/frontend": gate.Surface(
                    "packages/demo/frontend", True, "test surface"
                ),
            },
        )
        findings = gate.check_inventory(tmp_path)
        assert any("has no lockfile" in f for f in findings)

    def test_missing_scanner_reports_exit_3(
        self,
        gate: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        self._surface_tree(tmp_path)
        monkeypatch.setattr(
            gate,
            "SURFACES",
            {
                "packages/demo/frontend": gate.Surface(
                    "packages/demo/frontend", True, "test surface"
                ),
            },
        )
        code = gate.main(["--root", str(tmp_path)])
        assert code == 3
        assert "no npm audit report" in capsys.readouterr().out

    def test_unparseable_report_exits_3(
        self,
        gate: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        root = self._surface_tree(tmp_path)
        monkeypatch.setattr(
            gate,
            "SURFACES",
            {
                "packages/demo/frontend": gate.Surface(
                    "packages/demo/frontend", True, "test surface"
                ),
            },
        )
        report = root / "audit.json"
        report.write_text("{not json", encoding="utf-8")
        code = gate.main(
            [
                "--root",
                str(root),
                "--audit-report",
                f"packages/demo/frontend={report}",
            ]
        )
        assert code == 3
        assert "not usable" in capsys.readouterr().out

    def test_clean_surface_with_clean_reports_passes(
        self,
        gate: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        root = self._surface_tree(tmp_path)
        monkeypatch.setattr(
            gate,
            "SURFACES",
            {
                "packages/demo/frontend": gate.Surface(
                    "packages/demo/frontend", True, "test surface"
                ),
            },
        )
        audit = root / "audit.json"
        audit.write_text(json.dumps({"vulnerabilities": {}}), encoding="utf-8")
        guarddog = root / "guarddog.json"
        guarddog.write_text(json.dumps({"react": {"results": {}}}), encoding="utf-8")
        code = gate.main(
            [
                "--root",
                str(root),
                "--audit-report",
                f"packages/demo/frontend={audit}",
                "--guarddog-report",
                f"packages/demo/frontend={guarddog}",
            ]
        )
        assert code == 0, capsys.readouterr().out

    def test_unaudited_surface_is_skipped_by_the_gate(
        self,
        gate: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        root = self._surface_tree(tmp_path)
        retired = root / "packages" / "retired" / "frontend"
        retired.mkdir(parents=True)
        (retired / "package.json").write_text(
            json.dumps({"name": "retired", "dependencies": {"react": "^19.0.0"}}),
            encoding="utf-8",
        )
        (retired / "package-lock.json").write_text(
            (root / "packages" / "demo" / "frontend" / "package-lock.json").read_text(
                encoding="utf-8"
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            gate,
            "SURFACES",
            {
                "packages/demo/frontend": gate.Surface(
                    "packages/demo/frontend", True, "test surface"
                ),
                "packages/retired/frontend": gate.Surface(
                    "packages/retired/frontend",
                    True,
                    "retained, not a merge gate",
                    audited=False,
                ),
            },
        )
        audit = root / "audit.json"
        audit.write_text(json.dumps({"vulnerabilities": {}}), encoding="utf-8")
        guarddog = root / "guarddog.json"
        guarddog.write_text(json.dumps({"react": {"results": {}}}), encoding="utf-8")
        code = gate.main(
            [
                "--root",
                str(root),
                "--audit-report",
                f"packages/demo/frontend={audit}",
                "--guarddog-report",
                f"packages/demo/frontend={guarddog}",
            ]
        )
        assert code == 0, capsys.readouterr().out
        assert set(gate.direct_dependencies(root)) == {"packages/demo/frontend"}


class TestTheRealRepo:
    def test_inventory_is_complete(self, gate: Any) -> None:
        assert gate.check_inventory(ROOT) == []

    def test_local_policies_pass_on_every_surface(self, gate: Any) -> None:
        for name in gate.SURFACES:
            directory = ROOT / name
            package_json = json.loads((directory / "package.json").read_text(encoding="utf-8"))
            lock = json.loads((directory / "package-lock.json").read_text(encoding="utf-8"))
            assert gate.check_lock_drift(name, package_json, lock) == []
            assert gate.check_provenance(name, lock) == []
            license_findings, _ = gate.check_licenses(name, lock)
            assert license_findings == []
            assert gate.check_install_scripts(name, lock) == []

    def test_direct_deps_listing_covers_every_surface(self, gate: Any) -> None:
        deps = gate.direct_dependencies(ROOT)
        assert set(deps) == {name for name, surface in gate.SURFACES.items() if surface.audited}
        for surface, direct in deps.items():
            assert direct, f"{surface} lists no direct dependencies"

    def test_dependabot_covers_every_surface(self, gate: Any) -> None:
        config = yaml.safe_load(DEPENDABOT.read_text(encoding="utf-8"))
        npm_dirs = {
            update["directory"]
            for update in config["updates"]
            if update["package-ecosystem"] == "npm"
        }
        audited = {f"/{name}" for name, surface in gate.SURFACES.items() if surface.audited}
        assert npm_dirs == audited, (
            "Dependabot npm entries and the gate's audited surfaces drifted: a "
            "surface without update coverage fails #344's definition of done"
        )
        for update in config["updates"]:
            if update["package-ecosystem"] == "npm":
                assert update.get("groups"), "npm updates must be grouped (rate control)"
                assert "open-pull-requests-limit" in update, "npm updates must be rate-limited"

    def test_builds_reconcile_to_the_audited_lockfiles(self, gate: Any) -> None:
        """`npm ci` (lockfile-exact), never `npm install`, in every build path."""
        ci = CI_WORKFLOW.read_text(encoding="utf-8")
        for surface in gate.SURFACES:
            if not gate.SURFACES[surface].shipped:
                continue
            assert f"working-directory: {surface}" in ci, f"{surface} lost its CI build step"
        assert "npm install" not in ci, (
            "CI must install from the lockfile (npm ci) so build artifacts "
            "reconcile to the audited lockfile"
        )
        dockerfile = HIVE_DOCKERFILE.read_text(encoding="utf-8")
        assert (
            "COPY packages/hive-conductor/frontend/package.json packages/hive-conductor/frontend/package-lock.json"
            in dockerfile
        )
        assert "RUN npm ci" in dockerfile
        assert "npm install" not in dockerfile

    def test_security_workflow_gates_every_surface(self, gate: Any) -> None:
        workflow = yaml.safe_load(SECURITY_WORKFLOW.read_text(encoding="utf-8"))
        job = workflow["jobs"]["js-supply-chain"]
        gate_steps = [
            step for step in job["steps"] if "js_dependency_gate.py" in str(step.get("run", ""))
        ]
        assert gate_steps, "security.yml must run the JS dependency gate"
        all_steps_text = "\n".join(str(step.get("run", "")) for step in job["steps"])
        for name, surface in gate.SURFACES.items():
            if surface.audited:
                assert name in all_steps_text, (
                    f"the js-supply-chain job lost its coverage of {name}"
                )
            else:
                assert name not in all_steps_text, (
                    f"{name} is retained but no longer a JS merge gate"
                )


class TestGuardDogScanDriver:
    def test_failed_scan_is_recorded_never_dropped(
        self, scanner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A package GuardDog cannot scan must surface as an error, not silence."""

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            import subprocess as real_subprocess

            return real_subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        monkeypatch.setattr(scanner.time, "sleep", lambda _s: None)
        written = scanner.scan_direct_dependencies(
            {"packages/demo/frontend": {"react": "19.0.0"}},
            output_dir=tmp_path,
            guarddog="guarddog",
            retry_pause=0.0,
        )
        report = json.loads(written["packages/demo/frontend"].read_text(encoding="utf-8"))
        assert report == {"react": {"errors": {"scan": "boom"}}}

    def test_timed_out_scan_is_recorded_never_dropped(
        self, scanner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A scan that hangs past the timeout is an errors entry, not silence."""

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            raise scanner.subprocess.TimeoutExpired(cmd, 1.5)

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        monkeypatch.setattr(scanner.time, "sleep", lambda _s: None)
        written = scanner.scan_direct_dependencies(
            {"packages/demo/frontend": {"react": "19.0.0"}},
            output_dir=tmp_path,
            guarddog="guarddog",
            timeout=1.5,
            retry_pause=0.0,
        )
        report = json.loads(written["packages/demo/frontend"].read_text(encoding="utf-8"))
        assert report == {"react": {"errors": {"timeout": "scan exceeded 1.5s"}}}

    def test_timed_out_scan_is_retried_and_second_attempt_recovers(
        self, scanner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A transient slow scan retries instead of failing the merge queue.

        CI 2026-12-02 (run 46828134105, job 143278224338) failed on exactly
        one finding: the 'express' GuardDog scan hit the 300s timeout once,
        while the same gate passed on 11 of the 12 surrounding runs. The
        first attempt timing out must not be the verdict when a second run
        completes; a bounded retry absorbs the slow window.
        """
        import subprocess as real_subprocess

        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            calls.append(list(cmd))
            if len(calls) == 1:
                raise scanner.subprocess.TimeoutExpired(cmd, 300.0)
            return real_subprocess.CompletedProcess(
                cmd, 0, stdout='{"results": {"typosquatting": []}}', stderr=""
            )

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        pauses: list[float] = []
        monkeypatch.setattr(scanner.time, "sleep", pauses.append)
        written = scanner.scan_direct_dependencies(
            {"packages/demo/frontend": {"react": "19.0.0"}},
            output_dir=tmp_path,
            guarddog="guarddog",
            timeout=300.0,
        )
        report = json.loads(written["packages/demo/frontend"].read_text(encoding="utf-8"))
        assert report == {"react": {"results": {"typosquatting": []}}}
        assert len(calls) == 2, "the timed-out scan must run exactly one more time"
        assert calls[0] == calls[1], "the retry must re-run the same scan command"
        assert pauses == [scanner.DEFAULT_RETRY_PAUSE_S], (
            "the default pause applies between the two attempts"
        )

    def test_exhausted_retries_record_the_last_error(
        self, scanner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Retry is not leniency: every attempt failing still records an error."""
        import subprocess as real_subprocess

        attempts_seen: list[int] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            attempts_seen.append(len(attempts_seen) + 1)
            return real_subprocess.CompletedProcess(
                cmd, 1, stdout="", stderr=f"boom attempt {attempts_seen[-1]}"
            )

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        monkeypatch.setattr(scanner.time, "sleep", lambda _s: None)
        written = scanner.scan_direct_dependencies(
            {"packages/demo/frontend": {"react": "19.0.0"}},
            output_dir=tmp_path,
            guarddog="guarddog",
            attempts=3,
            retry_pause=0.0,
        )
        report = json.loads(written["packages/demo/frontend"].read_text(encoding="utf-8"))
        assert report == {"react": {"errors": {"scan": "boom attempt 3"}}}, (
            "the last attempt's error is the recorded verdict"
        )
        assert len(attempts_seen) == 3, "exactly `attempts` runs, then stop"

    def test_parseable_scan_report_is_merged_verbatim(
        self, scanner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Exit 0 with JSON stdout: the report lands in the merged file as-is."""

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            import subprocess as real_subprocess

            return real_subprocess.CompletedProcess(
                cmd, 0, stdout='{"results": {"typosquatting": []}}', stderr=""
            )

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        written = scanner.scan_direct_dependencies(
            {"packages/demo/frontend": {"react": "19.0.0"}},
            output_dir=tmp_path,
            guarddog="guarddog",
        )
        report = json.loads(written["packages/demo/frontend"].read_text(encoding="utf-8"))
        assert report == {"react": {"results": {"typosquatting": []}}}

    def test_exit_zero_with_unparseable_stdout_is_an_unavailable_scanner(
        self, scanner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Exit 0 without a parseable report cannot read as a clean scan."""

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            import subprocess as real_subprocess

            return real_subprocess.CompletedProcess(
                cmd, 0, stdout="<html>login page</html>", stderr="   "
            )

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        monkeypatch.setattr(scanner.time, "sleep", lambda _s: None)
        written = scanner.scan_direct_dependencies(
            {"packages/demo/frontend": {"react": "19.0.0"}},
            output_dir=tmp_path,
            guarddog="guarddog",
            retry_pause=0.0,
        )
        report = json.loads(written["packages/demo/frontend"].read_text(encoding="utf-8"))
        assert report == {"react": {"errors": {"scan": "exit 0"}}}

    def test_main_scans_exactly_the_gate_direct_deps_listing(
        self,
        scanner: Any,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """main() consumes the gate's --direct-deps list: one source of truth."""

        scan_cmds: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            import subprocess as real_subprocess

            if cmd[-1] == "--direct-deps":
                return real_subprocess.CompletedProcess(
                    cmd,
                    0,
                    stdout="packages/demo/frontend react 19.0.0\n"
                    "packages/demo/frontend zod 3.23.0\n",
                    stderr="",
                )
            scan_cmds.append(list(cmd))
            return real_subprocess.CompletedProcess(cmd, 0, stdout='{"results": {}}', stderr="")

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        assert scanner.main(["--output-dir", str(tmp_path), "--guarddog", "fake-guarddog"]) == 0
        # Every listed dependency was scanned at its LOCKED version, nothing else.
        assert [(cmd[3], cmd[5]) for cmd in scan_cmds] == [
            ("react", "19.0.0"),
            ("zod", "3.23.0"),
        ]
        assert all(cmd[0] == "fake-guarddog" for cmd in scan_cmds)
        report = json.loads((tmp_path / "packages_demo_frontend.json").read_text(encoding="utf-8"))
        assert report == {"react": {"results": {}}, "zod": {"results": {}}}
        assert capsys.readouterr().out == (
            f"packages/demo/frontend -> {tmp_path / 'packages_demo_frontend.json'}\n"
        )

    def test_main_guard_invokes_the_cli(
        self, scanner: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The __main__ guard sys.exits with main()'s code (runpy, in-process)."""

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            import subprocess as real_subprocess

            if cmd[-1] == "--direct-deps":
                return real_subprocess.CompletedProcess(
                    cmd, 0, stdout="packages/demo/frontend react 19.0.0\n", stderr=""
                )
            return real_subprocess.CompletedProcess(cmd, 0, stdout='{"results": {}}', stderr="")

        monkeypatch.setattr(scanner.subprocess, "run", fake_run)
        monkeypatch.setattr(
            sys,
            "argv",
            [str(SCAN_SCRIPT), "--output-dir", str(tmp_path), "--guarddog", "fake-guarddog"],
        )
        with pytest.raises(SystemExit) as exited:
            runpy.run_path(str(SCAN_SCRIPT), run_name="__main__")
        assert exited.value.code == 0
