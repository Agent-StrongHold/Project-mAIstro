"""Reusable integration contracts for M1 cross-product parity (#459).

This module is test/evidence code only. It deliberately does not emulate a
product runtime or fill a missing convergence seam. Source probes remain
optional development diagnostics; strict closeout evidence requires a real
producer and observer callback and records an unavailable seam as a failure.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import inspect
import json
import os
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
_STRICT_ENV_VAR: Final = "MAISTRO_PARITY_STRICT"
_MODE_ENV_VAR: Final = "MAISTRO_PARITY_MODE"


def _strict_mode_enabled() -> bool:
    """True when the fail-closed M1 closeout mode is selected.

    One strict concept, two spellings: ``MAISTRO_PARITY_MODE=m1-closeout`` is
    the explicit closeout invocation switch (scripts/run-m1-closeout.py) and
    ``MAISTRO_PARITY_STRICT=1`` is the equivalent env spelling kept so existing
    strict invocations and ``dependency_assessment``'s fail-closed contract
    agree on a single mode authority.
    """
    return parity_mode() is ParityMode.M1_CLOSEOUT


class DependencyUnavailable(AssertionError):
    """A named upstream convergence dependency has not landed on this branch."""


class ParityContractError(AssertionError):
    """A product projection diverged from canonical execution identity/lifecycle."""


class ScenarioAbstained(AssertionError):
    """A required product scenario did not execute its real producer boundary."""


class CloseoutFailure(AssertionError):
    """The strict M1 closeout report contains a failed required scenario."""


class ParityMode(StrEnum):
    """The development diagnostic mode and the fail-closed M1 closeout mode."""

    DEVELOPMENT = "development"
    M1_CLOSEOUT = "m1-closeout"


@dataclass(frozen=True, slots=True)
class SourceProbe:
    """Repository-visible evidence that a dependency's public seam has landed."""

    path: str
    required_tokens: tuple[str, ...] = ()
    forbidden_tokens: tuple[str, ...] = ()

    def failures(self) -> list[str]:
        source = REPO_ROOT / self.path
        if not source.exists():
            return [f"missing {self.path}"]

        text = source.read_text(encoding="utf-8")
        failures: list[str] = []
        for token in self.required_tokens:
            if token not in text:
                failures.append(f"{self.path} lacks {token!r}")
        for token in self.forbidden_tokens:
            if token in text:
                failures.append(f"{self.path} still contains {token!r}")
        return failures


@dataclass(frozen=True, slots=True)
class Dependency:
    key: str
    issue: int
    pr: int | None
    description: str
    probes: tuple[SourceProbe, ...]

    @property
    def label(self) -> str:
        owner = f"issue #{self.issue}"
        if self.pr is not None:
            owner = f"PR #{self.pr}"
        return f"{self.key} ({owner})"

    def failures(self) -> list[str]:
        failures: list[str] = []
        for probe in self.probes:
            failures.extend(probe.failures())
        return failures

    def available(self) -> bool:
        return not self.failures()


@dataclass(frozen=True, slots=True)
class DependencyAssessment:
    """Executable or explicitly blocked state for one parity scenario."""

    ready: bool
    blockers: tuple[str, ...]


BUILDERS = Dependency(
    key="Builders canonical execution",
    issue=734,
    pr=744,
    description="Builders exposes its canonical Graph/Run execution adapter.",
    probes=(
        SourceProbe(
            "packages/maistro-core/src/maistro/builders/graph_executor.py",
            required_tokens=("class CanonicalGraphPipelineExecutor",),
        ),
    ),
)

EVOLVE = Dependency(
    key="Evolve canonical execution",
    issue=51,
    pr=733,
    description="The shipped Evolve cycle returns and records its canonical Run identity.",
    probes=(
        SourceProbe(
            "packages/hive-conductor/backend/services/evolution.py",
            required_tokens=("run_canonical_evolution_cycle", "last_run_id"),
        ),
    ),
)

SCHEDULER = Dependency(
    key="scheduler canonical admission",
    issue=231,
    pr=759,
    description="The live scheduler delegates occurrence admission to ScheduleRunAdmitter.",
    probes=(
        SourceProbe(
            "packages/hive-conductor/backend/services/scheduler.py",
            required_tokens=("ScheduleRunAdmitter", "_canonical_admitter"),
        ),
    ),
)

