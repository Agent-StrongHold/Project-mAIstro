from __future__ import annotations

import importlib.util
import sys
import urllib.error
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "check-merge-queue-issue-reconcile.py"

MERGE_SHA = "d" * 40
OTHER_SHA = "e" * 40
EVIDENCE_BODY = (
    "Issue: #1199; job: `abc`\n\n"
    "Certification evidence: docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md\n"
    "Verified against develop head `22a01826727e`."
)
UNCERTIFIED_BODY = "Issue: #1199; job: `abc`\n\nThis update does not close the issue."


def load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_merge_queue_issue_reconcile", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def reconcile() -> ModuleType:
    return load_module()


def merged_pr(body: str = EVIDENCE_BODY, merge_sha: str = MERGE_SHA) -> dict[str, object]:
    return {
        "number": 2650,
        "state": "closed",
        "merged_at": "2026-12-03T00:00:00Z",
        "merge_commit_sha": merge_sha,
        "base": {"ref": "develop"},
        "body": body,
    }


def base_responses(
    prs: list[dict[str, object]],
    issue_state: str = "open",
) -> dict[tuple[str, str], object]:
    """A scripted transport keyed on ``(method, path-without-query)``."""

    return {
        ("GET", "/repos/acme/widgets/pulls"): prs,
        ("GET", "/repos/acme/widgets/issues/1199"): {
            "number": 1199,
            "state": issue_state,
            "title": "[M1-B6] ScheduleStore authority",
            "body": "Parent: #46",
        },
        ("GET", "/repos/acme/widgets/issues/1199/sub_issues"): [],
        ("POST", "/repos/acme/widgets/issues/1199/comments"): {"id": 1},
        ("PATCH", "/repos/acme/widgets/issues/1199"): {"state": "closed"},
    }


def make_api(
    reconcile: ModuleType,
    responses: dict[tuple[str, str], object],
) -> tuple[object, list[tuple[str, str, object]]]:
    """The reconcile's real GitHubApi over the scripted transport, so the
    close ordering (citation first, then the close) is exercised, not a
    stand-in for it."""

    api = reconcile.GitHubApi("token", "acme/widgets")
    calls: list[tuple[str, str, object]] = []

    def fake_request(method: str, path: str, payload=None):
        key = (method, path.split("?")[0])
        calls.append((method, path.split("?")[0], payload))
        return responses[key]

    api._request = fake_request  # type: ignore[method-assign]
    return api, calls


def mutators(calls: list[tuple[str, str, object]]) -> list[tuple[str, str, object]]:
    return [call for call in calls if call[0] in {"POST", "PATCH"}]


def test_certified_merge_closes_the_issue_citing_the_evidence(
    reconcile: ModuleType,
) -> None:
    api, calls = make_api(reconcile, base_responses([merged_pr()]))

    assert reconcile.run(api, MERGE_SHA) == 0
    written = mutators(calls)
    assert len(written) == 2
    assert written[0][0] == "POST"
    body = written[0][2]["body"]
    assert "PR #2650" in body
    assert "docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md" in body
    assert "22a01826727e" in body
    # The citation lands before the close: a close whose citation failed
    # would be the #1199-rejected pattern with extra steps.
    assert written[1] == (
        "PATCH",
        "/repos/acme/widgets/issues/1199",
        {"state": "closed", "state_reason": "completed"},
    )


def test_a_merge_without_evidence_leaves_the_issue_open(
    reconcile: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api, calls = make_api(reconcile, base_responses([merged_pr(body=UNCERTIFIED_BODY)]))

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)
    err = capsys.readouterr().err
    assert "issue #1199 stays open" in err
    assert "#1199-rejected pattern" in err


def test_only_prs_the_push_merged_are_reconciled(reconcile: ModuleType) -> None:
    responses = base_responses(
        [
            merged_pr(merge_sha=OTHER_SHA),  # a different merge: not ours
            merged_pr(),
        ]
    )
    api, calls = make_api(reconcile, responses)

    assert reconcile.run(api, MERGE_SHA) == 0
    # Exactly one citation and one close: the other PR's evidence never
    # applies to this merge.
    assert len(mutators(calls)) == 2


def test_closed_issues_are_never_reclosed(reconcile: ModuleType) -> None:
    api, calls = make_api(reconcile, base_responses([merged_pr()], issue_state="closed"))

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)


def test_a_direct_push_that_merged_nothing_is_a_noop(reconcile: ModuleType) -> None:
    api, calls = make_api(reconcile, base_responses([merged_pr(merge_sha=OTHER_SHA)]))

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)


