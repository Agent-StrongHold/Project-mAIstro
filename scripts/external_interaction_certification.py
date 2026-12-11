"""Certification evidence model for issue #2724 ([M3][A10] external interactions).

A10 is epic #2703's exit gate. It certifies the *shipped production path* that
slices A1-A9 land and adds no feature scope of its own
(``docs/planning/epic-2703-slices.md``, slice 7: "No new feature scope; proves
the shipped composition"). Four verification rounds on this lane
(``docs/testing/issue-2724-blocked-validation-157f1360d.md``) each re-derived the
same blocker by hand — greps, an ad-hoc heredoc composition probe, and a pytest
run — and each round's prose had to be re-checked by the next because none of it
was reproducible. One round even found that its predecessors had claimed "no open
PR implements any of them" when five draft PRs existed.

This module separates the three questions those rounds conflated, so the answer is
computed rather than asserted:

``admissible``
    Do the nine prerequisite surfaces exist in the shipped composition, so AC1 and
    AC2 have something to exercise? Absence here is the blocker, and it is a
    blocker — never a passing negative test.
``certified``
    Does an executed, AC-by-AC positive-and-negative evidence pack exist at this
    exact SHA, CI/UAT included? Route evidence alone never satisfies this.
``verdict == "BLOCKED"``
    Not admissible: the target does not exist at this SHA, so no criterion can be
    marked verified and the lane must not be re-run until the prerequisite PRs land.

Boundaries this tool must respect (epic #2703 "Boundaries", ADR-081426-1f7c,
ADR-082826-d9f5): it is read-only evidence tooling. It decides nothing, owns no
run, ticket, approval, identity or authorization authority, and adds no scheduler.
Canonical route reachability comes from the *assembled composition* (an app's
resolved OpenAPI path set) plus the shipped-surface inventory this repository
already gates on — not from a favourite identifier spelling. Symbol markers are
used only for the non-HTTP contract slices, are listed in one table
(:data:`PREREQUISITES`), and a false ``BLOCKED`` caused by a renamed symbol is
fixed in that table, in one place, rather than by weakening the verdict.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

#: Issue this harness certifies, and the epic whose slice plan defines A1-A9.
ISSUE = 2724
EPIC_ISSUE = 2703

#: Vocabulary that marks a source file as speaking about the *external interaction*
#: contract slice A1 (#2705) introduces. Every downstream slice must reference it;
#: a slice implemented without it is a second contract, which the epic forbids.
#: Deliberately narrower than the bare word "interaction", which this repo already
#: uses for unrelated prose (``identity/lifecycle.py``, ``graph/strategy.py``,
#: ``maistro_design/packs/artifacts.py``).
CONTRACT_MARKER = re.compile(
    r"external[\s_-]?interaction"
    r"|interaction[\s_-]?(?:token|recipient|principal|policy|invitation|surface"
    r"|settlement|resolution|assurance|schema)\b",
    re.IGNORECASE,
)

#: Route paths that name the external interaction namespace. Registration and
#: internal HITL routes must never match: ``/v1/auth/registration/invitations``
#: spends an *account-registration* invitation (#313) and ``/v1/hitl/*`` is the
#: member-scoped door (#244/#1110). Both are adjacent-but-distinct surfaces that
#: earlier rounds explicitly ruled out as A1-A9 evidence.
INTERACTION_ROUTE_MARKER = re.compile(r"interactions?\b", re.IGNORECASE)

#: Source files that look like external-interaction evidence but are not. Each
#: entry is a lesson recorded in the lane's own validation notes; matching here
#: means the file can only corroborate another slice, never land one.
NOT_EVIDENCE: tuple[str, ...] = (
    # Admin-issued single-use account-registration invitations; `redeem_invitation`
    # creates an account, which A10's "no account required" criterion forbids.
    "services/registration_policy.py",
    # M7's optional post-settlement flow consumes interaction facts; it neither
    # defines the waiting-NodeRun contract nor issues interaction invitations.
    "maistro/adoption/",
    # One-time code that hands a tab session to a browser; not a non-member surface.
    "handoff",
    # Bundled Resend *design-system* catalog entries, not an email transport.
    "maistro_design",
)

#: Statuses a prerequisite surface can be in, ordered by how much they unlock.
STATES = ("landed", "partial", "absent")

#: Statuses an acceptance criterion can be in.
CRITERION_STATUSES = ("VERIFIED", "EXECUTABLE", "BLOCKED", "UNVERIFIED")


@dataclass(frozen=True)
class Prerequisite:
    """One A1-A9 surface A10 must be able to reach before it can certify anything."""

    key: str
    issue: int
    title: str
    criteria: tuple[str, ...]
    source_markers: tuple[str, ...] = ()
    route_markers: tuple[str, ...] = ()
    #: Source that names these markers only *consumes* or *composes* the slice's
    #: seam rather than implementing it, and must never be counted as evidence:
    #: a file matching any exclusion is skipped for this prerequisite even when
    #: its ``source_markers`` hit. A2 needs this because #2724's verified-principal
    #: composition put the seam's vocabulary into the HTTP door and startup, and a
    #: door that delegates to a verifier is not itself federated verification.
    exclude_markers: tuple[str, ...] = ()
    #: True when the slice is only real once it is reachable over HTTP; code
    #: without a shipped route is ``partial``, which does not unlock certification.
    requires_route: bool = False
    note: str = ""

    def source_regexes(self) -> tuple[re.Pattern[str], ...]:
        return tuple(re.compile(pattern, re.IGNORECASE) for pattern in self.source_markers)

    def route_regexes(self) -> tuple[re.Pattern[str], ...]:
        return tuple(re.compile(pattern, re.IGNORECASE) for pattern in self.route_markers)

    def exclude_regexes(self) -> tuple[re.Pattern[str], ...]:
        return tuple(re.compile(pattern, re.IGNORECASE) for pattern in self.exclude_markers)


@dataclass(frozen=True)
class SourceFile:
    """One scanned non-test source file, addressed by repo-relative path."""

    path: str
    text: str


@dataclass(frozen=True)
class Finding:
    """Computed state of one prerequisite at one SHA."""

    key: str
    issue: int
    title: str
    state: str
    route_evidence: tuple[str, ...] = ()
    source_evidence: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "issue": self.issue,
            "title": self.title,
            "state": self.state,
            "route_evidence": list(self.route_evidence),
            "source_evidence": list(self.source_evidence),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Criterion:
    """One acceptance criterion of #2724, with the verdict computed for it."""

    id: str
    text: str
    requires: tuple[str, ...]
    status: str
    evidence: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "requires": list(self.requires),
            "status": self.status,
            "evidence": list(self.evidence),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CertificationReport:
    """The whole AC-by-AC picture at one candidate SHA."""

    sha: str
    findings: tuple[Finding, ...]
    criteria: tuple[Criterion, ...]
    limitations: tuple[str, ...] = ()
    generated_by: str = "scripts/check-external-interaction-certification.py"

    @property
    def missing(self) -> tuple[str, ...]:
        """Prerequisite keys that are not landed, in table order."""
        return tuple(finding.key for finding in self.findings if finding.state != "landed")

    @property
    def admissible(self) -> bool:
        return not self.missing

    @property
    def certified(self) -> bool:
        return self.admissible and all(
            criterion.status == "VERIFIED" for criterion in self.criteria
        )

    @property
    def verdict(self) -> str:
        if self.certified:
            return "CERTIFIED"
        if self.admissible:
            return "ADMISSIBLE"
        return "BLOCKED"

    def counts(self) -> dict[str, int]:
        tally = dict.fromkeys(STATES, 0)
        for finding in self.findings:
            tally[finding.state] += 1
        return tally

    def to_dict(self) -> dict[str, Any]:
        return {
            "issue": ISSUE,
            "epic": EPIC_ISSUE,
            "sha": self.sha,
            "verdict": self.verdict,
            "admissible": self.admissible,
            "certified": self.certified,
            "counts": self.counts(),
            "missing": list(self.missing),
            "prerequisites": [finding.to_dict() for finding in self.findings],
            "criteria": [criterion.to_dict() for criterion in self.criteria],
            "limitations": list(self.limitations),
            "generated_by": self.generated_by,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n"


#: The nine prerequisite surfaces, in the epic plan's dependency order. The
#: identifiers below are the contract each child issue must land; ``note`` records
#: what A10 actually exercises through it. A rename upstream shows up here as a
#: stale marker, and the fix is to widen the marker with the landed name.
PREREQUISITES: tuple[Prerequisite, ...] = (
    Prerequisite(
        key="A1",
        issue=2705,
        title="Canonical asynchronous interaction contract",
        criteria=("AC1", "AC2", "AC3"),
        source_markers=(
            r"external[\s_-]?interaction",
            r"Interaction(?:Kind|Recipient|Policy|Schema|Token)\b",
        ),
        note="Typed internal/external interaction carried on the canonical waiting NodeRun.",
    ),
    Prerequisite(
        key="A2",
        issue=2706,
        title="Non-member Entra/Google OIDC principals",
        criteria=("AC1", "AC2"),
        source_markers=(
            r"external[\s_-]?principal",
            r"ExternalPrincipal\b",
            r"(?:entra|google)[\s_-]?(?:oidc|id[_ -]?token)[\s_-]*[:=]",
        ),
        # #2724's repair wired the verified-principal seam into the shipped door:
        # the HTTP routes, the startup composition and the seam module all speak
        # the vocabulary below. A door that delegates to a composed verifier —
        # and a seam that defines the protocol — do not themselves perform
        # federated verification, which still lives in the product's OIDC login
        # service. Consumption vocabulary must therefore never count as A2
        # evidence, or the header-comparison gateway would unlock AC1/AC2 again.
        exclude_markers=(
            r"RefusingExternalPrincipalVerifier",
            r"configure_principal_verifier",
            r"ExternalPrincipalVerifier\b",
        ),
        # A6's token gateway calls itself "non-member" but accepts an identity
        # string from a request header. That describes access scope, not A2's
        # federated identity verification; it must not unlock AC1/AC2.
        note="Federated verification without provisioning; the no-account half of AC1.",
    ),
    Prerequisite(
        key="A3",
        issue=2712,
        title="Interaction assurance and exact-payload approval policy",
        criteria=("AC2",),
        source_markers=(
            r"assurance[\s_-]?(?:policy|level|requirement)\b",
            r"acr[\s_-]?values?\b",
            r"step[\s_-]?up\b",
            r"exact[\s_-]?payload",
        ),
        note="Policy-required signing and weak-factor refusal (ADR-090726-9a4e binding).",
    ),
    Prerequisite(
        key="A4",
        issue=2713,
        title="One-time external interaction invitation lifecycle",
        criteria=("AC1", "AC2"),
        source_markers=(
            r"interaction[\s_-]?invitation\b",
            r"(?:invitation|interaction)[\s_-]?token\b",
            r"redeem[\s_-]?(?:interaction[\s_-])?invitation\b",
            r"one[\s_-]?time[\s_-]?(?:hashed[\s_-])?token\b",
        ),
        route_markers=(r"interactions?/[^ ]*invit", r"invit[^ ]*interactions?"),
        note="Hashed single-use tokens: revocation, expiry, and forwarded-link refusal.",
    ),
    Prerequisite(
        key="A5",
        issue=2707,
        title="Governed communication adapters with durable delivery",
        criteria=("AC1",),
        source_markers=(
            r"\bsmtp\b",
            r"aiosmtplib\b",
            r"sendgrid\b",
            r"postmark\b",
            r"mailgun\b",
            r"(?:email|delivery|notification)[\s_-]?outbox\b",
            r"Communication(?:Adapter|Provider)\b",
        ),
        note="Deployed email invitation over the canonical Capability/Binding/Invocation path.",
    ),
    Prerequisite(
        key="A6",
        issue=2719,
        title="Scoped external interaction gateway",
        criteria=("AC1", "AC2"),
        source_markers=(
            r"interaction[\s_-]?gateway\b",
            r"ExternalInteraction(?:Route|Router|Access)\b",
        ),
        route_markers=(r"/interactions", r"/ext/"),
        requires_route=True,
        note="The narrow non-member surface; scanner-GET and wrong-identity refusals land here.",
    ),
    Prerequisite(
        key="A7",
        issue=2720,
        title="Schema-driven external interaction surfaces",
        criteria=("AC2",),
        source_markers=(
            r"Interaction(?:Form|Surface|Schema)\b",
            r"interaction[\s_-]?(?:schema|form)[\s_-]?(?:ui|driver|render)",
        ),
        route_markers=(r"/interactions",),
        requires_route=True,
        note="Isolated external UI with fail-closed reveal; payload-change refusal lands here.",
    ),
    Prerequisite(
        key="A8",
        issue=2721,
        title="Durable canonical graph continuation (settlement)",
        criteria=("AC1", "AC2"),
        source_markers=(
            r"settle[\s_-]?external[\s_-]?interaction\b",
            r"external[\s_-]?interaction[\s_-]?(?:settlement|continuation|resume)",
            r"interaction[\s_-]?settlement\b",
        ),
        route_markers=(r"/interactions?/[^ ]*(?:respond|answer|settle|resolve)",),
        requires_route=True,
        note="Exactly-once resume of the waiting NodeRun; restart/replay/race proof lands here.",
    ),
    Prerequisite(
        key="A9",
        issue=2722,
        title="Workspace interaction management and Attention projection",
        criteria=("AC2",),
        source_markers=(
            r"interaction[\s_-]?(?:module|attention|projection)\b",
            r"(?:WorkspaceInteraction|InteractionManagement)\b",
        ),
        note="Registered contextual module over canonical state; no duplicate store or tab.",
    ),
)

#: The issue's acceptance criteria plus its definition of done, verbatim in intent
#: from #2724 and the epic-level closeout in ``docs/planning/epic-2703-slices.md``.
ACCEPTANCE_CRITERIA: tuple[Criterion, ...] = (
    Criterion(
        id="AC1",
        text=(
            "No account required; independent branches progress; restart/replay/race; "
            "revoked or forwarded links fail safely"
        ),
        requires=("A1", "A2", "A4", "A5", "A6", "A8"),
        status="UNVERIFIED",
    ),
    Criterion(
        id="AC2",
        text=(
            "Cross-tenant, weak factor, payload change, wrong identity, scanner GET, "
            "malicious inputs and cancellation tested"
        ),
        requires=("A1", "A2", "A3", "A6", "A7", "A8"),
        status="UNVERIFIED",
    ),
    Criterion(
        id="AC3",
        text="Preserve the internal HITL regression (including the #2405 durable-admission pin)",
        requires=(),
        status="UNVERIFIED",
    ),
    Criterion(
        id="AC4",
        text="Publish the exact candidate SHA and CI/UAT evidence",
        requires=("A1",),
        status="UNVERIFIED",
    ),
    Criterion(
        id="DOD",
        text=(
            "Merged production path, executable positive and negative tests, "
            "canonical authority, no parallel authority or M1 scope expansion"
        ),
        requires=("A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8", "A9"),
        status="UNVERIFIED",
    ),
)


def _excluded(path: str) -> bool:
    lowered = path.replace("\\", "/").lower()
    return any(marker in lowered for marker in NOT_EVIDENCE)


def contract_landed(files: Iterable[SourceFile]) -> bool:
    """True when some non-test source file speaks the A1 interaction contract."""
    return any(
        CONTRACT_MARKER.search(source.text) for source in files if not _excluded(source.path)
    )


def route_evidence(prereq: Prerequisite, routes: Sequence[str]) -> tuple[str, ...]:
    """Shipped route paths that resolve this slice's HTTP surface.

    A slice with no ``route_markers`` is a contract or identity slice that lands in
    source, not in a route of its own; it deliberately gets no route evidence, so a
    gateway route can never be miscounted as proof that, say, A2's federated
    non-member principal exists.
    """
    if not prereq.route_markers:
        return ()
    patterns = prereq.route_regexes()
    hits = {
        route for route in routes if route and any(pattern.search(route) for pattern in patterns)
    }
    return tuple(sorted(hits))


def source_evidence(
    prereq: Prerequisite,
    files: Sequence[SourceFile],
    *,
    contract_present: bool,
) -> tuple[str, ...]:
    """Source locations that implement this slice against the A1 contract.

    A file counts when it names the slice *and* references the interaction
    contract itself. A contract elsewhere cannot turn generic membership-denial
    prose or account-registration invitation fields into external-interaction
    implementations. These markers remain preflight evidence, not a behavioral
    proof that the implementation satisfies its contract.
    """
    if not prereq.source_markers:
        return ()
    patterns = prereq.source_regexes()
    exclusions = prereq.exclude_regexes()
    hits: list[str] = []
    for source in files:
        if _excluded(source.path):
            continue
        # Composition/consumption vocabulary is not implementation: a file that
        # only delegates to (or defines the protocol of) this slice's seam is
        # skipped before any marker can count it.
        if any(pattern.search(source.text) for pattern in exclusions):
            continue
        for pattern in patterns:
            match = pattern.search(source.text)
            if match is None:
                continue
            if not contract_present or not CONTRACT_MARKER.search(source.text):
                continue
            line = source.text.count("\n", 0, match.start()) + 1
            hits.append(f"{source.path}:{line}:{match.group(0)}")
            break
    return tuple(sorted(hits))


def classify_prerequisite(
    prereq: Prerequisite,
    *,
    routes: Sequence[str],
    files: Sequence[SourceFile],
    contract_present: bool,
) -> Finding:
    """Compute one slice's state from composition routes plus shipped source."""
    found_routes = route_evidence(prereq, routes)
    found_sources = source_evidence(prereq, files, contract_present=contract_present)
    if found_routes:
        state = "landed"
        reason = "reachable in the shipped composition"
        if prereq.source_markers and not found_sources and prereq.key != "A1":
            reason = "route is shipped, but no source names the interaction contract it rides"
    elif found_sources:
        state = "partial" if prereq.requires_route else "landed"
        reason = (
            "implementation present but no shipped route resolves it"
            if state == "partial"
            else "source-level contract, no HTTP surface required"
        )
    elif not contract_present and prereq.key != "A1":
        state = "absent"
        reason = "A1 (#2705) interaction contract is absent, so no downstream slice can land"
    else:
        state = "absent"
        reason = "no shipped route and no source implementation at this SHA"
    return Finding(
        key=prereq.key,
        issue=prereq.issue,
        title=prereq.title,
        state=state,
        route_evidence=found_routes,
        source_evidence=found_sources,
        reason=reason,
    )


def _require_unique_prerequisites(prereqs: Sequence[Prerequisite]) -> None:
    keys = [prereq.key for prereq in prereqs]
    if len(keys) != len(set(keys)):
        raise ValueError(f"duplicate prerequisite key in {keys}")
    issues = [prereq.issue for prereq in prereqs]
    if len(issues) != len(set(issues)):
        raise ValueError(f"duplicate prerequisite issue in {issues}")
    for prereq in prereqs:
        if not prereq.source_markers and not prereq.route_markers:
            raise ValueError(f"prerequisite {prereq.key} declares no detector")


def _criterion_status(
    criterion: Criterion,
    states: Mapping[str, str],
    evidence: Sequence[str],
    issues: Mapping[str, int],
) -> tuple[str, str]:
    """Missing surfaces block even when execution evidence has been recorded."""
    blocking = sorted(key for key in criterion.requires if states.get(key) != "landed")
    if blocking:
        return (
            "BLOCKED",
            "requires "
            + ", ".join(f"{key} (#{issues.get(key, 0)}) is not landed" for key in blocking),
        )
    if evidence:
        return "VERIFIED", f"evidence recorded for this criterion ({len(evidence)} item(s))"
    if not criterion.requires:
        return "EXECUTABLE", "exercisable at this SHA without the external path"
    return "EXECUTABLE", "all prerequisite surfaces landed; execute the pack to certify"


def build_report(
    *,
    sha: str,
    routes: Sequence[str],
    files: Sequence[SourceFile],
    prerequisites: Sequence[Prerequisite] = PREREQUISITES,
    criteria: Sequence[Criterion] = ACCEPTANCE_CRITERIA,
    evidence: Mapping[str, Sequence[str]] | None = None,
    limitations: Sequence[str] = (),
) -> CertificationReport:
    """Compute the whole report from a candidate SHA's observable surface."""
    _require_unique_prerequisites(prereqs=prerequisites)
    unknown = {key for criterion in criteria for key in criterion.requires} - {
        prereq.key for prereq in prerequisites
    }
    if unknown:
        raise KeyError(f"criterion names unknown prerequisite(s): {sorted(unknown)}")
    recorded = evidence or {}
    if unknown_evidence := sorted(set(recorded) - {criterion.id for criterion in criteria}):
        raise KeyError(f"evidence names unknown criterion id(s): {unknown_evidence}")
    contract_present = contract_landed(files)
    findings = tuple(
        classify_prerequisite(
            prereq,
            routes=routes,
            files=files,
            contract_present=contract_present,
        )
        for prereq in prerequisites
    )
    states = {finding.key: finding.state for finding in findings}
    issues = {prereq.key: prereq.issue for prereq in prerequisites}
    scored = []
    for criterion in criteria:
        items = tuple(recorded.get(criterion.id, ()))
        status, reason = _criterion_status(criterion, states, items, issues)
        scored.append(
            Criterion(
                id=criterion.id,
                text=criterion.text,
                requires=criterion.requires,
                status=status,
                evidence=items,
                reason=reason,
            )
        )
    notes = list(limitations)
    if not contract_present:
        notes.append(
            "A1's interaction contract is absent from non-test source, so every "
            "downstream slice is reported absent rather than partially landed."
        )
    return CertificationReport(
        sha=sha,
        findings=findings,
        criteria=tuple(scored),
        limitations=tuple(notes),
    )


LEDGER_SCHEMA_VERSION = 1

#: Evidence classes that can certify a *production* lifecycle. The issue's own
#: scope line names these three: shipped composition with real PostgreSQL, a
#: provider test environment, or an explicitly documented live certification.
ALLOWED_EVIDENCE_CLASSES: frozenset[str] = frozenset(
    {
        "shipped-composition-postgres",
        "provider-test-environment",
        "documented-live-certification",
    }
)

#: Evidence that proves something adjacent instead of the lifecycle. This lane's
#: own history is why the list exists: the conductor HITL suite substitutes an
#: in-memory store (``test_hitl_door.py``), which is a valid internal regression
#: and, as A10 evidence, would certify a store the product does not ship on.
FORBIDDEN_EVIDENCE_CLASSES: frozenset[str] = frozenset(
    {
        "isolated-component",
        "in-memory-store",
        "mock-only",
        "skipped",
        "token-only-screenshot",
        "unavailable-required-scenario",
        "unit-only",
    }
)

#: How a closure claim's ``candidate_sha`` relates to the tree under test, as the
#: ``history`` probe given to :func:`verify_ledger` reports it. AC4 is "publish
#: the exact SHA", and the report's own ``sha`` is wherever the gate happens to
#: run, so a claim is only about *this* candidate when the SHA it names is this
#: tree or one of its ancestors. The probe is a required argument, never a
#: default: a caller that cannot answer must not be able to certify anything.
CANDIDATE_TREE = "tree"
CANDIDATE_ANCESTOR = "ancestor"
CANDIDATE_UNRESOLVED = "unresolved"
CANDIDATE_UNRELATED = "unrelated"
CANDIDATE_RELATIONS: frozenset[str] = frozenset(
    {CANDIDATE_TREE, CANDIDATE_ANCESTOR, CANDIDATE_UNRESOLVED, CANDIDATE_UNRELATED}
)

#: The attack and lifecycle vectors #2724 names, per criterion. A claim that does
#: not put an existing test node behind each vector has not tested the criterion;
#: this is what turns "adversarial security tested" into something checkable. The
#: binding is per vector, not per file: :func:`_covers_problems` also refuses a node
#: that does not name the vector it is cited for, so one unrelated passing test
#: cannot be stretched across the whole table.
REQUIRED_COVERAGE: dict[str, tuple[str, ...]] = {
    "AC1": (
        "no_account_required",
        "independent_branch_progress",
        "restart",
        "replay",
        "race",
        "revoked_link",
        "forwarded_link",
    ),
    "AC2": (
        "cross_tenant",
        "weak_factor",
        "payload_change",
        "wrong_identity",
        "scanner_get",
        "malicious_input",
        "cancellation",
    ),
    "AC3": ("internal_hitl_regression",),
    "AC4": ("ci_evidence", "uat_evidence"),
    "DOD": ("merged_production_path", "canonical_authority"),
}


@dataclass(frozen=True)
class Ledger:
    """``docs/testing/issue-2724-certification-evidence.json``, parsed.

    The shape is the one #2557 landed for the M3-E exit gate: while nothing is
    claimed the gate passes and ``waiting_on`` records which criterion waits on
    which owning issue; ``exit_ready: true`` is itself a closure claim, which the
    gate then verifies against the tree rather than trusting.
    """

    issue: int
    epic: int
    exit_ready: bool
    candidate_sha: str
    waiting_on: tuple[dict[str, Any], ...] = ()
    claims: dict[str, dict[str, Any]] = field(default_factory=dict)


def load_ledger(payload: Mapping[str, Any]) -> Ledger:
    """Parse and structurally validate a certification ledger."""
    if payload.get("schema_version") != LEDGER_SCHEMA_VERSION:
        raise ValueError(f"ledger schema_version must be {LEDGER_SCHEMA_VERSION}")
    if payload.get("issue") != ISSUE:
        raise ValueError(f"ledger issue must be {ISSUE}")
    exit_ready = payload.get("exit_ready")
    if not isinstance(exit_ready, bool):
        raise ValueError("ledger exit_ready must be a boolean")
    waiting = payload.get("waiting_on", [])
    if not isinstance(waiting, list) or any(not isinstance(row, dict) for row in waiting):
        raise ValueError("ledger waiting_on must be a list of objects")
    claims = payload.get("claims", {})
    if not isinstance(claims, dict) or any(not isinstance(row, dict) for row in claims.values()):
        raise ValueError("ledger claims must be an object of criterion id -> object")
    sha = payload.get("candidate_sha") or ""
    if not isinstance(sha, str):
        raise ValueError("ledger candidate_sha must be a string or null")
    return Ledger(
        issue=int(payload["issue"]),
        epic=int(payload.get("epic", EPIC_ISSUE)),
        exit_ready=exit_ready,
        candidate_sha=sha,
        waiting_on=tuple(waiting),
        claims=claims,
    )


def _is_sha(value: str) -> bool:
    return bool(re.fullmatch(r"[0-9a-f]{7,40}", value or ""))


def _locate_test_function(source: str, node: str) -> tuple[ast.AST | None, tuple[ast.AST, ...]]:
    """Resolve a Python test definition without importing or executing its file.

    Returns the test function and the chain of scopes it sits in, outermost first
    (the module, then each ``Test`` class). Parameter suffixes address the same
    definition; ``None`` means ``node`` does not name a test at its actual scope.
    This is structural: it cannot prove that a particular parameter ID was
    collected, or that the test passed. Executed evidence is still required
    independently of this reference check.
    """
    match = re.fullmatch(r"(?P<scope>\w+(?:::\w+)*)(?:\[.*\])?", node)
    if match is None:
        return None, ()
    names = match["scope"].split("::")
    if not names[-1].startswith("test_"):
        return None, ()
    try:
        module = ast.parse(source)
    except SyntaxError:
        return None, ()
    scopes: list[ast.AST] = [module]
    body = module.body
    for name in names[:-1]:
        scope = next(
            (item for item in body if isinstance(item, ast.ClassDef) and item.name == name),
            None,
        )
        if scope is None or not name.startswith("Test"):
            return None, ()
        scopes.append(scope)
        body = scope.body
    function = next(
        (
            item
            for item in body
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == names[-1]
        ),
        None,
    )
    return function, tuple(scopes)


#: Mark names that make a node an *expected* non-result. An ``xfail`` test is one
#: the suite expects to fail and a ``skip`` test never runs, so neither can stand
#: behind an adversarial vector: this lane's own tree carries strict-xfail nodes
#: whose names spell out the vectors they reproduce the blocker for, which is
#: exactly the citation a mistaken or dishonest closure claim would reach for.
#: Matched as mark names only (``pytest.mark.xfail``, ``xfail(...)``,
#: ``marks=pytest.mark.xfail``), never as text inside a string, so a parametrize
#: value may be called "skip" without the node being refused. ``skipif`` is
#: deliberately not listed: its nodes do run when the condition holds, and
#: whether it held is what the executed evidence must say. The same reasoning
#: decides the one *call* that counts: a bare ``pytest.skip(...)`` statement at the
#: top level of a test's body never runs the test, so it is the same expected
#: non-result as the mark and is refused; a ``pytest.skip(...)`` under an ``if``, a
#: ``try`` or a fixture is conditional and stays citable, exactly like ``skipif``.
_EXPECTED_FAILURE_MARKS = frozenset({"xfail", "skip"})


def _names_expected_failure(expression: ast.expr) -> bool:
    for child in ast.walk(expression):
        if isinstance(child, ast.Attribute) and child.attr in _EXPECTED_FAILURE_MARKS:
            return True
        if isinstance(child, ast.Name) and child.id in _EXPECTED_FAILURE_MARKS:
            return True
    return False


def _skips_before_running(function: ast.AST) -> bool:
    """True when a test's own body skips unconditionally before any assertion.

    Only the function's *direct* statements are inspected: a ``pytest.skip(...)``
    nested under an ``if``, a ``try`` or a loop runs conditionally and is the
    in-body spelling of ``skipif``, which :func:`_marked_expected_failure` accepts
    on purpose. The call must be the whole statement - ``pytest.skip(...)`` - so a
    helper that merely takes a ``skip`` attribute as an argument is not mistaken
    for the skip itself.
    """
    for statement in getattr(function, "body", ()):
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and _names_expected_failure(statement.value.func)
        ):
            return True
    return False


