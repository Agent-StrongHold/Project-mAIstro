"""Certification markers shared by the merge-queue admission and reconcile gates.

#2645: the #2613/#2630 pattern -- a claim-stake PR merged while its issue sat
uncertified -- happened because admission looked at almost nothing a work-start
claim says, and because the campaign's progress template deliberately avoids
closing keywords ("This update does not close the issue"), so certified merges
left their issues open with no evidence-cited close to audit against.

Both halves of the coupling -- the admission scan
(``scripts/check-enqueue-merge-queue.py``) and the post-merge reconcile
(``scripts/check-merge-queue-issue-reconcile.py``) -- must classify the same
PR the same way, so the markers live here once. This module is deliberately
side-effect-free: it is loaded by file path from both controllers (the same
pattern the autonomous-merge policy uses) and must stay importable from a
trusted checkout with no secrets and no network.

GitHub text is evidence, never authority: nothing here reads a marker into a
decision the issue body did not claim for itself. A bare ``#N`` in prose is a
mention, not a link; only the link conventions this repository actually writes
couple a PR to an issue.
"""

from __future__ import annotations

import re
from typing import Any

#: A work-start claim in the PR body (#2626): the word, word-bounded on both
#: sides so "claim stakeholder review" and "claim-staker" stay prose.
CLAIM_STAKE_MARKER = re.compile(r"(?<![\w-])claim-stake(?![\w-])", re.IGNORECASE)

#: Title prefixes that mark a work-start claim rather than a review request
#: (#2645). GitHub's merge queue skips draft PRs by itself, but a ready PR
#: wearing a ``WIP:``/``Draft:`` title -- or restating the claim-stake
#: stake-out in the one field every queue listing shows first -- walks past
#: that refusal. Anchored at the start: "WIPed state" or "Drafty notes" in a
#: title are not claims.
WIP_TITLE_MARKER = re.compile(r"^\s*(?:wip\s*:|draft\s*:|claim-stake\b)", re.IGNORECASE)

#: The body sentence every claim-stake stake-out pairs with the marker (#2645,
#: observed verbatim on the merged claim-stake PRs: "claim-stake; do not
#: review yet"). Whitespace-flexible so markup cannot launder it.
DO_NOT_REVIEW_MARKER = re.compile(r"do\s+not\s+review\s+yet", re.IGNORECASE)

#: The campaign's certification contract, in the words it is actually posted
#: in (#1199: "Certification pass required -- M1 certification matrix (Wave 1
#: RECERT)"). The contract arrives as an issue *comment* -- #1199's title and
#: body carry neither marker -- so the issue's comments are part of its
#: record. ``re-?cert(?:ification)?`` covers RECERT, recert and
#: recertification; word-bounded so "recertify" prose inside an unrelated
#: issue is judged by the same rule as the contract that demands it.
CERTIFICATION_MARKER = re.compile(
    r"certification\s+pass\s+required|\bre-?cert(?:ification)?\b",
    re.IGNORECASE,
)

#: The evidence doc conventions the certification closeouts actually use:
#: a note under the suite inventory, or the per-issue recert note
#: (``docs/issue-1242-recert-4f2ea7c4a.md``).
EVIDENCE_DOC_MARKER = re.compile(
    r"docs/(?:testing/inventory-notes/[\w./-]+|issue-[\w.-]*recert[\w./-]*)",
    re.IGNORECASE,
)

#: The verified develop head a certification cites (#1199's closeout:
#: "Verified against develop head ``22a01826727e``"; the audit contracts
#: write ``develop@f4579ae07bbf``). The token must sit within a short
#: non-digit gap of the word "develop" -- a bare hex-looking English word
#: elsewhere in a body ("defaced") is prose, not a SHA, and an action pin's
#: 40-hex in a quoted ``uses:`` line is not a develop claim either.
DEVELOP_SHA_MARKER = re.compile(
    r"\bdevelop\D{0,30}?(?P<sha>[0-9a-f]{7,40})\b",
    re.IGNORECASE,
)

#: The maistro-progress template's issue line ("Issue: #1199; job: ...") --
#: the link every campaign PR actually carries, in place of closing keywords.
TEMPLATE_ISSUE_REF = re.compile(
    r"^\s*issues?\s*:\s*(?P<refs>#\d+(?:\s*[;,]\s*#\d+)*)",
    re.IGNORECASE | re.MULTILINE,
)

#: The closing keywords ``scripts/check-closure-targets.py`` already judges:
#: a PR that says it closes an issue has coupled itself to that issue. Both
#: spellings GitHub itself closes on are matched -- the ``#N`` shorthand
#: (optionally qualified as ``owner/repo#N``) and the full issues URL -- so a
#: ``Fixes acme/widgets#1199`` reaches this gate under the same rule the
#: closure-target CI applies, not a narrower reading of the same words.
CLOSING_ISSUE_REF = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+"
    r"(?:"
    r"(?:(?P<repo>[\w.-]+/[\w.-]+))?#(?P<number>\d+)\b"
    r"|"
    r"https?://github\.com/(?P<url_repo>[\w.-]+/[\w.-]+)/issues/(?P<url_number>\d+)\b"
    r")",
    re.IGNORECASE,
)