CONDUCTOR_INSPECTION = Dependency(
    key="Conductor canonical inspection plane",
    issue=1036,
    pr=None,
    description=(
        "The #1036 inspection/control boundary must resolve canonical Run evidence "
        "instead of a product-private dag_run_store authority."
    ),
    probes=(
        SourceProbe(
            "packages/hive-conductor/backend/routes/dag_runs.py",
            required_tokens=("run_store",),
            forbidden_tokens=("from services.dag_run_store import get_dag_run_store",),
        ),
    ),
)

ONTOLOGY = Dependency(
    key="importable interoperability ontology",
    issue=458,
    pr=870,
    description="maistro.interop exposes the executable shared identity registry.",
    probes=(
        SourceProbe(
            "packages/maistro-core/src/maistro/interop/__init__.py",
            required_tokens=("INTEROP_ONTOLOGY_V1",),
        ),
    ),
)

GOLDEN_BASELINES = Dependency(
    key="golden behavioral baselines",
    issue=463,
    pr=869,
    description="The immutable #463 fixtures and fail-closed matcher are available.",
    probes=(
        SourceProbe(
            "tests/golden_baselines/contract.py",
            required_tokens=("assert_observation_matches",),
        ),
        SourceProbe("tests/golden_baselines/manifest.json"),
    ),
)

# A dependency's source-level seam landing is necessary but not sufficient for a
# scenario to count as executed: a scenario that only proves its dependency
# landed (import/source-token checks, or feeding a fixture its own example) has
# not exercised the real product path. Each of these stays a named,
# permanently-evidenced probe -- probing for a marker/rewrite that only exists
# once real assertions replace the scaffold -- so strict mode cannot go green
# on that scaffold once the named dependency above it lands. Implementing the
# real scenario clears the blocker by construction: the marker only exists
# once real assertions replace the scaffold. Scenario 1 (Builders -> Conductor)
# made that replacement (#49); scenarios 2 and 3 followed; and scenario 6's
# Builders half made it too -- the fixture self-feed is gone, and the recorded
# product observation under tests/golden_baselines/observations feeds the #463
# matcher. What keeps #459's strict closeout red is the aggregate golden
# scenario: the conductor, evolve, and schedules product observations are not
# recorded yet, and the harness must not fabricate them.
_TEST_SUITE_PATH = "tests/cross_product_parity/test_cross_product_parity.py"

REAL_BUILDERS_CONDUCTOR_SCENARIO = Dependency(
    key="Builders->Conductor real executed scenario",
    issue=459,
    pr=None,
    description=(
        "Scenario 1 must create a real canonical Run through Builders' executor and "
        "observe it through Conductor's landed inspection seam; import/source-token "
        "checks alone do not exercise the real product path."
    ),
    probes=(
        SourceProbe(
            _TEST_SUITE_PATH,
            required_tokens=("REAL_SCENARIO_EVIDENCE: builders-conductor",),
        ),
    ),
)

REAL_SCHEDULE_CONDUCTOR_SCENARIO = Dependency(
    key="schedule fire->Conductor real executed scenario",
    issue=459,
    pr=None,
    description=(
        "Scenario 2 must admit a real schedule occurrence and observe its canonical "
        "Run through Conductor's landed inspection seam; source-token checks alone "
        "do not exercise the real product path."
    ),
    probes=(
        SourceProbe(
            _TEST_SUITE_PATH,
            required_tokens=("REAL_SCENARIO_EVIDENCE: schedule-conductor",),
        ),
    ),
)

REAL_EVOLVE_CONDUCTOR_SCENARIO = Dependency(
    key="Evolve->Conductor real executed scenario",
    issue=459,
    pr=None,
    description=(
        "Scenario 3 must run a real Evolve cycle and observe its canonical Run "
        "through Conductor's landed inspection seam; source-token checks alone do "
        "not exercise the real product path."
    ),
    probes=(
        SourceProbe(
            _TEST_SUITE_PATH,
            required_tokens=("REAL_SCENARIO_EVIDENCE: evolve-conductor",),
        ),
    ),
)