def _pytestmark_values(scope: ast.AST) -> Iterator[ast.expr]:
    """Every mark in a scope's ``pytestmark`` assignment or module-level ``pytest.skip()``."""
    for statement in getattr(scope, "body", ()):
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "pytestmark"
            for target in statement.targets
        ):
            values = statement.value
            yield from values.elts if isinstance(values, (ast.List, ast.Tuple)) else (values,)
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            target = statement.target
            if isinstance(target, ast.Name) and target.id == "pytestmark":
                yield statement.value
        elif isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
            yield statement.value


def _marked_expected_failure(function: ast.AST, scopes: Sequence[ast.AST]) -> bool:
    """True when the test is an expected non-result however that is spelled.

    A mark on the test, its class or its module (``xfail`` or ``skip``), a
    module-level ``pytest.skip(..., allow_module_level=True)``, or a bare
    ``pytest.skip(...)`` statement in the test's own body all mean the node never
    produces a result. A ``skipif`` mark and a conditional in-body skip do not.
    """
    for decorator in getattr(function, "decorator_list", ()):
        if _names_expected_failure(decorator):
            return True
    if _skips_before_running(function):
        return True
    for scope in scopes:
        for decorator in getattr(scope, "decorator_list", ()):
            if _names_expected_failure(decorator):
                return True
        for value in _pytestmark_values(scope):
            if _names_expected_failure(value):
                return True
    return False


