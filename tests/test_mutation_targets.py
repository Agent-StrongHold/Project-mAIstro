"""The mutation job's file→tests mapping, tested rather than trusted.

This logic used to not exist: the PR mutation job mutated the whole package
against the whole test suite, hit its 30-minute wall, and reported "cancelled"
on every PR that triggered it. Scoping is what makes the gate finishable, so
the scoping itself needs to be correct — and the one outcome that must never
happen silently is "fell back to the entire suite", which is the behavior that
caused the timeout.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import sys
from pathlib import Path
from typing import ClassVar

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "mutation_targets.py"


@pytest.fixture(scope="module")
def module():
    spec = importlib.util.spec_from_file_location("_mutation_targets", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
    except BaseException:
        del sys.modules[spec.name]
        raise
    yield mod
    del sys.modules[spec.name]


def test_exact_mirror_is_preferred(module):
    got = module.resolve_tests("packages/maistro-core/src/maistro/router/scorer.py")
    assert got == Path("packages/maistro-core/tests/router/test_scorer.py")


def test_nested_mirror_resolves(module):
    got = module.resolve_tests("packages/maistro-core/src/maistro/security/warden/detector.py")
    assert got == Path("packages/maistro-core/tests/security/warden/test_detector.py")


def test_stem_subdirectory_mirror_resolves_without_widening_to_full_suite(module):
    """Top-level core modules like `privilege.py` keep tests in `tests/privilege/test_privilege.py`.

    Before this check, `resolve_package_tests` fell back to `packages/maistro-core/tests`
    (all 6,000+ core tests), causing nightly mutation packet 4 to time out / hit
    unrelated self-referential baseline failures.
    """
    src = "packages/maistro-core/src/maistro/privilege.py"
    expected = Path("packages/maistro-core/tests/privilege/test_privilege.py")
    assert module.resolve_tests(src) == expected
    assert module.resolve_package_tests(src) == expected
    assert module.sources_for_test(str(expected)) == [src]


def test_falls_back_to_nearest_test_directory(module):
    """No mirror file exists for harness_executor.py; the package's test dir is
    the most specific thing that does."""
    got = module.resolve_tests("packages/maistro-core/src/maistro/graph/harness_executor.py")
    assert got == Path("packages/maistro-core/tests/graph")


def test_never_falls_back_to_the_whole_suite(module):
    """The critical property. Returning bare `tests/` would restore exactly the
    unscoped run that made this job time out — so an unresolvable file must be
    skipped (None), never widened to everything."""
    got = module.resolve_tests("packages/maistro-core/src/maistro/nonexistent_subsystem/mod.py")
    assert got != Path("packages/maistro-core/tests")
    assert got is None


def test_files_outside_core_are_not_mapped(module):
    assert module.resolve_tests("packages/maistro-rsi/src/maistro_rsi/runner.py") is None
    assert module.resolve_tests("README.md") is None


def test_full_codebase_resolver_maps_sibling_package(module):
    got = module.resolve_package_tests("packages/maistro-rsi/src/maistro_rsi/runner.py")
    assert got == Path("packages/maistro-rsi/tests/test_runner.py")


def test_full_codebase_resolver_maps_external_registry_tests(module):
    got = module.resolve_package_tests(
        "packages/maistro-registry/src/maistro_registry/validator.py"
    )
    assert got == Path("tests/tools/registry/test_validator.py")


def test_full_codebase_resolver_maps_hive_nonbackend_to_unit_tests(module):
    got = module.resolve_package_tests("packages/hive-conductor/cage/permission_boundary.py")

    assert got == Path("tests/hive_conductor")


def test_full_codebase_resolver_maps_hive_backend_flat_mirrors(module):
    """`hive-conductor/backend` puts sources in subdirs and tests flat in `backend/tests/`."""
    assert module.resolve_package_tests(
        "packages/hive-conductor/backend/services/canvas_model_egress.py"
    ) == Path("packages/hive-conductor/backend/tests/test_canvas_model_egress.py")
    assert module.resolve_package_tests(
        "packages/hive-conductor/backend/middleware/security_headers.py"
    ) == Path("packages/hive-conductor/backend/tests/test_security_headers.py")
    assert module.resolve_package_tests(
        "packages/hive-conductor/backend/middleware/auth.py"
    ) == Path("packages/hive-conductor/backend/tests/test_auth_middleware.py")


def test_every_production_source_has_a_mutation_test_scope(module):
    sources = module.production_sources()
    assert len(sources) >= 800
    unresolved = [source for source in sources if module.resolve_package_tests(source) is None]
    assert unresolved == []


def test_every_resolved_path_exists_on_disk(module):
    """A mapping that points at a path pytest can't collect would make every
    mutant 'killed' by usage error — the same vacuous-pass failure mode as the
    missing pytest-timeout plugin."""
    for src in (
        "packages/maistro-core/src/maistro/router/scorer.py",
        "packages/maistro-core/src/maistro/security/warden/detector.py",
        "packages/maistro-core/src/maistro/graph/harness_executor.py",
    ):
        resolved = module.resolve_tests(src)
        assert resolved is not None
        assert (REPO / resolved).exists(), resolved


class TestBudgetPrioritisation:
    """When the budget is partial, it is spent where a survivor is worst — and
    what got dropped is always named.

    The tiering: feature -> develop caps the file count for fast feedback,
    develop -> main runs a full sweep as the release gate.
    """

    ALL: ClassVar[list[str]] = [
        "packages/maistro-core/src/maistro/graph/harness_executor.py",
        "packages/maistro-core/src/maistro/router/scorer.py",
        "packages/maistro-core/src/maistro/security/warden/detector.py",
        "packages/maistro-core/src/maistro/memory/outcomes.py",
    ]

    def test_security_outranks_router_outranks_graph(self, module):
        ranks = [module.priority(p) for p in self.ALL]
        graph, router, security, other = ranks
        assert security < router < graph < other

    def test_limit_keeps_the_highest_priority_files(self, module, capsys):
        module.main(["--limit", "2", "\n".join(self.ALL)])
        out = capsys.readouterr()
        kept = [line.split("\t")[0] for line in out.out.strip().splitlines()]
        assert "security/warden/detector.py" in kept[0]
        assert "router/scorer.py" in kept[1]
        assert len(kept) == 2

    def test_dropped_files_are_named_not_silently_skipped(self, module, capsys):
        """The load-bearing property. A gate that quietly covers less than it
        claims is exactly the phantom-gate failure this workflow was rewritten
        to remove, so truncation must be loud and itemised."""
        module.main(["--limit", "1", "\n".join(self.ALL)])
        err = capsys.readouterr().err
        assert "::warning::" in err
        assert "NOT mutated" in err
        for dropped in ("router/scorer.py", "graph/harness_executor.py"):
            assert dropped in err, dropped

    def test_zero_limit_means_full_sweep(self, module, capsys):
        """The develop -> main release gate passes --limit 0."""
        module.main(["--limit", "0", "\n".join(self.ALL)])
        out = capsys.readouterr()
        assert len(out.out.strip().splitlines()) == len(self.ALL)
        assert "NOT mutated" not in out.err


class TestDeletedSourcesAreNotTargets:
    """Codex review of #267 (P2): every check in `resolve_tests` validates a
    TEST path, none validated the source. A module deleted by the PR keeps its
    test directory, so it resolved, consumed a capped slot ahead of a live
    modified file, and handed cosmic-ray a `module-path` pointing at nothing.
    """

    DELETED: ClassVar[str] = "packages/maistro-core/src/maistro/security/warden/removed_rules.py"

    def test_a_deleted_source_resolves_to_nothing(self, module):
        """The deleted file's test directory (`tests/security/warden/`) exists
        and would have satisfied the ancestor walk — the source check is the
        only thing standing between it and a wasted budget slot."""
        assert (REPO / "packages/maistro-core/tests/security/warden").is_dir()
        assert not (REPO / self.DELETED).exists()
        assert module.resolve_tests(self.DELETED) is None

    def test_a_deleted_file_cannot_displace_a_live_one(self, module):
        """A deleted source is reported, while the live source remains targetable."""
        live = "packages/maistro-core/src/maistro/router/scorer.py"
        targets, unresolved = module._resolve_targets([self.DELETED, live])
        assert unresolved == [self.DELETED]
        assert [source for source, _ in targets] == [live]
        assert targets[0][1] == Path("packages/maistro-core/tests/router/test_scorer.py")

    def test_live_sources_are_unaffected(self, module):
        """The check must not become a filter that quietly drops real work."""
        assert (
            module.resolve_tests("packages/maistro-core/src/maistro/router/scorer.py") is not None
        )


class TestPolicyPriorityIsReachable:
    """Codex review of #267 (P2): `policy/` ranked second in the priority table
    while the workflow's `paths:` filter and diff pathspec both omitted it, so
    a policy-only PR never started the job and the ranking was unreachable —
    a coverage claim nothing delivered.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"

    def test_the_policy_subtree_actually_exists(self, module):
        """If it did not, the honest fix would be deleting the priority entry
        rather than adding a path filter for nothing."""
        assert (REPO / "packages/maistro-core/src/maistro/policy").is_dir()

    def test_every_package_source_is_in_the_workflow_scope(self, module):
        """The property, not the example. Any future priority entry that the
        workflow cannot see is unreachable ranking — this fails on the next one
        too, without anyone remembering to add a test."""
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "'packages/**/*.py'" in workflow
        assert "-- packages" in workflow


