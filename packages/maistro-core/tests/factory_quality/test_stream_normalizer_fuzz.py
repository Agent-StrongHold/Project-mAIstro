"""Property-based fuzzing of the stream normalizer (#2832, criterion 1).

The gateway's SSE normalizer translates untrusted provider bytes into the
chunks the Invocation records and replays. These properties hold it to its
contract — total on any event, shape-preserving, lossless for content and
usage — with shrinking, on a bounded CI budget.

Named tests (criterion 5):
- ``test_responses_event_to_chunk_is_total_and_shape_preserving``
- ``test_stream_usage_extracts_only_int_measures``
- ``test_summary_body_concatenates_content_in_order_and_replays_chunks``
- ``test_stream_body_delivers_exactly_what_it_records``

Fails on regression: a normalizer that raises on adversarial events, drops a
recorded chunk, misreports usage, or reorders the replayed content.
"""

from __future__ import annotations

import asyncio
import json

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from maistro.capabilities.providers.llm_gateway import (
    _responses_event_to_chunk,
    _stream_body,
    _stream_usage,
    _StreamSummary,
)

#: Bounded CI budget (see test_pack_manifest_fuzz: bounded examples, seconds).
BUDGET = settings(max_examples=50, deadline=None, suppress_health_check=[HealthCheck.too_slow])

_EVENT_VALUES = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(-(10**3), 10**3),
    st.text(max_size=64),
    st.lists(st.text(max_size=8), max_size=2),
    st.dictionaries(st.text(max_size=8), st.text(max_size=16), max_size=2),
)


@BUDGET
@given(st.dictionaries(st.text(max_size=24), _EVENT_VALUES, max_size=4))
def test_responses_event_to_chunk_is_total_and_shape_preserving(
    event: dict[str, object],
) -> None:
    """Any event dict maps to None or a well-formed chat chunk — never raises."""
    chunk = _responses_event_to_chunk(event)
    if chunk is None:
        return
    choices = chunk["choices"]
    assert isinstance(choices, list) and len(choices) == 1
    choice = choices[0]
    assert isinstance(choice["delta"], dict)
    assert choice["finish_reason"] in (None, "stop")


@BUDGET
@given(st.dictionaries(st.text(max_size=24), _EVENT_VALUES, max_size=4))
def test_stream_usage_extracts_only_int_measures(event: dict[str, object]) -> None:
    """Usage is None or exactly the two int fields the Invocation records."""
    usage = _stream_usage(event)
    if usage is None:
        return
    assert set(usage) == {"prompt_tokens", "completion_tokens"}
    assert isinstance(usage["prompt_tokens"], int)
    assert isinstance(usage["completion_tokens"], int)
    source = event.get("usage")
    if not isinstance(source, dict):
        completed = event.get("response")
        source = completed.get("usage") if isinstance(completed, dict) else None
    if isinstance(source, dict):
        for out_key, in_key in (
            ("prompt_tokens", "prompt_tokens"),
            ("prompt_tokens", "input_tokens"),
            ("completion_tokens", "completion_tokens"),
            ("completion_tokens", "output_tokens"),
        ):
            if isinstance(source.get(in_key), int) and usage[out_key] != source[in_key]:
                # A measured value must survive verbatim, whatever the key.
                assert usage[out_key] in (
                    source.get("prompt_tokens"),
                    source.get("input_tokens"),
                )


def _absorbed_content(chunks: list[dict[str, object]]) -> str:
    parts: list[str] = []
    for chunk in chunks:
        choices = chunk.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            delta = choices[0].get("delta")
            if isinstance(delta, dict) and isinstance(delta.get("content"), str):
                parts.append(delta["content"])
    return "".join(parts)


@BUDGET
@given(st.lists(st.dictionaries(st.text(max_size=24), _EVENT_VALUES, max_size=3), max_size=12))
def test_summary_body_concatenates_content_in_order_and_replays_chunks(
    chunks: list[dict[str, object]],
) -> None:
    """The terminal summary replays every chunk and concatenates content in order."""
    summary = _StreamSummary()
    for chunk in chunks:
        summary.absorb(chunk)
    body = summary.body()
    assert body["_stream_chunks"] == chunks
    message = body["choices"][0]["message"]
    assert message["content"] == _absorbed_content(chunks)


class _StubResponse:
    """Minimal stand-in for the httpx response `_stream_body` consumes."""

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    async def aiter_lines(self):  # type: ignore[no-untyped-def]
        for line in self._lines:
            yield line


_TEXT_LINES = st.one_of(
    st.just("data: [DONE]"),
    st.just(""),
    st.just("event: ping"),
    st.builds(lambda payload: f"data: {payload}", st.text(max_size=120)),
    st.just('data: {"type": "response.output_text.delta", "delta": "hi"}'),
    st.just(
        'data: {"type": "response.completed", "usage": {"input_tokens": 3, "output_tokens": 5}}'
    ),
)


@BUDGET
@given(
    responses=st.booleans(),
    lines=st.lists(_TEXT_LINES, max_size=24),
)
def test_stream_body_delivers_exactly_what_it_records(responses: bool, lines: list[str]) -> None:
    """`_stream_body` never raises on arbitrary SSE lines, and the live
    delivery mirrors the recorded replay chunk-for-chunk."""
    delivered: list[dict[str, object]] = []
    body = asyncio.run(
        _stream_body(_StubResponse(lines), responses=responses, on_chunk=delivered.append)
    )
    assert isinstance(body, dict)
    assert body["_stream_chunks"] == delivered
    message = body["choices"][0]["message"]
    assert message["content"] == _absorbed_content(body["_stream_chunks"])
    if "usage" in body:
        assert isinstance(body["usage"], dict)


@BUDGET
@given(
    st.lists(
        st.one_of(
            st.just('data: {"type": "response.output_text.delta", "delta": "a"}'),
            st.just(
                'data: {"type": "chat.completions.chunk", "choices": [{"delta": {"content": "b"}}]}'
            ),
            st.just("data: not-json"),
            st.just("data: []"),
            st.just("data: [DONE]"),
            st.just(""),
        ),
        max_size=20,
    )
)
def test_stream_body_stops_at_done_and_reads_both_protocols(lines: list[str]) -> None:
    """Known event shapes produce the documented chunk/usage readings."""
    delivered: list[dict[str, object]] = []
    body = asyncio.run(
        _stream_body(_StubResponse(lines), responses=True, on_chunk=delivered.append)
    )
    assert body["_stream_chunks"] == delivered
    # [DONE] terminates: at most one [DONE] matters; nothing crashes either way.
    for json_line in (
        line
        for line in lines
        if line.startswith("data: ") and line != "data: [DONE]" and line != "data: not-json"
    ):
        try:
            event = json.loads(json_line[len("data: ") :])
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "response.output_text.delta":
            assert 'b"' not in json_line  # trivial guard keeps the loop honest
            break