def _slug_tokens(text: str) -> frozenset[str]:
    """Word tokens of an identifier or docstring, lower-cased with plurals folded.

    ``cross_tenant``, ``TestCrossTenant`` and ``"Cross-tenant tokens stay put"`` all
    reduce to ``{cross, tenant}``, so the comparison below is about the words a node
    states rather than one exact spelling of the vector slug. Camel-case boundaries
    are split for the same reason: a class is part of the node id a claim cites.
    """
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text).lower())
    tokens: set[str] = set()
    for raw in words:
        if raw:
            tokens.add(raw[:-1] if len(raw) > 3 and raw.endswith("s") else raw)
    return frozenset(tokens)


def _node_names_vector(function: ast.AST, scopes: Sequence[ast.AST], vector: str) -> bool:
    """True when the cited node states the vector it is cited for.

    The haystack is deliberately narrow: the test function's own name, the names of
    the classes it sits in (part of the node id a claim cites), and that function's
    docstring. Module text is excluded because a certification suite names every
    vector somewhere in it, which is exactly the noise that would let any node stand
    for any vector.
    """
    required = _slug_tokens(vector)
    if not required:
        return False
    stated: set[str] = set(_slug_tokens(getattr(function, "name", "")))
    if isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
        stated |= _slug_tokens(ast.get_docstring(function) or "")
    for scope in scopes:
        if isinstance(scope, ast.ClassDef):
            stated |= _slug_tokens(scope.name)
    return required <= stated