REAL_GOLDEN_PRODUCT_OBSERVATION = Dependency(
    key="#463 golden fixtures checked against a real product observation",
    issue=459,
    pr=None,
    description=(
        "Scenario 6 must feed a converged product's own observation to the #463 "
        "matcher; feeding the fixture's own example_observation back at itself "
        "only proves oracle wiring, not product behavior."
    ),
    probes=(
        SourceProbe(
            _TEST_SUITE_PATH,
            forbidden_tokens=(
                'assert_matches_golden("builders", "retry_keeps_logical_run", '
                'scenario["example_observation"])',
            ),
        ),
    ),
)

_DEPENDENCY_LIST: Final = (
    BUILDERS,
    EVOLVE,
    SCHEDULER,
    CONDUCTOR_INSPECTION,
    ONTOLOGY,
    GOLDEN_BASELINES,
    REAL_BUILDERS_CONDUCTOR_SCENARIO,
    REAL_SCHEDULE_CONDUCTOR_SCENARIO,
    REAL_EVOLVE_CONDUCTOR_SCENARIO,
    REAL_GOLDEN_PRODUCT_OBSERVATION,
)
DEPENDENCIES: Final = {dependency.key: dependency for dependency in _DEPENDENCY_LIST}


def _assess_dependencies(*dependencies: Dependency) -> DependencyAssessment:
    """Non-raising dependency state; the strict wrapper adds the fail-closed raise.

    ``execute_scenario`` must see the raw blockers so strict closeout evidence
    can name them per scenario (EXECUTED/PASSED or FAILED per required
    scenario) instead of short-circuiting before any evidence is emitted.
    """
    blockers: list[str] = []
    for dependency in dependencies:
        failures = dependency.failures()
        if not failures:
            continue

        owner = f"issue #{dependency.issue}"
        if dependency.pr is not None:
            owner = f"PR #{dependency.pr}"
        assert dependency.key.strip(), "unavailable dependency must have a stable name"
        assert dependency.issue > 0, f"{dependency.key} must name a tracking issue"
        assert failures, f"{dependency.label} cannot be unavailable without probe evidence"
        detail = "; ".join(failures)
        blockers.append(f"{dependency.key}: waiting on {owner}: {detail}")

    assessment = DependencyAssessment(ready=not blockers, blockers=tuple(blockers))
    assert assessment.ready is (not assessment.blockers)
    return assessment


def dependency_assessment(*dependencies: Dependency) -> DependencyAssessment:
    """Return an assertion-backed dependency state for an executable scenario.

    A blocked scenario is only accepted when every blocker is tied to a named
    issue/PR and a concrete missing/legacy source seam. This is intentionally
    not a pytest skip or expected-failure mechanism. Once the probes pass the
    caller must execute the scenario's real assertions.

    Under strict M1 closeout mode (``MAISTRO_PARITY_MODE=m1-closeout`` or the
    equivalent ``MAISTRO_PARITY_STRICT=1`` spelling) a blocker is not a named,
    evidence-backed state to report and continue past: it raises
    ``DependencyUnavailable`` instead, so a scenario that only proved its
    dependency missing cannot register as a pass.
    """
    assessment = _assess_dependencies(*dependencies)
    if assessment.blockers and _strict_mode_enabled():
        raise DependencyUnavailable(" | ".join(assessment.blockers))
    return assessment


def require_dependencies(*dependencies: Dependency) -> None:
    """Fail loudly if code reaches a dependency-owned public seam too early."""
    assessment = dependency_assessment(*dependencies)
    if assessment.blockers:
        raise DependencyUnavailable(" | ".join(assessment.blockers))


@dataclass(frozen=True, slots=True)
class ScenarioExecution:
    """The real product observation returned by an executed scenario."""

    observation: Mapping[str, Any] | None = None


ScenarioCallable = Callable[[], ScenarioExecution | Awaitable[ScenarioExecution]]
ScenarioValidator = Callable[[Mapping[str, Any]], None]


@dataclass(frozen=True, slots=True)
class ParityScenario:
    """One required producer -> canonical spine -> observer/control scenario."""

    name: str
    dependencies: tuple[Dependency, ...]
    execute: ScenarioCallable
    validate_observation: ScenarioValidator | None = None


