"""The execution record is refused by shape, not by name (#40).

`RUNTIME_STATE_FIELDS` refuses execution identity by name and honestly could
not do more: R12's remaining vocabulary -- `status`, `ordinal`,
`started_at`, `finished_at`, `deadline_at`, `expires_at`, `issued_at`,
`holder` -- is ordinary words in legitimate definition data, and a name-level
ban would stop previously-valid persisted templates from loading. The residue
(`RUNTIME_STATE_UNENFORCEABLE`) was raised, not guessed away: an execution
record projected under an innocent parent key --

    metadata={"execution": {"status": "failed", "ordinal": 3, "deadline_at": ...}}

-- was accepted, stored and read back by every store family, because no key
in it is name-rejected.

ADR-120226-b0d9 closes that residue structurally: a dict carrying a canonical
execution status beside at least one execution-evidence sibling is an
execution record wherever it hides, refused as one unit at construction, at
persist (`revalidated()`), and at durable reconstruction. This module pins
that rule from four sides: the refusal (including the canonical models'
actual dumps), the legitimate shapes that must keep constructing, the
wholesale split (`separate_runtime_state`), and the mutation proof that the
suite catches a build with the structural check disabled.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

import maistro.graph.definitions as definitions_module
from maistro.graph.definitions import (
    EXECUTION_RECORD_EVIDENCE_FIELDS,
    EXECUTION_STATUS_VALUES,
    RUNTIME_STATE_UNENFORCEABLE,
    Graph,
    GraphTemplate,
    Node,
    NodeTemplate,
    RuntimeStateInTemplate,
    separate_runtime_state,
)
from maistro.runs.model import (
    Attempt,
    AttemptResult,
    AttemptStatus,
    ExecutionLease,
    NodeRun,
    Run,
    RunStatus,
)

REPO_ROOT = Path(__file__).resolve().parents[4]

#: A record the audit on #40 accepted: terminal status, retry counter,
#: runtime deadline -- and not one name-rejected key among them.
AUDIT_RECORD = {
    "execution": {
        "status": "failed",
        "ordinal": 3,
        "deadline_at": "2026-10-23T00:00:00Z",
    }
}


def _refusal(exc: ValidationError) -> RuntimeStateInTemplate:
    """Pydantic wraps a validator's exception; the refusal is what we assert on."""
    inner = exc.errors()[0]["ctx"]["error"]
    assert isinstance(inner, RuntimeStateInTemplate)
    return inner


def _node_template(**content: object) -> NodeTemplate:
    return NodeTemplate(workspace_id="w", name="n", node_type="agent", **content)


def _record(**extra: Any) -> dict[str, Any]:
    """A minimal execution record: canonical status plus one evidence key."""
    body: dict[str, Any] = {"status": "failed", "ordinal": 3}
    body.update(extra)
    return body


# ── the refusal ───────────────────────────────────────────────────────────


