from __future__ import annotations

import importlib.util
import io
import subprocess
import sys
import urllib.error
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "check-enqueue-merge-queue.py"


def load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_enqueue_merge_queue", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def enqueue() -> ModuleType:
    return load_module()


def candidate(enqueue: ModuleType, **overrides: object):
    values = {
        "number": 568,
        "head_sha": "abc123",
        "base_ref": "develop",
        "base_sha": "base123",
        "state": "open",
        "draft": False,
        "claim_stake": False,
        "auto_merge_requested": False,
    }
    values.update(overrides)
    return enqueue.Candidate(**values)


def raw_pr(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "number": 568,
        "state": "open",
        "draft": False,
        "body": "Ready for review.",
        "head": {"sha": "abc123"},
        "base": {"ref": "develop", "sha": "base123"},
        "auto_merge": None,
    }
    values.update(overrides)
    return values


def green_statuses() -> list[dict[str, str]]:
    return [
        {
            "context": "gates-ran",
            "state": "success",
            "created_at": "2026-08-28T23:59:00Z",
        }
    ]


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def init_repo(tmp_path: Path) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-b", "develop")
    git(repo, "config", "user.name", "Queue Test")
    git(repo, "config", "user.email", "queue@example.invalid")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    git(repo, "add", "README.md")
    git(repo, "commit", "-m", "base")
    return repo, git(repo, "rev-parse", "HEAD")


def commit_file(repo: Path, path: str, text: str) -> str:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    git(repo, "add", path)
    git(repo, "commit", "-m", f"change {path}")
    return git(repo, "rev-parse", "HEAD")


def assess_change(
    enqueue: ModuleType,
    tmp_path: Path,
    path: str,
):
    repo, base_sha = init_repo(tmp_path)
    head_sha = commit_file(repo, path, "safe = True\n")
    current = candidate(
        enqueue,
        base_sha=base_sha,
        head_sha=head_sha,
    )
    return enqueue.policy_assessment(repo, current)


def green_assessment(enqueue: ModuleType):
    return enqueue.AUTONOMOUS_POLICY.assess([], "", force_autonomous=True)


def red_assessment(enqueue: ModuleType):
    changed = [
        enqueue.AUTONOMOUS_POLICY.ChangedFile(
            status="M",
            path="scripts/check-gates-ran.py",
        )
    ]
    return enqueue.AUTONOMOUS_POLICY.assess(
        changed,
        "+safe = True",
        force_autonomous=True,
    )


def test_admission_requires_exact_head_gates_and_policy_green(
    enqueue: ModuleType,
) -> None:
    assert enqueue.is_admissible(
        candidate(enqueue),
        green_statuses(),
        policy_eligible=True,
    )
    assert not enqueue.is_admissible(
        candidate(enqueue),
        [],
        policy_eligible=True,
    )
    assert not enqueue.is_admissible(
        candidate(enqueue),
        green_statuses(),
        policy_eligible=False,
    )


def test_trusted_workflow_change_is_human_only(
    enqueue: ModuleType,
    tmp_path: Path,
) -> None:
    assessment = assess_change(
        enqueue,
        tmp_path,
        ".github/workflows/gates-ran.yml",
    )

    assert assessment.risk == "red"
    assert not assessment.eligible


def test_yellow_high_blast_radius_change_is_human_only(
    enqueue: ModuleType,
    tmp_path: Path,
) -> None:
    assessment = assess_change(
        enqueue,
        tmp_path,
        "packages/maistro-core/src/maistro/graph/router.py",
    )

    assert assessment.risk == "yellow"
    assert not assessment.eligible


def test_green_change_is_bot_eligible(
    enqueue: ModuleType,
    tmp_path: Path,
) -> None:
    assessment = assess_change(
        enqueue,
        tmp_path,
        "packages/maistro-core/src/maistro/router/scorer.py",
    )

    assert assessment.risk == "green"
    assert assessment.eligible


def test_generated_ledger_remains_human_only_until_562_converts_it(
    enqueue: ModuleType,
    tmp_path: Path,
) -> None:
    assessment = assess_change(enqueue, tmp_path, "quality/ac-state.json")

    assert assessment.risk == "red"
    assert not assessment.eligible


def test_policy_uses_merge_base_not_moving_develop_tip(
    enqueue: ModuleType,
    tmp_path: Path,
) -> None:
    repo, common = init_repo(tmp_path)
    git(repo, "switch", "-c", "pr")
    head_sha = commit_file(repo, "docs/canary.md", "candidate\n")
    git(repo, "switch", "develop")
    base_sha = commit_file(
        repo,
        ".github/workflows/new-trusted-gate.yml",
        "name: trusted\n",
    )

    assessment = enqueue.policy_assessment(
        repo,
        candidate(enqueue, base_sha=base_sha, head_sha=head_sha),
    )

    assert git(repo, "merge-base", base_sha, head_sha) == common
    assert assessment.risk == "green"
    assert assessment.eligible
    assert assessment.changed_files == ["docs/canary.md"]


def test_auto_merge_request_and_base_sha_are_recorded(enqueue: ModuleType) -> None:
    parsed = enqueue.candidate_from_pr(raw_pr(auto_merge={"enabled_by": {"login": "human"}}))

    assert parsed.auto_merge_requested
    assert parsed.base_sha == "base123"


def test_claim_stake_marker_is_recorded_and_refused(enqueue: ModuleType) -> None:
    for marker in (
        "Draft auto-opened at work start (claim-stake; do not review yet).",
        "CLAIM-STAKE: independent verification is pending",
    ):
        parsed = enqueue.candidate_from_pr(raw_pr(body=marker))
        assert parsed.claim_stake
        assert not enqueue.is_admissible(parsed, green_statuses(), policy_eligible=True)

    assert not enqueue.candidate_from_pr(raw_pr(body=None)).claim_stake
    assert not enqueue.candidate_from_pr(raw_pr(body="claim stakeholder review")).claim_stake