@dataclass(frozen=True, slots=True)
class ScenarioEvidence:
    """Machine-readable result for one required scenario."""

    name: str
    status: str
    executed: bool
    blockers: tuple[str, ...] = ()
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.name,
            "status": self.status,
            "executed": self.executed,
            "blockers": list(self.blockers),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class CloseoutReport:
    """The complete strict report; no strict scenario can be BLOCKED-as-green."""

    evidence: tuple[ScenarioEvidence, ...]

    @property
    def passed(self) -> bool:
        return bool(self.evidence) and all(item.status == "PASSED" for item in self.evidence)

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": ParityMode.M1_CLOSEOUT.value,
            "scenarios": [item.as_dict() for item in self.evidence],
            "passed": self.passed,
        }


def parity_mode(value: str | None = None) -> ParityMode:
    """Resolve the explicit mode switch used by the closeout invocation.

    ``MAISTRO_PARITY_MODE`` selects the mode when set; otherwise the
    equivalent ``MAISTRO_PARITY_STRICT=1`` spelling selects M1 closeout mode;
    otherwise development mode reports named blockers without failing closed.

    Codex review (PR #1789 follow-up): the two spellings name one concept, so
    they must agree. ``MAISTRO_PARITY_STRICT=1`` combined with an explicit
    ``MAISTRO_PARITY_MODE`` other than ``m1-closeout`` is rejected instead of
    silently downgrading the fail-closed flag.
    """
    if value is None:
        raw = os.environ.get(_MODE_ENV_VAR)
        strict = os.environ.get(_STRICT_ENV_VAR) == "1"
        if raw is None:
            if strict:
                return ParityMode.M1_CLOSEOUT
            raw = "development"
        elif strict and raw != ParityMode.M1_CLOSEOUT.value:
            allowed = ", ".join(item.value for item in ParityMode)
            raise ValueError(
                f"{_STRICT_ENV_VAR}=1 conflicts with {_MODE_ENV_VAR}={raw!r}: "
                "the strict spelling selects m1-closeout, so an explicit "
                f"{_MODE_ENV_VAR} must also be m1-closeout (allowed: {allowed})"
            )
    else:
        raw = value
    try:
        return ParityMode(raw)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in ParityMode)
        raise ValueError(f"{_MODE_ENV_VAR} must be one of: {allowed}") from exc


def _emit_evidence(evidence: ScenarioEvidence) -> None:
    """Emit one JSON object per scenario for CI log/artifact consumers."""
    print(f"M1_PARITY_EVIDENCE {json.dumps(evidence.as_dict(), sort_keys=True)}")


def _blocked_evidence(
    scenario: ParityScenario,
    assessment: DependencyAssessment,
    selected_mode: ParityMode,
) -> ScenarioEvidence:
    """Record a required scenario that never reached its producer boundary."""
    status = "FAILED" if selected_mode is ParityMode.M1_CLOSEOUT else "BLOCKED"
    return ScenarioEvidence(
        name=scenario.name,
        status=status,
        executed=False,
        blockers=assessment.blockers,
    )


def _failure_status(exc: BaseException, selected_mode: ParityMode) -> str:
    """Classify an execution failure; raise through what must not be recorded.

    Development mode only turns intentional abstentions into BLOCKED evidence;
    execution and validation failures must stay visible so a real parity
    regression cannot hide behind a green check.
    """
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc
    if selected_mode is ParityMode.M1_CLOSEOUT:
        return "FAILED"
    if not isinstance(exc, ScenarioAbstained):
        raise exc
    return "BLOCKED"


