from __future__ import annotations

import importlib.util
import sys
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