class TestAnExecutionRecordIsRefusedWhereverItHides:
    # ADR-120226-b0d9's behavioral contract, evidenced by this test (first in
    # the ADR's `tests:` list is its companion exclusion suite; this is the
    # structural half): an execution record is refused by shape wherever it
    # hides, at construction, at store put, and at durable reconstruction.
    @pytest.mark.contract("behavioral")
    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    @pytest.mark.parametrize(
        ("field", "payload", "where"),
        [
            # the audit reproduction, verbatim in shape
            ("metadata", AUDIT_RECORD, "metadata.execution"),
            # terminal status beside started/finished evidence
            (
                "metadata",
                {"last_run": {"status": "completed", "started_at": "t0", "finished_at": "t1"}},
                "metadata.last_run",
            ),
            # retry counter alone beside status is already a record
            ("parameters", {"attempt": _record()}, "parameters.attempt"),
            # deadline state beside a live status
            ("policies", {"poll": {"status": "running", "deadline_at": "t0"}}, "policies.poll"),
            # lease holder beside expiry bookkeeping
            (
                "inputs",
                {"lease": {"status": "running", "holder": "worker-1", "issued_at": "t0"}},
                "inputs.lease",
            ),
            # a record arriving as one element of a list
            ("outputs", {"steps": [{"name": "one"}, _record()]}, "outputs.steps[1]"),
            # a record under a key that itself is fine
            (
                "metadata",
                {"projection": {"nested": {"deep": _record()}}},
                "metadata.projection.nested.deep",
            ),
        ],
    )
    def test_a_record_is_refused_at_its_own_path(
        self, field: str, payload: dict[str, object], where: str
    ) -> None:
        with pytest.raises(ValidationError) as caught:
            _node_template(**{field: payload})

        assert _refusal(caught.value).paths == [where]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_the_record_is_reported_once_not_key_by_key(self) -> None:
        """A record is one unit of runtime state, not a pile of suspect keys.

        Reporting each key would invite the exact repair AC-9 forbids: move
        the status here, the timestamps there, keep the parent. The path
        names the record, so the whole record moves.
        """
        with pytest.raises(ValidationError) as caught:
            _node_template(metadata=AUDIT_RECORD)

        assert _refusal(caught.value).paths == ["metadata.execution"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_a_graph_template_is_answerable_for_a_record_in_a_node_it_embeds(self) -> None:
        """Inheritance is by value: the embedded Node's content is its content."""
        with pytest.raises(ValidationError) as caught:
            GraphTemplate(
                workspace_id="w",
                name="g",
                nodes=[Node(node_type="agent", metadata=AUDIT_RECORD)],
            )

        assert _refusal(caught.value).paths == ["nodes[0].metadata.execution"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_every_status_that_is_not_canonical_is_not_evidence(self) -> None:
        """The detector reserves execution statuses, not the word `status`."""
        for status in ("200", "draft", "enabled", "archived", "scheduled"):
            template = _node_template(parameters={"step": {"status": status, "ordinal": 3}})
            assert template.content_hash


class TestEveryCanonicalExecutionRecordIsRefused:
    """The shape rule must recognise the models it was derived from.

    Each dump below is what an ExecutionRecord->Template projection actually
    copies: the record as the execution layer serialises it, under whatever
    parent key the projection chose.
    """

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_a_run_dump_is_refused(self) -> None:
        run = Run(
            workspace_id="w", project_id="p", actor_principal_id="u1", graph=_graph_snapshot()
        )
        with pytest.raises(ValidationError) as caught:
            _node_template(metadata={"source_run": run.model_dump(mode="json")})
        assert _refusal(caught.value).paths == ["metadata.source_run"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_a_node_run_dump_is_refused(self) -> None:
        node_run = NodeRun(run_id="r1", node_id="n1", ordinal=1)
        with pytest.raises(ValidationError) as caught:
            _node_template(metadata={"node_run": node_run.model_dump(mode="json")})
        assert _refusal(caught.value).paths == ["metadata.node_run"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_an_attempt_dump_is_refused(self) -> None:
        attempt = Attempt(
            node_run_id="nr1",
            ordinal=2,
            status=AttemptStatus.FAILED,
            finished_at="2026-12-02T00:00:00Z",
        )
        with pytest.raises(ValidationError) as caught:
            _node_template(metadata={"try": attempt.model_dump(mode="json")})
        assert _refusal(caught.value).paths == ["metadata.try"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_an_attempt_result_dump_is_refused(self) -> None:
        result = AttemptResult(
            attempt_id="a1",
            node_run_id="nr1",
            ordinal=1,
            status=AttemptStatus.FAILED,
            error="boom",
            finished_at="2026-12-02T00:00:00Z",
        )
        with pytest.raises(ValidationError) as caught:
            _node_template(metadata={"evidence": result.model_dump(mode="json")})
        assert _refusal(caught.value).paths == ["metadata.evidence"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_an_execution_lease_dump_is_refused(self) -> None:
        lease = ExecutionLease(node_run_id="nr1", attempt_id="a1", lease_epoch=1, holder="w-1")
        with pytest.raises(ValidationError) as caught:
            _node_template(parameters={"lease": lease.model_dump(mode="json")})
        # The lease carries name-rejected keys, so the name rule reports them;
        # either way the lease does not enter template content.
        assert _refusal(caught.value).paths  # a refusal with named paths, not silence


def _graph_snapshot() -> Any:

    graph = Graph(
        workspace_id="w",
        project_id="p",
        name="pipeline",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    return {
        "graph_id": graph.graph_id,
        "workspace_id": "w",
        "project_id": "p",
        "content_hash": graph.content_hash,
        "definition_json": graph.model_dump_json(),
    }


# ── the legitimate shapes ─────────────────────────────────────────────────


class TestDefinitionDataThatMerelyLooksSimilarStaysValid:
    """The structural rule is only as good as what it refuses to touch.

    Every row here is documented definition data the residue debate named:
    an HTTP expectation, an output schema, a schedule's own deadline. A
    detector that refuses any of these has re-created the name-ban under a
    different name, and historical templates stop loading.
    """

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    @pytest.mark.parametrize(
        "content",
        [
            # the shape the reviewer named, twice over
            {"expected_response": {"status": 200}},
            {"expected_response": {"status": "429"}},
            # an output schema's `status` property
            {"schema": {"properties": {"status": {"type": "string"}}}},
            # a scheduled template's own deadline, and a credential TTL
            {"window": {"deadline_at": "2026-12-01T09:00:00Z"}},
            {"credential": {"expires_at": "2027-01-01", "issued_at": "2026-01-01"}},
            # a lone canonical status -- a document state, no evidence beside it
            {"publication": {"status": "failed"}},
            {"publication": {"status": "completed"}},
            # a lone ordinal -- a position in a user-defined sequence
            {"step": {"ordinal": 1, "name": "first"}},
            # record metadata companions are admitted names, not evidence
            {"doc": {"status": "completed", "created_at": "t0", "updated_at": "t1"}},
            # status beside keys no canonical record pairs with it
            {"doc": {"status": "waiting", "audience": "platform"}},
        ],
    )
    def test_definition_data_constructs_and_instantiates(self, content: dict[str, Any]) -> None:
        template = _node_template(parameters=dict(content))
        assert template.instantiate().parameters == dict(content)

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_the_canonical_vocabulary_is_narrower_than_the_word_status(self) -> None:
        """Only strings an execution can actually report count as evidence."""
        for value in (200, None, {"type": "string"}, ["failed"], True):
            template = _node_template(parameters={"step": {"status": value, "ordinal": 3}})
            assert template.content_hash


# ── the split ─────────────────────────────────────────────────────────────


class TestSeparationMovesARecordWhole:
    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_a_record_is_split_whole_not_key_by_key(self) -> None:
        definition, runtime = separate_runtime_state({"model": "claude", **AUDIT_RECORD})

        # Nothing of the record survives under its own keys in the definition:
        # reassembling status beside ordinal beside deadline_at is exactly the
        # harmless-key persistence AC-9 forbids.
        assert definition == {"model": "claude", "execution": {}}
        assert runtime == {"execution": AUDIT_RECORD["execution"]}

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_the_projection_output_constructs(self) -> None:
        """The helper the refusal names must hand back constructible content."""
        definition, runtime = separate_runtime_state({"model": "claude", **AUDIT_RECORD})

        template = _node_template(parameters=definition)
        assert template.content_hash
        assert runtime["execution"]["status"] == "failed"

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_a_record_as_the_whole_payload_is_split_to_empty(self) -> None:
        definition, runtime = separate_runtime_state(dict(AUDIT_RECORD["execution"]))

        assert definition == {}
        assert runtime == AUDIT_RECORD["execution"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_a_record_inside_a_list_moves_with_the_list_shape(self) -> None:
        definition, runtime = separate_runtime_state(
            {"steps": [{"name": "one"}, _record(deadline_at="t0")]}
        )

        assert definition == {"steps": [{"name": "one"}, {}]}
        assert runtime == {"steps": [None, _record(deadline_at="t0")]}

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_definition_data_with_nothing_to_split_is_returned_unchanged(self) -> None:
        content = {"expected_response": {"status": 200}, "window": {"deadline_at": "t0"}}
        definition, runtime = separate_runtime_state(dict(content))

        assert definition == content
        assert runtime == {}


# ── the rule tracks the canonical models ──────────────────────────────────


class TestTheRecordShapeTracksTheCanonicalModels:
    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_the_status_vocabulary_is_exactly_the_execution_enums(self) -> None:
        """A status added to RunStatus/AttemptStatus fails here until decided.

        The detector cannot import the enums -- a reusable definition must not
        depend on the records that execute it -- so the pin runs the other
        way: the vocabulary is proven equal to the union, both directions.
        """
        canonical = {status.value for status in RunStatus} | {
            status.value for status in AttemptStatus
        }

        assert canonical == EXECUTION_STATUS_VALUES

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_the_evidence_keys_are_exactly_the_unenforceable_minus_status(self) -> None:
        """Evidence is the residue debate's own list, no invented names."""
        assert set(RUNTIME_STATE_UNENFORCEABLE) - {"status"} == EXECUTION_RECORD_EVIDENCE_FIELDS
        assert "status" not in EXECUTION_RECORD_EVIDENCE_FIELDS

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    def test_the_verdict_is_a_pure_function_of_content(self) -> None:
        """The compatibility disposition is repeatability: same payload, same
        verdict, at construction and at reconstruction, in any process."""
        payload = {"execution": AUDIT_RECORD["execution"]}

        first = definitions_module._runtime_state_paths({"metadata": payload}, path="")
        second = definitions_module._runtime_state_paths({"metadata": payload}, path="")
        assert first == second == ["metadata.execution"]


# ── persistence: mutation, byte-equivalence, instantiation ────────────────


class _Backend:
    """A store backend, and the ability to reopen a store over the same state.

    Same contract as `test_node_template_store._Backend`: AC-12 is about what
    survives a restart, and a test holding one store instance cannot see the
    difference between "persisted" and "still in the object I put it in".
    """

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.durable = kind != "memory"
        self._pg_pool: Any = None
        self._path: Any = None
        self._connections: list[Any] = []
        self._memory: Any = None
        self._memory_nodes: Any = None

    async def graph_store(self) -> Any:
        if self.kind == "postgres":
            from maistro.graph.pg_templates import PgGraphTemplateStore

            return PgGraphTemplateStore(self._pg_pool)
        if self.kind == "sqlite":
            import aiosqlite

            from maistro.graph.sqlite_templates import SqliteGraphTemplateStore

            conn = await aiosqlite.connect(self._path)
            self._connections.append(conn)
            made = SqliteGraphTemplateStore(conn)
            await made.ensure_schema()
            return made
        from maistro.graph.templates import InMemoryGraphTemplateStore

        self._memory = self._memory or InMemoryGraphTemplateStore()
        return self._memory

    async def node_store(self) -> Any:
        if self.kind == "postgres":
            from maistro.graph.pg_templates import PgNodeTemplateStore

            return PgNodeTemplateStore(self._pg_pool)
        if self.kind == "sqlite":
            import aiosqlite

            from maistro.graph.sqlite_templates import SqliteNodeTemplateStore

            conn = await aiosqlite.connect(self._path)
            self._connections.append(conn)
            made = SqliteNodeTemplateStore(conn)
            await made.ensure_schema()
            return made
        from maistro.graph.templates import InMemoryNodeTemplateStore

        self._memory_nodes = self._memory_nodes or InMemoryNodeTemplateStore()
        return self._memory_nodes

    async def close(self) -> None:
        # Closed rather than dropped: aiosqlite runs its connection on a
        # non-daemon thread, and a live one blocks interpreter shutdown.
        for conn in self._connections:
            await conn.close()


@pytest.fixture(params=["memory", "sqlite", "postgres"])
async def backend(request: pytest.FixtureRequest, pg_pool: Any, tmp_path: Any) -> Any:
    """All three backends the spine can select; the PG leg must really run.

    A skipped PostgreSQL leg is untested, not passing (#135) -- which matters
    double here, because reconstruction (`model_validate_json`) is one of the
    three boundaries the record rule is enforced at.
    """
    made = _Backend(request.param)
    if request.param == "postgres":
        if pg_pool is None:
            pytest.skip("MAISTRO_TEST_PG_DSN is not set")
        made._pg_pool = pg_pool
    elif request.param == "sqlite":
        made._path = tmp_path / "templates.db"
    try:
        yield made
    finally:
        await made.close()


class TestTheRefusalSurvivesMutationAndPersistence:
    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    async def test_a_template_valid_at_construction_is_refused_at_put_once_mutated(
        self, backend: Any
    ) -> None:
        """`validate_assignment` cannot see in-place mutation of open dicts.

        The boundary that can is the one where content becomes a record:
        every `put` revalidates, so a template built clean and mutated into
        carrying an execution record never reaches a store.
        """
        template = _node_template(parameters={"model": "claude"})
        template.metadata["execution"] = AUDIT_RECORD["execution"]

        with pytest.raises(ValidationError) as caught:
            await (await backend.node_store()).put(template)

        assert _refusal(caught.value).paths == ["metadata.execution"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    async def test_a_refused_put_persists_nothing(self, backend: Any) -> None:
        template = _node_template(parameters={"model": "claude"})
        template.metadata["execution"] = AUDIT_RECORD["execution"]
        store = await backend.node_store()

        with pytest.raises(ValidationError):
            await store.put(template)

        assert await store.versions(template.template_id) == []

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    async def test_a_graph_template_mutated_through_an_embedded_node_is_refused_at_put(
        self, backend: Any
    ) -> None:
        published = GraphTemplate(
            workspace_id="w",
            name="pipeline",
            nodes=[Node(node_type="agent", parameters={"model": "v1"})],
        )
        published.nodes[0].metadata["execution"] = AUDIT_RECORD["execution"]

        with pytest.raises(ValidationError) as caught:
            await (await backend.graph_store()).put(published)

        assert _refusal(caught.value).paths == ["nodes[0].metadata.execution"]

    @pytest.mark.ac("SPEC-081226-bb3a/AC-9")
    async def test_a_legitimate_template_persists_and_reads_back(self, backend: Any) -> None:
        """The detector must not make stores refuse ordinary definition data."""
        template = _node_template(
            parameters={
                "expected_response": {"status": 200},
                "window": {"deadline_at": "2026-12-01T09:00:00Z"},
                "publication": {"status": "failed"},
            }
        )
        store = await backend.node_store()
        await store.put(template)

        loaded = await store.get(template.template_id, version=template.version)
        assert loaded is not None
        assert loaded.parameters == template.parameters


class TestHistoricalVersionsReconstructByteIdentically:
    """AC-12 with the record rule active: nothing legitimate moves.

    The compatibility disposition (ADR-120226-b0d9) is that historical
    legitimate versions reconstruct byte-equivalently across every store
    family. "Byte-equivalent" is the repo's own canonical byte form: the
    digest `content_hash` is defined over -- `json.dumps` with sorted keys --
    because PostgreSQL's JSONB normalises key order, so an insertion-order
    dump is not a stable byte form across backends. Each store gets its own
    put of the same content, and each reopened store must hand back the same
    canonical bytes, the same hash, and the same values.
    """

    @staticmethod
    def _canonical_bytes(template: NodeTemplate | GraphTemplate) -> str:
        payload = template.model_dump(mode="json")

        return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)

    @pytest.mark.ac("SPEC-081226-bb3a/AC-12")
    async def test_a_node_template_version_reconstructs_identically_per_backend(
        self, backend: Any, request: pytest.FixtureRequest
    ) -> None:
        template = _node_template(
            template_id=f"ntpl-{request.node.name}-{backend.kind}",
            parameters={
                "expected_response": {"status": 200},
                "steps": [{"ordinal": 1, "name": "first"}],
                "window": {"deadline_at": "2026-12-01T09:00:00Z"},
            },
            metadata={"publication": {"status": "failed"}},
        )
        store = await backend.node_store()
        await store.put(template)
        reopened = await backend.node_store() if backend.durable else store

        loaded = await reopened.get(template.template_id, version=1)
        assert loaded is not None
        assert loaded.content_hash == template.content_hash
        assert self._canonical_bytes(loaded) == self._canonical_bytes(template)
        assert loaded.parameters == template.parameters

    @pytest.mark.ac("SPEC-081226-bb3a/AC-12")
    async def test_a_graph_template_version_reconstructs_identically_per_backend(
        self, backend: Any, request: pytest.FixtureRequest
    ) -> None:
        template = GraphTemplate(
            template_id=f"gtpl-{request.node.name}-{backend.kind}",
            workspace_id="w",
            name="pipeline",
            nodes=[Node(node_type="agent", parameters={"expected_response": {"status": 200}})],
            metadata={"publication": {"status": "failed"}},
        )
        store = await backend.graph_store()
        await store.put(template)
        reopened = await backend.graph_store() if backend.durable else store

        loaded = await reopened.get(template.template_id, version=1)
        assert loaded is not None
        assert loaded.content_hash == template.content_hash
        assert self._canonical_bytes(loaded) == self._canonical_bytes(template)
        assert loaded.nodes[0].parameters == template.nodes[0].parameters


class TestInstantiationMintsIdentityAndPinsProvenance:
    """R12's last clause: saved template fields never become execution identity."""

    @pytest.mark.ac("SPEC-081226-bb3a/AC-3")
    def test_no_instantiated_identity_is_derived_from_template_content(self) -> None:
        template = _node_template(
            parameters={"model": "claude"},
            metadata={"holder": "platform", "ordinal": 1},
        )
        first = template.instantiate()
        second = template.instantiate()

        assert first.node_id != second.node_id
        assert first.node_id != template.template_id
        # Provenance pins the exact version, and does not move between calls.
        assert first.source_template == second.source_template
        assert first.source_template is not None
        assert first.source_template.template_version == template.version
        assert first.source_template.template_hash == template.content_hash

    @pytest.mark.ac("SPEC-081226-bb3a/AC-3")
    def test_a_graph_instantiation_allocates_fresh_topology_per_call(self) -> None:
        template = GraphTemplate(
            workspace_id="w",
            name="pipeline",
            nodes=[Node(node_type="agent")],
        )
        first = template.instantiate(project_id="p")
        second = template.instantiate(project_id="p")

        assert first.graph_id != second.graph_id
        assert first.nodes[0].node_id != second.nodes[0].node_id
        assert first.source_template == second.source_template


# ── the negative mutation proof ───────────────────────────────────────────


class TestDisablingTheStructuralCheckIsWhatTheSuiteCatches:
    """The acceptance contract asks for the mutation, not just the refusal.

    "Negative mutation test disables structural check and admits a
    runtime-bearing template; current test suite must fail." Both halves are
    proven: in-process, disabling the detector admits the audit record (so
    the refusal is *caused by* the structural check, not by a name hit);
    in a subprocess, the same disabling plugin makes the refusal suite fail --
    so the suite genuinely depends on the check being active, and a build
    that loses it cannot pass green.
    """

    _MUTATION_PLUGIN = """
import maistro.graph.definitions as definitions

definitions._execution_record_shape = lambda entry: False
"""

    def test_with_the_detector_disabled_the_audit_record_is_admitted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(definitions_module, "_execution_record_shape", lambda entry: False)
        template = _node_template(metadata=AUDIT_RECORD)

        assert template.metadata["execution"]["status"] == "failed"

    def test_the_suite_fails_under_the_mutation_and_passes_without_it(self, tmp_path: Path) -> None:
        plugin = tmp_path / "mutation_plugin.py"
        plugin.write_text(self._MUTATION_PLUGIN)
        target = f"{Path(__file__)}::TestAnExecutionRecordIsRefusedWhereverItHides"
        env = {**os.environ, "PYTHONPATH": str(tmp_path)}

        mutated = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-p",
                "mutation_plugin",
                "-q",
                "--no-header",
                target,
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )

        assert mutated.returncode != 0, (
            "the refusal suite passed with the structural check disabled: the "
            "suite would not catch a build that loses the record detector"
        )
        assert "failed" in mutated.stdout

        intact = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--no-header", target],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
        )

        assert intact.returncode == 0, intact.stdout