async def execute_scenario(
    scenario: ParityScenario,
    *,
    mode: ParityMode | None = None,
    raise_on_failure: bool = True,
) -> ScenarioEvidence:
    """Run one scenario, converting every strict abstention into a failure.

    Uses the non-raising dependency assessment so the blocker evidence is
    emitted here with the scenario's own name; the strict raise stays this
    function's job. A PASSED record always carries a real product observation,
    and in strict mode it additionally requires an observation invariant
    (``validate_observation``), so a degenerate execution cannot satisfy the
    closeout while proving nothing.
    """
    selected_mode = mode or parity_mode()
    assessment = _assess_dependencies(*scenario.dependencies)
    if assessment.blockers:
        evidence = _blocked_evidence(scenario, assessment, selected_mode)
        _emit_evidence(evidence)
        if selected_mode is ParityMode.M1_CLOSEOUT and raise_on_failure:
            raise DependencyUnavailable(" | ".join(assessment.blockers))
        return evidence

    try:
        result = scenario.execute()
        if inspect.isawaitable(result):
            result = await result
        if not isinstance(result, ScenarioExecution):
            raise ScenarioAbstained(
                f"{scenario.name} returned no real ScenarioExecution observation"
            )
        # A PASSED record is the closeout's only green state, so it must carry
        # real observation evidence. Codex review (PR #2210): previously the
        # observation was required only when a validator was configured, so a
        # degenerate ``ScenarioExecution()`` -- no observation, no validator --
        # was recorded as ``executed=true, PASSED`` even in strict release
        # mode. Now the observation is required in every mode, and a strict
        # PASSED additionally requires an invariant (``validate_observation``)
        # over the real producer/observer records; development mode keeps its
        # two-mode contract and stays lenient about which invariant is named.
        if result.observation is None:
            raise ScenarioAbstained(f"{scenario.name} returned no product observation")
        if selected_mode is ParityMode.M1_CLOSEOUT and scenario.validate_observation is None:
            raise ScenarioAbstained(
                f"{scenario.name} has no observation invariant: a strict PASSED "
                "requires a validator over the real producer/observer records"
            )
        if scenario.validate_observation is not None:
            scenario.validate_observation(result.observation)
    except BaseException as exc:
        status = _failure_status(exc, selected_mode)
        evidence = ScenarioEvidence(
            name=scenario.name,
            status=status,
            executed=False,
            error=f"{type(exc).__name__}: {exc}",
        )
        _emit_evidence(evidence)
        if selected_mode is ParityMode.M1_CLOSEOUT and raise_on_failure:
            raise
        return evidence

    evidence = ScenarioEvidence(name=scenario.name, status="PASSED", executed=True)
    _emit_evidence(evidence)
    return evidence


def execute_scenario_sync(
    scenario: ParityScenario,
    *,
    mode: ParityMode | None = None,
) -> ScenarioEvidence:
    """Synchronous wrapper for ordinary pytest tests and small CI probes."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(execute_scenario(scenario, mode=mode))
    raise RuntimeError("execute_scenario_sync cannot run inside an active event loop")


async def execute_closeout(scenarios: tuple[ParityScenario, ...]) -> CloseoutReport:
    """Execute every required scenario and raise only after all evidence is emitted."""
    evidence: list[ScenarioEvidence] = []
    for scenario in scenarios:
        evidence.append(
            await execute_scenario(
                scenario,
                mode=ParityMode.M1_CLOSEOUT,
                raise_on_failure=False,
            )
        )
    report = CloseoutReport(tuple(evidence))
    if not report.passed:
        raise CloseoutFailure(json.dumps(report.as_dict(), sort_keys=True))
    return report


@dataclass(slots=True)
class DurableIntegrationProfile:
    """The supported SQLite execution-spine profile used by parity scenarios."""

    db_path: Path
    connection: Any
    workspace_id: str
    project_id: str
    project_store: Any
    run_store: Any
    task_admitter: Any
    template_store: Any
    schedule_store: Any
    continuation_store: Any

    async def close(self) -> None:
        await self.connection.close()


async def open_durable_profile(db_path: Path, *, workspace_id: str) -> DurableIntegrationProfile:
    """Wire the real durable spine through the repository's supported factory."""
    import aiosqlite

    from maistro.runs.wiring import wire_execution_spine

    connection = await aiosqlite.connect(db_path)
    stores = await wire_execution_spine(connection, workspace_id=workspace_id)
    (
        project_store,
        run_store,
        task_admitter,
        template_store,
        schedule_store,
        continuation_store,
    ) = stores
    project = await project_store.root_for_workspace(workspace_id)
    if project is None:
        await connection.close()
        message = f"durable profile did not create Root Project for {workspace_id!r}"
        raise ParityContractError(message)

    return DurableIntegrationProfile(
        db_path=db_path,
        connection=connection,
        workspace_id=workspace_id,
        project_id=project.project_id,
        project_store=project_store,
        run_store=run_store,
        task_admitter=task_admitter,
        template_store=template_store,
        schedule_store=schedule_store,
        continuation_store=continuation_store,
    )


