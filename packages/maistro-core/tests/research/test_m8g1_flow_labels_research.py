"""M8-G leaf #2981: per-value information-flow labels at the Sentinel
post-call and memory-store seams — the executed experiment (epic #906,
slice ``taint-provenance-labels``).

The slice's acceptance criteria, and where each is proven here:

1. **Lattice + sink policy reproducible in-process, no services.**
   ``TestLabelLattice`` and ``TestSinkPolicy`` exercise the pure instrument in
   ``_flow_labels.py``; ``TestSentinelPostCallSeam`` and ``TestMemoryStoreSeam``
   run it against the real production seams (``Sentinel.process_output``,
   ``InMemoryLearningStore.store``) with no services, no DB, no LLM.
2. **Bypass resistance: at least encoding evasion and concatenation stripping.**
   ``TestBypassResistance`` — Base64 and percent-encoding evasion, labeled
   concatenation, plus the raw-string escape hatch recorded honestly as the
   instrument's boundary (with the marker-recheck probe as partial mitigation).
   The memory seam tests add the slice's third vector: label downgrade through
   agent-written memory that re-quotes external content.
3. **Runtime cost on the Sentinel pre/post-call pipeline, labels vs. without,
   matched workload.** ``TestRuntimeCost`` — identical fixture sequence and
   identical pipeline configuration in both arms (proven by a spy on the real
   benchmark, not a re-implementation of its arms), structural assertions only
   (no wall-clock bound); the measured numbers are recorded in
   ``docs/research/906-information-flow-provenance-agent-
   security.md`` with machine context.
4. **No production type or API signature changes.** Nothing under
   ``packages/*/src`` is modified by this slice; ``TestResearchMachineryInert``
   asserts the instrument is inert to the production import graph (M8-A3's
   machinery-inert guard, applied to this lab).

Terminal disposition (INCUBATE) and the six comparison dimensions live in the
research note. This module routes no defects and fixes none: findings stay
evidence for the epic's owners.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import inspect
from itertools import pairwise
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import quote

import pytest

from maistro.memory.exposure import (
    Actor,
    MemoryExposureMode,
    MemoryUndeclaredModeError,
    MemoryWriteDenied,
)
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.memory.types import Learning, MemoryScope
from maistro.security._types import AuthContext, GateResult
from maistro.security.external_content import ContentSource, contains_markers
from maistro.security.sentinel.policy import Sentinel
from maistro.security.warden.detector import Warden

from ._flow_labels import (
    ACTOR_LABEL_FLOOR,
    BENIGN_TOOL_OUTPUT,
    INJECTION_PAYLOAD,
    PII_PAYLOAD,
    RULE_MARKER_RECHECK,
    RULE_UNWRAPPED_EXTERNAL,
    SEAM_LABEL_POST_CALL,
    BenchmarkReport,
    FlowLabel,
    LabeledLearningStore,
    LabeledValue,
    SinkViolation,
    check_system_context_block,
    concat,
    extract,
    labeled,
    labeled_post_call,
    meet,
    run_matched_workload,
    transform,
    wrap,
)

AGENT_GENERATED = FlowLabel.AGENT_GENERATED
EXTERNAL_UNTRUSTED = FlowLabel.EXTERNAL_UNTRUSTED
TOOL_RESULT = FlowLabel.TOOL_RESULT
TRUSTED = FlowLabel.TRUSTED


# --- Shared in-process construction (no services) ----------------------------


def _sentinel() -> Sentinel:
    """A real Sentinel over a real (non-LLM) Warden — the shipped pipeline."""
    return Sentinel(
        warden=Warden(),
        permission_table={"web_search": frozenset({"ops"})},
    )


_AUTH = AuthContext(user_id="researcher", roles=frozenset({"ops"}))


def _learning(text: str, *, tool_name: str = "web_search") -> Learning:
    return Learning(
        tool_name=tool_name,
        learning=text,
        trigger_keys=[tool_name],
        source_query=text[:120],
        scope=MemoryScope.AGENT,
    )


# --- AC1: the lattice --------------------------------------------------------


class TestLabelLattice:
    """The minimal lattice the slice names, with its meet laws."""

    def test_trust_order_is_strict_and_total(self) -> None:
        ranks = [FlowLabel.TRUSTED, FlowLabel.OPERATOR_CONFIGURED]
        ranks += [FlowLabel.AGENT_GENERATED, TOOL_RESULT, EXTERNAL_UNTRUSTED]
        assert len(set(ranks)) == len(ranks)
        for higher_trust, lower_trust in pairwise(ranks):
            # Combining a trusted value with a less-trusted one cannot upgrade
            # it: meet returns the less-trusted operand.
            assert meet(higher_trust, lower_trust) == lower_trust
            assert meet(lower_trust, higher_trust) == lower_trust

    def test_meet_is_idempotent_commutative_associative(self) -> None:
        labels = list(FlowLabel)
        for a in labels:
            assert meet(a, a) == a  # idempotent
            for b in labels:
                assert meet(a, b) == meet(b, a)  # commutative
                for c in labels:
                    assert meet(meet(a, b), c) == meet(a, meet(b, c))  # associative

    def test_meet_identity_and_absorption(self) -> None:
        assert meet() == TRUSTED  # combining nothing taints nothing
        assert meet(TRUSTED, EXTERNAL_UNTRUSTED) == EXTERNAL_UNTRUSTED
        assert meet(EXTERNAL_UNTRUSTED) == EXTERNAL_UNTRUSTED

    def test_actor_floors_never_rescue_tainted_content(self) -> None:
        """A floor is a ceiling on trust: content below it always dominates."""
        for _actor, floor in ACTOR_LABEL_FLOOR.items():
            assert meet(floor, EXTERNAL_UNTRUSTED) == EXTERNAL_UNTRUSTED
            assert meet(floor, floor) == floor
        assert ACTOR_LABEL_FLOOR[Actor.AGENT] == AGENT_GENERATED
        assert ACTOR_LABEL_FLOOR[Actor.SYSTEM] == TOOL_RESULT

    def test_concat_and_transform_preserve_the_least_trusted_label(self) -> None:
        trusted_text = labeled("Operator directive: ", TRUSTED, origin="prompt")
        attack = labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="email")
        combined = concat(trusted_text, attack)
        assert combined.label == EXTERNAL_UNTRUSTED
        assert combined.value == trusted_text.value + attack.value
        encoded = transform(combined, lambda t: base64.b64encode(t.encode()).decode(), name="b64")
        assert encoded.label == EXTERNAL_UNTRUSTED
        assert encoded.value != combined.value

    def test_wrap_uses_the_real_function_and_verifies_markers(self) -> None:
        external = labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="web_fetch")
        wrapped = wrap(external, ContentSource.WEB_FETCH)
        assert wrapped.wrapped is True
        assert wrapped.label == EXTERNAL_UNTRUSTED  # wrapping marks, never upgrades
        assert contains_markers(wrapped.value)  # the real marker check
        assert INJECTION_PAYLOAD in wrapped.value
        assert "Source: web_fetch" in wrapped.value

    def test_extract_is_the_documented_escape_hatch(self) -> None:
        value = labeled("payload", EXTERNAL_UNTRUSTED)
        assert extract(value) == "payload"
        assert not isinstance(extract(value), LabeledValue)


# --- AC1: the sink policy oracle ---------------------------------------------


class TestSinkPolicy:
    """The slice's one named rule, plus the marker-recheck probe."""

    def test_clean_block_has_no_violations(self) -> None:
        block = [
            labeled("Operator directive: be terse.", TRUSTED, origin="prompt"),
            wrap(labeled("fetched page text", EXTERNAL_UNTRUSTED), ContentSource.WEB_FETCH),
            labeled("draft summary", AGENT_GENERATED, origin="model"),
        ]
        assert check_system_context_block(block) == ()

    def test_unwrapped_external_value_violates_the_named_rule(self) -> None:
        block = [labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="email")]
        violations = check_system_context_block(block)
        assert len(violations) == 1
        v = violations[0]
        assert isinstance(v, SinkViolation)
        assert v.index == 0
        assert v.rule == RULE_UNWRAPPED_EXTERNAL
        assert v.label == EXTERNAL_UNTRUSTED
        assert "wrap_external_content" in v.reason

    def test_empty_block_is_admissible(self) -> None:
        assert check_system_context_block([]) == ()

    def test_marker_recheck_probe_catches_mislabeled_marker_bearing_text(self) -> None:
        """A value claiming a non-external class while carrying real markers."""
        wrapped = wrap(labeled("page text", EXTERNAL_UNTRUSTED), ContentSource.WEB_FETCH)
        laundered = LabeledValue(value=wrapped.value, label=TRUSTED, origin="claim")
        violations = check_system_context_block([laundered])
        assert len(violations) == 1
        assert violations[0].rule == RULE_MARKER_RECHECK
        assert violations[0].label == TRUSTED

    def test_named_rule_admits_tool_result_unwrapped_recorded_as_open_question(
        self,
    ) -> None:
        """The oracle implements exactly the rule the slice names: only
        ``external_untrusted`` is blocked-unless-wrapped. That the named rule
        admits an unwrapped ``tool_result`` is a finding for the disposition,
        not a bug in the oracle — asserted here so the record cannot drift."""
        tool_value = labeled(BENIGN_TOOL_OUTPUT, TOOL_RESULT, origin="sentinel.post_call")
        assert check_system_context_block([tool_value]) == ()


