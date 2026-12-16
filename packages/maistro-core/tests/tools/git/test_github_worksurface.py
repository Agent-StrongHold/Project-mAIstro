"""Tests for governed read-only GitHub worksurface boundary (#2808)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from maistro.tools.git.github_worksurface import (
    GitHubCheckRun,
    GitHubChecksSummary,
    GitHubWorksurfaceReadError,
    _auth_headers,
    _closing_keyword_evidence,
    _collect_pr_links,
    _extract_author_login,
    _extract_issue_labels,
    _extract_next_page_cursor,
    _heuristic_mention_evidence,
    _parse_rate_limit,
    _project_changed_files,
    _project_issue_item,
    _timeline_event_pr_link,
    _timeline_linked_pr_numbers,
    fetch_issue_linked_prs,
    fetch_issues,
    fetch_pr_checks,
    fetch_pull_request,
    fetch_repository,
    parse_repo_full_name,
    sanitize_untrusted_text,
    summarize_checks,
    trusted_github_web_url,
)
from maistro.tools.git.server import github_get_pr_checks, github_list_linked_prs


def _mock_client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


class TestValidationAndSanitization:
    @pytest.mark.parametrize(
        "bad",
        [
            "",
            "just-owner",
            "https://github.com/org/repo",
            "org/repo/extra",
            "../etc/passwd",
            "org/..",
            "org/repo with space",
        ],
    )
    def test_parse_repo_full_name_refuses_invalid_inputs(self, bad: str) -> None:
        with pytest.raises(ValueError, match="owner/name"):
            parse_repo_full_name(bad)

    def test_parse_repo_full_name_accepts_canonical_slug(self) -> None:
        assert parse_repo_full_name("Agent-StrongHold/Project-mAIstro") == (
            "Agent-StrongHold",
            "Project-mAIstro",
        )

    def test_trusted_github_web_url_rejects_untrusted_schemes_and_hosts(self) -> None:
        assert trusted_github_web_url("https://github.com/org/repo/issues/42") == (
            "https://github.com/org/repo/issues/42"
        )
        assert trusted_github_web_url(None) is None
        assert trusted_github_web_url("   ") is None
        assert trusted_github_web_url("javascript:alert(1)") is None
        assert trusted_github_web_url("http://github.com/org/repo") is None
        assert trusted_github_web_url("https://evil.example/org/repo") is None
        assert trusted_github_web_url("https://user:pass@github.com/org/repo") is None

    def test_sanitize_untrusted_text_redacts_tokens_and_strips_control_chars(self) -> None:
        raw = "Title\x00with\x07secret ghp_" + "A" * 38
        cleaned = sanitize_untrusted_text(raw, max_len=200)
        assert "\x00" not in cleaned
        assert "\x07" not in cleaned
        assert "ghp_" not in cleaned
        assert sanitize_untrusted_text(None, max_len=200) == ""
        assert sanitize_untrusted_text("  \x00  ", max_len=200) == ""
        assert "Authorization" not in _auth_headers(None)
        assert _parse_rate_limit({"Retry-After": "12", "X-RateLimit-Reset": "1893456000"})[0] == 12
        assert _extract_next_page_cursor({}) is None
        assert _closing_keyword_evidence("fixes #99", 42) is None
        assert _heuristic_mention_evidence("see #99", 42) is None
        assert _extract_issue_labels("not-a-list") == ()
        assert _extract_issue_labels([{"name": "   "}, "bug"]) == ("bug",)
        assert _extract_author_login("not-a-dict") == ""
        assert _project_issue_item({"number": 0}, web_base="https://github.com") is None
        assert _project_changed_files("not-a-list") == ()
        assert _project_changed_files(["not-a-dict"]) == ()
        assert _timeline_event_pr_link("not-a-dict") is None
        assert _timeline_event_pr_link({"event": "commented"}) is None
        assert _timeline_event_pr_link({"event": "cross-referenced", "source": {}}) is None
        assert (
            _timeline_event_pr_link(
                {
                    "event": "cross-referenced",
                    "source": {"issue": {"pull_request": {}, "number": 0}},
                }
            )
            is None
        )
        assert _timeline_linked_pr_numbers("not-a-list") == {}
        # Cross-repository timeline cross-references MUST be filtered out against expected_repo.
        assert (
            _timeline_event_pr_link(
                {
                    "event": "cross-referenced",
                    "source": {
                        "issue": {
                            "number": 81,
                            "pull_request": {
                                "url": "https://api.github.com/repos/other/repo/pulls/81"
                            },
                            "repository": {"full_name": "other/repo"},
                        }
                    },
                },
                expected_repo="org/repo",
            )
            is None
        )
        assert (
            _timeline_event_pr_link(
                {
                    "event": "cross-referenced",
                    "source": {
                        "issue": {
                            "number": 81,
                            "pull_request": {},
                            "repository_url": "https://api.github.com/repos/other/repo",
                        }
                    },
                },
                expected_repo="org/repo",
            )
            is None
        )
        assert (
            _timeline_event_pr_link(
                {
                    "event": "cross-referenced",
                    "source": {
                        "issue": {
                            "number": 81,
                            "pull_request": {},
                            "html_url": "https://github.com/other/repo/pull/81",
                        }
                    },
                },
                expected_repo="org/repo",
            )
            is None
        )
        assert _timeline_event_pr_link(
            {
                "event": "cross-referenced",
                "source": {
                    "issue": {
                        "number": 81,
                        "pull_request": {},
                        "repository": {"full_name": "org/repo"},
                    }
                },
            },
            expected_repo="org/repo",
        ) == (81, "timeline:cross-referenced")
        assert _collect_pr_links("not-a-list", 42, {}) == ({}, {})
        assert _collect_pr_links(["bad", {"number": 5, "title": "no match"}], 42, {})[1] == {}


class TestSummarizeChecksTruthfulness:
    def _run(
        self,
        check_id: int,
        name: str,
        *,
        status: str = "completed",
        conclusion: str | None = "success",
        head_sha: str = "aaaaaaa1111111",
    ) -> GitHubCheckRun:
        return GitHubCheckRun(
            check_run_id=check_id,
            name=name,
            status=status,  # type: ignore[arg-type]
            conclusion=conclusion,  # type: ignore[arg-type]
            head_sha=head_sha,
        )

    def test_empty_checks_never_report_passing(self) -> None:
        summary = summarize_checks("aaaaaaa1111111", [])
        assert summary.overall_state == "no_checks"
        assert summary.total_count == 0
        assert summary.passed_count == 0
        with pytest.raises(ValueError, match="unsupported check status"):
            self._run(99, "bad", status="invalid")
        with pytest.raises(ValueError, match="unsupported checks overall state"):
            GitHubChecksSummary(
                head_sha="aaaaaaa1111111",
                overall_state="invalid",
                total_count=0,
                passed_count=0,
                failed_count=0,
                pending_count=0,
                skipped_count=0,
                cancelled_count=0,
                observed_at="2026-01-01T00:00:00Z",
            )

    def test_all_passing_checks_report_passing(self) -> None:
        summary = summarize_checks("aaaaaaa1111111", [self._run(1, "unit"), self._run(2, "lint")])
        assert summary.overall_state == "passing"
        assert summary.passed_count == 2
        assert summary.failed_count == 0

    def test_failing_check_dominates_passing_and_pending(self) -> None:
        runs = [
            self._run(1, "lint", conclusion="success"),
            self._run(2, "unit", conclusion="failure"),
            self._run(3, "e2e", status="in_progress", conclusion=None),
        ]
        summary = summarize_checks("aaaaaaa1111111", runs)
        assert summary.overall_state == "failing"
        assert summary.passed_count == 1
        assert summary.failed_count == 1
        assert summary.pending_count == 1

    def test_pending_cancelled_and_skipped_states(self) -> None:
        pending = summarize_checks(
            "aaaaaaa1111111",
            [self._run(1, "build", status="queued", conclusion=None)],
        )
        assert pending.overall_state == "pending"

        cancelled = summarize_checks(
            "aaaaaaa1111111",
            [self._run(1, "build", conclusion="cancelled")],
        )
        assert cancelled.overall_state == "cancelled"

        skipped = summarize_checks(
            "aaaaaaa1111111",
            [self._run(1, "optional", conclusion="skipped")],
        )
        assert skipped.overall_state == "skipped"


class TestGitHubRestReads:
    @pytest.mark.asyncio
    async def test_fetch_repository_and_paginated_issues_filter_out_prs(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/repos/org/repo":
                return httpx.Response(
                    200,
                    json={
                        "id": 9901,
                        "full_name": "org/repo",
                        "html_url": "https://github.com/org/repo",
                        "default_branch": "develop",
                    },
                )
            if request.url.path == "/repos/org/repo/issues":
                return httpx.Response(
                    200,
                    headers={
                        "Link": '<https://api.github.com/repos/org/repo/issues?page=2>; rel="next"'
                    },
                    json=[
                        {
                            "number": 42,
                            "node_id": "I_kw42",
                            "title": "Live worksurface proof",
                            "state": "open",
                            "user": {"login": "blake"},
                            "labels": [{"name": "priority:P0"}],
                            "html_url": "https://github.com/org/repo/issues/42",
                            "body": "Secret leak ghp_" + "X" * 38,
                        },
                        {
                            "number": 81,
                            "title": "PR returned in issues endpoint",
                            "state": "open",
                            "pull_request": {
                                "url": "https://api.github.com/repos/org/repo/pulls/81"
                            },
                        },
                    ],
                )
            return httpx.Response(404)

        async with _mock_client(handler) as client:
            repo = await fetch_repository("org/repo", token="tok", client=client)
            issues, cursor = await fetch_issues("org/repo", token="tok", client=client)

        assert repo.repo_id == 9901
        assert repo.default_branch == "develop"
        assert cursor == "2"
        assert len(issues) == 1
        assert issues[0].number == 42
        assert "ghp_" not in issues[0].body_excerpt

    @pytest.mark.asyncio
    async def test_fetch_issue_linked_prs_separates_explicit_and_heuristic_and_fork(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path == "/repos/org/repo/issues/42/timeline":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "event": "cross-referenced",
                            "source": {
                                "issue": {
                                    "number": 81,
                                    "pull_request": {
                                        "url": "https://api.github.com/repos/org/repo/pulls/81"
                                    },
                                }
                            },
                        }
                    ],
                )
            if path == "/repos/org/repo/pulls":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "number": 81,
                            "node_id": "PR_81",
                            "title": "Implement worksurface",
                            "state": "open",
                            "body": "Closes #42",
                            "base": {"ref": "develop", "sha": "1111111aaaaaaaa"},
                            "head": {
                                "ref": "feat/42",
                                "sha": "3a9bbbb2222222",
                                "repo": {"full_name": "contributor/repo"},
                            },
                            "html_url": "https://github.com/org/repo/pull/81",
                            "changed_files": 2,
                            "additions": 10,
                            "deletions": 2,
                        },
                        {
                            "number": 82,
                            "node_id": "PR_82",
                            "title": "Related cleanup mentioning #42",
                            "state": "closed",
                            "merged_at": "2026-12-14T10:00:00Z",
                            "body": "Touches areas near #42",
                            "base": {"ref": "develop", "sha": "1111111aaaaaaaa"},
                            "head": {
                                "ref": "chore/cleanup",
                                "sha": "9999999cccccccc",
                                "repo": {"full_name": "org/repo"},
                            },
                            "html_url": "https://github.com/org/repo/pull/82",
                            "changed_files": 1,
                            "additions": 3,
                            "deletions": 1,
                        },
                    ],
                )
            if path in ("/repos/org/repo/pulls/81/files", "/repos/org/repo/pulls/82/files"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "filename": "src/app.py",
                            "status": "modified",
                            "additions": 10,
                            "deletions": 2,
                            "patch": "@@ -1 +1 @@\n+hello",
                        }
                    ],
                )
            return httpx.Response(404)

        async with _mock_client(handler) as client:
            prs = await fetch_issue_linked_prs("org/repo", 42, token="tok", client=client)

        assert [p.number for p in prs] == [81, 82]
        assert prs[0].linkage_kind == "explicit"
        assert prs[0].linkage_evidence == "timeline:cross-referenced"
        assert prs[0].is_fork is True
        assert prs[0].head_repo_full_name == "contributor/repo"
        assert prs[1].linkage_kind == "heuristic"
        assert prs[1].linkage_evidence == "mention:#42"
        assert prs[1].merged is True
        assert prs[1].state == "closed"

    @pytest.mark.asyncio
    async def test_fetch_pr_checks_quarantines_mismatched_head_sha(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "check_runs": [
                        {
                            "id": 101,
                            "name": "unit",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": "0000000abcdef0",
                            "html_url": "https://github.com/org/repo/runs/101",
                        }
                    ]
                },
            )

        async with _mock_client(handler) as client:
            with pytest.raises(GitHubWorksurfaceReadError) as exc_info:
                await fetch_pr_checks(
                    "org/repo",
                    "1111111abcdef0",
                    expected_head_sha="1111111abcdef0",
                    token="tok",
                    client=client,
                )
        assert exc_info.value.kind == "stale_head_quarantined"

        # Multi-page check runs: page 1 succeeds, page 2 fails -> overall MUST be failing with total=2.
        def paged_handler(request: httpx.Request) -> httpx.Response:
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(
                    200,
                    headers={
                        "Link": '<https://api.github.com/repos/org/repo/commits/1111111abcdef0/check-runs?per_page=100&page=2>; rel="next"'
                    },
                    json={
                        "total_count": 2,
                        "check_runs": [
                            {
                                "id": 201,
                                "name": "lint",
                                "status": "completed",
                                "conclusion": "success",
                                "head_sha": "1111111abcdef0",
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "total_count": 2,
                    "check_runs": [
                        {
                            "id": 202,
                            "name": "integration",
                            "status": "completed",
                            "conclusion": "failure",
                            "head_sha": "1111111abcdef0",
                        }
                    ],
                },
            )

        async with _mock_client(paged_handler) as client:
            summary = await fetch_pr_checks(
                "org/repo", "1111111abcdef0", token="tok", client=client
            )
        assert summary.total_count == 2
        assert summary.passed_count == 1
        assert summary.failed_count == 1
        assert summary.overall_state == "failing"

        # Truncated check-run response (reported total exceeds fetched runs) -> degraded, NEVER passing.
        def truncated_handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "total_count": 5000,
                    "check_runs": [
                        {
                            "id": 301,
                            "name": "lint",
                            "status": "completed",
                            "conclusion": "success",
                            "head_sha": "1111111abcdef0",
                        }
                    ],
                },
            )

        async with _mock_client(truncated_handler) as client:
            trunc = await fetch_pr_checks("org/repo", "1111111abcdef0", token="tok", client=client)
        assert trunc.overall_state == "degraded"

        # Direct PR fetch resolves an explicit PR within the bound repo and fails truthfully if invalid.
        def direct_pr_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/repos/org/repo/pulls/99":
                return httpx.Response(
                    200,
                    json={
                        "number": 99,
                        "title": "Direct PR #99",
                        "state": "open",
                        "draft": False,
                        "merged": False,
                        "html_url": "https://github.com/org/repo/pull/99",
                        "head": {
                            "sha": "9999999abcdef0",
                            "ref": "feat/direct",
                            "repo": {"full_name": "org/repo"},
                        },
                        "base": {"ref": "develop", "repo": {"full_name": "org/repo"}},
                        "changed_files": 1,
                        "additions": 3,
                        "deletions": 1,
                    },
                )
            if request.url.path == "/repos/org/repo/pulls/99/files":
                return httpx.Response(200, json=[])
            return httpx.Response(404, json={"message": "Not Found"})

        async with _mock_client(direct_pr_handler) as client:
            pr99 = await fetch_pull_request("org/repo", 99, token="tok", client=client)
            assert pr99.number == 99
            assert pr99.head_sha == "9999999abcdef0"
            with pytest.raises(GitHubWorksurfaceReadError):
                await fetch_pull_request("org/repo", 404, token="tok", client=client)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status_code", "headers", "expected_kind"),
        [
            (401, {}, "disconnected_credential"),
            (403, {}, "restricted_object"),
            (404, {}, "restricted_object"),
            (429, {"Retry-After": "45"}, "rate_limited"),
            (
                403,
                {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1893456000"},
                "rate_limited",
            ),
            (502, {}, "network_error"),
        ],
    )
    async def test_upstream_http_errors_classify_honestly(
        self, status_code: int, headers: dict[str, str], expected_kind: str
    ) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(status_code, headers=headers, json={"message": "err"})

        async with _mock_client(handler) as client:
            with pytest.raises(GitHubWorksurfaceReadError) as exc_info:
                await fetch_issues("org/repo", token="tok", client=client)
        assert exc_info.value.kind == expected_kind
        if status_code == 429:
            assert exc_info.value.retry_after_seconds == 45

    @pytest.mark.asyncio
    async def test_mcp_read_tools_return_structured_payloads(self) -> None:
        with patch(
            "maistro.tools.git.server.fetch_issue_linked_prs",
            new=AsyncMock(return_value=[]),
        ):
            res = await github_list_linked_prs("org/repo", 42)
        assert res["success"] is True
        assert res["linked_pr_count"] == 0

        empty_summary = summarize_checks("3a9bbbb2222222", [])
        with patch(
            "maistro.tools.git.server.fetch_pr_checks",
            new=AsyncMock(return_value=empty_summary),
        ):
            chk = await github_get_pr_checks("org/repo", "3a9bbbb2222222")
        assert chk["success"] is True
        assert chk["overall_state"] == "no_checks"

        # Error paths return structured fail envelopes with honest recoverability
        with patch(
            "maistro.tools.git.server.fetch_issue_linked_prs",
            new=AsyncMock(side_effect=GitHubWorksurfaceReadError("rate_limited", "slow down")),
        ):
            err_pr = await github_list_linked_prs("org/repo", 42)
        assert err_pr["success"] is False
        assert err_pr["error_code"] == "rate_limited"
        assert err_pr["recoverable"] is True

        with patch(
            "maistro.tools.git.server.fetch_pr_checks",
            new=AsyncMock(side_effect=ValueError("bad head sha")),
        ):
            err_chk = await github_get_pr_checks("org/repo", "bad")
        assert err_chk["success"] is False
        assert err_chk["error_code"] == "invalid_input"
        assert err_chk["recoverable"] is False
