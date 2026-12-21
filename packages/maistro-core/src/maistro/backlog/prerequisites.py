"""Deduplicated shared prerequisites and complementary-lane verification (#3104).

Workers discovering the same prerequisite must not each file their own copy of
it: two simultaneous requests for one scoped prerequisite produce **one**
backlog item, **one** claim, **one** canonical admission, and wakes for every
requester referencing the **same** verified evidence. What keeps requests
apart is only real disagreement about the work: a different input revision, a
different verifier contract, or an explicit replication. This module is the
contract for that behavior, built on the generic #82/#100 backlog — no second
scheduler, no parallel backlog, no Goal reassignment.

Three pieces:

- **Scope identity.** :func:`scope_key` derives one deterministic key from the
  prerequisite's contract (Goal linkage, subject, input revision, verifier
  contract, replication flag); :func:`prerequisite_item_id` turns it into the
  BacklogItem id the dedupe races on. Same contract, same id, one item —
  the store's own duplicate-id refusal is the dedupe.
- **Combined verification at a seam.** Complementary lanes can each be green
  under their own verifier contract and still disagree where they join.
  :func:`verify_complementary` checks the seam contract across lanes and, on
  disagreement, returns a :class:`SeamConflict` naming the seam and the exact
  lane values; :func:`route_repair` turns a conflict into a repair routing
  that *references* the unchanged evidence — a repair never discards it.
- **Lane coordination.** :func:`coordinate_lanes` maps candidate requests to
  directives — admit, join, compete, split, stop — as a pure policy over
  scope keys, claimed work, and capacity. It decides nothing at runtime and
  drives nothing: the canonical claim/admission path
  (``Goal -> Graph -> Run -> NodeRun -> Attempt``) executes the directives.

:func:`PrerequisiteCoordinator.ensure` composes the pieces on a real
:class:`~maistro.backlog.store.BacklogStore` and
:class:`~maistro.backlog.prereq_gate.PrereqGateStore`: it races the
deterministic item id, claims for exactly one requester, and registers every
requester's wait; :meth:`PrerequisiteCoordinator.landed` closes the item with
evidence and fans the wake out to every waiter, citing the same refs.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from maistro.backlog.model import BacklogClaimError
from maistro.backlog.prereq_gate import PrereqGateStore, PrereqWait
from maistro.backlog.store import DEFAULT_LEASE_SECONDS, BacklogStore

#: ``tags`` entry marking an item as a deduplicated prerequisite, carrying its
#: scope key so workers can find the shared item without a second index.
PREREQ_TAG_PREFIX = "prereq:"

#: ``source`` value on prerequisite items a worker filed through this module.
#: Like RSI's ``rsi`` source, discovered work stays visibly worker-authored.
WORKER_SOURCE = "worker"

LaneAction = Literal["admit", "join", "compete", "split", "stop"]


class PrerequisiteRequest(BaseModel):
    """One worker's request for one scoped prerequisite.

    ``goal_id``/``goal_revision`` tie the request to the shared Goal — the
    prerequisite is claimable work *under* that Goal, never a fork of it.
    ``input_revision`` and ``verifier_contract`` are the two axes that keep
    merely similar requests separate; ``replication=True`` says the requester
    explicitly wants a competing copy even when the contract matches.
    """

    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    goal_id: str
    goal_revision: int = Field(ge=1)
    subject: str
    input_revision: str
    verifier_contract: str
    replication: bool = False
    requester: str
    priority: int = 3

    @field_validator(
        "workspace_id", "goal_id", "subject", "input_revision", "verifier_contract", "requester"
    )
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value

    @property
    def normalized_subject(self) -> str:
        """The subject as the scope key sees it: trimmed whitespace."""
        return " ".join(self.subject.split())


def scope_key(request: PrerequisiteRequest) -> str:
    """The deterministic dedupe key for one prerequisite request.

    Requests join (dedupe to one item) exactly when this key matches, and the
    key mixes in every axis the issue keeps separate: input revision, verifier
    contract, and explicit replication. The requester is deliberately absent —
    *who* asks never changes *what* work it is.
    """
    payload = json.dumps(
        [
            request.workspace_id,
            request.goal_id,
            request.normalized_subject,
            request.input_revision,
            request.verifier_contract,
            request.replication,
        ],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def prerequisite_item_id(key: str) -> str:
    """The deterministic BacklogItem id one scope key dedupes onto."""
    return f"prereq-{key[:20]}"


def prerequisite_tag(key: str) -> str:
    """The listable tag a prerequisite item carries for its scope key."""
    return f"{PREREQ_TAG_PREFIX}{key}"


# -- Combined verification at a seam -----------------------------------------


class SeamContract(BaseModel):
    """The contract complementary lanes must agree on where they join.

    ``fields`` name the seam values every lane must report identically; a
    lane's own verifier contract stays responsible for everything inside the
    lane — the seam is only the join.
    """

    model_config = ConfigDict(extra="forbid")

    seam_id: str
    #: At least one field, each named. A blank field name cannot be checked
    #: at a seam, so :func:`verify_complementary` refuses one at use time —
    #: the only path a contract is ever consumed through.
    fields: tuple[str, ...] = Field(min_length=1)

    @field_validator("seam_id")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value


class LaneOutput(BaseModel):
    """One complementary lane's individually verified output.

    ``individually_green`` asserts the lane passed its *own* verifier
    contract; ``seam_values`` carry the values this lane reports at the seam;
    ``evidence_refs`` are the lane's unchanged, queryable evidence.
    """

    model_config = ConfigDict(extra="forbid")

    lane: str
    evidence_refs: tuple[str, ...]
    seam_values: dict[str, str] = Field(default_factory=dict)
    individually_green: bool = True

    @field_validator("lane")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value


class SeamConflict(BaseModel):
    """One disagreement at one seam field, named precisely.

    ``evidence_refs`` is the union of the conflicting lanes' evidence — the
    record a repair routes against. The lanes' own outputs and evidence are
    untouched by the conflict; nothing is discarded.
    """

    model_config = ConfigDict(extra="forbid")

    seam_id: str
    field: str
    lanes: tuple[str, ...]
    values: dict[str, str]
    evidence_refs: tuple[str, ...]
    detail: str = ""

    @field_validator("seam_id", "field")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value


class CombinedVerification(BaseModel):
    """The verdict of one seam verification over complementary lanes."""

    model_config = ConfigDict(extra="forbid")

    seam_id: str
    lanes: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    passed: bool
    conflict: SeamConflict | None = None


def _require_checkable_seam(seam: SeamContract, lanes: tuple[LaneOutput, ...]) -> None:
    """Refuse a seam check that cannot name what it checks or trusts.

    A blank seam field names nothing, and a lane that failed its own verifier
    contract is a lane failure — laundering it into a seam verdict would turn
    a red lane into an ambiguous seam.
    """
    for field in seam.fields:
        if not field.strip():
            raise ValueError(
                f"seam {seam.seam_id} declares a blank field name; a seam check needs "
                "a nameable field"
            )
    for output in lanes:
        if not output.individually_green:
            raise ValueError(
                f"lane {output.lane!r} is not individually green; a failed lane is a "
                "lane failure, not a seam conflict — verify the lane first"
            )


def _evidence_union(lanes: tuple[LaneOutput, ...]) -> tuple[str, ...]:
    """Every lane's evidence refs, first-seen order, no duplicates."""
    evidence: list[str] = []
    for output in lanes:
        for ref in output.evidence_refs:
            if ref not in evidence:
                evidence.append(ref)
    return tuple(evidence)