_SHARED_ID_FIELDS: Final = (
    "workspace_id",
    "project_id",
    "graph_id",
    "run_id",
    "node_run_id",
    "attempt_id",
    "event_id",
    "invocation_id",
    "artifact_id",
    "provenance_id",
)
_RUN_ID_ALIASES: Final = ("product_run_id", "execution_run_id", "job_run_id")
_TERMINAL_STATUSES: Final = frozenset({"completed", "failed", "cancelled", "timed_out"})


def assert_identity_projection(
    canonical: Mapping[str, object],
    projected: Mapping[str, object],
) -> None:
    """Require one identity and one terminal lifecycle authority across a projection."""
    compared = 0
    for field in _SHARED_ID_FIELDS:
        expected = canonical.get(field)
        if expected is None:
            continue
        compared += 1
        actual = projected.get(field)
        if actual != expected:
            message = f"{field} diverged: canonical {expected!r}, product projection {actual!r}"
            raise ParityContractError(message)

    if compared == 0:
        message = "canonical observation contains no shared identity to compare"
        raise ParityContractError(message)

    run_id = canonical.get("run_id")
    if run_id is not None:
        for alias in _RUN_ID_ALIASES:
            if alias in projected and projected[alias] != run_id:
                product_id = projected[alias]
                message = f"{alias} creates a second Run identity: {product_id!r} != {run_id!r}"
                raise ParityContractError(message)

    canonical_status = canonical.get("status")
    product_terminal = projected.get("terminal_state")
    terminal_diverged = (
        canonical_status in _TERMINAL_STATUSES
        and product_terminal is not None
        and product_terminal != canonical_status
    )
    if terminal_diverged:
        prefix = "product-private terminal state diverged from canonical Run status"
        message = f"{prefix}: {product_terminal!r} != {canonical_status!r}"
        raise ParityContractError(message)


def assert_ontology_identity_projection(
    canonical: Mapping[str, object],
    projected: Mapping[str, object],
) -> None:
    """Use #458's executable ontology as the shared-identity field authority."""
    require_dependencies(ONTOLOGY)
    ontology_module = importlib.import_module("maistro.interop")
    ontology = ontology_module.INTEROP_ONTOLOGY_V1

    concepts = (
        "Workspace",
        "Project",
        "Graph",
        "Run",
        "NodeRun",
        "Attempt",
        "Invocation",
    )
    observed = 0
    for concept in concepts:
        identity = ontology.concept(concept).identity
        if canonical.get(identity) is None:
            continue
        observed += 1
        projected_identity = ontology.validate_projection(concept, projected)
        if projected_identity != canonical[identity]:
            expected = canonical[identity]
            message = f"{concept}.{identity} diverged: {projected_identity!r} != {expected!r}"
            raise ParityContractError(message)

    if observed == 0:
        message = "observation contains none of the #459 ontology identities"
        raise ParityContractError(message)

    # Event and artifact/provenance identities are not ontology concepts in v1.
    # If a scenario exposes them, the generic parity contract still requires the
    # exact canonical id instead of inventing an ontology extension in test code.
    assert_identity_projection(canonical, projected)


