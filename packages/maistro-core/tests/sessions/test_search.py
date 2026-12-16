"""Tests for session search snippet highlighting + cursor pagination (SPEC-250 / ADR-048)."""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta

import pytest

from maistro.sessions.search import (
    SessionSummary,
    make_snippet,
    search_sessions,
)

BASE = datetime(2026, 6, 1, tzinfo=UTC)


def _summary(n: int, body: str = "hello world") -> SessionSummary:
    return SessionSummary(
        session_id=f"s{n}",
        started_at=BASE + timedelta(minutes=n),
        message_count=1,
        title=f"session {n}",
        body=body,
    )


class TestMakeSnippet:
    def test_returns_none_when_query_absent(self) -> None:
        assert make_snippet("hello world", "xyz") is None

    def test_wraps_hit_in_markers(self) -> None:
        snippet = make_snippet("the quick brown fox", "quick")
        assert snippet is not None
        assert "<<quick>>" in snippet

    def test_windows_around_hit(self) -> None:
        body = ("a" * 200) + "TARGET" + ("b" * 200)
        snippet = make_snippet(body, "TARGET", width=10)
        assert snippet is not None
        assert snippet == ("a" * 10) + "<<TARGET>>" + ("b" * 10)

    def test_case_insensitive_match_preserves_body_case(self) -> None:
        snippet = make_snippet("Hello World", "world")
        assert snippet is not None
        assert "<<World>>" in snippet


class TestSearchSessions:
    def test_no_query_returns_reverse_chronological(self) -> None:
        sessions = [_summary(0), _summary(1), _summary(2)]
        page = search_sessions(sessions)
        assert [item.session_id for item in page.items] == ["s2", "s1", "s0"]
        assert all(item.snippet is None for item in page.items)

    def test_query_filters_to_matching_bodies(self) -> None:
        sessions = [_summary(0, "talks about cats"), _summary(1, "talks about dogs")]
        page = search_sessions(sessions, query="cats")
        assert [item.session_id for item in page.items] == ["s0"]
        assert page.items[0].snippet is not None
        assert "<<cats>>" in page.items[0].snippet

    def test_since_filters_out_older_sessions(self) -> None:
        sessions = [_summary(0), _summary(1), _summary(2)]
        page = search_sessions(sessions, since=BASE + timedelta(minutes=1))
        assert [item.session_id for item in page.items] == ["s2", "s1"]

    def test_empty_input_returns_empty_page(self) -> None:
        page = search_sessions([])
        assert page.items == ()
        assert page.next_cursor is None

    def test_cursor_pagination_matches_single_page_reassembly(self) -> None:
        sessions = [_summary(i) for i in range(5)]
        single_page = search_sessions(sessions, limit=5)

        reassembled: list[str] = []
        cursor: str | None = None
        for _ in range(10):
            page = search_sessions(sessions, limit=1, cursor=cursor)
            if not page.items:
                break
            reassembled.extend(item.session_id for item in page.items)
            cursor = page.next_cursor
            if cursor is None:
                break

        assert reassembled == [item.session_id for item in single_page.items]

    def test_next_cursor_none_when_exhausted(self) -> None:
        sessions = [_summary(0), _summary(1)]
        page = search_sessions(sessions, limit=50)
        assert page.next_cursor is None

    def test_default_snippet_width_clamping_kwonly_and_frozen_page(self) -> None:
        assert (
            inspect.signature(make_snippet).parameters["width"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(search_sessions).parameters["query"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        body = ("a" * 100) + "HIT" + ("b" * 100)
        assert make_snippet(body, "HIT") == ("a" * 80) + "<<HIT>>" + ("b" * 80)
        assert make_snippet("abHITcd", "HIT", width=10) == "ab<<HIT>>cd"

        page = search_sessions([_summary(0)])
        with pytest.raises(FrozenInstanceError):
            page.next_cursor = "tampered"  # type: ignore[misc]

    def test_default_limit_50_multi_item_cursor_and_large_limit_equality(self) -> None:
        sessions_51 = [_summary(i) for i in range(51)]
        default_page = search_sessions(sessions_51)
        assert len(default_page.items) == 50
        assert default_page.next_cursor is not None

        page_two = search_sessions([_summary(i) for i in range(4)], limit=2)
        assert [item.session_id for item in page_two.items] == ["s3", "s2"]
        assert page_two.next_cursor is not None
        assert page_two.next_cursor.endswith("|s2")

        # Limit > 256 avoids CPython small-int interning (kills `==` -> `is`).
        large_limit = int("300")
        sessions_300 = [_summary(i) for i in range(large_limit)]
        large_page = search_sessions(sessions_300, limit=large_limit)
        assert large_page.next_cursor is not None
        assert large_page.next_cursor.endswith("|s0")