def _combined_record(
    seam: SeamContract,
    lanes: tuple[LaneOutput, ...],
    evidence: tuple[str, ...],
    conflict: SeamConflict | None,
) -> CombinedVerification:
    """The verdict record over every lane; the evidence union is always cited."""
    return CombinedVerification(
        seam_id=seam.seam_id,
        lanes=tuple(output.lane for output in lanes),
        evidence_refs=tuple(evidence),
        passed=conflict is None,
        conflict=conflict,
    )


def _seam_conflict(
    seam: SeamContract,
    field: str,
    lanes: tuple[LaneOutput, ...],
    evidence: tuple[str, ...],
) -> SeamConflict:
    """One disagreement at ``field``: the lanes, their exact values, the evidence union."""
    values = {output.lane: output.seam_values.get(field) for output in lanes}
    return SeamConflict(
        seam_id=seam.seam_id,
        field=field,
        lanes=tuple(output.lane for output in lanes),
        values={lane: value for lane, value in values.items() if value is not None},
        evidence_refs=tuple(evidence),
        detail=(
            f"complementary lanes disagree at seam field {field!r}: "
            + ", ".join(f"{lane}={value!r}" for lane, value in values.items())
        ),
    )


def verify_complementary(
    outputs: tuple[LaneOutput, ...] | list[LaneOutput], seam: SeamContract
) -> CombinedVerification:
    """Verify complementary lanes at one seam.

    Every lane must be individually green — a lane that failed its own
    verifier contract is a lane failure, not a seam conflict, and is refused
    outright rather than laundered into a seam verdict. For each seam field,
    every lane must report the same value; the first disagreement fails the
    combined verification with a :class:`SeamConflict` naming the field and
    the exact values, while the combined record still cites every lane's
    evidence refs — the unchanged evidence survives the failure.
    """
    lanes = tuple(outputs)
    if len(lanes) < 2:
        raise ValueError(
            "combined verification needs at least two complementary lanes; one output "
            "has no seam to disagree at"
        )
    _require_checkable_seam(seam, lanes)
    evidence = _evidence_union(lanes)
    for field in seam.fields:
        distinct = {output.seam_values.get(field) for output in lanes}
        if len(distinct) > 1:
            return _combined_record(
                seam, lanes, evidence, _seam_conflict(seam, field, lanes, evidence)
            )
    return _combined_record(seam, lanes, evidence, None)