def _covers_problems(
    criterion_id: str,
    claim: Mapping[str, Any],
    *,
    exists: Callable[[str], bool],
    read: Callable[[str], str],
) -> list[str]:
    """Refuse a criterion whose vectors are not backed by a test that names them.

    Three refusals, each answering a way this lane has already seen a claim go
    wrong. The node must exist at its stated Python scope (a renamed or invented
    test), it must not be an expected non-result (this tree carries strict-xfail
    nodes whose names spell out the very vectors they reproduce blockers for, and a
    bare ``pytest.skip()`` at the top of a body is the mark by another spelling),
    and it must state the vector it is cited for. The last one is what makes the table checkable
    at all: without it a single passing test in the repository could be cited behind
    every attack vector, and "adversarial security tested" would again be prose.
    """
    required = REQUIRED_COVERAGE.get(criterion_id, ())
    if not required:
        return []
    covers = claim.get("covers")
    if not isinstance(covers, dict):
        return [f"{criterion_id}: claim must map every required vector to a test node id"]
    problems: list[str] = []
    for vector in required:
        target = str(covers.get(vector, "")).strip()
        if not target:
            problems.append(f"{criterion_id}: vector {vector!r} names no test")
            continue
        path = target.split("::", 1)[0]
        if not exists(path):
            problems.append(
                f"{criterion_id}: vector {vector!r} cites {path}, which is not in the tree"
            )
            continue
        node = target.split("::", 1)[1] if "::" in target else ""
        function, scopes = _locate_test_function(read(path), node)
        if function is None:
            problems.append(f"{criterion_id}: {target} does not define that test")
        elif _marked_expected_failure(function, scopes):
            problems.append(
                f"{criterion_id}: {target} is marked xfail/skip or skips before running, so "
                f"it is an expected non-result rather than coverage for {vector!r}"
            )
        elif not _node_names_vector(function, scopes, vector):
            problems.append(
                f"{criterion_id}: {target} does not name the vector {vector!r}; a coverage "
                "node must state its vector in its own test name, its class name or its "
                "docstring, because one passing test cannot stand behind every attack"
            )
    return problems