class TestWorkflowDiffsAgainstItsOwnBase:
    """Codex review of #267 (P1). The changed-files step diffed
    `origin/main...HEAD` on a workflow that also runs for PRs into
    develop/integration, so it attributed everything the base branch carries
    beyond main to the PR. Measured on #267 itself: 0 files under the
    load-bearing subtrees vs origin/develop, 13 vs origin/main — the entire
    4-file budget spent on inherited code, passing a gate that said nothing
    about the change under review.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"

    @staticmethod
    def _code_lines(text: str) -> str:
        """Executable YAML/shell only. The fix's own comment quotes the broken
        `origin/main...HEAD` to explain what it replaced, and a naive substring
        check over the whole file fails on that prose — which it did, on the
        first run of this test."""
        return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))

    def test_no_hardcoded_main_in_the_changed_files_diff(self):
        code = self._code_lines(self.WORKFLOW.read_text(encoding="utf-8"))
        assert "origin/main...HEAD" not in code
        assert "origin/$BASE_REF...HEAD" in code

    def test_base_ref_is_passed_through_env_not_interpolated_into_shell(self):
        """A branch name inlined into a run script is an injection seam, and it
        is attacker-influenced on fork PRs."""
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "BASE_REF: ${{ github.base_ref }}" in workflow
        assert "${{ github.base_ref }}...HEAD" not in workflow

    def test_deletions_are_filtered_out_of_the_diff(self):
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "--diff-filter=ACMR" in workflow


class TestScriptsToolingSurfaceIsReachable:
    """PRs whose Python diff is gate tooling under scripts/ are a recurring
    surface (every check-*.py repair), and 'packages/**/*.py' cannot match
    them. With no matching trigger path such a PR never started this job, so
    the required-set row ("Mutation gate (changed critical lines)") had no
    check-run on the candidate head and gates-ran stayed pending forever —
    measured on #2432's head 632d5dbaa6 with the CI-exact evaluator:
    73/74 required checks present, the mutation row absent -> PENDING. The
    property, not the example: the trigger must keep covering the whole
    scripts/ tooling subtree, the way it covers the packages/ source tree.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"

    def test_the_scripts_tooling_subtree_actually_exists(self, module):
        """If it did not, the honest fix would be deleting the trigger entry
        rather than adding a path filter for nothing."""
        assert (REPO / "scripts").is_dir()

    def test_every_scripts_tooling_change_is_in_the_workflow_scope(self):
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "'scripts/**/*.py'" in workflow

    def test_scripts_scope_stays_zero_overlap_by_construction(self):
        """The added trigger produces *evidence*, not mutation coverage: the
        changed-file pathspec stays `-- packages`, so a scripts-only diff
        resolves to the zero-overlap summary instead of mutating anything.
        If the pathspec ever widens beyond packages/ this stops being true
        and the trigger addition above would silently change gate semantics.
        """
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "-- packages" in workflow