def route_repair(conflict: SeamConflict, *, repaired_by: str) -> SeamConflict:
    """The repair routing for one seam conflict.

    The routing is the conflict itself, carried forward under the repairing
    actor's name: it references the seam, the lanes, and the unchanged
    evidence refs. The conflict record is not mutated — filing a repair
    neither edits nor discards the evidence that produced it. ``repaired_by``
    is validated so a routing can never be filed anonymously.
    """
    if not repaired_by.strip():
        raise ValueError("repaired_by must be a non-empty string")
    return conflict


# -- Lane coordination -------------------------------------------------------


class LaneDirective(BaseModel):
    """What the coordinator decided for one request, and why.

    An ``admit`` directive names the item the canonical admission happens on.
    A ``join`` directive names the *same* item another lane already owns, so
    the requester waits instead of duplicating the work. ``compete`` names the
    requester's own item (explicit replication stays separate). ``split``
    names the requester's own item plus the seam id the complementary lanes
    will be combined-verified at. A ``stop`` directive names no item: capacity
    or duplicate work made running the lane wasteful.
    """

    model_config = ConfigDict(extra="forbid")

    requester: str
    action: LaneAction
    item_id: str | None = None
    seam_id: str | None = None
    reason: str = ""

    @field_validator("requester")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must be a non-empty string")
        return value


def seam_id_for_subject(subject: str) -> str:
    """The deterministic seam id the complementary contracts of one subject share."""
    digest = hashlib.sha256(" ".join(subject.split()).encode("utf-8")).hexdigest()
    return f"seam-{digest[:16]}"