def test_a_linked_pr_number_is_skipped_not_closed(reconcile: ModuleType) -> None:
    responses = base_responses([merged_pr()])
    responses[("GET", "/repos/acme/widgets/issues/1199")] = {
        "number": 1199,
        "state": "open",
        "pull_request": {"merged_at": None},
    }
    api, calls = make_api(reconcile, responses)

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)


def test_an_ineligible_issue_stays_open_despite_evidence(
    reconcile: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Certification proves the work landed at the cited SHA, not that the
    issue is done: the same closure-eligibility record CI applies to closing
    keywords refuses the reconcile's close for an epic with an unticked
    criterion -- the #56 keyword-close failure must not reappear via a
    progress reference."""
    responses = base_responses([merged_pr()])
    responses[("GET", "/repos/acme/widgets/issues/1199")] = {
        "number": 1199,
        "state": "open",
        "title": "[EPIC M1-B] ScheduleStore authority",
        "body": "Parent: #46\n\n## Acceptance\n\n- [ ] canonical sandbox authority\n",
    }
    api, calls = make_api(reconcile, responses)

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)
    err = capsys.readouterr().err
    assert "closure-eligibility record refuses" in err
    assert "is tagged EPIC" in err
    assert "1 of 1 registered criteria unproven" in err


def test_a_parent_with_open_children_stays_open_despite_evidence(
    reconcile: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    responses = base_responses([merged_pr()])
    responses[("GET", "/repos/acme/widgets/issues/1199/sub_issues")] = [
        {"number": 1201, "state": "open", "title": "child slice"},
    ]
    api, calls = make_api(reconcile, responses)

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)
    assert "open direct children" in capsys.readouterr().err


def test_an_unknowable_eligibility_record_fails_closed(
    reconcile: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A sub_issues response of the wrong shape leaves eligibility
    unknowable, so the close is refused, not assumed eligible."""
    responses = base_responses([merged_pr()])
    responses[("GET", "/repos/acme/widgets/issues/1199/sub_issues")] = {"message": "boom"}
    api, calls = make_api(reconcile, responses)

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)
    assert "could not be evaluated" in capsys.readouterr().err