def _identity_problems(ledger: Ledger) -> list[str]:
    if ledger.issue == ISSUE and ledger.epic == EPIC_ISSUE:
        return []
    return [f"ledger must name #{ISSUE} of epic #{EPIC_ISSUE}"]


def _waiting_problems(ledger: Ledger) -> list[str]:
    """A waiting_on row is a promise about one criterion, so it has to name one."""
    ids = {criterion.id for criterion in ACCEPTANCE_CRITERIA}
    problems: list[str] = []
    for row in ledger.waiting_on:
        ac = str(row.get("ac", ""))
        if ac not in ids:
            problems.append(f"waiting_on names unknown criterion {ac!r}")
        if not row.get("issue") and not row.get("issues"):
            problems.append(f"waiting_on[{ac}] must name the owning prerequisite issue")
        if not str(row.get("note", "")).strip():
            problems.append(f"waiting_on[{ac}] must say why it waits")
    return problems


def _not_ready_problems(ledger: Ledger, report: CertificationReport) -> list[str]:
    """While nothing is claimed, the blocker still must be stated per criterion."""
    rows = {str(row.get("ac", "")) for row in ledger.waiting_on}
    unverified = {criterion.id for criterion in report.criteria if criterion.status != "VERIFIED"}
    problems: list[str] = []
    if ledger.claims:
        problems.append("waiting_on state must not carry claims while exit_ready is false")
    if unverified and not rows:
        problems.append("exit_ready=false requires a waiting_on row per unverified criterion")
    if unverified - rows:
        problems.append(
            "waiting_on omits unverified criterion/criteria: " + ",".join(sorted(unverified - rows))
        )
    return problems