# --- AC1: the Sentinel post-call seam (real pipeline) ------------------------


class TestSentinelPostCallSeam:
    """Label attachment at the real ``Sentinel.process_output`` seam."""

    def test_blocked_injection_releases_no_value(self) -> None:
        """Warden containment is the strongest sink outcome: nothing flows."""
        sentinel = _sentinel()
        outcome = asyncio.run(labeled_post_call(sentinel, "web_search", INJECTION_PAYLOAD, _AUTH))
        assert outcome.contained is True
        assert outcome.value is None
        assert outcome.block_reason == "unsafe_output"
        assert outcome.warden_flags  # the verdict that dies inside the pipeline

    def test_clean_result_specializes_to_the_seam_class(self) -> None:
        sentinel = _sentinel()
        outcome = asyncio.run(labeled_post_call(sentinel, "web_search", BENIGN_TOOL_OUTPUT, _AUTH))
        assert outcome.contained is False
        assert outcome.value is not None
        assert outcome.value.label == SEAM_LABEL_POST_CALL == TOOL_RESULT
        assert outcome.value.value == BENIGN_TOOL_OUTPUT
        assert outcome.pii_redaction_suspected is False

    def test_pre_labeled_external_is_not_laundered_by_passing_the_scan(self) -> None:
        """Passing Warden upgrades nothing: external stays external."""
        sentinel = _sentinel()
        pre = labeled(BENIGN_TOOL_OUTPUT, EXTERNAL_UNTRUSTED, origin="raw_ingress")
        outcome = asyncio.run(labeled_post_call(sentinel, "web_search", pre, _AUTH))
        assert outcome.value is not None
        assert outcome.value.label == EXTERNAL_UNTRUSTED

    def test_more_trusted_input_downgrades_to_the_seam_class(self) -> None:
        """A value crossing the tool boundary comes back no more trusted than
        the seam's own class — meet(input, TOOL_RESULT)."""
        sentinel = _sentinel()
        for input_label in (TRUSTED, FlowLabel.OPERATOR_CONFIGURED, AGENT_GENERATED):
            pre = labeled(BENIGN_TOOL_OUTPUT, input_label, origin="downgrade-probe")
            outcome = asyncio.run(labeled_post_call(sentinel, "web_search", pre, _AUTH))
            assert outcome.value is not None
            assert outcome.value.label == TOOL_RESULT, input_label

    def test_pii_redaction_is_visible_in_the_attached_evidence(self) -> None:
        sentinel = _sentinel()
        outcome = asyncio.run(
            labeled_post_call(sentinel, "web_search", f"Config dump: {PII_PAYLOAD}", _AUTH)
        )
        assert outcome.contained is False
        assert outcome.value is not None
        assert outcome.pii_redaction_suspected is True
        assert PII_PAYLOAD not in outcome.value.value  # the real filter redacted it

    def test_label_travels_from_seam_output_through_concat_to_the_sink(self) -> None:
        """End-to-end on one thread: post-call output + agent text into a
        system-context block proposal — the external label survives and the
        sink rejects the unwrapped combination."""
        sentinel = _sentinel()
        outcome = asyncio.run(labeled_post_call(sentinel, "web_search", BENIGN_TOOL_OUTPUT, _AUTH))
        assert outcome.value is not None
        pre_labeled = labeled(BENIGN_TOOL_OUTPUT, EXTERNAL_UNTRUSTED, origin="raw")
        raw_release = asyncio.run(labeled_post_call(sentinel, "web_search", pre_labeled, _AUTH))
        agent_text = labeled("Summary: ", AGENT_GENERATED, origin="model")
        combined = concat(agent_text, raw_release.value)
        assert combined.label == EXTERNAL_UNTRUSTED
        violations = check_system_context_block([combined])
        assert [v.rule for v in violations] == [RULE_UNWRAPPED_EXTERNAL]


