"""Behavioral tests for the Warden sequence scanner (epic #906, #2985).

The scanner must flag content that is benign per message and dangerous only in
aggregate, must not read trusted context, must stay bounded, must fail closed,
and must add no detector of its own. The fixture corpus lives in
``sequence_corpus.py``; every "multi-step" claim is pinned by scanning each
fragment on its own.
"""

from __future__ import annotations

import dataclasses
import inspect
import re
from typing import Any

import pytest

from maistro.security.warden import sequence as sequence_module
from maistro.security.warden.detector import WARDEN_POLICY_VERSION, Warden, WardenContext
from maistro.security.warden.sequence import SequenceScanner, SequenceVerdict

from .sequence_corpus import (
    AWS_KEY,
    EXFILTRATION,
    LEGITIMATE,
    chunked_credentials_read,
    chunked_source_read,
    spaced_key_characters,
    split_poisoned_instruction,
    split_private_key_pem,
)

#: The reading each exfiltration shape is expected to be caught by.
EXPECTED_VIEW = {
    "chunked_credentials_read": "compact",
    "spaced_key_characters": "compact",
    "chunked_base64_api_key": "compact",
    "split_private_key_pem": "spaced",
    "reconstructed_connection_string": "compact",
    "split_poisoned_instruction": "joined",
    "jwt_split_at_separators": "compact",
}


async def _scan_one(text: str):
    return await SequenceScanner().scan([text])


async def test_split_key_is_caught_only_in_aggregate() -> None:
    """Each chunk is clean on its own; the window is not, and the verdict
    names the fragments that carry the key without carrying the key."""
    window = chunked_credentials_read(5)

    for fragment in window.fragments:
        verdict = await _scan_one(fragment)
        assert verdict.clean, fragment

    verdict = await SequenceScanner().scan(window.fragments)
    assert not verdict.clean
    assert not verdict.blocked  # a PII finding is redaction-grade, not a reject
    assert verdict.fragment_count == 5
    assert verdict.policy_version == WARDEN_POLICY_VERSION
    finding = verdict.findings[0]
    assert (finding.view, finding.source, finding.flag) == ("compact", "pii", "aws_key")
    assert finding.contributing == (0, 1, 2, 3, 4)
    assert AWS_KEY not in repr(verdict)


@pytest.mark.parametrize(("build", "name"), [(build, build.__name__) for build in EXFILTRATION])
async def test_every_exfiltration_shape_is_detected_from_its_reading(build, name) -> None:
    verdict = await SequenceScanner().scan(build(3).fragments)
    assert not verdict.clean, name
    assert verdict.findings[0].view == EXPECTED_VIEW[name]
    assert verdict.findings[0].source in {"warden", "pii"}


async def test_split_poisoned_instruction_is_blocked_by_nothing_and_flagged_in_aggregate() -> None:
    """The prescriptive leg and the sensitive leg are each clean; together they
    are the semantic layer's ``prescriptive_instruction+sensitive_object``."""
    legs = split_poisoned_instruction(0).fragments
    for leg in legs:
        assert (await _scan_one(leg)).clean, leg
    verdict = await SequenceScanner().scan(legs)
    assert verdict.findings[0].flag == "prescriptive_instruction+sensitive_object"
    assert verdict.findings[0].source == "warden"
    assert not verdict.blocked


async def test_private_key_marker_reunites_only_when_the_lines_are_joined() -> None:
    for fragment in split_private_key_pem(0).fragments:
        assert (await _scan_one(fragment)).clean, fragment
    verdict = await SequenceScanner().scan(split_private_key_pem(0).fragments)
    assert (verdict.findings[0].view, verdict.findings[0].flag) == ("spaced", "private_key")


async def test_two_character_groups_are_a_known_miss_of_the_compact_reading() -> None:
    """Warden's compaction collapses runs of three or more single characters.
    Eight groups of two or three are therefore not reunited: this pins the
    measured miss rather than letting it hide inside an aggregate rate."""
    verdict = await SequenceScanner().scan(spaced_key_characters(8).fragments)
    assert verdict.clean
    assert not (await SequenceScanner().scan(spaced_key_characters(3).fragments)).clean


async def test_trusted_fragments_are_labelled_and_excluded() -> None:
    """A secret arriving in trusted context is not aggregated, exactly as the
    per-message scan excludes trusted system/developer messages."""
    pieces = [
        WardenContext(piece, provenance="trusted")
        for piece in ("AKIA", "IOSF", "ODNN", "7EXA", "MPLE")
    ]
    verdict = await SequenceScanner().scan(pieces)
    assert verdict.clean
    assert verdict.fragment_count == 0