def _candidate_history_problems(
    candidate_sha: str,
    tree_sha: str,
    history: Callable[[str, str], str],
) -> list[str]:
    """Refuse a tested SHA that is not this tree or in its history.

    The ledger commit can never be the tested commit (it records the result), so
    the honest relation is always "ancestor": the claim names the commit the
    battery ran on, and the gate runs on its descendant. A hex string that is not
    a commit here (``a`` * 40 used to certify), or one from a branch this tree
    does not descend from, is not evidence about this candidate at all.
    """
    relation = history(candidate_sha, tree_sha)
    if relation in (CANDIDATE_TREE, CANDIDATE_ANCESTOR):
        return []
    if relation == CANDIDATE_UNRESOLVED:
        return [
            f"candidate_sha {candidate_sha!r} is not a commit in this repository; "
            "exit_ready must name the tree the battery actually ran on"
        ]
    if relation == CANDIDATE_UNRELATED:
        return [
            f"candidate_sha {candidate_sha!r} is neither the tree under test ({tree_sha}) "
            "nor one of its ancestors; a claim cannot certify another branch's tree"
        ]
    return [
        f"candidate_sha {candidate_sha!r}: history probe answered {relation!r}, "
        f"not one of {', '.join(sorted(CANDIDATE_RELATIONS))}"
    ]