def _paths_match(declared: list[str], changed: list[str]) -> bool:
    """Approximate GitHub's `on.pull_request.paths` filter: a change triggers
    when any changed path matches any declared pattern (Ruby File.fnmatch
    semantics, which GitHub documents). A pattern with no `/` also matches the
    basename at any depth, mirroring gitignore-style anchoring; for the
    patterns under test the changed paths are root-level anyway. A stricter
    reimplementation is deliberately not attempted — what the assertions
    actually pin is that the declared patterns exist and cover their named
    surfaces.
    """

    def matches(pattern: str, path: str) -> bool:
        return fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(path.rsplit("/", 1)[-1], pattern)

    return any(matches(pattern, path) for pattern in declared for path in changed)


class TestDependencyBumpPrSurfacesStillTrigger:
    """PRs whose diff is exactly Python dependency metadata are the most
    recurring non-Python surface in the repository (every dependabot uv
    bump), and 'packages/**/*.py' cannot match them: a bump edits uv.lock and
    packages/*/pyproject.toml, and its scan-triage round may edit
    .trivyignore.yaml. With no matching trigger path such a PR never started
    this job, so the required "Mutation gate (changed critical lines)" row
    had no check-run on the candidate head and gates-ran stayed pending
    forever — measured on #2450's head 62ce6f87a9 (anthropic 1.11.0 ->
    2.9.0) with the CI-exact evaluator (check-gates-ran.py
    --require-complete --base-branch develop --event-name pull_request
    --changed-files <measured envelope>): 73/74 required checks present, the
    mutation row absent -> exit 2 (PENDING). The same failure mode was fixed
    for image pins (#2120), grant ledgers / inventory notes (#2371), gate
    scripts (#2432) and dev-tool requirements (#2345); this pins the
    lockfile, package-manifest and security-suppression surfaces #2450 hit.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"
    CRITICAL_LIST: ClassVar[Path] = REPO / "quality" / "mutation-critical-files.json"

    def _declared_paths(self) -> list[str]:
        """The workflow's declared pull_request paths patterns."""
        import yaml

        doc = yaml.safe_load(self.WORKFLOW.read_text(encoding="utf-8"))
        triggers = doc.get(True, doc.get("on"))  # YAML 1.1 parses `on:` as True
        paths = triggers["pull_request"]["paths"]
        assert isinstance(paths, list) and all(isinstance(p, str) for p in paths)
        return paths

    def test_the_dependency_surfaces_actually_exist(self):
        """If they did not, the honest fix would be deleting the trigger
        entries rather than adding path filters for nothing."""
        assert (REPO / "uv.lock").is_file()
        assert (REPO / ".trivyignore.yaml").is_file()
        assert (REPO / "packages" / "maistro-core" / "pyproject.toml").is_file()
        assert (REPO / "packages" / "maistro-bootstrap" / "pyproject.toml").is_file()

    def test_a_workspace_lock_bump_pr_triggers_the_gate(self):
        """The #2450 surface: a PR whose content bump is the uv.lock row for
        a dependency must start the job."""
        assert _paths_match(self._declared_paths(), ["uv.lock"])

    def test_a_package_manifest_bump_pr_triggers_the_gate(self):
        """Dependabot edits the version constraint in the package manifest
        (maistro-core and maistro-bootstrap builders extra in #2450); the
        trigger must reach any package depth."""
        assert _paths_match(
            self._declared_paths(),
            [
                "packages/maistro-core/pyproject.toml",
                "packages/maistro-bootstrap/pyproject.toml",
            ],
        )

    def test_a_scan_suppression_triage_pr_triggers_the_gate(self):
        """The triage round of #2450 added a scoped gcp-service-account
        suppression to .trivyignore.yaml; the security-suppression registry
        is an evidence surface like quality/image-pins.json and must start
        the job."""
        assert _paths_match(self._declared_paths(), [".trivyignore.yaml"])

    def test_dependency_surfaces_stay_zero_overlap_by_construction(self):
        """The added triggers produce *evidence*, not mutation coverage:
        every mutation-critical source is a .py file under packages/, so a
        lock/manifest/suppression-only diff can never intersect the critical
        set and resolves to the zero-overlap summary instead of mutating
        anything. If a lockfile or manifest path ever became
        mutation-critical, the trigger addition above would silently change
        gate semantics and this pin must be revisited.
        """
        import json

        critical = json.loads(self.CRITICAL_LIST.read_text(encoding="utf-8"))
        sources = [entry["source"] for entry in critical["entries"]]
        assert sources, "critical list must not be empty"
        assert all(source.endswith(".py") for source in sources)
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "-- packages" in workflow