def load_golden_scenario(product: str, scenario_id: str) -> tuple[dict[str, Any], Any]:
    """Return one immutable #463 scenario plus its independent matcher."""
    require_dependencies(GOLDEN_BASELINES)
    fixture_path = REPO_ROOT.joinpath(
        "tests",
        "golden_baselines",
        "fixtures",
        "v1",
        f"{product}.json",
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    try:
        scenario = next(item for item in fixture["scenarios"] if item["id"] == scenario_id)
    except StopIteration as exc:
        message = f"#463 baseline {product!r} has no scenario {scenario_id!r}"
        raise ParityContractError(message) from exc

    contract = importlib.import_module("tests.golden_baselines.contract")
    return scenario, contract.assert_observation_matches


def assert_matches_golden(
    product: str,
    scenario_id: str,
    observation: Mapping[str, Any],
) -> None:
    """Feed a converged product observation to #463 without duplicating its expectations."""
    scenario, matcher = load_golden_scenario(product, scenario_id)
    matcher(scenario, observation)


#: Root of the recorded converged-product observations (#459 scenario 6):
#: one immutable record per product, mirroring the #463 fixture layout.
_OBSERVATIONS_ROOT: Final = Path("tests") / "golden_baselines" / "observations" / "v1"
_COMMIT_SHA40 = re.compile(r"^[0-9a-f]{40}$")
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def _observation_content_sha256(observation: Mapping[str, Any]) -> str:
    """The byte-stable content hash of one recorded product observation."""
    payload = json.dumps(observation, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _load_observation_record(product: str) -> dict[str, Any]:
    """Load one product's observation record and check its locked header."""
    record_path = REPO_ROOT / _OBSERVATIONS_ROOT / f"{product}.json"
    if not record_path.exists():
        raise ParityContractError(
            f"no recorded product observation for product {product!r}: record one under "
            f"{_OBSERVATIONS_ROOT.as_posix()}/{product}.json by executing the scenario "
            "through the parity suite's real harness path"
        )
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("schema_version") != 1 or record.get("record_kind") != "product-observation":
        raise ParityContractError(
            f"observation record for {product!r} must be a schema v1 product-observation"
        )
    if record.get("locked") is not True:
        raise ParityContractError(f"recorded observation for {product!r} must stay locked")
    if record.get("product") != product:
        observed_product = record.get("product")
        raise ParityContractError(
            f"observation record names product {observed_product!r}, not {product!r}"
        )
    entries = record.get("observations")
    if not isinstance(entries, list) or not entries:
        raise ParityContractError(
            f"observation record for {product!r} must list at least one recorded observation"
        )
    return record


def _require_capture_provenance(
    product: str,
    scenario_id: str,
    captured: Mapping[str, Any],
) -> None:
    """Verify a record entry's capture provenance, fail-closed (#459)."""
    commit = str(captured.get("commit", ""))
    if not _COMMIT_SHA40.fullmatch(commit):
        raise ParityContractError(
            f"{product}/{scenario_id}: captured_from.commit must be a 40-character git SHA"
        )
    harness_version = str(captured.get("harness_version", ""))
    if not _SHA256_HEX.fullmatch(harness_version):
        raise ParityContractError(
            f"{product}/{scenario_id}: captured_from.harness_version must be the harness "
            "content sha256"
        )
    capture_command = captured.get("capture_command")
    if not isinstance(capture_command, str) or not capture_command.strip():
        raise ParityContractError(
            f"{product}/{scenario_id}: captured_from.capture_command must record the exact "
            "command that produced the observation"
        )


def load_recorded_observation(product: str, scenario_id: str) -> dict[str, Any]:
    """Return one recorded converged-product observation (#459 scenario 6).

    The records under ``tests/golden_baselines/observations`` are durable
    capture evidence: the converged product's own observation, executed
    through this harness's scenario runner with a deterministic model
    stand-in. Loading verifies each record's provenance contract fail-closed
    -- scenario id, harness version, capture commit, the exact capture
    command, and a content hash that must match the observation bytes -- so a
    hand-edited record cannot masquerade as a real capture. Reproducing the
    observation from the live product is the parity suite's own job (the
    scenario-6 capture scenario), not this loader's.
    """
    record = _load_observation_record(product)
    entry = next(
        (item for item in record["observations"] if item.get("scenario_id") == scenario_id),
        None,
    )
    if entry is None:
        raise ParityContractError(
            f"observation record for {product!r} has no scenario {scenario_id!r}"
        )
    captured = entry.get("captured_from")
    if not isinstance(captured, Mapping):
        raise ParityContractError(
            f"{product}/{scenario_id}: captured_from must carry the capture provenance"
        )
    _require_capture_provenance(product, scenario_id, captured)

    observation = entry.get("observation")
    if not isinstance(observation, dict):
        raise ParityContractError(f"{product}/{scenario_id}: observation must be an object")
    recorded_hash = str(captured.get("content_sha256", ""))
    actual_hash = _observation_content_sha256(observation)
    if recorded_hash != actual_hash:
        raise ParityContractError(
            f"{product}/{scenario_id}: observation content hash diverged: recorded "
            f"{recorded_hash!r}, observed {actual_hash!r} -- the record was edited after "
            "capture; re-capture it through the real harness path instead"
        )
    return observation