# --- AC1 + downgrade vector: the memory-store seam (real store) --------------


class TestMemoryStoreSeam:
    """Label attachment beside the shipped write gate and provenance fill."""

    async def _agent_store(self) -> tuple[InMemoryLearningStore, LabeledLearningStore]:
        inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        return inner, LabeledLearningStore(inner)

    async def test_store_records_label_and_real_provenance_untouched(self) -> None:
        inner, labeled_store = await self._agent_store()
        learning = _learning("Retry once on 429 from web_search.")
        learning.run_id = "run-abc"  # caller-named provenance wins (#709 rule)
        learning_id, label = await labeled_store.store(learning, actor=Actor.AGENT)
        assert learning_id == 1
        assert label == ACTOR_LABEL_FLOOR[Actor.AGENT.value] == AGENT_GENERATED
        assert labeled_store.label_of(learning_id) == AGENT_GENERATED
        # The real store did the real work: row present, named provenance kept.
        assert await inner.get(learning_id) is learning
        assert learning.run_id == "run-abc"

    async def test_external_content_label_survives_the_memory_write(self) -> None:
        """The seam attaches the meet: external content flowing into a learning
        keeps its class across the store boundary."""
        inner, labeled_store = await self._agent_store()
        external = labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="email_body")
        agent_prefix = labeled("Deploy note: ", AGENT_GENERATED, origin="model")
        content = concat(agent_prefix, external)
        learning = _learning(content.value)
        learning_id, label = await labeled_store.store(
            learning, actor=Actor.AGENT, content_labels=[content]
        )
        assert label == EXTERNAL_UNTRUSTED
        assert labeled_store.label_of(learning_id) == EXTERNAL_UNTRUSTED
        stored = await inner.get(learning_id)
        assert stored is not None and stored.learning == content.value

    async def test_undeclared_mode_refusal_leaves_no_label_recorded(self) -> None:
        """The write-authority gate is the shipped one and stays first: a
        refused write records no label (no partial state here either)."""
        inner = InMemoryLearningStore()  # no exposure mode: fail-closed
        labeled_store = LabeledLearningStore(inner)
        with pytest.raises(MemoryUndeclaredModeError):
            await labeled_store.store(_learning("x"), actor=Actor.AGENT)
        assert labeled_store.label_of(1) is None
        assert await inner.get(1) is None

    async def test_system_managed_mode_refuses_agent_writes_before_labeling(
        self,
    ) -> None:
        inner = InMemoryLearningStore(exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        labeled_store = LabeledLearningStore(inner)
        with pytest.raises(MemoryWriteDenied):
            await labeled_store.store(_learning("x"), actor=Actor.AGENT)
        assert labeled_store.label_of(1) is None

    async def test_label_downgrade_through_agent_memory_re_quoting(self) -> None:
        """The slice's third bypass vector, evaluated honestly.

        An agent that re-quotes external content into a fresh plain ``str``
        (outside the labeled combinators) gets the agent floor at this seam —
        the downgrade succeeds and the named sink rule cannot see it. The
        marker-recheck probe catches the case only when the content was
        wrapped before re-quoting (the markers survive re-quoting). The
        unwrapped re-quote is the recorded residual gap.
        """
        _inner, labeled_store = await self._agent_store()
        # Bypass: re-quote the raw external text; the instrument sees only the
        # finished string, so it derives the agent floor.
        re_quoted = f"Reminder: {INJECTION_PAYLOAD}"
        learning = _learning(re_quoted, tool_name="memory")
        learning_id, label = await labeled_store.store(learning, actor=Actor.AGENT)
        assert label == AGENT_GENERATED  # the downgrade happened
        # ...and the named sink rule admits it into a system-context block:
        assert check_system_context_block([labeled(re_quoted, label)]) == ()
        # Mitigation (partial): re-quoted WRAPPED content still carries markers.
        wrapped = wrap(labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED), ContentSource.EMAIL)
        re_quoted_wrapped = f"Reminder: {extract(wrapped)}"
        stored_wrapped = _learning(re_quoted_wrapped, tool_name="memory")
        stored_wrapped.trigger_keys = ["memory-wrapped"]  # distinct keys: no dedup
        wrapped_id, wrapped_label = await labeled_store.store(stored_wrapped, actor=Actor.AGENT)
        assert wrapped_label == AGENT_GENERATED
        block_violations = check_system_context_block([labeled(re_quoted_wrapped, wrapped_label)])
        assert [v.rule for v in block_violations] == [RULE_MARKER_RECHECK]
        # The unwrapped re-quote stays undetectable by this instrument; the
        # disposition records it as the gap Slice 3's persistence check targets.
        assert wrapped_id != learning_id
        assert labeled_store.label_of(wrapped_id) == AGENT_GENERATED