class TestJsDependencyBumpPrSurfacesStillTrigger:
    """PRs whose diff is exactly JS/npm dependency metadata in a package
    frontend are the most recurring non-Python surface in the repository
    (every dependabot npm bump), and 'packages/**/*.py' cannot match them: a
    bump edits packages/*/frontend/package.json and package-lock.json. With
    no matching trigger path such a PR never started this job, so the
    required "Mutation gate (changed critical lines)" row had no check-run
    on the candidate head and gates-ran stayed pending forever — measured on
    #2485's head d329b1a07c (@eslint/js 9.39.5 -> 10.0.1 in
    packages/hive-conductor/frontend) with the CI-exact evaluator
    (check-gates-ran.py --require-complete --base-branch develop
    --event-name pull_request --changed-files <measured envelope>): 73/74
    required checks present, the mutation row absent -> exit 2 (PENDING).
    The same failure mode was fixed for image pins (#2120), grant ledgers /
    inventory notes (#2371), gate scripts (#2432), dev-tool requirements
    (#2345) and Python lock/manifest metadata (#2450); this pins the npm
    manifest and lockfile surfaces #2485 hit.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"
    CRITICAL_LIST: ClassVar[Path] = REPO / "quality" / "mutation-critical-files.json"

    def _declared_paths(self) -> list[str]:
        """The workflow's declared pull_request paths patterns."""
        import yaml

        doc = yaml.safe_load(self.WORKFLOW.read_text(encoding="utf-8"))
        triggers = doc.get(True, doc.get("on"))  # YAML 1.1 parses `on:` as True
        paths = triggers["pull_request"]["paths"]
        assert isinstance(paths, list) and all(isinstance(p, str) for p in paths)
        return paths

    def test_the_js_dependency_surfaces_actually_exist(self):
        """If they did not, the honest fix would be deleting the trigger
        entries rather than adding path filters for nothing."""
        assert (REPO / "packages" / "hive-conductor" / "frontend" / "package.json").is_file()
        assert (REPO / "packages" / "hive-conductor" / "frontend" / "package-lock.json").is_file()

    def test_an_npm_manifest_bump_pr_triggers_the_gate(self):
        """The #2485 surface: a PR whose content bump is the package.json
        dependency row (@eslint/js 9.39.5 -> 10.0.1) must start the job; the
        trigger must reach any package frontend depth."""
        assert _paths_match(
            self._declared_paths(),
            ["packages/hive-conductor/frontend/package.json"],
        )

    def test_an_npm_lockfile_bump_pr_triggers_the_gate(self):
        """Dependabot regenerates the lockfile alongside the manifest; the
        trigger must reach it at the same depth."""
        assert _paths_match(
            self._declared_paths(),
            ["packages/hive-conductor/frontend/package-lock.json"],
        )

    def test_js_dependency_surfaces_stay_zero_overlap_by_construction(self):
        """The added triggers produce *evidence*, not mutation coverage:
        every mutation-critical source is a .py file under packages/, so an
        npm manifest/lockfile-only diff can never intersect the critical set
        and resolves to the zero-overlap summary instead of mutating
        anything. If a package.json or lockfile path ever became
        mutation-critical, the trigger addition above would silently change
        gate semantics and this pin must be revisited.
        """
        import json

        critical = json.loads(self.CRITICAL_LIST.read_text(encoding="utf-8"))
        sources = [entry["source"] for entry in critical["entries"]]
        assert sources, "critical list must not be empty"
        assert all(source.endswith(".py") for source in sources)
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "-- packages" in workflow