def claim_stake_reasons(title: str, body: str) -> tuple[str, ...]:
    """Every work-start claim a PR's title and body make, each with its fix.

    The reasons are the actionable refusal message (#2645 acceptance): a
    WIP-titled PR is told exactly which field to clear once verification
    passes, so the hold is a to-do list rather than a dead end.
    """

    reasons: list[str] = []
    title_match = WIP_TITLE_MARKER.match(title)
    if title_match:
        reasons.append(
            f"title opens with a work-in-progress prefix ({title_match.group(0).strip()!r})"
            " -- rename the title once verification passes"
        )
    if CLAIM_STAKE_MARKER.search(body):
        reasons.append("claim-stake marker present; independent verification required")
    if DO_NOT_REVIEW_MARKER.search(body):
        reasons.append(
            "PR body claims 'do not review yet' -- a work-start claim, not a review request"
        )
    return tuple(reasons)


def linked_issue_numbers(body: str | None, repository: str | None = None) -> tuple[int, ...]:
    """Issue numbers a PR body explicitly couples to, in first-mention order.

    Three conventions carry links here: the progress template's ``Issue: #N``
    line, the closing keywords, and the qualified forms GitHub closes on --
    ``Fixes owner/repo#N`` and ``Closes https://github.com/owner/repo/issues/N``
    (the same two forms ``check-closure-targets.closing_targets`` judges).
    A bare ``#N`` is a mention, not a link -- prose cites issues it does not
    own, and holding (or closing) on a passing reference would couple the
    wrong issue to the decision. A qualified reference counts only when it
    names ``repository`` itself; with no repository to compare against, a
    qualified reference is skipped rather than trusted, so a cross-repo
    ``Fixes`` can never pull another repository's issue into this gate.
    """

    text = str(body or "")
    found: dict[int, None] = {}
    for match in TEMPLATE_ISSUE_REF.finditer(text):
        for token in re.findall(r"#(\d+)", match.group("refs")):
            found.setdefault(int(token), None)
    for match in CLOSING_ISSUE_REF.finditer(text):
        other = match.group("repo") or match.group("url_repo")
        if other and (repository is None or other.lower() != repository.lower()):
            continue
        found.setdefault(int(match.group("number") or match.group("url_number")), None)
    return tuple(found)


def issue_is_recert_class(issue: dict[str, Any], comments: list[dict[str, Any]]) -> bool:
    """Whether an issue carries the campaign's certification contract.

    The contract is read wherever it is actually written (#2645 evidence:
    #1199's contract lives only in a comment): the title, the body, or any
    comment body. An ordinary issue matches none of the markers and is never
    held, so the gate costs nothing where no certification was demanded.
    """

    texts = [str(issue.get("title") or ""), str(issue.get("body") or "")]
    texts.extend(str(comment.get("body") or "") for comment in comments)
    return any(CERTIFICATION_MARKER.search(text) for text in texts)


def evidence_paths(body: str | None) -> tuple[str, ...]:
    """The evidence-note paths a PR body cites, in order, without duplicates."""

    found: dict[str, None] = {}
    for match in EVIDENCE_DOC_MARKER.finditer(str(body or "")):
        found.setdefault(match.group(0), None)
    return tuple(found)


def evidence_sha(body: str | None) -> str | None:
    """The first develop SHA a PR body cites, or None when it cites none."""

    match = DEVELOP_SHA_MARKER.search(str(body or ""))
    return match.group("sha") if match else None


def has_certification_evidence(body: str | None) -> bool:
    """Whether a PR body claims both halves of the certification evidence.

    An evidence note without the SHA it was verified at is the unverifiable
    half of a certification; a bare SHA without the note is an untestable
    claim. #2645 requires both, so this requires both.
    """

    return bool(evidence_paths(body)) and evidence_sha(str(body or "")) is not None


def admission_note(pr_number: int) -> str:
    """The queue-admission audit note, in the words #2645 specifies."""

    return f"PR #{pr_number} admitted — certification evidence claimed"


def close_comment(pr_number: int, paths: tuple[str, ...], sha: str) -> str:
    """The post-merge close, citing the evidence it closed on.

    A close that names no evidence is the #1199-rejected pattern; this
    comment is the citation that makes the close auditable.
    """

    cited = "\n".join(f"- {path}" for path in paths)
    return (
        f"Closed by PR #{pr_number} post-merge — certification evidence:\n"
        f"{cited}\n"
        f"Verified against develop `{sha}`."
    )