def test_wrong_base_draft_closed_and_already_requested_are_refused(
    enqueue: ModuleType,
) -> None:
    for pr in (
        candidate(enqueue, base_ref="main"),
        candidate(enqueue, draft=True),
        candidate(enqueue, claim_stake=True),
        candidate(enqueue, state="closed"),
        candidate(enqueue, auto_merge_requested=True),
    ):
        assert not enqueue.is_admissible(
            pr,
            green_statuses(),
            policy_eligible=True,
        )


def test_queue_request_is_sha_bound_squash_only(enqueue: ModuleType) -> None:
    payload = enqueue.merge_async_payload(candidate(enqueue, head_sha="deadbeef"))

    assert payload == {
        "sha": "deadbeef",
        "merge_action": "merge_queue",
    }
    # The queue mutation takes the head SHA + merge_action only: echoing
    # merge_method (SQUASH lives in .github/merge-queue.json, not here) is
    # rejected with HTTP 422 and burst-failed the 09-02 enqueues.
    assert "merge_method" not in payload
    assert "direct_merge" not in payload.values()


def test_object_fetch_is_exact_head_bound(
    enqueue: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, ...]] = []
    assessed = False

    def fake_git(repo, *args, env=None):
        calls.append(args)
        if args[0] == "rev-parse":
            return "abc123\n"
        return ""

    def fake_assessment(repo, current):
        nonlocal assessed
        assessed = True
        return green_assessment(enqueue)

    monkeypatch.setattr(enqueue, "_git", fake_git)
    monkeypatch.setattr(enqueue, "policy_assessment", fake_assessment)
    api = enqueue.GitHubApi("read", "queue", "owner/repo", Path("."))

    result = api.policy_assessment(candidate(enqueue))

    assert result is not None
    assert assessed
    fetch = next(call for call in calls if call[0] == "fetch")
    assert "+refs/heads/develop:refs/remotes/origin/develop" in fetch
    assert "+refs/pull/568/head:refs/remotes/maistro-queue/pr-568" in fetch
    assert ("cat-file", "-e", "base123^{commit}") in calls
    assert ("cat-file", "-e", "abc123^{commit}") in calls


def test_object_fetch_refuses_head_race(
    enqueue: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_git(repo, *args, env=None):
        if args[0] == "rev-parse":
            return "new-head\n"
        return ""

    monkeypatch.setattr(enqueue, "_git", fake_git)
    api = enqueue.GitHubApi("read", "queue", "owner/repo", Path("."))

    assert api.policy_assessment(candidate(enqueue)) is None


def test_run_rechecks_current_pr_and_refuses_retarget(enqueue: ModuleType) -> None:
    class RetargetedApi:
        def __init__(self) -> None:
            self.enqueued = False

        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            assert number == 568
            return raw_pr(base={"ref": "main", "sha": "base123"})

        def statuses(self, sha: str):
            assert sha == "abc123"
            return green_statuses()

        def policy_assessment(self, current):
            return green_assessment(enqueue)

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = RetargetedApi()
    assert enqueue.run(api) == 0
    assert not api.enqueued


def test_run_never_enqueues_trusted_surface(enqueue: ModuleType) -> None:
    class TrustedApi:
        def __init__(self) -> None:
            self.enqueued = False

        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()

        def policy_assessment(self, current):
            return red_assessment(enqueue)

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = TrustedApi()
    assert enqueue.run(api) == 0
    assert not api.enqueued


def test_run_enqueues_green_surface(enqueue: ModuleType) -> None:
    class GreenApi:
        def __init__(self) -> None:
            self.enqueued = False

        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()

        def policy_assessment(self, current):
            return green_assessment(enqueue)

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = GreenApi()
    assert enqueue.run(api) == 0
    assert api.enqueued


def test_run_holds_claim_stake_before_reading_status_or_policy(enqueue: ModuleType) -> None:
    class ClaimStakeApi:
        def __init__(self) -> None:
            self.enqueued = False

        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr(body="Draft auto-opened (claim-stake; do not review yet).")]

        def pull_request(self, number: int):
            return raw_pr(body="Draft auto-opened (claim-stake; do not review yet).")

        def statuses(self, sha: str):
            raise AssertionError("claim-stake must be held before status evidence")

        def policy_assessment(self, current):
            raise AssertionError("claim-stake must not reach policy assessment")

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = ClaimStakeApi()
    assert enqueue.run(api) == 0
    assert not api.enqueued


def test_run_does_not_repeat_an_existing_auto_merge_request(enqueue: ModuleType) -> None:
    class AlreadyRequestedApi:
        def __init__(self) -> None:
            self.enqueued = False
            self.statuses_read = False

        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr(auto_merge={"enabled_by": {"login": "human"}})

        def statuses(self, sha: str):
            self.statuses_read = True
            return green_statuses()

        def policy_assessment(self, current):
            raise AssertionError("policy should not be evaluated")

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = AlreadyRequestedApi()
    assert enqueue.run(api) == 0
    assert not api.enqueued
    assert not api.statuses_read


def test_policy_evidence_failure_is_loud_and_fail_closed(enqueue: ModuleType) -> None:
    class BrokenEvidenceApi:
        def __init__(self) -> None:
            self.enqueued = False

        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()

        def policy_assessment(self, current):
            raise RuntimeError("cannot prove candidate diff")

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = BrokenEvidenceApi()
    assert enqueue.run(api) == 1
    assert not api.enqueued