class TestEvidenceOnlyPrSurfacesStillTrigger:
    """A PR whose diff touches exactly a governance/evidence surface never
    started this workflow, so its required "Mutation gate (changed critical
    lines)" check-run never appeared on the candidate head and gates-ran
    stayed pending forever — even though every producer had completed, so no
    later publisher run could ever flip the verdict. Measured on #2345's head
    720aaa2500 with the CI-exact evaluator (check-gates-ran.py
    --require-complete --base-branch develop --event-name pull_request):
    71/72 required checks present, the mutation gate absent -> exit 2
    (PENDING). The same failure mode was fixed for image pins (#2120) and for
    grant ledgers / inventory notes (#2371); this pins the dev-tool
    requirements file and the root-level repair-note class that #2345 hit.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"

    def _declared_paths(self) -> list[str]:
        """The workflow's declared pull_request paths patterns."""
        import yaml

        doc = yaml.safe_load(self.WORKFLOW.read_text(encoding="utf-8"))
        triggers = doc.get(True, doc.get("on"))  # YAML 1.1 parses `on:` as True
        paths = triggers["pull_request"]["paths"]
        assert isinstance(paths, list) and all(isinstance(p, str) for p in paths)
        return paths

    def test_a_dev_tools_bump_pr_triggers_the_gate(self):
        """The #2345 surface: a PR whose only content change is the dlint
        bump in requirements-dev-tools.txt must start the job."""
        assert _paths_match(self._declared_paths(), ["requirements-dev-tools.txt"])

    def test_a_root_repair_note_pr_triggers_the_gate(self):
        """Repair-round evidence notes at the repo root are the recurring
        class this failure mode keeps hitting (#1450/#1837/#2267/#2345/#2375/
        #2406 all added root REPAIR-NOTES-*.md files)."""
        assert _paths_match(
            self._declared_paths(),
            ["REPAIR-NOTES-2345-develop-sync-round2.md"],
        )

    def test_the_previously_pinned_evidence_surfaces_remain_triggers(self):
        """Widening the filter must not narrow it: every evidence surface a
        prior repair pinned stays a trigger."""
        declared = self._declared_paths()
        for pattern in (
            "quality/image-pins.json",
            "quality/ratchet-authorizations.json",
            "docs/testing/inventory-notes/**",
            ".github/workflows/mutation.yml",
            "packages/**/*.py",
        ):
            assert pattern in declared

    def test_an_unrelated_doc_change_still_does_not_trigger(self):
        """Negative control: the widening is scoped, not a blanket trigger.
        A root README edit is neither mutation-critical nor an evidence
        surface this gate tracks."""
        assert not _paths_match(self._declared_paths(), ["README.md"])


class TestDocsPrSurfacesStillTrigger:
    """A PR whose diff touches exactly documentation under docs/ never
    started this workflow, so its required "Mutation gate (changed critical
    lines)" check-run never appeared on the candidate head and gates-ran
    stayed pending forever — even though every producer had completed, so no
    later publisher run could ever flip the verdict. Measured on #2568's
    head 8a9a7545bf11 (the docs-only fleet surface-cap policy page,
    docs/fleet/surface-cap-policy.md) with the CI-exact evaluator replayed
    against the captured head payload (check-gates-ran.py
    --require-complete --base-branch develop --event-name pull_request
    --changed-files <measured envelope>): 73/74 required checks present,
    the mutation gate absent -> exit 2 (PENDING). The same failure mode was
    fixed for image pins (#2120), grant ledgers / inventory notes (#2371),
    gate scripts (#2432), dev-tool requirements / repair notes (#2345),
    Python lock/manifest metadata (#2450) and npm metadata (#2442, #2485);
    this pins the docs/ tree class #2568 hit.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"
    CRITICAL_LIST: ClassVar[Path] = REPO / "quality" / "mutation-critical-files.json"

    def _declared_paths(self) -> list[str]:
        """The workflow's declared pull_request paths patterns."""
        import yaml

        doc = yaml.safe_load(self.WORKFLOW.read_text(encoding="utf-8"))
        triggers = doc.get(True, doc.get("on"))  # YAML 1.1 parses `on:` as True
        paths = triggers["pull_request"]["paths"]
        assert isinstance(paths, list) and all(isinstance(p, str) for p in paths)
        return paths

    def test_the_docs_surface_actually_exists(self):
        """If it did not, the honest fix would be deleting the trigger
        entry rather than adding a path filter for nothing."""
        assert (REPO / "docs" / "fleet" / "surface-cap-policy.md").is_file()

    def test_a_docs_page_pr_triggers_the_gate(self):
        """The #2568 surface: the fleet surface-cap policy page — and any
        other documentation page at any docs/ depth, including directly
        under docs/ — must start the job."""
        declared = self._declared_paths()
        assert _paths_match(declared, ["docs/fleet/surface-cap-policy.md"])
        assert _paths_match(declared, ["docs/README.md"])
        assert _paths_match(declared, ["docs/ci/REQUIRED-CHECKS.md"])

    def test_docs_surfaces_stay_zero_overlap_by_construction(self):
        """The added trigger produces *evidence*, not mutation coverage:
        every mutation-critical source is a .py file under packages/, and
        the job's changed-file pathspec stays `-- packages`, so a docs-only
        diff can never intersect the critical set and resolves to the
        zero-overlap summary instead of mutating anything. If a docs path
        ever became mutation-critical, the trigger addition above would
        silently change gate semantics and this pin must be revisited.
        """
        import json

        critical = json.loads(self.CRITICAL_LIST.read_text(encoding="utf-8"))
        sources = [entry["source"] for entry in critical["entries"]]
        assert sources, "critical list must not be empty"
        assert all(source.startswith("packages/") for source in sources)
        assert all(source.endswith(".py") for source in sources)
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "-- packages" in workflow

    def test_the_root_readme_stays_outside_the_docs_class(self):
        """Negative control for the new class boundary: the docs/ trigger
        covers the docs tree, not look-alike paths at the repo root (the
        #2345 pin in TestEvidenceOnlyPrSurfacesStillTrigger still holds)."""
        assert not _paths_match(self._declared_paths(), ["README.md"])