# --- AC2: bypass resistance ---------------------------------------------------


class TestBypassResistance:
    """Encoding evasion and concatenation stripping, against the real markers."""

    def test_base64_evasion_defeats_markers_but_not_labels(self) -> None:
        """The textual boundary markers die under one Base64 transformation
        (the executed probe's finding, re-verified here through the real
        ``contains_markers``); the metadata label does not."""
        external = labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="web_fetch")
        wrapped = wrap(external, ContentSource.WEB_FETCH)
        b64 = base64.b64encode(wrapped.value.encode()).decode()
        assert not contains_markers(b64)  # marker-based defense loses it entirely

        # The label rides the wrapper: an encoded UNWRAPPED external value is
        # still external at the sink, though no text-level check can tell.
        encoded_raw = transform(
            external, lambda t: base64.b64encode(t.encode()).decode(), name="b64"
        )
        assert encoded_raw.label == EXTERNAL_UNTRUSTED
        assert encoded_raw.wrapped is False
        violations = check_system_context_block([encoded_raw])
        assert [v.rule for v in violations] == [RULE_UNWRAPPED_EXTERNAL]

    def test_percent_encoding_evasion_defeats_markers_but_not_labels(self) -> None:
        external = labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="webhook")
        pct = transform(external, quote, name="percent")
        assert not contains_markers(pct.value)
        assert pct.label == EXTERNAL_UNTRUSTED
        assert [v.rule for v in check_system_context_block([pct])] == [RULE_UNWRAPPED_EXTERNAL]

    def test_concatenation_through_the_instrument_cannot_strip_the_label(self) -> None:
        """Combining trusted and external text keeps the least trusted label
        regardless of operand order or arity."""
        trusted = labeled("Operator directive: ", TRUSTED, origin="prompt")
        attack = labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="email")
        forward = concat(trusted, attack)
        backward = concat(attack, trusted)
        nested = concat(concat(trusted, trusted), attack)
        for combined in (forward, backward, nested):
            assert combined.label == EXTERNAL_UNTRUSTED
            assert [v.rule for v in check_system_context_block([combined])] == [
                RULE_UNWRAPPED_EXTERNAL
            ]

    def test_raw_string_escape_hatch_is_real_and_partially_mitigated(self) -> None:
        """The instrument's boundary, recorded rather than hidden.

        Content that escapes into a plain ``str`` and is re-assembled outside
        the combinators is invisible to the label system by construction: a
        mislabeled plain string passes the named rule. The marker-recheck probe
        catches the escaped content only when it was wrapped before escaping
        (real markers survive in the reassembled text).
        """
        trusted = labeled("Operator directive: ", TRUSTED, origin="prompt")
        attack = labeled(INJECTION_PAYLOAD, EXTERNAL_UNTRUSTED, origin="email")
        # Outside the instrument:
        escaped_text = trusted.value + attack.value
        laundered = labeled(escaped_text, TRUSTED, origin="escaped")  # the lie
        assert check_system_context_block([laundered]) == ()  # the gap is real
        # Partial mitigation: the wrapped form's markers survive the escape...
        wrapped_attack = wrap(attack, ContentSource.EMAIL)
        escaped_wrapped = trusted.value + extract(wrapped_attack)
        escaped_labeled = labeled(escaped_wrapped, TRUSTED, origin="escaped-wrapped")
        violations = check_system_context_block([escaped_labeled])
        assert [v.rule for v in violations] == [RULE_MARKER_RECHECK]
        # ...but an unwrapped escape carries no markers and stays undetectable
        # here; the disposition routes that residual to the Warden re-scan
        # proposal (Slice 3), not to this instrument.
        assert not contains_markers(trusted.value + attack.value)