def _compete_directives(
    members: list[PrerequisiteRequest], *, capacity: int | None, spent: int
) -> tuple[list[LaneDirective], int]:
    """Directives for one explicitly-replicating group: each member competes."""
    directives: list[LaneDirective] = []
    for member in members:
        if capacity is None or spent < capacity:
            spent += 1
            directives.append(
                LaneDirective(
                    requester=member.requester,
                    action="compete",
                    item_id=prerequisite_item_id(scope_key(member)),
                    reason="explicit replication runs as its own competing lane",
                )
            )
        else:
            directives.append(
                LaneDirective(
                    requester=member.requester,
                    action="stop",
                    reason="capacity bottleneck: replication budget exhausted",
                )
            )
    return directives, spent


def _join_directives(
    leader: PrerequisiteRequest,
    followers: list[PrerequisiteRequest],
    *,
    item_id: str,
) -> list[LaneDirective]:
    """Directives joining a group onto an already-claimed item; joins spend nothing."""
    directives = [
        LaneDirective(
            requester=leader.requester,
            action="join",
            item_id=item_id,
            reason="the prerequisite is already claimed; joining the existing claim",
        )
    ]
    directives.extend(
        LaneDirective(
            requester=follower.requester,
            action="join",
            item_id=item_id,
            reason="same scoped prerequisite as a claimed lane; one claim",
        )
        for follower in followers
    )
    return directives


def _admit_directive(
    leader: PrerequisiteRequest,
    *,
    item_id: str,
    has_complementary: bool,
) -> LaneDirective:
    """One admission for the group leader — split when a complementary contract waits."""
    if has_complementary:
        return LaneDirective(
            requester=leader.requester,
            action="split",
            item_id=item_id,
            seam_id=seam_id_for_subject(leader.normalized_subject),
            reason=(
                "complementary verifier contracts run as separate lanes, "
                "combined-verified at the seam"
            ),
        )
    return LaneDirective(
        requester=leader.requester,
        action="admit",
        item_id=item_id,
        reason="one claim and one canonical admission for this scope",
    )


def _dedupe_group_directives(
    leader: PrerequisiteRequest,
    followers: list[PrerequisiteRequest],
    *,
    item_id: str,
    claimed: bool,
    capacity: int | None,
    spent: int,
    has_complementary: bool,
) -> tuple[list[LaneDirective], int]:
    """Directives for one dedupe group: admit the leader, join the followers."""
    if claimed:
        return _join_directives(leader, followers, item_id=item_id), spent
    if capacity is not None and spent >= capacity:
        stopped = [
            LaneDirective(
                requester=leader.requester,
                action="stop",
                reason="capacity bottleneck: admitting this lane would overspend",
            )
        ]
        stopped.extend(
            LaneDirective(
                requester=follower.requester,
                action="stop",
                reason="capacity bottleneck: duplicate work made this lane wasteful",
            )
            for follower in followers
        )
        return stopped, spent
    directives = [_admit_directive(leader, item_id=item_id, has_complementary=has_complementary)]
    directives.extend(
        LaneDirective(
            requester=follower.requester,
            action="join",
            item_id=item_id,
            reason="same scoped prerequisite; one claim, wakes over shared evidence",
        )
        for follower in followers
    )
    return directives, spent + 1


def _scope_groups(
    requests: tuple[PrerequisiteRequest, ...] | list[PrerequisiteRequest],
) -> tuple[list[PrerequisiteRequest], dict[str, list[PrerequisiteRequest]]]:
    """The requests in policy order, and their groups by scope key (insertion order)."""
    ordered = sorted(requests, key=lambda r: (r.priority, r.requester, r.normalized_subject))
    groups: dict[str, list[PrerequisiteRequest]] = {}
    for request in ordered:
        groups.setdefault(scope_key(request), []).append(request)
    return ordered, groups