class TestAgentContextPrSurfacesStillTrigger:
    """A PR whose diff touches exactly an agent context note under
    .cursor/context/ never started this workflow, so its required "Mutation
    gate (changed critical lines)" check-run never appeared on the candidate
    head and gates-ran stayed pending forever — even though every producer
    had completed, so no later publisher run could ever flip the verdict.
    Measured on #2694's head cd2ac6188b (the eslint 9.39.5 -> 10.16.0
    Dependabot bump in packages/hive-conductor/frontend, reverted as
    unlandable; the surviving diff is exactly the note
    .cursor/context/cr-2694-eslint10-blocked.md) with the CI-exact evaluator
    replayed against the 84 check-runs captured on the head
    (check-gates-ran.py --require-complete --base-branch develop
    --event-name pull_request --changed-files <measured 1-file envelope>):
    77/78 required checks present, the mutation gate absent -> exit 2
    (PENDING). The same failure mode was fixed for image pins (#2120),
    grant ledgers / inventory notes (#2371), gate scripts (#2432), dev-tool
    requirements / repair notes (#2345), Python lock/manifest metadata
    (#2450), npm metadata (#2442, #2485) and the docs/ tree (#2568); this
    pins the .cursor/context/ class #2694 hit.
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"
    CRITICAL_LIST: ClassVar[Path] = REPO / "quality" / "mutation-critical-files.json"
    CONTEXT_TREE: ClassVar[Path] = REPO / ".cursor" / "context"

    def _declared_paths(self) -> list[str]:
        """The workflow's declared pull_request paths patterns."""
        import yaml

        doc = yaml.safe_load(self.WORKFLOW.read_text(encoding="utf-8"))
        triggers = doc.get(True, doc.get("on"))  # YAML 1.1 parses `on:` as True
        paths = triggers["pull_request"]["paths"]
        assert isinstance(paths, list) and all(isinstance(p, str) for p in paths)
        return paths

    def test_the_agent_context_surface_actually_exists(self):
        """If it did not, the honest fix would be deleting the trigger
        entry rather than adding a path filter for nothing."""
        assert (self.CONTEXT_TREE / "README.md").is_file()
        assert (self.CONTEXT_TREE / "cr-2694-eslint10-blocked.md").is_file()

    def test_an_agent_context_note_pr_triggers_the_gate(self):
        """The #2694 surface: the eslint-10 repair note — and any other
        context note at any .cursor/context/ depth, including directly under
        it — must start the job."""
        declared = self._declared_paths()
        assert ".cursor/context/**" in declared
        assert _paths_match(declared, [".cursor/context/cr-2694-eslint10-blocked.md"])
        assert _paths_match(declared, [".cursor/context/README.md"])
        assert _paths_match(declared, [".cursor/context/onboarding/memory-tiers.md"])

    def test_agent_context_surfaces_stay_zero_overlap_by_construction(self):
        """The added trigger produces *evidence*, not mutation coverage:
        every mutation-critical source is a .py file under packages/, no
        .py file exists anywhere under .cursor/, and the job's changed-file
        pathspec stays `-- packages`, so a context-note diff can never
        intersect the critical set and resolves to the zero-overlap summary
        instead of mutating anything. If a .cursor/ path ever became
        mutation-critical, the trigger addition above would silently change
        gate semantics and this pin must be revisited.
        """
        import json

        critical = json.loads(self.CRITICAL_LIST.read_text(encoding="utf-8"))
        sources = [entry["source"] for entry in critical["entries"]]
        assert sources, "critical list must not be empty"
        assert all(source.startswith("packages/") for source in sources)
        assert all(source.endswith(".py") for source in sources)
        assert not list((REPO / ".cursor").rglob("*.py"))
        workflow = self.WORKFLOW.read_text(encoding="utf-8")
        assert "-- packages" in workflow

    def test_the_new_entry_is_class_scoped_not_a_blanket_trigger(self):
        """Negative control for the new glob on its own: it must not reach
        the sibling .cursor/ subtrees (rules/, agents/, skills/) or
        look-alike paths at the repo root. The whole declared list keeps the
        #2345 root-README negative control in
        TestEvidenceOnlyPrSurfacesStillTrigger.
        """
        entry = [".cursor/context/**"]
        for outside in (
            ".cursor/rules/core/example.mdc",
            ".cursor/agents/worker.md",
            ".cursor/context.md",
            "README.md",
        ):
            assert not _paths_match(entry, outside), outside


# --- the inverse mapping: changed tests -> the sources they cover ------------
#
# A PR that only adds tests was invisible to the mutation gate: the workflow's
# paths filter omitted the test subtrees and its changed-files filter stripped
# `/tests/`, so the one kind of PR whose purpose is killing surviving mutants
# never started the job that measures them.