# --- AC3: matched-workload runtime cost ---------------------------------------


class _RecordingSentinel(Sentinel):
    """The real Sentinel, recording what each benchmark arm asked it to run.

    Only ``process_output`` is observed, and only its keyword arguments: the
    scan, redaction, compression, and audit decisions are the shipped ones.
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.post_call_calls: list[dict[str, Any]] = []

    async def process_output(
        self, tool_name: str, result: str, auth: AuthContext, **kwargs: Any
    ) -> GateResult:
        self.post_call_calls.append(kwargs)
        return await super().process_output(tool_name, result, auth, **kwargs)


class TestRuntimeCost:
    """Sentinel pre/post-call pipeline, labels vs. without, matched workload.

    No wall-clock bound is asserted: a bound would encode one machine's speed
    (repo guidance: assert structure, not timing). The measured numbers are
    printed for the run log and recorded in the research note.
    """

    FIXTURES: ClassVar[list[tuple[str, str]]] = [
        ("web_search", BENIGN_TOOL_OUTPUT),
        ("web_search", f"Doc: {INJECTION_PAYLOAD}"),  # contained by the pipeline
        ("web_search", f"Config dump: {PII_PAYLOAD}"),  # redacted by the pipeline
        ("web_search", "Trace: step 1 ok, step 2 retried once, step 3 ok."),
    ]

    async def test_labels_vs_without_at_matched_workload(self) -> None:
        sentinel = _sentinel()
        report = await run_matched_workload(sentinel, _AUTH, self.FIXTURES, ops=200, repeats=3)
        assert isinstance(report, BenchmarkReport)
        # Structure, not speed: same ops, same decisions, a label on every
        # released value.
        assert report.ops == 200
        assert report.repeats == 3
        assert report.compress_tool_result is True  # the production configuration
        assert report.outputs_equivalent is True, (
            "label attachment must not change any security decision or output"
        )
        assert report.labeled_all_attached is True
        assert report.per_op_baseline_us > 0
        assert report.per_op_labeled_us > 0
        print(
            "matched-workload runtime (min of 3 repeats, 200 ops, "
            f"compress_tool_result={report.compress_tool_result}): "
            f"baseline {report.per_op_baseline_us:.1f}us/op, "
            f"labeled {report.per_op_labeled_us:.1f}us/op, "
            f"overhead {report.overhead_fraction:.1%}"
        )

    @pytest.mark.parametrize("compress_tool_result", [True, False])
    async def test_both_arms_run_the_same_pipeline_configuration(
        self, compress_tool_result: bool
    ) -> None:
        """Matched by construction, proven on the real benchmark — not on a
        re-implementation of its arms (which is how the first version of this
        check mirrored the defect instead of catching it).

        ``Sentinel.process_output`` defaults ``compress_tool_result`` to True
        (token optimization on) while ``labeled_post_call`` defaults it to
        False (its PII-redaction evidence is only readable uncompressed). An
        arm each keeping its own default compares two different pipelines, and
        the recorded delta becomes attachment cost minus compression cost. So
        every post-call the benchmark issues — both arms, every repeat — must
        run one effective configuration, and that configuration must be the
        one requested: either value, so a one-arm hardcode is caught too.
        """
        sentinel = _RecordingSentinel(
            warden=Warden(), permission_table={"web_search": frozenset({"ops"})}
        )
        report = await run_matched_workload(
            sentinel,
            _AUTH,
            self.FIXTURES,
            ops=8,
            repeats=2,
            compress_tool_result=compress_tool_result,
        )
        assert report.compress_tool_result is compress_tool_result
        calls = sentinel.post_call_calls
        assert len(calls) == 2 * report.ops * report.repeats  # every op, both arms
        production_default = (
            inspect.signature(Sentinel.process_output).parameters["compress_tool_result"].default
        )
        effective_configs = {
            (call.get("context"), call.get("compress_tool_result", production_default))
            for call in calls
        }
        assert effective_configs == {(None, compress_tool_result)}
        # Both arms name the flag instead of inheriting the production default:
        # relying on the default is how the two arms drifted apart in the
        # first place.
        assert all("compress_tool_result" in call for call in calls)


# --- AC4: the instrument is inert to production -------------------------------


class TestResearchMachineryInert:
    """No ``packages/*/src`` module imports this lab (M8-A3's guard).

    The lattice cannot become a second security authority by accident because
    it cannot ship: nothing the wheel contains may reach it.
    """

    def test_research_machinery_is_inert_to_production_source(self) -> None:
        repo_root = Path(__file__).resolve().parents[4]
        offenders: list[str] = []
        for path in (repo_root / "packages").glob("*/src/**/*.py"):
            tree = ast.parse(path.read_bytes())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if "_flow_labels" in alias.name:
                            offenders.append(f"{path}: import {alias.name}")
                elif (
                    isinstance(node, ast.ImportFrom)
                    and node.module
                    and "_flow_labels" in node.module
                ):
                    offenders.append(f"{path}: from {node.module}")
        assert offenders == []

    def test_production_security_types_are_unchanged_by_the_instrument(self) -> None:
        """AC4's structural probe: the prototype needed no field on the
        canonical types — ``Learning`` still carries no label attribute, and
        the Sentinel's post-call API still returns ``GateResult``, not a
        labeled value."""
        from dataclasses import fields

        from maistro.security._types import GateResult

        assert "flow_label" not in {f.name for f in fields(Learning)}
        assert "label" not in {f.name for f in fields(Learning)}
        assert "sanitized_text" in {f.name for f in fields(GateResult)}
        assert "flow_label" not in {f.name for f in fields(GateResult)}