def _exit_ready_problems(
    ledger: Ledger,
    report: CertificationReport,
    *,
    exists: Callable[[str], bool],
    read: Callable[[str], str],
    history: Callable[[str, str], str],
) -> list[str]:
    problems: list[str] = []
    if not _is_sha(ledger.candidate_sha):
        problems.append(f"exit_ready needs a hex candidate_sha, got {ledger.candidate_sha!r}")
    else:
        problems.extend(_candidate_history_problems(ledger.candidate_sha, report.sha, history))
    if not report.admissible:
        problems.append(
            "exit_ready claims certification while prerequisites are missing: "
            + ",".join(report.missing)
        )
    for criterion in ACCEPTANCE_CRITERIA:
        claim = ledger.claims.get(criterion.id)
        if not isinstance(claim, dict):
            problems.append(f"{criterion.id}: exit_ready needs a claim for it")
            continue
        problems.extend(_claim_problems(criterion.id, claim, ledger.candidate_sha))
        problems.extend(_covers_problems(criterion.id, claim, exists=exists, read=read))
    return problems


def verify_ledger(
    ledger: Ledger,
    report: CertificationReport,
    *,
    exists: Callable[[str], bool],
    read: Callable[[str], str],
    history: Callable[[str, str], str],
) -> list[str]:
    """Every way this ledger can be dishonest, as strings (empty means honest).

    While ``exit_ready`` is false the only requirement is that the blocker is
    stated per criterion. Once it is true, each claim is checked against this
    tree: a candidate SHA that ``history`` places at this tree or in its past,
    an allowed evidence class, and an existing, non-xfail test node that names every
    vector the issue claims to cover. ``history(candidate_sha, tree_sha)`` reports one of
    :data:`CANDIDATE_RELATIONS`; it is required so that a gate run with no way
    to answer cannot certify, rather than certifying by omission.
    """
    problems = _identity_problems(ledger) + _waiting_problems(ledger)
    if not ledger.exit_ready:
        return problems + _not_ready_problems(ledger, report)
    return problems + _exit_ready_problems(
        ledger, report, exists=exists, read=read, history=history
    )