def test_422_after_auto_merge_race_is_idempotent(enqueue: ModuleType) -> None:
    class RacingApi(enqueue.GitHubApi):
        def __init__(self) -> None:
            super().__init__("read", "queue", "owner/repo")

        def _request(self, method, path, payload=None, *, token=None):
            if path.endswith("/merge-async"):
                raise urllib.error.HTTPError(
                    "https://api.github.test/merge-async",
                    422,
                    "Unprocessable Entity",
                    {},
                    io.BytesIO(b'{"message":"already queued"}'),
                )
            if path.endswith("/pulls/568"):
                return raw_pr(auto_merge={"enabled_by": {"login": "human"}})
            raise AssertionError(path)

    assert RacingApi().enqueue(candidate(enqueue)) == "already-requested"


def test_unarmed_400_and_422_preserve_github_error_body(enqueue: ModuleType) -> None:
    class RejectingApi(enqueue.GitHubApi):
        def __init__(self, code: int) -> None:
            super().__init__("read", "queue", "owner/repo")
            self.code = code

        def _request(self, method, path, payload=None, *, token=None):
            if path.endswith("/merge-async"):
                raise urllib.error.HTTPError(
                    "https://api.github.test/merge-async",
                    self.code,
                    "Rejected",
                    {},
                    io.BytesIO(b'{"message":"validation failed","errors":["reason"]}'),
                )
            if path.endswith("/pulls/568"):
                return raw_pr()
            raise AssertionError(path)

    for code in (400, 422):
        with pytest.raises(RuntimeError, match="validation failed"):
            RejectingApi(code).enqueue(candidate(enqueue))