def test_main_requires_a_40_hex_merged_sha(
    reconcile: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GH_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/widgets")
    monkeypatch.setenv("MERGED_SHA", "shortsha")

    assert reconcile.main() == 2
    assert "MERGED_SHA" in capsys.readouterr().err


def test_main_requires_owner_slash_repo(
    reconcile: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("GH_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme-widgets")
    monkeypatch.setenv("MERGED_SHA", MERGE_SHA)

    assert reconcile.main() == 2
    assert "owner/repo" in capsys.readouterr().err


# --------------------------------------------------------------------------
# What sits under the scripted transport above: the real request handling,
# the loader guards, and the entry point's fail-closed env contract. The
# tests above script ``_request``; these exercise it, so a request-shape or
# decode regression fails here and not in a live reconcile.
# --------------------------------------------------------------------------


class FakeResponse:
    """A ``urlopen`` stand-in: one payload, usable as a context manager."""

    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def test_the_real_transport_builds_requests_and_parses_replies(
    reconcile: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = reconcile.GitHubApi("token", "acme/widgets")
    assert api.repository == "acme/widgets"
    seen: dict[str, object] = {}

    def fake_urlopen(request: object, timeout: object = None) -> FakeResponse:
        seen["method"] = request.get_method()  # type: ignore[attr-defined]
        seen["url"] = request.full_url  # type: ignore[attr-defined]
        seen["auth"] = request.headers.get("Authorization")  # type: ignore[attr-defined]
        return FakeResponse(b'{"number": 1199, "state": "open"}')

    monkeypatch.setattr(reconcile.urllib.request, "urlopen", fake_urlopen)

    # A GET with no payload builds the trusted-controller request and parses.
    data = api._request("GET", "/repos/acme/widgets/issues/1199")
    assert data == {"number": 1199, "state": "open"}
    assert seen["method"] == "GET"
    assert seen["url"] == "https://api.github.com/repos/acme/widgets/issues/1199"
    assert seen["auth"] == "Bearer token"

    # A mutating call serializes its payload into the request body.
    def posting(request: object, timeout: object = None) -> FakeResponse:
        return FakeResponse(b'{"id": 1}')

    monkeypatch.setattr(reconcile.urllib.request, "urlopen", posting)
    assert api._request(
        "POST", "/repos/acme/widgets/issues/1199/comments", {"body": "evidence"}
    ) == {"id": 1}

    # An empty body is a no-content reply: None, not a decode failure.
    monkeypatch.setattr(
        reconcile.urllib.request,
        "urlopen",
        lambda request, timeout=None: FakeResponse(b""),
    )
    assert api._request("GET", "/repos/acme/widgets/issues/1199") is None

    # Undecodable bytes fail loudly rather than parsing to something falsy.
    monkeypatch.setattr(
        reconcile.urllib.request,
        "urlopen",
        lambda request, timeout=None: FakeResponse(b"\xff\xfe{"),
    )
    with pytest.raises(RuntimeError, match="invalid JSON"):
        api._request("GET", "/repos/acme/widgets/issues/1199")

    # Valid UTF-8 that is not JSON fails the same way.
    monkeypatch.setattr(
        reconcile.urllib.request,
        "urlopen",
        lambda request, timeout=None: FakeResponse(b"<html>not json</html>"),
    )
    with pytest.raises(RuntimeError, match="invalid JSON"):
        api._request("GET", "/repos/acme/widgets/issues/1199")


def test_issue_404_is_not_an_issue_and_other_transport_errors_stay_loud(
    reconcile: ModuleType,
) -> None:
    api = reconcile.GitHubApi("token", "acme/widgets")

    def transport(code: int) -> object:
        def raise_it(method: str, path: str, payload: object = None) -> object:
            raise urllib.error.HTTPError(path, code, "nope", None, None)  # type: ignore[arg-type]

        return raise_it

    api._request = transport(404)  # type: ignore[method-assign]
    assert api.issue(1199) is None
    # A missing sub_issues endpoint counts as no children, not a crash.
    assert api.has_open_sub_issues(1199) is False

    api._request = transport(500)  # type: ignore[method-assign]
    with pytest.raises(urllib.error.HTTPError):
        api.issue(1199)
    with pytest.raises(urllib.error.HTTPError):
        api.has_open_sub_issues(1199)


def test_the_sub_issue_scan_is_bounded_by_pages(reconcile: ModuleType) -> None:
    """Ten full pages of closed children end the scan: the loop cap returns
    False instead of paging forever at a hostile backend's pace."""

    api = reconcile.GitHubApi("token", "acme/widgets")
    pages_requested: list[int] = []

    def every_page_full(method: str, path: str, payload: object = None) -> list[dict[str, object]]:
        pages_requested.append(int(path.split("page=")[-1]))
        return [{"number": n, "state": "closed"} for n in range(100)]

    api._request = every_page_full  # type: ignore[method-assign]
    assert api.has_open_sub_issues(1199) is False
    assert pages_requested == list(range(1, 11))


def test_the_loader_guards_refuse_an_unloadable_spec(
    reconcile: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reconcile.importlib.util, "spec_from_file_location", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="cannot load merge-queue certification"):
        reconcile._load_certification()
    with pytest.raises(RuntimeError, match="cannot load check-closure-targets"):
        reconcile._load_closure_checks()


def test_a_no_evidence_merge_with_a_gone_issue_is_silent(
    reconcile: ModuleType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The loud refusal is for an issue still open; an issue that is gone
    needs neither a close nor a warning."""

    responses = base_responses([merged_pr(body=UNCERTIFIED_BODY)])
    responses[("GET", "/repos/acme/widgets/issues/1199")] = None
    api, calls = make_api(reconcile, responses)

    assert reconcile.run(api, MERGE_SHA) == 0
    assert not mutators(calls)
    assert "stays open" not in capsys.readouterr().err


def test_main_requires_a_token(
    reconcile: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/widgets")
    monkeypatch.setenv("MERGED_SHA", MERGE_SHA)

    assert reconcile.main() == 2
    assert "GH_TOKEN" in capsys.readouterr().err


def test_main_builds_the_transport_and_runs_the_reconcile(
    reconcile: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GH_TOKEN", "token")
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/widgets")
    monkeypatch.setenv("MERGED_SHA", MERGE_SHA)
    seen: dict[str, object] = {}

    def fake_run(api: object, merge_commit_sha: str) -> int:
        seen["repository"] = api.repository  # type: ignore[attr-defined]
        seen["sha"] = merge_commit_sha
        return 0

    monkeypatch.setattr(reconcile, "run", fake_run)
    assert reconcile.main() == 0
    assert seen == {"repository": "acme/widgets", "sha": MERGE_SHA}


def test_the_module_entry_fails_closed_without_a_token(
    reconcile: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``python check-merge-queue-issue-reconcile.py`` with no GH_TOKEN is a
    refusal at the entry point, not a crash and not a partial run."""

    import runpy

    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_REPOSITORY", "acme/widgets")
    monkeypatch.setenv("MERGED_SHA", MERGE_SHA)
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert excinfo.value.code == 2