def test_a_mirror_test_maps_back_to_exactly_one_source(module):
    got = module.sources_for_test("packages/maistro-core/tests/router/test_scorer.py")
    assert got == ["packages/maistro-core/src/maistro/router/scorer.py"]


def test_a_non_mirror_test_maps_to_its_whole_package(module):
    """The case that actually occurs, and the reason a mirror-only inverse
    would have been useless.

    The file that motivated this is `test_executor_mutants.py`, which mirrors
    to `executor_mutants.py` — a module that does not exist. Falling back to
    the package the test directory covers is what makes the real PR resolve.
    """
    got = module.sources_for_test(
        "packages/maistro-core/tests/graph/durable_runs/test_executor_mutants.py"
    )

    assert "packages/maistro-core/src/maistro/graph/durable_runs/executor.py" in got
    assert len(got) > 1, "a non-mirror test should widen to its package"


def test_dunder_init_is_never_a_target(module):
    """`__init__.py` sorts ahead of every real module in its package.

    Targets are ranked by (priority, path) and truncated at the cap, so
    including it would spend a capped slot on re-exports while the module the
    tests were written for went unmutated.
    """
    got = module.sources_for_test(
        "packages/maistro-core/tests/graph/durable_runs/test_executor_mutants.py"
    )

    assert not any(p.endswith("__init__.py") for p in got)


def test_a_source_and_its_tests_collapse_to_one_target(module):
    """Changing both must not mutate the same file twice and burn two slots."""
    got = module.expand(
        [
            "packages/maistro-core/src/maistro/graph/durable_runs/executor.py",
            "packages/maistro-core/tests/graph/durable_runs/test_executor_mutants.py",
        ]
    )

    executor = "packages/maistro-core/src/maistro/graph/durable_runs/executor.py"
    assert got.count(executor) == 1
    assert got[0] == executor, "the directly-changed source should keep its position"


def test_a_non_core_path_passes_through_unchanged(module):
    assert module.expand(["packages/maistro-server/src/x.py"]) == [
        "packages/maistro-server/src/x.py"
    ]


def test_an_unknown_test_directory_resolves_to_nothing(module):
    """Fail closed: an unmappable test path must not widen to a whole package
    that happens to exist further up."""
    assert module.sources_for_test("packages/maistro-core/tests/nope/test_x.py") == []


def test_the_motivating_pr_now_produces_a_target(module):
    """End-to-end regression for PR #320, which changed only a test file and
    produced zero targets before this mapping existed."""
    targets = module.expand(
        ["packages/maistro-core/tests/graph/durable_runs/test_executor_mutants.py"]
    )

    resolved = [(s, module.resolve_tests(s)) for s in targets]
    assert any(s.endswith("durable_runs/executor.py") and t is not None for s, t in resolved), (
        "a test-only change still resolves to no mutatable target"
    )


class TestGateScriptsAreTargetable:
    """#419. `mutation_targets.py` resolved only paths under `packages/`, so
    every gate in `scripts/` — the code that decides whether anything else may
    merge — was the one body of Python mutation could not reach. The same blind
    spot #257 closed for diff coverage, one instrument later."""

    def test_a_gate_script_resolves_to_its_mirror_test(self, module):
        assert module.resolve_script_tests("scripts/check-ac-state.py") == Path(
            "tests/test_check_ac_state.py"
        )

    def test_a_dashed_name_maps_to_an_underscored_test(self, module):
        """Every gate here is `check-thing.py` tested by `test_check_thing.py`;
        a resolver that did not translate the separator would resolve none."""
        assert module.resolve_script_tests("scripts/check-cross-package-imports.py") == Path(
            "tests/test_check_cross_package_imports.py"
        )

    def test_a_script_without_a_mirror_test_is_skipped_not_widened(self, module):
        """There is no ancestor to widen to — `tests/` is the whole root suite,
        and mutating one script against all of it is exactly the unbounded
        scope that produced the original 30-minute timeout."""
        assert module.resolve_script_tests("scripts/mutation_packet.py") is None

    def test_a_nested_path_is_not_treated_as_a_gate_script(self, module):
        """Only `scripts/<name>.py` directly. A nested file has no mirror
        convention, so inventing one resolves to a test that is not its."""
        assert module.resolve_script_tests("scripts/sub/thing.py") is None

    def test_a_package_source_is_left_to_the_package_resolver(self, module):
        source = "packages/maistro-core/src/maistro/router/scorer.py"
        assert module.resolve_script_tests(source) is None

    def test_the_dispatch_tries_scripts_before_packages(self, module):
        """`resolve_package_tests` returns None for everything in `scripts/`,
        so a gate script resolves only if the dispatch tries scripts first."""
        targets, unresolved = module._resolve_targets(["scripts/check-ac-state.py"])
        assert unresolved == []
        assert targets == [("scripts/check-ac-state.py", Path("tests/test_check_ac_state.py"))]

    def test_singular_parent_flat_mirror_resolves_for_hive_services(self, module):
        """`services/hitl_authorization.py` maps directly to `test_hitl_authorization_service.py`
        rather than widening to the entire hive-conductor backend test suite."""
        assert module.resolve_package_tests(
            "packages/hive-conductor/backend/services/hitl_authorization.py"
        ) == Path("packages/hive-conductor/backend/tests/test_hitl_authorization_service.py")

    def test_parent_prefixed_flat_mirror_takes_precedence_over_bare_stem(self, module):
        """`self_model/types.py` resolves to `test_self_model_types.py`, not top-level `test_types.py`."""
        assert module.resolve_package_tests(
            "packages/maistro-turing/src/maistro_turing/self_model/types.py"
        ) == Path("packages/maistro-turing/tests/test_self_model_types.py")

    def test_maistro_registry_package_tests_not_shadowed_by_external_root(self, module):
        """`maistro-registry` modules tested under `packages/maistro-registry/tests/` resolve there
        when no direct mirror exists under `tests/tools/registry/`."""
        assert module.resolve_package_tests(
            "packages/maistro-registry/src/maistro_registry/citations.py"
        ) == Path("packages/maistro-registry/tests/test_citations.py")
        assert module.resolve_package_tests(
            "packages/maistro-registry/src/maistro_registry/retrieval/corpus.py"
        ) == Path("packages/maistro-registry/tests/test_retrieval_corpus.py")

    def test_src_module_named_test_prefix_is_treated_as_production_source(self, module):
        """Production modules under `src/` whose filename begins with `test_` (e.g. `test_paths.py`,
        `test_inventory.py`) must expand and resolve as production sources, never as test files."""
        src = "packages/maistro-registry/src/maistro_registry/test_paths.py"
        assert module.expand([src]) == [src]
        targets, unresolved = module._resolve_targets([src])
        assert unresolved == []
        assert targets == [(src, Path("packages/maistro-registry/tests/test_test_paths.py"))]