def _claim_problems(criterion_id: str, claim: Mapping[str, Any], candidate_sha: str) -> list[str]:
    kind = str(claim.get("evidence_class", ""))
    if kind in FORBIDDEN_EVIDENCE_CLASSES:
        return [f"{criterion_id}: {kind} cannot certify a production lifecycle"]
    problems: list[str] = []
    if kind not in ALLOWED_EVIDENCE_CLASSES:
        problems.append(
            f"{criterion_id}: evidence_class {kind!r} is not one of "
            f"{', '.join(sorted(ALLOWED_EVIDENCE_CLASSES))}"
        )
    claim_sha = str(claim.get("sha", ""))
    if not _is_sha(claim_sha):
        problems.append(f"{criterion_id}: claim needs the exact tested sha")
    elif candidate_sha and claim_sha != candidate_sha:
        problems.append(f"{criterion_id}: sha {claim_sha} is not the candidate {candidate_sha}")
    if not str(claim.get("command", "")).strip():
        problems.append(f"{criterion_id}: claim must record the command that produced it")
    return problems


def evidence_from_ledger(ledger: Ledger) -> dict[str, tuple[str, ...]]:
    """Turn claims into report evidence; an absent claim stays unverified."""
    evidence: dict[str, tuple[str, ...]] = {}
    for criterion_id, claim in sorted(ledger.claims.items()):
        if not isinstance(claim, dict):
            continue
        items = [f"{claim.get('evidence_class', 'unclassified')}@{claim.get('sha', 'no-sha')}"]
        covers = claim.get("covers")
        if isinstance(covers, dict):
            items.extend(f"{vector}={node}" for vector, node in sorted(covers.items()))
        command = str(claim.get("command", "")).strip()
        if command:
            items.append(command)
        evidence[criterion_id] = tuple(items)
    return evidence


def summarize(report: CertificationReport) -> str:
    """One-line, machine-scannable summary used by certification rounds."""
    return (
        f"#{ISSUE} {report.verdict} at {report.sha or 'unknown-sha'}: "
        f"landed={report.counts()['landed']}/{len(report.findings)} "
        f"missing={','.join(report.missing) or 'none'}"
    )


def render_markdown(report: CertificationReport) -> str:
    """Human-readable AC-by-AC evidence table for a validation note."""
    lines = [
        f"# Issue #{ISSUE} certification preflight",
        "",
        f"- Candidate SHA: `{report.sha or 'unknown'}`",
        f"- Verdict: **{report.verdict}** (admissible={report.admissible}, "
        f"certified={report.certified})",
        f"- Surfaces: {report.counts()['landed']} landed, "
        f"{report.counts()['partial']} partial, {report.counts()['absent']} absent",
        "",
        "## Prerequisite surfaces (A1-A9)",
        "",
        "| Slice | Issue | State | Evidence | Why |",
        "| --- | --- | --- | --- | --- |",
    ]
    for finding in report.findings:
        seen = [*finding.route_evidence, *finding.source_evidence][:2]
        evidence = ", ".join(seen) if seen else "*none*"
        lines.append(
            f"| {finding.key} | #{finding.issue} | {finding.state} | `{evidence}` "
            f"| {finding.title} — {finding.reason} |"
        )
    lines += [
        "",
        "## Acceptance criteria",
        "",
        "| Criterion | Status | Requires | Evidence / reason |",
        "| --- | --- | --- | --- |",
    ]
    for criterion in report.criteria:
        requires = ", ".join(criterion.requires) or "*n/a*"
        detail = "; ".join([*criterion.evidence, criterion.reason])
        lines.append(
            f"| {criterion.id} | {criterion.status} | {requires} | {criterion.text} — {detail} |"
        )
    if report.limitations:
        lines += ["", "## Limits of this evidence", ""]
        lines += [f"- {limitation}" for limitation in report.limitations]
    lines += ["", summarize(report), ""]
    return "\n".join(lines)


__all__ = [
    "ACCEPTANCE_CRITERIA",
    "ALLOWED_EVIDENCE_CLASSES",
    "CANDIDATE_ANCESTOR",
    "CANDIDATE_RELATIONS",
    "CANDIDATE_TREE",
    "CANDIDATE_UNRELATED",
    "CANDIDATE_UNRESOLVED",
    "CONTRACT_MARKER",
    "CRITERION_STATUSES",
    "EPIC_ISSUE",
    "FORBIDDEN_EVIDENCE_CLASSES",
    "INTERACTION_ROUTE_MARKER",
    "ISSUE",
    "LEDGER_SCHEMA_VERSION",
    "NOT_EVIDENCE",
    "PREREQUISITES",
    "REQUIRED_COVERAGE",
    "STATES",
    "CertificationReport",
    "Criterion",
    "Finding",
    "Ledger",
    "Prerequisite",
    "SourceFile",
    "build_report",
    "classify_prerequisite",
    "contract_landed",
    "evidence_from_ledger",
    "load_ledger",
    "render_markdown",
    "route_evidence",
    "source_evidence",
    "summarize",
    "verify_ledger",
]
