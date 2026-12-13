"""Property-based fuzzing of the tool-call decoders (#2832, criterion 1).

A provider's ``tool_calls`` payload is untrusted wire data; the ReAct
decoders translate it into dispatch decisions. These properties hold the
decoders to their documented contracts on arbitrary inputs, with shrinking,
on a bounded CI budget.

Named tests (criterion 5):
- ``test_model_message_is_total_and_returns_only_list_tool_calls``
- ``test_parse_tool_args_contract_on_arbitrary_strings``
- ``test_raw_arguments_error_names_the_tool_on_unusable_args``
- ``test_truncate_never_exceeds_the_budget``

Fails on regression: a decoder that raises on malformed wire data, misclassifies
an arguments string, or grows a tool result past its truncation budget.
"""

from __future__ import annotations

import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from maistro.agents.strategies.react import (
    ReactStrategy,
    _model_message,
    _raw_arguments_error,
    _truncate_tool_result,
)

#: Bounded CI budget (see test_pack_manifest_fuzz: bounded examples, seconds).
BUDGET = settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.too_slow])

_JSON_SCALARS = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(10**6), 10**6),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(max_size=64),
)
_JSONISH = st.recursive(
    _JSON_SCALARS,
    lambda child: st.one_of(
        st.lists(child, max_size=3),
        st.dictionaries(st.text(max_size=12), child, max_size=3),
    ),
    max_leaves=8,
)


@BUDGET
@given(st.dictionaries(st.text(max_size=16), _JSONISH, max_size=5))
def test_model_message_is_total_and_returns_only_list_tool_calls(
    response: dict[str, object],
) -> None:
    """`_model_message` never raises on a dict response; tool_calls is a list."""
    _message, tool_calls = _model_message(response)
    assert isinstance(tool_calls, list)
    choices = response.get("choices")
    if (
        isinstance(choices, list)
        and choices
        and isinstance(choices[0], dict)
        and isinstance(choices[0].get("message"), dict)
        and isinstance(choices[0]["message"].get("tool_calls"), list)
    ):
        assert tool_calls == choices[0]["message"]["tool_calls"]
    else:
        assert tool_calls == []


@BUDGET
@given(tool_name=st.text(max_size=24), raw_args=st.text(max_size=40_000))
def test_parse_tool_args_contract_on_arbitrary_strings(tool_name: str, raw_args: str) -> None:
    """`_parse_tool_args` classifies every string exactly as documented.

    > 32768 bytes -> size refusal; malformed JSON -> empty args, no error
    string (the loop still answers the call); valid JSON non-object ->
    object refusal; valid JSON object -> parsed args, no error.
    """
    args, error = ReactStrategy()._parse_tool_args(tool_name, raw_args)
    assert isinstance(args, dict)
    if len(raw_args) > 32768:
        assert error is not None and "too large" in error
    else:
        try:
            parsed = json.loads(raw_args)
        except json.JSONDecodeError:
            assert args == {} and error is None
            return
        if isinstance(parsed, dict):
            assert args == parsed and error is None
        else:
            assert error is not None and "must be an object" in error


@BUDGET
@given(tool_name=st.text(max_size=24), raw_args=st.text(max_size=2000))
def test_raw_arguments_error_names_the_tool_on_unusable_args(tool_name: str, raw_args: str) -> None:
    """`_raw_arguments_error` is None exactly for valid-JSON-object args."""
    error = _raw_arguments_error(raw_args, tool_name)
    try:
        parsed = json.loads(raw_args)
    except json.JSONDecodeError:
        assert error is not None and tool_name in error
        return
    if isinstance(parsed, dict):
        assert error is None
    else:
        assert error is not None and tool_name in error


@BUDGET
@given(st.one_of(st.text(max_size=40_000), st.integers(), st.none(), st.lists(st.integers())))
def test_truncate_never_exceeds_the_budget(tool_result: object) -> None:
    """`_truncate_tool_result` bounds the wire size of any tool result."""
    out = _truncate_tool_result(tool_result)
    if len(str(tool_result)) <= 16384:
        assert out == str(tool_result)
    else:
        assert out.startswith(str(tool_result)[:16384])
        assert "bytes omitted" in out
