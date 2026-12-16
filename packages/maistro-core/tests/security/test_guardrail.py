from __future__ import annotations

from maistro.security.guardrail import (
    GuardrailAction,
    GuardrailResult,
    GuardrailThresholds,
    LoopPattern,
    ToolCallRecord,
    ToolGuardrail,
    _canonical_args,
    _hash,
)


def _call(
    guardrail: ToolGuardrail,
    tool: str,
    args: dict | None = None,
    result: object = None,
    error: str | None = None,
) -> GuardrailResult:
    return guardrail.record(tool, args or {}, result=result, error=error)


class TestGuardrailThresholds:
    def test_defaults(self):
        t = GuardrailThresholds()
        assert t.warn_after == 2
        assert t.block_after == 4
        assert t.same_tool_failure_warn == 3
        assert t.same_tool_failure_block == 5
        assert t.idempotent_warn == 2
        assert t.idempotent_block == 3


class TestToolGuardrailExactRepeat:
    def test_first_call_allowed(self):
        g = ToolGuardrail()
        r = _call(g, "read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.ALLOW

    def test_warn_on_repeat(self):
        g = ToolGuardrail()
        _call(g, "read_file", {"path": "/tmp/x"})
        _call(g, "read_file", {"path": "/tmp/x"})
        r = _call(g, "read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.WARN
        assert r.pattern == LoopPattern.EXACT_REPEAT
        assert r.repeat_count == 3

    def test_block_on_excessive_repeat(self):
        g = ToolGuardrail()
        for _ in range(4):
            _call(g, "read_file", {"path": "/tmp/x"})
        r = _call(g, "read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.BLOCK
        assert r.pattern == LoopPattern.EXACT_REPEAT

    def test_different_args_not_counted(self):
        g = ToolGuardrail()
        _call(g, "read_file", {"path": "/tmp/a"})
        _call(g, "read_file", {"path": "/tmp/b"})
        r = _call(g, "read_file", {"path": "/tmp/c"})
        assert r.action == GuardrailAction.ALLOW

    def test_different_tools_not_counted(self):
        g = ToolGuardrail()
        _call(g, "read_file", {"path": "/tmp/x"})
        _call(g, "write_file", {"path": "/tmp/x"})
        r = _call(g, "list_dir", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.ALLOW

    def test_custom_thresholds(self):
        g = ToolGuardrail(GuardrailThresholds(warn_after=1, block_after=2))
        _call(g, "read_file", {"path": "/tmp/x"})
        r = _call(g, "read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.WARN
        r = _call(g, "read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.BLOCK


class TestToolGuardrailSameToolFailures:
    def test_warn_on_repeated_failures(self):
        g = ToolGuardrail(GuardrailThresholds(same_tool_failure_warn=2, same_tool_failure_block=4))
        _call(g, "exec", {"cmd": "ls"}, error="permission denied")
        _call(g, "exec", {"cmd": "pwd"}, error="permission denied")
        r = _call(g, "exec", {"cmd": "whoami"}, error="permission denied")
        assert r.action == GuardrailAction.WARN
        assert r.pattern == LoopPattern.SAME_TOOL_FAILURES

    def test_block_on_excessive_failures(self):
        g = ToolGuardrail(GuardrailThresholds(same_tool_failure_warn=1, same_tool_failure_block=3))
        for i in range(3):
            _call(g, "exec", {"cmd": f"cmd{i}"}, error="fail")
        r = _call(g, "exec", {"cmd": "another"}, error="fail")
        assert r.action == GuardrailAction.BLOCK
        assert r.pattern == LoopPattern.SAME_TOOL_FAILURES

    def test_success_does_not_trigger_failure_pattern(self):
        g = ToolGuardrail()
        _call(g, "exec", {"cmd": "ls"}, result={"exit_code": 0})
        r = _call(g, "exec", {"cmd": "pwd"}, result={"exit_code": 0})
        assert r.action == GuardrailAction.ALLOW


class TestToolGuardrailIdempotent:
    def test_warn_on_same_result(self):
        g = ToolGuardrail(GuardrailThresholds(idempotent_warn=1, idempotent_block=3))
        _call(g, "read_file", {"path": "/tmp/x"}, result="same content")
        r = _call(g, "read_file", {"path": "/tmp/x"}, result="same content")
        assert r.action == GuardrailAction.WARN
        assert r.pattern == LoopPattern.IDEMPOTENT_NO_PROGRESS

    def test_different_result_not_flagged(self):
        g = ToolGuardrail()
        _call(g, "read_file", {"path": "/tmp/x"}, result="content v1")
        r = _call(g, "read_file", {"path": "/tmp/x"}, result="content v2")
        assert r.action == GuardrailAction.ALLOW

    def test_block_on_idempotent_loop(self):
        g = ToolGuardrail(
            GuardrailThresholds(
                warn_after=10,
                block_after=20,
                idempotent_warn=1,
                idempotent_block=2,
            )
        )
        _call(g, "read_file", {"path": "/tmp/x"}, result="same")
        _call(g, "read_file", {"path": "/tmp/x"}, result="same")
        r = _call(g, "read_file", {"path": "/tmp/x"}, result="same")
        assert r.action == GuardrailAction.BLOCK
        assert r.pattern == LoopPattern.IDEMPOTENT_NO_PROGRESS


class TestToolGuardrailCheck:
    def test_check_before_call(self):
        g = ToolGuardrail()
        for _ in range(4):
            _call(g, "read_file", {"path": "/tmp/x"})
        r = g.check("read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.BLOCK

    def test_check_allows_new_call(self):
        g = ToolGuardrail()
        r = g.check("read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.ALLOW


class TestToolGuardrailReset:
    def test_reset_clears_history(self):
        g = ToolGuardrail()
        for _ in range(5):
            _call(g, "read_file", {"path": "/tmp/x"})
        assert len(g.history) == 5
        g.reset()
        assert len(g.history) == 0
        r = _call(g, "read_file", {"path": "/tmp/x"})
        assert r.action == GuardrailAction.ALLOW


class TestToolGuardrailHistory:
    def test_history_trims(self):
        g = ToolGuardrail(max_history=10)
        for i in range(20):
            _call(g, "read_file", {"path": f"/tmp/{i}"})
        assert len(g.history) == 10

    def test_history_preserves_recent(self):
        g = ToolGuardrail(max_history=5)
        for i in range(10):
            _call(g, "read_file", {"path": f"/tmp/{i}"})
        assert g.history[-1].args_hash != g.history[0].args_hash


class TestToolGuardrailHashConsistency:
    def test_same_args_same_hash(self):
        g = ToolGuardrail()
        _call(g, "test", {"a": 1, "b": 2})
        _call(g, "test", {"b": 2, "a": 1})
        assert g.history[0].args_hash == g.history[1].args_hash

    def test_different_args_different_hash(self):
        g = ToolGuardrail()
        _call(g, "test", {"a": 1})
        _call(g, "test", {"a": 2})
        assert g.history[0].args_hash != g.history[1].args_hash


class TestToolGuardrailPriority:
    def test_exact_repeat_takes_priority_over_same_tool(self):
        g = ToolGuardrail(
            GuardrailThresholds(
                warn_after=2,
                block_after=3,
                same_tool_failure_warn=1,
                same_tool_failure_block=5,
            )
        )
        _call(g, "exec", {"cmd": "ls"}, error="fail")
        _call(g, "exec", {"cmd": "ls"}, error="fail")
        r = _call(g, "exec", {"cmd": "ls"}, error="fail")
        assert r.pattern == LoopPattern.EXACT_REPEAT


def _find_bracketed_hashes(
    make_payload: object,
    target_hash: str,
) -> tuple[object, object]:
    """Return two payloads whose hashes are strictly < and strictly > target_hash."""
    low = high = None
    for i in range(1, 500):
        payload, h = make_payload(i)  # type: ignore[operator]
        if low is None and h < target_hash:
            low = payload
        if high is None and h > target_hash:
            high = payload
        if low is not None and high is not None:
            return low, high
    raise AssertionError("could not bracket hash")


class TestGuardrailMutationHardening:
    def test_defaults_hash_length_thresholds_property_and_history_cap(self) -> None:
        default_result = GuardrailResult()
        assert default_result.repeat_count == 0
        default_rec = ToolCallRecord(tool_name="t", args_hash="abc")
        assert default_rec.timestamp == 0.0

        g = ToolGuardrail()
        assert g.thresholds == GuardrailThresholds()

        # Default max_history == 200 and preserves most recent 200 (not slicing from front)
        for i in range(200):
            _call(g, f"t{i}", {"i": i})
        assert len(g.history) == 200
        assert len(g.history[0].args_hash) == 16
        assert g.history[0].tool_name == "t0"

        _call(g, "t200", {"i": 200})
        assert len(g.history) == 200
        assert g.history[0].tool_name == "t1"
        assert g.history[-1].tool_name == "t200"

        # Result hashing sorts dict keys deterministically
        g2 = ToolGuardrail()
        _call(g2, "t", {"k": 1}, result={"a": 1, "b": 2})
        _call(g2, "t", {"k": 2}, result={"b": 2, "a": 1})
        assert g2.history[0].result_hash == g2.history[1].result_hash

    def test_check_and_exact_repeat_counts_messages_and_distractors(self) -> None:
        target_args = {"k": 0}
        target_hash = _hash(_canonical_args(target_args))
        low_args, high_args = _find_bracketed_hashes(
            lambda i: ({"k": i}, _hash(_canonical_args({"k": i}))),
            target_hash,
        )

        # Odd thresholds (warn_after=3, block_after=5) separate +1 from every binary operator
        g = ToolGuardrail(GuardrailThresholds(warn_after=3, block_after=5))

        # Populate distractors (4 < block_after=5 so _dispatch_block does not latch,
        # while 4 >= warn_after=3 still proves tool_name/args_hash filtering):
        # tool_name < target, tool_name > target, args_hash < target, args_hash > target
        for _ in range(4):
            _call(g, "tool_a", target_args)
            _call(g, "tool_z", target_args)
            _call(g, "tool_m", low_args)  # type: ignore[arg-type]
            _call(g, "tool_m", high_args)  # type: ignore[arg-type]

        # None of those distractors should trigger check() or record() for tool_m + target_args
        def _fresh_name() -> str:
            return "".join(["tool", "_m"])

        assert g.check(_fresh_name(), target_args).action == GuardrailAction.ALLOW

        for idx in range(1, 8):
            r = _call(g, _fresh_name(), target_args)
            chk = g.check(_fresh_name(), target_args)
            if idx < 3:
                assert chk.action == GuardrailAction.ALLOW
            elif idx in (3, 4):
                assert chk.action == GuardrailAction.WARN
                assert chk.repeat_count == idx
                assert f"({idx} times)" in chk.message
            else:
                assert chk.action == GuardrailAction.BLOCK
                assert chk.repeat_count == idx
                assert f"{idx} times" in chk.message

            # record() compares prior exact matches (idx - 1) against warn_after=3 / block_after=5
            if idx <= 3:
                assert r.action == GuardrailAction.ALLOW
            elif idx in (4, 5):
                assert r.action == GuardrailAction.WARN
                assert r.pattern == LoopPattern.EXACT_REPEAT
                assert r.repeat_count == idx
                assert r.message == f"Exact repeat warning: 'tool_m' ({idx} times)"
            else:
                assert r.action == GuardrailAction.BLOCK
                assert r.pattern == LoopPattern.EXACT_REPEAT
                assert r.repeat_count == idx
                assert r.message == f"Exact repeat: 'tool_m' with same args {idx} times"

    def test_same_tool_failures_counts_messages_and_distractors(self) -> None:
        g = ToolGuardrail(
            GuardrailThresholds(
                warn_after=50,
                block_after=100,
                same_tool_failure_warn=3,
                same_tool_failure_block=5,
            )
        )
        # Distractors: other tool errors (< and >) and same-tool successes (error="")
        for i in range(6):
            _call(g, "tool_a", {"i": i}, error="err")
            _call(g, "tool_z", {"i": i}, error="err")
            _call(g, "tool_m", {"ok": i}, result="ok")

        def _fresh_name() -> str:
            return "".join(["tool", "_m"])

        for idx in range(1, 8):
            r = _call(g, _fresh_name(), {"fail": idx}, error="boom")
            if idx <= 3:
                assert r.action == GuardrailAction.ALLOW
            elif idx in (4, 5):
                assert r.action == GuardrailAction.WARN
                assert r.pattern == LoopPattern.SAME_TOOL_FAILURES
                assert r.repeat_count == idx
                assert r.message == f"Same-tool failure warning: 'tool_m' ({idx} failures)"
            else:
                assert r.action == GuardrailAction.BLOCK
                assert r.pattern == LoopPattern.SAME_TOOL_FAILURES
                assert r.repeat_count == idx
                assert r.message == f"Same-tool failures: 'tool_m' failed {idx} times"

    def test_idempotent_no_progress_counts_messages_and_distractors(self) -> None:
        target_args = {"k": 0}
        target_args_hash = _hash(_canonical_args(target_args))
        low_args, high_args = _find_bracketed_hashes(
            lambda i: ({"k": i}, _hash(_canonical_args({"k": i}))),
            target_args_hash,
        )
        target_res = "res_0"
        target_res_hash = _hash(f'"{target_res}"')
        low_res, high_res = _find_bracketed_hashes(
            lambda i: (f"res_{i}", _hash(f'"res_{i}"')),
            target_res_hash,
        )

        # Verify result=None + error=None never enters idempotent branch (kills L173 and -> or)
        g_empty = ToolGuardrail(
            GuardrailThresholds(
                warn_after=50, block_after=100, idempotent_warn=1, idempotent_block=2
            )
        )
        for _ in range(4):
            assert (
                _call(g_empty, "tool_m", target_args, result=None, error=None).action
                == GuardrailAction.ALLOW
            )

        g = ToolGuardrail(
            GuardrailThresholds(
                warn_after=100,
                block_after=200,
                same_tool_failure_warn=100,
                same_tool_failure_block=200,
                idempotent_warn=3,
                idempotent_block=5,
            )
        )

        # Distractors along every predicate axis: tool <, tool >, args <, args >, res <, res >, and prior errors
        for _ in range(6):
            _call(g, "tool_a", target_args, result=target_res)
            _call(g, "tool_z", target_args, result=target_res)
            _call(g, "tool_m", low_args, result=target_res)  # type: ignore[arg-type]
            _call(g, "tool_m", high_args, result=target_res)  # type: ignore[arg-type]
            _call(g, "tool_m", target_args, result=low_res)
            _call(g, "tool_m", target_args, result=high_res)
            _call(g, "tool_m", target_args, result=target_res, error="err")

        def _fresh_name() -> str:
            return "".join(["tool", "_m"])

        for idx in range(1, 8):
            r = _call(g, _fresh_name(), target_args, result=target_res)
            if idx <= 3:
                assert r.action == GuardrailAction.ALLOW
            elif idx in (4, 5):
                assert r.action == GuardrailAction.WARN
                assert r.pattern == LoopPattern.IDEMPOTENT_NO_PROGRESS
                assert r.repeat_count == idx
                assert r.message == f"Idempotent warning: 'tool_m' same result ({idx} times)"
            else:
                assert r.action == GuardrailAction.BLOCK
                assert r.pattern == LoopPattern.IDEMPOTENT_NO_PROGRESS
                assert r.repeat_count == idx
                assert (
                    r.message
                    == f"Idempotent no-progress: 'tool_m' returning same result {idx} times"
                )