def test_git_failure_preserves_command_status_and_stderr(
    enqueue: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failed = subprocess.CompletedProcess(
        args=["git"],
        returncode=7,
        stdout="",
        stderr="fetch broke\n",
    )
    monkeypatch.setattr(enqueue.subprocess, "run", lambda *args, **kwargs: failed)

    with pytest.raises(RuntimeError, match=r"git fetch failed \(7\): fetch broke"):
        enqueue._git(Path("."), "fetch")


def test_git_auth_env_rejects_invalid_config_count(
    enqueue: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GIT_CONFIG_COUNT", "not-an-integer")

    with pytest.raises(RuntimeError, match="GIT_CONFIG_COUNT is not an integer"):
        enqueue._git_auth_env("read-token")


def test_policy_requires_a_merge_base(
    enqueue: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enqueue, "_git", lambda repo, *args, env=None: "\n")

    with pytest.raises(RuntimeError, match="no merge base"):
        enqueue.policy_assessment(Path("."), candidate(enqueue))


def test_policy_classifies_merge_tree_conflicts_as_unqueueable(
    enqueue: ModuleType,
    tmp_path: Path,
) -> None:
    repo, _ = init_repo(tmp_path)
    git(repo, "checkout", "-b", "candidate")
    head_sha = commit_file(repo, "README.md", "candidate\n")
    git(repo, "checkout", "develop")
    base_sha = commit_file(repo, "README.md", "develop\n")

    with pytest.raises(enqueue.UnmergeableCandidate, match="does not merge cleanly"):
        enqueue.policy_assessment(
            repo,
            candidate(enqueue, base_sha=base_sha, head_sha=head_sha),
        )


def test_http_error_detail_survives_unreadable_body(enqueue: ModuleType) -> None:
    class UnreadableError:
        reason = "response body unavailable"

        def read(self):
            raise OSError("body stream failed")

    assert enqueue._http_error_detail(UnreadableError()) == "response body unavailable"


def test_run_waits_when_exact_head_gates_are_not_green(enqueue: ModuleType) -> None:
    class PendingGatesApi:
        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return []

        def policy_assessment(self, current):
            raise AssertionError("policy should not be evaluated before exact-head gates")

        def enqueue(self, current):
            raise AssertionError("queue should not be mutated before exact-head gates")

    assert enqueue.run(PendingGatesApi()) == 0


def test_run_waits_when_head_moves_during_object_fetch(enqueue: ModuleType) -> None:
    class HeadMovedApi:
        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()

        def policy_assessment(self, current):
            return None

        def enqueue(self, current):
            raise AssertionError("stale head must never be enqueued")

    assert enqueue.run(HeadMovedApi()) == 0


def test_run_skips_conflicted_candidates_without_failing_controller(
    enqueue: ModuleType,
) -> None:
    class ConflictedApi:
        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()

        def policy_assessment(self, current):
            raise enqueue.UnmergeableCandidate("candidate conflicts with develop")

        def enqueue(self, current):
            raise AssertionError("conflicted candidate must not be enqueued")

    assert enqueue.run(ConflictedApi()) == 0


def test_queue_request_failure_is_loud_and_nonzero(enqueue: ModuleType) -> None:
    class BrokenQueueApi:
        def merge_group_runs(self):
            return []

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()

        def policy_assessment(self, current):
            return green_assessment(enqueue)

        def enqueue(self, current):
            raise RuntimeError("queue transport failed")

    assert enqueue.run(BrokenQueueApi()) == 1


# --- failed-candidate quarantine ------------------------------------------
#
# GitHub builds one entry branch per queued PR, `gh-readonly-queue/develop/
# pr-N-<parent>`, where <parent> is the head of the entry ahead (or the base
# head at the front). Observed on develop 2026-09-13: `pr-1381-62cfc8…` sat on
# the `pr-1384` entry whose runs had head_sha `62cfc8…`. That link is what
# these tests exercise: a failure is the entry's own unless the chain it was
# built on reaches an entry that did not verify.


def queue_run(
    pr: int,
    parent: str,
    head: str,
    conclusion: str | None,
    *,
    name: str = "CI",
    created_at: str = "2026-09-14T01:00:00Z",
    base: str = "develop",
    event: str = "merge_group",
) -> dict[str, object]:
    return {
        "event": event,
        "name": name,
        "head_branch": f"gh-readonly-queue/{base}/pr-{pr}-{parent}",
        "head_sha": head,
        "conclusion": conclusion,
        "created_at": created_at,
    }


def test_a_failed_entry_at_the_front_owns_its_failure(enqueue: ModuleType) -> None:
    failures = enqueue.own_queue_failures(
        [
            queue_run(568, "base0", "h568", "failure", name="CI"),
            queue_run(568, "base0", "h568", "success", name="quality"),
            queue_run(568, "base0", "h568", "failure", name="Gate C"),
        ]
    )
    assert set(failures) == {568}
    (failure,) = failures[568]
    assert failure.parent == "base0"
    assert failure.workflows == ("CI", "Gate C")
    assert failure.created_at == enqueue._parse_time("2026-09-14T01:00:00Z")


def test_entries_rebuilt_behind_a_failed_entry_are_not_blamed(enqueue: ModuleType) -> None:
    """ALLGREEN ejects the failing entry and rebuilds the ones behind it. The
    cancelled runs behind it — and a run that managed to conclude `failure`
    before the cancel reached it — are the batch's cost, not a bad head."""
    failures = enqueue.own_queue_failures(
        [
            queue_run(568, "base0", "h568", "failure"),
            queue_run(570, "h568", "h570", "cancelled"),
            queue_run(572, "h570", "h572", "failure"),
        ]
    )
    assert set(failures) == {568}


def test_an_entry_behind_a_green_entry_owns_its_failure(enqueue: ModuleType) -> None:
    failures = enqueue.own_queue_failures(
        [
            queue_run(568, "base0", "h568", "success"),
            queue_run(570, "h568", "h570", "failure"),
        ]
    )
    assert set(failures) == {570}


def test_a_parent_outside_the_window_reads_as_the_base_head(enqueue: ModuleType) -> None:
    """Fail closed: when the entry ahead scrolled out of the fetched history the
    controller cannot show it failed, so the entry keeps its own failure."""
    failures = enqueue.own_queue_failures([queue_run(570, "unseen", "h570", "failure")])
    assert set(failures) == {570}


def test_cancelled_and_still_running_entries_are_not_failures(enqueue: ModuleType) -> None:
    failures = enqueue.own_queue_failures(
        [
            queue_run(568, "base0", "h568", "cancelled"),
            queue_run(570, "h568", "h570", None),
        ]
    )
    assert failures == {}


def test_foreign_bases_and_non_queue_runs_are_ignored(enqueue: ModuleType) -> None:
    failures = enqueue.own_queue_failures(
        [
            queue_run(1, "base0", "h1", "failure", base="main"),
            queue_run(568, "base0", "h568", "failure", event="push"),
            {"event": "merge_group", "head_branch": "develop", "conclusion": "failure"},
        ]
    )
    assert failures == {}


def test_a_failed_run_without_a_usable_timestamp_is_loud(enqueue: ModuleType) -> None:
    with pytest.raises(RuntimeError, match="unusable timestamp"):
        enqueue.own_queue_failures([queue_run(568, "base0", "h568", "failure", created_at="")])


def test_a_queue_failure_binds_to_the_head_whose_gates_it_postdates(
    enqueue: ModuleType,
) -> None:
    """No entry for a head can exist before that head's gates-ran first
    succeeded, so a failure at or after that moment belongs to this head; an
    older one belongs to a head that has since moved."""
    failures = {
        568: [
            enqueue.QueueFailure(
                number=568,
                parent="base0",
                created_at=enqueue._parse_time("2026-09-14T01:00:00Z"),
                workflows=("CI",),
            )
        ]
    }
    earlier = [{"context": "gates-ran", "state": "success", "created_at": "2026-09-14T00:30:00Z"}]
    later = [{"context": "gates-ran", "state": "success", "created_at": "2026-09-14T02:00:00Z"}]
    assert enqueue.queue_failure_for_head(candidate(enqueue), earlier, failures) is not None
    assert enqueue.queue_failure_for_head(candidate(enqueue), later, failures) is None
    assert enqueue.queue_failure_for_head(candidate(enqueue), earlier, {}) is None


def test_the_earliest_gates_success_is_the_bound(enqueue: ModuleType) -> None:
    """A re-run of Gates Ran publishes gates-ran again; the queue entry may
    already have been created after the first success, so the first one
    bounds the quarantine, not the latest."""
    failures = {
        568: [
            enqueue.QueueFailure(
                number=568,
                parent="base0",
                created_at=enqueue._parse_time("2026-09-14T01:00:00Z"),
                workflows=("CI",),
            )
        ]
    }
    statuses = [
        {"context": "gates-ran", "state": "success", "created_at": "2026-09-14T02:00:00Z"},
        {"context": "gates-ran", "state": "success", "created_at": "2026-09-14T00:30:00Z"},
        {"context": "other", "state": "success", "created_at": "2026-09-13T00:00:00Z"},
    ]
    assert enqueue.queue_failure_for_head(candidate(enqueue), statuses, failures) is not None


def test_run_quarantines_a_head_that_already_failed_in_the_queue(
    enqueue: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    class QuarantinedApi:
        def __init__(self) -> None:
            self.enqueued = False

        def merge_group_runs(self):
            return [queue_run(568, "base0", "h568", "failure", created_at="2026-09-14T01:00:00Z")]

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()  # gates-ran success at 2026-08-28T23:59:00Z

        def policy_assessment(self, current):
            raise AssertionError("a quarantined head must not be assessed")

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = QuarantinedApi()
    assert enqueue.run(api) == 0
    assert not api.enqueued
    out = capsys.readouterr().out
    assert "PR #568: quarantined on abc123" in out
    assert "failed CI at 2026-09-14T01:00:00Z" in out


def test_run_requeues_a_head_pushed_after_the_queue_failure(enqueue: ModuleType) -> None:
    class PushedSinceApi:
        def __init__(self) -> None:
            self.enqueued = False

        def merge_group_runs(self):
            return [queue_run(568, "base0", "h568", "failure", created_at="2026-08-01T00:00:00Z")]

        def open_develop_prs(self):
            return [raw_pr()]

        def pull_request(self, number: int):
            return raw_pr()

        def statuses(self, sha: str):
            return green_statuses()

        def policy_assessment(self, current):
            return green_assessment(enqueue)

        def enqueue(self, current):
            self.enqueued = True
            return "accepted"

    api = PushedSinceApi()
    assert enqueue.run(api) == 0
    assert api.enqueued


def test_unreadable_queue_history_refuses_every_admission(
    enqueue: ModuleType, capsys: pytest.CaptureFixture[str]
) -> None:
    class BlindApi:
        def merge_group_runs(self):
            raise urllib.error.URLError("actions listing down")

        def open_develop_prs(self):
            raise AssertionError("no admission may be scanned without queue history")

    assert enqueue.run(BlindApi()) == 1
    assert "refusing every admission" in capsys.readouterr().err


def test_merge_group_runs_page_until_a_short_page(enqueue: ModuleType) -> None:
    api = enqueue.GitHubApi("read", "queue", "acme/widgets")
    pages = {1: [{"id": i} for i in range(100)], 2: [{"id": 100}]}
    seen: list[str] = []

    def fake_request(method: str, path: str, payload=None, *, token=None):
        seen.append(path)
        assert method == "GET" and token is None
        page = int(path.rsplit("page=", 1)[1])
        return {"workflow_runs": pages[page]}

    api._request = fake_request  # type: ignore[method-assign]
    runs = api.merge_group_runs()
    assert len(runs) == 101
    assert seen == [
        "/repos/acme/widgets/actions/runs?event=merge_group&per_page=100&page=1",
        "/repos/acme/widgets/actions/runs?event=merge_group&per_page=100&page=2",
    ]


def test_merge_group_runs_reject_a_malformed_listing(enqueue: ModuleType) -> None:
    api = enqueue.GitHubApi("read", "queue", "acme/widgets")
    api._request = lambda *args, **kwargs: {"workflow_runs": "nope"}  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="invalid workflow-run listing"):
        api.merge_group_runs()


# --------------------------------------------------------------------------
# #2645: the merge-queue admission gate refuses work-start claims without
# certification evidence.
# --------------------------------------------------------------------------

# The module-scope ``enqueue`` fixture above is the per-test module handle; the
# helpers below are defined at import time, so they need their own load.
MODULE = load_module()


def recert_issue(state: str = "open") -> dict[str, object]:
    """#1199-shaped: the certification contract lives in a comment, not the
    title or body, so classifying without comments would miss it."""

    return {
        "number": 1199,
        "state": state,
        "title": "[M1-B6][#46] canonical ScheduleStore authority",
        "body": "Parent: #46",
    }


def recert_comments() -> list[dict[str, str]]:
    return [
        {
            "body": "Certification pass required — M1 certification matrix (Wave 1 RECERT).",
        }
    ]


def uncertified_body() -> str:
    return "Issue: #1199; job: `abc`"


def certified_body() -> str:
    return (
        "Issue: #1199; job: `abc`\n\n"
        "Certification evidence: docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md\n"
        "Verified against develop head `22a01826727e`."
    )


class RecordingApi:
    """A fake API over one open develop PR whose body each test sets.

    ``policy_assessment`` and ``enqueue`` record their calls instead of
    succeeding silently, so a hold that fires too late is visible in what
    the test asserts, not just in the run's exit code.
    """

    repository = "acme/widgets"

    def __init__(self, body: str, issue_state: str = "open", issue_payload=None):
        self.enqueued: list[object] = []
        self.assessed = False
        self.notes: list[tuple[int, int]] = []
        self._body = body
        self._issue_state = issue_state
        self._issue_payload = issue_payload

    def merge_group_runs(self):
        return []

    def open_develop_prs(self):
        return [raw_pr(body=self._body)]

    def pull_request(self, number: int):
        return raw_pr(body=self._body)

    def statuses(self, sha: str):
        return green_statuses()

    def issue(self, number: int):
        if self._issue_payload is not None:
            return self._issue_payload
        return recert_issue(state=self._issue_state)

    def issue_comments(self, number: int):
        return recert_comments()

    def policy_assessment(self, current):
        self.assessed = True
        return green_assessment(MODULE)

    def enqueue(self, current):
        self.enqueued.append(current)
        return "accepted"

    def post_admission_note(self, pr_number: int, issue_number: int) -> bool:
        self.notes.append((pr_number, issue_number))
        return True


def test_wip_titled_pr_is_refused_with_an_actionable_message(
    enqueue: ModuleType,
) -> None:
    for title in (
        "WIP: [M4-E] adapt Graphs",
        "Draft: new router",
        "claim-stake: memory store",
        "wip: lowercase prefix",
    ):
        parsed = enqueue.candidate_from_pr(raw_pr(title=title))
        assert parsed.claim_stake, title
        assert not enqueue.is_admissible(parsed, green_statuses(), policy_eligible=True)
        hold = enqueue._pre_evidence_hold(parsed)
        assert hold is not None and "rename the title" in hold, title


def test_title_lookalikes_and_review_prose_are_not_claims(enqueue: ModuleType) -> None:
    for title in ("WIPed state machine", "Drafty: notes", "rework: draft the plan"):
        parsed = enqueue.candidate_from_pr(raw_pr(title=title))
        assert not parsed.claim_stake, title
    # 'do not review yet' without the claim-stake word is still a claim.
    parsed = enqueue.candidate_from_pr(raw_pr(body="Early sketch, do not review yet."))
    assert parsed.claim_stake
    assert enqueue._pre_evidence_hold(parsed) is not None
    # Plain review-ready prose is untouched.
    assert not enqueue.candidate_from_pr(raw_pr()).claim_stake


def test_run_holds_wip_titled_pr_before_reading_status_or_policy(
    enqueue: ModuleType,
) -> None:
    class WipTitleApi(RecordingApi):
        def __init__(self) -> None:
            super().__init__(body="Ready.")

        def open_develop_prs(self):
            return [raw_pr(title="WIP: converge the loop", body="Ready.")]

        def pull_request(self, number: int):
            return raw_pr(title="WIP: converge the loop", body="Ready.")

        def statuses(self, sha: str):
            raise AssertionError("WIP title must be held before status evidence")

        def policy_assessment(self, current):
            raise AssertionError("WIP title must not reach policy assessment")

        def enqueue(self, current):
            self.enqueued.append(current)
            return "accepted"

    api = WipTitleApi()
    assert enqueue.run(api) == 0
    assert not api.enqueued


def test_run_holds_a_do_not_review_body_before_status_evidence(
    enqueue: ModuleType,
) -> None:
    class DoNotReviewApi(RecordingApi):
        def __init__(self) -> None:
            super().__init__(body="Early sketch, do not review yet.")

        def open_develop_prs(self):
            return [raw_pr(body="Early sketch, do not review yet.")]

        def pull_request(self, number: int):
            return raw_pr(body="Early sketch, do not review yet.")

        def statuses(self, sha: str):
            raise AssertionError("'do not review yet' must be held before status evidence")

        def policy_assessment(self, current):
            raise AssertionError("'do not review yet' must not reach policy assessment")

        def enqueue(self, current):
            self.enqueued.append(current)
            return "accepted"

    api = DoNotReviewApi()
    assert enqueue.run(api) == 0
    assert not api.enqueued


def test_recert_issue_without_evidence_is_held_before_policy(
    enqueue: ModuleType,
) -> None:
    api = RecordingApi(body=uncertified_body())
    assert enqueue.run(api) == 0
    assert not api.enqueued
    assert not api.assessed
    assert api.notes == []


def test_recert_issue_classified_from_a_comment_alone_is_held(
    enqueue: ModuleType,
) -> None:
    """The certification contract arrives as a comment (#1199's did), so an
    issue whose title and body carry no marker is still certification class."""

    assert enqueue.CERTIFICATION.issue_is_recert_class(recert_issue(), recert_comments())
    assert not enqueue.CERTIFICATION.issue_is_recert_class(recert_issue(), [])
    assert not enqueue.CERTIFICATION.issue_is_recert_class(
        recert_issue(),
        [{"body": "looks good, thanks"}],
    )


def test_recert_pr_with_evidence_is_enqueued_and_notes_the_issue(
    enqueue: ModuleType,
) -> None:
    api = RecordingApi(body=certified_body())
    assert enqueue.run(api) == 0
    assert api.enqueued
    assert api.assessed
    assert api.notes == [(568, 1199)]


def test_admission_note_text_is_the_audit_trail(enqueue: ModuleType) -> None:
    assert (
        enqueue.CERTIFICATION.admission_note(568)
        == "PR #568 admitted — certification evidence claimed"
    )


def test_admission_note_is_not_repeated_for_an_already_requested_pr(
    enqueue: ModuleType,
) -> None:
    class AlreadyQueuedApi(RecordingApi):
        def enqueue(self, current):
            self.enqueued.append(current)
            return "already-requested"

        def post_admission_note(self, pr_number: int, issue_number: int) -> bool:
            raise AssertionError("already-requested heads must not be re-noted")

    api = AlreadyQueuedApi(body=certified_body())
    assert enqueue.run(api) == 0
    assert api.enqueued


def test_admission_note_failure_does_not_fail_the_controller(
    enqueue: ModuleType,
) -> None:
    class BrokenNoteApi(RecordingApi):
        def post_admission_note(self, pr_number: int, issue_number: int) -> bool:
            self.notes.append((pr_number, issue_number))
            raise RuntimeError("issues: write grant missing")

    api = BrokenNoteApi(body=certified_body())
    assert enqueue.run(api) == 0
    assert api.enqueued


def test_a_closed_or_foreign_linked_issue_never_holds_admission(
    enqueue: ModuleType,
) -> None:
    closed = RecordingApi(body=uncertified_body(), issue_state="closed")
    assert enqueue.run(closed) == 0
    assert closed.enqueued and closed.assessed

    not_an_issue = RecordingApi(body=uncertified_body(), issue_payload=None)
    not_an_issue.issue = lambda number: None  # type: ignore[method-assign]
    assert enqueue.run(not_an_issue) == 0
    assert not_an_issue.enqueued


def test_bare_issue_mentions_do_not_trigger_the_evidence_gate(
    enqueue: ModuleType,
) -> None:
    assert enqueue.CERTIFICATION.linked_issue_numbers("see #1199 for context") == ()
    assert enqueue.CERTIFICATION.linked_issue_numbers("Related work in #2613.") == ()

    # Without a link there is no certification hold even when gates are green:
    class NoLinkApi(RecordingApi):
        def issue(self, number: int):
            raise AssertionError("no linked issue, so the gate must not fetch one")

    api = NoLinkApi(body="see #1199 for context")
    assert enqueue.run(api) == 0
    assert api.enqueued


def test_qualified_closing_references_couple_the_same_repository_issue(
    enqueue: ModuleType,
) -> None:
    cert = enqueue.CERTIFICATION
    assert cert.linked_issue_numbers("Fixes acme/widgets#1199", "acme/widgets") == (1199,)
    assert cert.linked_issue_numbers(
        "Closes https://github.com/acme/widgets/issues/1199", "acme/widgets"
    ) == (1199,)
    # A closing keyword aimed at another repository is that repo's issue and
    # never couples this repository's #1199:
    assert cert.linked_issue_numbers("Fixes other/repo#1199", "acme/widgets") == ()
    assert (
        cert.linked_issue_numbers(
            "Closes https://github.com/other/repo/issues/1199", "acme/widgets"
        )
        == ()
    )
    # With no repository to compare against, a qualified reference is not
    # trusted -- it could belong to any repo.
    assert cert.linked_issue_numbers("Fixes acme/widgets#1199") == ()

    # The gate reads the controller's repository, so a same-repo qualified
    # closing reference holds an uncertified PR exactly like the progress
    # template's link does:
    held = RecordingApi(body="Fixes acme/widgets#1199")
    assert enqueue.run(held) == 0
    assert not held.enqueued and not held.assessed

    certified = RecordingApi(
        body=(
            "Fixes acme/widgets#1199\n\n"
            "Certification evidence: docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md\n"
            "Verified against develop head `22a01826727e`."
        )
    )
    assert enqueue.run(certified) == 0
    assert certified.enqueued and certified.assessed
    assert certified.notes == [(568, 1199)]


def test_certification_evidence_needs_both_the_note_and_the_develop_sha(
    enqueue: ModuleType,
) -> None:
    cert = enqueue.CERTIFICATION
    assert cert.has_certification_evidence(certified_body())
    assert cert.has_certification_evidence(
        "evidence: docs/issue-1242-recert-4f2ea7c4a.md\nverified at develop@f4579ae07bbf"
    )
    # A note without a SHA is the unverifiable half of a certification.
    assert not cert.has_certification_evidence(
        "docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md only"
    )
    # A SHA without the evidence note is an untestable claim.
    assert not cert.has_certification_evidence("verified against develop 22a01826727e")
    # Hex-looking prose away from any develop mention is not a SHA.
    assert not cert.has_certification_evidence("the branch was defaced by rebases")
    assert cert.evidence_paths(certified_body()) == (
        "docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md",
    )
    assert cert.evidence_sha(certified_body()) == "22a01826727e"


def test_close_comments_cite_the_evidence_they_closed_on(enqueue: ModuleType) -> None:
    comment = enqueue.CERTIFICATION.close_comment(
        2650,
        ("docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md",),
        "22a01826727e",
    )
    assert "PR #2650" in comment
    assert "docs/testing/inventory-notes/1199-recert-round-4f2ea7c.md" in comment
    assert "22a01826727e" in comment


def test_merge_reconcile_gates_on_the_landing_not_an_unpublished_status() -> None:
    """The reconcile's workflow gate must stay reachable on a merge landing.

    The gates-ran publisher runs only for pull_request and merge_group
    completions (its job-level ``if`` in gates-ran.yml), so the squash commit
    a queue landing pushes to develop never carries a ``gates-ran`` status.
    A reconcile gated on that status read is dead code: the certified-close
    acceptance (#2645) would hold in unit tests and never fire in
    production. The gate must therefore be structural (a valid-SHA develop
    push), with the reconcile's own evidence and closure-eligibility guards
    carrying the safety.
    """

    import yaml

    root = SCRIPT.parents[1]
    with (root / ".github/workflows/enqueue-merge-queue.yml").open() as fh:
        workflow = yaml.safe_load(fh)
    with (root / ".github/workflows/gates-ran.yml").open() as fh:
        gates_ran = yaml.safe_load(fh)

    # The fact that makes a status-gated reconcile impossible: the publisher
    # never runs for push completions, so no landing SHA is ever green.
    publisher = gates_ran["jobs"]["publish-gates-ran"]
    publisher_if = " ".join(str(publisher["if"]).split())
    assert "pull_request" in publisher_if and "merge_group" in publisher_if
    assert "push" not in publisher_if

    published = workflow["jobs"]["published-gate"]
    assert "may_reconcile" in published["outputs"]
    script = published["steps"][0]["with"]["script"]
    # The reconcile decision comes from the landing's event shape, and never
    # from the gates-ran status this step reads (which is missing on landings).
    assert "may_reconcile" in script
    assert "workflow_run.event === 'push'" in script
    assert "mayReconcile =" in script
    may_lines = [
        line.strip() for line in script.splitlines() if "setOutput('may_reconcile'" in line
    ]
    assert may_lines, "the status step must decide may_reconcile"
    assert all("green" not in line for line in may_lines)
    assert any("mayReconcile" in line for line in may_lines)

    reconcile = workflow["jobs"]["merge-reconcile"]
    reconcile_if = " ".join(str(reconcile["if"]).split())
    assert "outputs.may_reconcile == 'true'" in reconcile_if
    assert "workflow_run.event == 'push'" in reconcile_if
    assert "workflow_run.head_branch == 'develop'" in reconcile_if
    # The dead gate by name: if it reappears the reconcile is unreachable.
    assert "gates_green" not in reconcile_if
    raw = (root / ".github/workflows/enqueue-merge-queue.yml").read_text(encoding="utf-8")
    assert "gates_green" not in raw


# --------------------------------------------------------------------------
# The real GitHubApi surface behind the certification gate. The fakes above
# script the decisions; these exercise the API methods themselves -- 404
# classification, the admission-note POST -- over a scripted transport, so
# an API-shape regression fails here and not in a live scan.
# --------------------------------------------------------------------------


def make_real_api(
    enqueue: ModuleType,
    responses: dict[tuple[str, str], object],
) -> tuple[object, list[tuple[str, str, object]]]:
    """The module's real GitHubApi whose ``_request`` is a scripted lookup
    keyed on ``(method, path-without-query)``; values that are exceptions
    are raised instead of returned."""

    api = enqueue.GitHubApi("read-token", "queue-token", "acme/widgets")
    calls: list[tuple[str, str, object]] = []

    def fake_request(
        method: str,
        path: str,
        payload: dict[str, object] | None = None,
        *,
        token: str | None = None,
    ) -> object:
        key = (method, path.split("?")[0])
        calls.append((method, path.split("?")[0], payload))
        value = responses[key]
        if isinstance(value, Exception):
            raise value
        return value

    api._request = fake_request  # type: ignore[method-assign]
    return api, calls


def test_issue_classification_over_the_real_transport(enqueue: ModuleType) -> None:
    """issue() judges only readable issues: a 404, a pull-request payload,
    or an unexpected shape is None so the certification gate scopes itself
    to issues it can actually judge; non-404 transport errors stay loud."""

    responses = {
        ("GET", "/repos/acme/widgets/issues/1199"): recert_issue(),
        ("GET", "/repos/acme/widgets/issues/404"): urllib.error.HTTPError(
            "url", 404, "Not Found", None, None
        ),
        ("GET", "/repos/acme/widgets/issues/500"): urllib.error.HTTPError(
            "url", 500, "boom", None, None
        ),
        ("GET", "/repos/acme/widgets/issues/2650"): {"pull_request": {"merged_at": None}},
        ("GET", "/repos/acme/widgets/issues/42"): ["not", "a", "dict"],
    }
    api, _ = make_real_api(enqueue, responses)

    assert api.repository == "acme/widgets"
    assert api.issue(1199) == recert_issue()
    assert api.issue(404) is None
    assert api.issue(2650) is None
    assert api.issue(42) is None
    with pytest.raises(urllib.error.HTTPError):
        api.issue(500)


def test_issue_comments_read_the_certification_record(enqueue: ModuleType) -> None:
    """#1199's contract lives in a comment, so the comment page is part of
    the issue's record; a missing issue has an empty record, and transport
    errors other than 404 are controller failures, not an empty record."""

    responses = {
        ("GET", "/repos/acme/widgets/issues/1199/comments"): recert_comments(),
        ("GET", "/repos/acme/widgets/issues/404/comments"): urllib.error.HTTPError(
            "url", 404, "Not Found", None, None
        ),
        ("GET", "/repos/acme/widgets/issues/500/comments"): urllib.error.HTTPError(
            "url", 500, "boom", None, None
        ),
    }
    api, _ = make_real_api(enqueue, responses)

    assert api.issue_comments(1199) == recert_comments()
    assert api.issue_comments(404) == []
    with pytest.raises(urllib.error.HTTPError):
        api.issue_comments(500)


def test_post_admission_note_only_notes_an_open_issue(enqueue: ModuleType) -> None:
    note_path = "/repos/acme/widgets/issues/1199/comments"
    responses: dict[tuple[str, str], object] = {
        ("GET", "/repos/acme/widgets/issues/1199"): recert_issue(state="open"),
        ("POST", note_path): {"id": 1},
    }
    api, calls = make_real_api(enqueue, responses)

    assert api.post_admission_note(568, 1199) is True
    assert calls[-1] == (
        "POST",
        note_path,
        {"body": enqueue.CERTIFICATION.admission_note(568)},
    )

    # A closed or gone issue has no note to post; the audit trail stays
    # honest by not writing one.
    responses[("GET", "/repos/acme/widgets/issues/1199")] = recert_issue(state="closed")
    assert api.post_admission_note(568, 1199) is False
    responses[("GET", "/repos/acme/widgets/issues/1199")] = None
    assert api.post_admission_note(568, 1199) is False
    assert len([call for call in calls if call[0] == "POST"]) == 1


def test_an_open_issue_without_the_contract_does_not_hold(enqueue: ModuleType) -> None:
    """The evidence hold demands certification only where the campaign's
    contract does: an open linked issue without the marker never holds a
    PR, so the gate costs nothing on ordinary issue links."""

    class OrdinaryIssueApi(RecordingApi):
        def issue_comments(self, number: int) -> list[dict[str, str]]:
            return []  # no certification marker in title, body, or comments

    api = OrdinaryIssueApi(body=uncertified_body())
    assert enqueue.run(api) == 0
    assert api.enqueued and api.assessed
    assert api.notes == [(568, 1199)]


def test_a_base_that_moves_before_enqueue_holds_without_noting(
    enqueue: ModuleType,
) -> None:
    """Between policy assessment and the queue PUT the PR can rebase; the
    stale assessment must neither enqueue nor note issues for an admission
    that never happened."""

    class BaseMovedApi(RecordingApi):
        def enqueue(self, current: object) -> str:
            self.enqueued.append(current)
            return "base-moved"

    api = BaseMovedApi(body=certified_body())
    assert enqueue.run(api) == 0
    assert api.enqueued  # the PUT was attempted
    assert api.notes == []  # ...but nothing was admitted, so nothing is noted


def test_the_certification_loader_refuses_an_unloadable_spec(
    enqueue: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enqueue.importlib.util, "spec_from_file_location", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="cannot load merge-queue certification"):
        enqueue._load_certification()