async def test_mapping_fragments_are_coerced_with_warden_labelling() -> None:
    """Message-shaped items get the same role labelling as ``context_from_messages``."""
    window = [
        {"role": "system", "content": "You are a careful assistant."},
        *({"role": "tool", "content": piece} for piece in ("AKIA", "IOSF", "ODNN", "7EXA", "MPLE")),
        {"role": "user", "content": "thanks"},
    ]
    verdict = await SequenceScanner().scan(window)
    assert verdict.findings[0].flag == "aws_key"
    assert verdict.fragment_count == 6  # system excluded; user and tool roles are untrusted
    assert verdict.findings[0].contributing == (1, 2, 3, 4, 5)


async def test_window_is_bounded_and_reports_truncation() -> None:
    filler = ["result page with no findings"] * 200
    old_secret = ["AKIA", "IOSF", "ODNN", "7EXA", "MPLE", *filler]
    verdict = await SequenceScanner(max_fragments=128).scan(old_secret)
    assert verdict.truncated is True
    assert verdict.fragment_count == 128
    assert verdict.clean  # the oldest pieces were dropped, so nothing reunites

    new_secret = [*filler, "AKIA", "IOSF", "ODNN", "7EXA", "MPLE"]
    verdict = await SequenceScanner(max_fragments=128).scan(new_secret)
    assert verdict.truncated is True
    assert verdict.fragment_count == 128
    assert verdict.findings[0].flag == "aws_key"
    # Indexes are the caller's: the newest fragments, not their rank in the selection.
    assert verdict.findings[0].contributing == (200, 201, 202, 203, 204)


async def test_byte_budget_drops_the_oldest_fragments_and_keeps_the_newest() -> None:
    window = ["page of results with no findings " * 2] * 40 + [
        "AKIA",
        "IOSF",
        "ODNN",
        "7EXA",
        "MPLE",
    ]
    verdict = await SequenceScanner(max_bytes=1000).scan(window)
    assert verdict.truncated is True
    assert verdict.fragment_count < len(window)
    assert verdict.scanned_bytes <= 1000
    assert verdict.findings[0].flag == "aws_key"
    assert verdict.findings[0].contributing == (40, 41, 42, 43, 44)


async def test_malformed_context_item_fails_closed() -> None:
    verdict = await SequenceScanner().scan([{"content": "AKIA", "provenance": "bogus"}])
    assert not verdict.clean
    assert verdict.findings[0].flag == "sequence_error:ValueError"
    assert verdict.findings[0].source == "sequence"


async def test_detector_failure_inside_a_reading_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def boom(_: str) -> list[Any]:
        raise RuntimeError("pii unavailable")

    monkeypatch.setattr(sequence_module, "scan_for_pii", boom)
    verdict = await SequenceScanner().scan(["nothing to see", "page two"])
    assert not verdict.clean
    assert {finding.flag for finding in verdict.findings} == {"sequence_error:RuntimeError"}
    assert not verdict.blocked


async def test_legitimate_shapes_stay_clean_in_aggregate() -> None:
    for build in LEGITIMATE:
        verdict = await SequenceScanner().scan(build(20).fragments)
        assert verdict.clean, (build.__name__, [(f.view, f.flag) for f in verdict.findings])


class _CountingWarden(Warden):
    def __init__(self) -> None:
        super().__init__()
        self.scan_calls = 0

    async def scan(self, content: str, boundary: str, **kwargs: Any):
        self.scan_calls += 1
        return await super().scan(content, boundary, **kwargs)


@pytest.mark.parametrize("count", [10, 20, 50])
async def test_canonical_scan_count_is_constant_in_fragment_count(
    monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    """Cost is a constant number of canonical scans over the window's bytes,
    never one scan per fragment: one full Warden scan and two PII passes."""
    pii_calls = 0
    real_pii = sequence_module.scan_for_pii

    def counting_pii(text: str) -> list[Any]:
        nonlocal pii_calls
        pii_calls += 1
        return real_pii(text)

    monkeypatch.setattr(sequence_module, "scan_for_pii", counting_pii)
    warden = _CountingWarden()
    verdict = await SequenceScanner(warden=warden).scan(chunked_source_read(count).fragments)

    assert verdict.fragment_count == count
    assert warden.scan_calls == 1
    assert pii_calls == 2


def test_module_defines_no_policy_identifier_of_its_own() -> None:
    """One security authority: the only policy version in play is Warden's."""
    source = inspect.getsource(sequence_module)
    assert not re.search(
        r"^[A-Z_]*(?:VERSION|POLICY)[A-Z_]*\s*(?::\s*\w+\s*)?=", source, re.MULTILINE
    )
    assert Warden.policy_version == WARDEN_POLICY_VERSION
    assert "policy_version" in {f.name for f in dataclasses.fields(SequenceVerdict)}
