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
develop SHA. The close comment cites both. Closing without evidence is the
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
from pathlib import Path
from types import ModuleType
from typing import Any

API_VERSION = "2026-03-10"
BASE_BRANCH = "develop"
#: Closed PRs are scanned newest-first; five pages bounds the scan without
#: turning every reconcile into a full-history walk.
CLOSED_PR_PAGES = 5

CERTIFICATION_PATH = Path(__file__).with_name("merge_queue_certification.py")


def _load_certification() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "maistro_merge_queue_certification",
        CERTIFICATION_PATH,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load merge-queue certification from {CERTIFICATION_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CERTIFICATION = _load_certification()


class GitHubApi:
    def __init__(self, token: str, repository: str) -> None:
        self._token = token
        self._repository = repository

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
            for number in CERTIFICATION.linked_issue_numbers(body):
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
        for number in CERTIFICATION.linked_issue_numbers(body):
            issue = api.issue(number)
            if issue is None:
                print(f"PR #{pr_number}: linked #{number} is not an issue; skipped")
                continue
            if issue.get("state") != "open":
                continue
            api.close_issue_with_evidence(number, pr_number, paths, sha)
            print(
                f"issue #{number} closed citing {len(paths)} evidence note(s) "
                f"at develop {sha} (merged by PR #{pr_number})"
            )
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