def _competing_keys(ordered: list[PrerequisiteRequest]) -> frozenset[str]:
    """Scope keys of every (subject, verifier contract) family touched by replication.

    Explicit replication turns a whole family into competing lanes — the flag
    stays in the scope key so every member keeps its own item, and a member
    without the flag is the incumbent the replicator competes against, not a
    duplicate to join.
    """
    families: dict[tuple[str, str], list[PrerequisiteRequest]] = {}
    for request in ordered:
        families.setdefault((request.normalized_subject, request.verifier_contract), []).append(
            request
        )
    competing = [
        member
        for family in families.values()
        if any(m.replication for m in family)
        for member in family
    ]
    return frozenset(scope_key(member) for member in competing)


def _has_complementary_contract(
    candidate: PrerequisiteRequest, ordered: list[PrerequisiteRequest]
) -> bool:
    """Does a non-replicating request share this subject under a different verifier contract?"""
    return any(
        other is not candidate
        and not other.replication
        and other.normalized_subject == candidate.normalized_subject
        and other.verifier_contract != candidate.verifier_contract
        for other in ordered
    )


def coordinate_lanes(
    requests: tuple[PrerequisiteRequest, ...] | list[PrerequisiteRequest],
    *,
    claimed_keys: tuple[str, ...] | frozenset[str] = frozenset(),
    capacity: int | None = None,
) -> tuple[LaneDirective, ...]:
    """Map candidate requests to per-lane directives — a policy, not a scheduler.

    Grouping is by :func:`scope_key`, and group order follows the stable
    ``(priority, requester, subject)`` sort — no clock reads, no coin flips.

    - A request whose key is already claimed **joins** the claimed item;
      joining spends no admission capacity.
    - A group of many without explicit replication admits its first member
      and **joins** the rest onto the same item: one claim, one canonical
      admission, wakes over shared evidence.
    - A group of many with explicit replication **competes**: every member is
      admitted on its own item (the replication flag already split the scope
      keys), each admission spending capacity.
    - Requests that share a subject but differ in verifier contract are
      complementary, not duplicates: an admitted request among them is a
      **split** stamped with the shared seam id its outputs will be
      combined-verified at.
    - When capacity is exhausted, the request **stops** — a capacity
      bottleneck or duplicate work made another lane wasteful. A stopped
      leader's same-key followers stop with it: there is no claim to join.

    The directives are the whole output; nothing here claims, admits, or
    executes. The canonical claim/admission path consumes them.
    """
    claimed = frozenset(claimed_keys)
    if capacity is not None and capacity < 0:
        raise ValueError("capacity must be non-negative")
    ordered, groups = _scope_groups(requests)
    compete_keys = _competing_keys(ordered)

    directives: list[LaneDirective] = []
    spent = 0
    for key, members in groups.items():
        if key in compete_keys:
            group_directives, spent = _compete_directives(members, capacity=capacity, spent=spent)
            directives.extend(group_directives)
            continue
        leader, followers = members[0], members[1:]
        group_directives, spent = _dedupe_group_directives(
            leader,
            followers,
            item_id=prerequisite_item_id(key),
            claimed=key in claimed,
            capacity=capacity,
            spent=spent,
            has_complementary=_has_complementary_contract(leader, ordered),
        )
        directives.extend(group_directives)
    return tuple(directives)


# -- Composition on the canonical stores -------------------------------------


class PrerequisiteDedupeError(RuntimeError):
    """The coordinator was asked for something it cannot do or may not do."""


class PrerequisiteOutcome(BaseModel):
    """What one ``ensure`` call resolved to for one requester.

    ``leader=True`` means this requester holds the one claim and owes the
    canonical admission (its own Run, on the canonical spine). ``leader=False``
    means another requester owns the claim and this requester waits — its
    wake arrives when the prerequisite lands, citing the shared evidence.
    Either way ``wait_id`` names this requester's durable wait.
    """

    model_config = ConfigDict(extra="forbid")

    item_id: str
    scope_key: str
    leader: bool
    wait_id: str
    claim_id: str | None = None


