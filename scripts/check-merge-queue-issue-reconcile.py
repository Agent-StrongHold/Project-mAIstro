#!/usr/bin/env python3
"""Close the issues a certified merge retired, citing its evidence (#2645).

The admission gate refuses a work-start claim, but the campaign's progress
template deliberately avoids closing keywords ("This update does not close the
issue"), so a merged PR leaves its linked issue open even after the work
landed -- certified work and its issue drift apart, and nobody can later tell
from the issue which merge retired it. #1199's closeout shows what the close
should look like: a comment naming the evidence note and the exact develop SHA
it was verified at, then the close itself.

This reconcile runs only from protected default-branch workflow code, after
Gates Ran reports a develop push -- the event a merge-queue landing produces.
For every PR the push actually merged (``merge_commit_sha`` equals the pushed
head, so a direct push that merges nothing reconciles nothing), it closes each
*open* issue the PR body explicitly couples to -- but only when the PR body
carries the certification evidence: an evidence-note path and the verified
develop SHA -- *and* the issue passes the closure-eligibility record CI
already applies to closing keywords (``check-closure-targets.problems_for``).
A progress ``Issue: #56`` reference never produces a closing-keyword target,
so that gate never sees it; the reconcile re-checks it itself -- an epic, a
parent with open children, or an issue with unticked acceptance criteria
stays open even with evidence. The close comment cites the evidence and the
SHA. Closing without evidence is the
#1199-rejected pattern, so evidence absence is logged loudly and the issue
stays open; a human close remains the only alternative.

The reconcile is idempotent: only open issues are acted on, so a rerun after a
partial failure re-cites and closes what is left and never duplicates a close
on an issue already retired.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any, cast

API_VERSION = "2026-03-10"
BASE_BRANCH = "develop"
#: Closed PRs are scanned newest-first; five pages bounds the scan without
#: turning every reconcile into a full-history walk.
CLOSED_PR_PAGES = 5

CERTIFICATION_STEM = "merge_queue_certification"
CERTIFICATION_PATH = Path(__file__).with_name(f"{CERTIFICATION_STEM}.py")
#: The closure-eligibility gate CI runs on closing keywords; the reconcile
#: applies the same verdict to its own closes.
CLOSURE_CHECKS_PATH = Path(__file__).with_name("check-closure-targets.py")


def _load_certification() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        f"maistro_{CERTIFICATION_STEM}",
        CERTIFICATION_PATH,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load merge-queue certification from {CERTIFICATION_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CERTIFICATION = _load_certification()


def _load_closure_checks() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "maistro_check_closure_targets",
        CLOSURE_CHECKS_PATH,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load check-closure-targets from {CLOSURE_CHECKS_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CLOSURE_CHECKS = _load_closure_checks()


class GitHubApi:
    def __init__(self, token: str, repository: str) -> None:
        self._token = token
        self._repository = repository

    @property
    def repository(self) -> str:
        return self._repository

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        body = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"https://api.github.com{path}",
            data=body,
            method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "X-GitHub-Api-Version": API_VERSION,
                "User-Agent": "maistro-merge-queue-reconcile",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read()
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("GitHub API returned invalid JSON") from exc

    def closed_develop_prs(self) -> list[dict[str, Any]]:
        """Recently closed develop PRs, newest first, bounded by pages."""

        result: list[dict[str, Any]] = []
        for page in range(1, CLOSED_PR_PAGES + 1):
            query = urllib.parse.urlencode(
                {
                    "state": "closed",
                    "base": BASE_BRANCH,
                    "sort": "updated",
                    "direction": "desc",
                    "per_page": 100,
                    "page": page,
                },
            )
            batch = self._request("GET", f"/repos/{self._repository}/pulls?{query}")
            assert isinstance(batch, list)
            result.extend(batch)
            if len(batch) < 100:
                break
        return result

    def prs_merged_at(self, merge_commit_sha: str) -> list[dict[str, Any]]:
        """The closed develop PRs this exact merge commit landed."""

        return [
            pr
            for pr in self.closed_develop_prs()
            if pr.get("merged_at") is not None and pr.get("merge_commit_sha") == merge_commit_sha
        ]

    def issue(self, number: int) -> dict[str, Any] | None:
        """The issue payload, or None when the number is not a readable issue."""

        try:
            data = self._request("GET", f"/repos/{self._repository}/issues/{number}")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        if not isinstance(data, dict) or data.get("pull_request") is not None:
            return None
        return data

    def has_open_sub_issues(self, number: int) -> bool:
        """Whether ``number`` has any open direct child (sub-issue).

        The bounded scan mirrors check-closure-targets.fetch_target: page
        until an open child is found, a short page ends the listing, or the
        cap is hit; a missing endpoint counts as no children, any other API
        failure raises so the caller can fail closed.
        """
        for page in range(1, 11):
            try:
                subs = self._request(
                    "GET",
                    f"/repos/{self._repository}/issues/{number}/sub_issues"
                    f"?per_page=100&page={page}",
                )
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    subs = []
                else:
                    raise
            if not isinstance(subs, list):
                raise RuntimeError(
                    f"sub_issues endpoint for #{number} returned an unexpected shape",
                )
            if any(isinstance(sub, dict) and sub.get("state") == "open" for sub in subs):
                return True
            if len(subs) < 100:
                return False
        return False

    def close_issue_with_evidence(
        self,
        number: int,
        pr_number: int,
        paths: tuple[str, ...],
        sha: str,
    ) -> None:
        """Cite the certification evidence, then close the issue as completed.

        The comment lands first: a close whose citation failed would be the
        #1199-rejected pattern with extra steps -- the issue would read
        closed while the evidence naming lived nowhere.
        """

        self._request(
            "POST",
            f"/repos/{self._repository}/issues/{number}/comments",
            {"body": CERTIFICATION.close_comment(pr_number, paths, sha)},
        )
        self._request(
            "PATCH",
            f"/repos/{self._repository}/issues/{number}",
            {"state": "closed", "state_reason": "completed"},
        )


def closure_problems(
    api: GitHubApi,
    pr_body: str,
    issue: dict[str, Any],
    number: int,
) -> list[str]:
    """Why the repository's own record refuses closing ``number``.

    Certification proves the PR's work landed at the cited SHA, not that the
    whole issue is done, and an ``Issue: #N`` progress reference never
    reaches CI's closing-keyword gate -- so the same verdict is applied here:
    an epic, a parent with open children, or an issue with unticked
    acceptance criteria stays open, and a claimed criterion must be ticked.
    """
    target = CLOSURE_CHECKS.Target(
        number=number,
        title=str(issue.get("title") or ""),
        state=str(issue.get("state") or "open"),
        body=str(issue.get("body") or ""),
        has_open_sub_issues=api.has_open_sub_issues(number),
    )
    claims = CLOSURE_CHECKS.claimed_criteria(pr_body, [number]).get(number, set())
    return cast("list[str]", CLOSURE_CHECKS.problems_for(target, claims))


def close_if_eligible(
    api: GitHubApi,
    pr_number: int,
    pr_body: str,
    paths: tuple[str, ...],
    sha: str,
    number: int,
) -> None:
    """Close ``number`` citing the evidence -- unless its record refuses.

    An epic, a parent with open children, or unticked acceptance criteria
    stays open loudly, as does any issue whose eligibility record cannot be
    evaluated: the refusal is fail-closed, never a pass.
    """
    issue = api.issue(number)
    if issue is None:
        print(f"PR #{pr_number}: linked #{number} is not an issue; skipped")
        return
    if issue.get("state") != "open":
        return
    try:
        problems = closure_problems(api, pr_body, issue, number)
    except (urllib.error.URLError, OSError, RuntimeError) as exc:
        # An unknowable eligibility record is a refusal, not a pass: fail
        # closed loudly rather than close a possibly unfinished issue.
        print(
            f"PR #{pr_number}: closure eligibility for #{number} could "
            f"not be evaluated ({exc}); issue stays open",
            file=sys.stderr,
        )
        return
    if problems:
        print(
            f"PR #{pr_number}: certification evidence names #{number}, "
            f"but the closure-eligibility record refuses: "
            f"{'; '.join(problems)}; issue stays open",
            file=sys.stderr,
        )
        return
    api.close_issue_with_evidence(number, pr_number, paths, sha)
    print(
        f"issue #{number} closed citing {len(paths)} evidence note(s) "
        f"at develop {sha} (merged by PR #{pr_number})"
    )


def run(api: GitHubApi, merge_commit_sha: str) -> int:
    merged = api.prs_merged_at(merge_commit_sha)
    if not merged:
        print(f"no merged develop PR for {merge_commit_sha}; nothing to reconcile")
        return 0

    uncited = 0
    for pr in merged:
        pr_number = int(pr["number"])
        body = str(pr.get("body") or "")
        paths = CERTIFICATION.evidence_paths(body)
        sha = CERTIFICATION.evidence_sha(body)
        if not paths or sha is None:
            # No evidence in the merged body: any linked issue stays open,
            # loudly. Closing without evidence is the #1199-rejected pattern.
            for number in CERTIFICATION.linked_issue_numbers(
                body, getattr(api, "repository", None)
            ):
                issue = api.issue(number)
                if issue is None or issue.get("state") != "open":
                    continue
                print(
                    f"PR #{pr_number} merged without certification evidence; "
                    f"issue #{number} stays open (closing without evidence is "
                    "the #1199-rejected pattern)",
                    file=sys.stderr,
                )
                uncited += 1
            continue
        for number in CERTIFICATION.linked_issue_numbers(body, getattr(api, "repository", None)):
            close_if_eligible(api, pr_number, body, paths, sha, number)
    return 0


def main() -> int:
    token = os.environ.get("GH_TOKEN", "")
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    merge_commit_sha = os.environ.get("MERGED_SHA", "")
    if not token:
        print("GH_TOKEN is required", file=sys.stderr)
        return 2
    if "/" not in repository:
        print("GITHUB_REPOSITORY must be owner/repo", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[0-9a-f]{40}", merge_commit_sha, re.IGNORECASE):
        # A push reconcile judges an exact merge commit; an unusable SHA is a
        # refusal, not a guess about what "recent" means.
        print("MERGED_SHA must be the 40-hex develop head the push landed", file=sys.stderr)
        return 2
    return run(GitHubApi(token, repository), merge_commit_sha)


if __name__ == "__main__":
    raise SystemExit(main())