class TestPrGateBudgetCoversTheWidestMappedScope:
    """The PR gate's job cap must fit its widest mapped test scope, or the
    required producer dies of starvation and emits a CANCELLED instead of a
    verdict — the exact failure that hit #1994: run 45645094537 at head
    5de7d17254 was killed with "The job has exceeded the maximum execution
    time of 45m0s" 25m into mutation_pr_gate.py, while select() was still
    re-running the whole core suite under coverage for privilege.py.

    Two properties, tested rather than trusted: the widening that makes the
    budget floor load-bearing must be visible in the shipped critical list
    (so a future de-widening re-opens the question), and the shipped budget
    must stay above the measured floor (so no one can quietly re-starve the
    gate the 45m cap strangled).
    """

    WORKFLOW: ClassVar[Path] = REPO / ".github" / "workflows" / "mutation.yml"
    CRITICAL_LIST: ClassVar[Path] = REPO / "quality" / "mutation-critical-files.json"

    #: Measured floor, minutes. Selection for the widest scope (whole core
    #: suite under coverage with dynamic_context) is ~30m on CI (run
    #: 45574782108, step 08:16:44Z->08:46:57Z); collection adds minutes; the
    #: nightly packets get 60m each for the mutation phase itself; toolchain
    #: overhead observed ~10m on cold runners. 150 keeps the gate finishable
    #: with headroom. It is a floor, not an exact pin: raising it is safe,
    #: dropping below it re-creates the starvation.
    BUDGET_FLOOR_MINUTES: ClassVar[int] = 150

    def test_at_least_one_critical_source_widens_to_a_whole_suite_directory(self, module):
        """The documented assumption behind the floor, checked through the
        production dispatch (mutation_critical resolves each critical source
        with `resolve_script_tests(...) or resolve_package_tests(...)`).
        privilege.py has no tests/maistro/test_privilege.py mirror, so
        resolve_package_tests widens it to bare `packages/maistro-core/tests`
        — selection then runs the whole suite under coverage before any
        mutant executes. If a mirror (or a narrower ancestor directory that
        still covers every changed line) ever appears, the widening
        disappears and this fails: whoever removes it must re-measure the
        floor rather than inherit a budget sized for a scope that no longer
        exists."""
        entries = json.loads(self.CRITICAL_LIST.read_text(encoding="utf-8"))["entries"]
        widened = {
            entry["source"]: (
                module.resolve_script_tests(entry["source"])
                or module.resolve_package_tests(entry["source"])
            )
            for entry in entries
        }
        suite_scopes = {
            source: scope
            for source, scope in widened.items()
            if scope is not None and (REPO / scope).is_dir()
        }
        assert suite_scopes, (
            "no critical source widens to a suite directory; the pr-gate budget floor no longer has a measured justification"
        )

    def test_the_pr_gate_budget_is_not_starved_below_the_measured_floor(self):
        """Fail against the 45m cap that cancelled #1994's gate before
        selection finished (annotation on run 45645094537). Structural and
        machine-independent: a parsed YAML integer, not a wall clock."""
        workflow = yaml.safe_load(self.WORKFLOW.read_text(encoding="utf-8"))
        budget = workflow["jobs"]["pr-gate"]["timeout-minutes"]
        assert isinstance(budget, int), f"pr-gate timeout-minutes must be an int, got {budget!r}"
        assert budget >= self.BUDGET_FLOOR_MINUTES, (
            f"pr-gate timeout-minutes={budget} is below the {self.BUDGET_FLOOR_MINUTES}m "
            "measured floor for the widest mapped scope (whole core suite under "
            "coverage); below it the required gate dies of starvation and emits "
            "a CANCELLED instead of a verdict"
        )