class PrerequisiteCoordinator:
    """The compose point: dedupe, claim, and wait on the generic stores.

    ``backlog`` is the authorized generic work source (#82/#100); ``gate`` is
    the durable wait/wake registry. Neither is created here — the embedder
    wires its own, so the coordinator never out-ranks the embedder's
    authorization.
    """

    def __init__(self, backlog: BacklogStore, gate: PrereqGateStore) -> None:
        self._backlog = backlog
        self._gate = gate

    async def ensure(
        self,
        request: PrerequisiteRequest,
        *,
        lease_seconds: float = DEFAULT_LEASE_SECONDS,
        details: str = "",
        parent_id: str | None = None,
        at: datetime | None = None,
    ) -> PrerequisiteOutcome:
        """Resolve one request to one item, one claim, and one durable wait.

        Two simultaneous calls with the same contract race the same
        deterministic item id: the first ``create_item`` wins, the loser reads
        the winner's item — so the item count for one scope key is one no
        matter how many requesters arrive together. The claim then picks
        exactly one leader; every other requester (and any leader that lost
        the claim race, e.g. after a crash-lapsed lease) registers a wait.
        """
        key = scope_key(request)
        item_id = prerequisite_item_id(key)
        now = at if at is not None else datetime.now(UTC)
        item = await self._backlog.get_item(item_id)
        if item is None:
            try:
                item = await self._backlog.create_item(
                    workspace_id=request.workspace_id,
                    title=request.normalized_subject,
                    actor=request.requester,
                    details=details,
                    tags=(prerequisite_tag(key),),
                    parent_id=parent_id,
                    goal_id=request.goal_id,
                    goal_revision=request.goal_revision,
                    source=WORKER_SOURCE,
                    item_id=item_id,
                    at=now,
                )
            except Exception:
                # Lost the create race: another requester's item is the
                # dedupe target. The failure surface differs per backend
                # (ValueError from the reference, a unique-violation from
                # PostgreSQL), so the catch is deliberately broad — and a
                # genuine store failure is re-raised wrapped below, because
                # the deterministic id guarantees the item exists if a peer
                # really won the race.
                item = await self._backlog.get_item(item_id)
                if item is None:
                    raise PrerequisiteDedupeError(
                        f"prerequisite item {item_id} vanished between create conflict "
                        "and read; the backlog store refused a stable read"
                    ) from None
        if item.workspace_id != request.workspace_id:
            raise PrerequisiteDedupeError(
                f"prerequisite item {item_id} belongs to workspace {item.workspace_id!r}, "
                f"not {request.workspace_id!r}; scope keys do not cross workspaces"
            )
        wait = await self._gate.declare_wait(
            workspace_id=request.workspace_id,
            item_id=item_id,
            waiter=request.requester,
            goal_id=request.goal_id,
            goal_revision=request.goal_revision,
            subject=request.normalized_subject,
            at=now,
        )
        claim_id: str | None = None
        leader = False
        try:
            claim = await self._backlog.claim_item(
                item_id,
                claimed_by=request.requester,
                lease_seconds=lease_seconds,
                at=now,
            )
            claim_id = claim.claim_id
            leader = True
        except BacklogClaimError:
            leader = False
        return PrerequisiteOutcome(
            item_id=item_id,
            scope_key=key,
            leader=leader,
            wait_id=wait.wait_id,
            claim_id=claim_id,
        )

    async def landed(
        self,
        outcome: PrerequisiteOutcome,
        *,
        actor: str,
        evidence_refs: tuple[str, ...],
        expected_version: int,
        goal_revision: int,
        outcome_status: str = "done",
        closure_summary: str = "",
        at: datetime | None = None,
    ) -> int:
        """Land the prerequisite: close with evidence, then fan the wake out.

        Only the leader may land: the item's active claim must be held by
        ``actor`` with ``outcome.claim_id`` — a stale snapshot or a claim
        another requester now holds is refused. Closing records the evidence
        refs on the item; the wake fans them out unchanged to every waiter,
        so all wakes reference the same verified evidence. Waits declared
        under a different Goal revision are fenced, and a landing that wakes
        nobody (everything fenced) fails loudly instead of silently.
        """
        now = at if at is not None else datetime.now(UTC)
        claim = await self._backlog.active_claim(outcome.item_id, at=now)
        if claim is None or not claim.is_active(at=now):
            raise PrerequisiteDedupeError(
                f"prerequisite item {outcome.item_id} holds no active claim; the "
                "landing actor must claim it before landing"
            )
        if actor != claim.claimed_by or outcome.claim_id != claim.claim_id:
            raise PrerequisiteDedupeError(
                f"landing actor {actor!r} does not hold the active claim on "
                f"{outcome.item_id} (held by {claim.claimed_by!r}, claim {claim.claim_id}); "
                "a stale actor cannot land shared evidence"
            )
        if not evidence_refs:
            raise PrerequisiteDedupeError(
                "landing a prerequisite requires evidence refs; a closed item without "
                "verified evidence would wake waiters with nothing to resume from"
            )
        await self._backlog.close_item(
            outcome.item_id,
            expected_version=expected_version,
            actor=actor,
            outcome=outcome_status,
            closure_summary=closure_summary or "prerequisite landed with verified evidence",
            evidence_refs=evidence_refs,
            at=now,
        )
        fanout = await self._gate.wake_item(
            outcome.item_id,
            evidence_refs=evidence_refs,
            goal_revision=goal_revision,
            actor=actor,
            at=now,
        )
        return len(fanout.woken)

    async def pending_wait(self, item_id: str, waiter: str) -> PrereqWait | None:
        """The waiter's still-pending wait on one item, if any.

        The resume point a worker needs after a restart: it no longer holds
        its :class:`PrerequisiteOutcome`, so it re-derives its wait from the
        item id and its own identity — open (still waiting) or woken (the
        evidence is ready to consume). The gate's ``open_wait`` alone would
        miss the second case, which is exactly the one a worker that died
        before wake delivery comes back to, so the pending wait is read as
        either status, newest declaration first.
        """
        pending = [
            wait
            for wait in await self._gate.waits_for_item(item_id)
            if wait.waiter == waiter and wait.status in ("open", "woken")
        ]
        if not pending:
            return None
        return max(pending, key=lambda wait: wait.declared_at)

    async def waiters(self, item_id: str) -> list[PrereqWait]:
        """Every wait registered on one prerequisite item, in declaration order.

        The coordinator's own lane visibility: which requesters wait, which
        are woken on shared evidence, which were fenced by a superseded Goal
        revision — the state a lane decision is made from.
        """
        return await self._gate.waits_for_item(item_id)

    async def consume(
        self,
        wait_id: str,
        *,
        waiter: str,
        at: datetime | None = None,
    ) -> PrereqWait:
        """Consume one requester's wake (the resume point after waiting).

        Only the waiter that declared the wait may consume it; a stale actor
        is refused by the gate (:class:`StaleWaiterRefused`). Returns the
        consumed wait carrying the evidence refs the requester resumes from.
        """
        now = at if at is not None else datetime.now(UTC)
        return await self._gate.consume_wake(wait_id, waiter=waiter, at=now)


__all__ = [
    "PREREQ_TAG_PREFIX",
    "WORKER_SOURCE",
    "CombinedVerification",
    "LaneDirective",
    "LaneOutput",
    "PrerequisiteCoordinator",
    "PrerequisiteDedupeError",
    "PrerequisiteOutcome",
    "PrerequisiteRequest",
    "SeamConflict",
    "SeamContract",
    "coordinate_lanes",
    "prerequisite_item_id",
    "prerequisite_tag",
    "route_repair",
    "scope_key",
    "seam_id_for_subject",
    "verify_complementary",
]
