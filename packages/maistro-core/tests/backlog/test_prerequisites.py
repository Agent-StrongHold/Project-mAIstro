"""Scope identity, seam verification, and lane coordination for #3104.

These are the contract's pure half: no stores, no clocks beyond fixed
datetimes. The durable half (one claim on real stores, wakes over shared
evidence, crash survival) lives in ``test_prereq_gate_conformance.py``; this
file pins what the durable half is built on — that scope identity dedupes on
work, not on workers, that a seam conflict names its field and preserves the
evidence, and that lane directives are a deterministic policy.
"""

from __future__ import annotations

import pytest

from maistro.backlog.prerequisites import (
    LaneOutput,
    PrerequisiteRequest,
    SeamConflict,
    SeamContract,
    coordinate_lanes,
    prerequisite_item_id,
    prerequisite_tag,
    route_repair,
    scope_key,
    seam_id_for_subject,
    verify_complementary,
)

GOAL = "goal-42"


def request(
    requester: str,
    *,
    subject: str = "verify the corpus digest",
    input_revision: str = "rev-1",
    verifier_contract: str = "digest-v1",
    replication: bool = False,
    priority: int = 3,
    goal_id: str = GOAL,
    goal_revision: int = 7,
) -> PrerequisiteRequest:
    return PrerequisiteRequest(
        workspace_id="ws-1",
        goal_id=goal_id,
        goal_revision=goal_revision,
        subject=subject,
        input_revision=input_revision,
        verifier_contract=verifier_contract,
        replication=replication,
        requester=requester,
        priority=priority,
    )


class TestScopeIdentity:
    def test_same_contract_from_two_requesters_is_one_scope(self) -> None:
        """Two simultaneous requests for the same scoped prerequisite share one key."""
        first = scope_key(request("lane-a"))
        second = scope_key(request("lane-b"))
        assert first == second
        assert prerequisite_item_id(first) == prerequisite_item_id(second)

    def test_item_id_is_deterministic_and_prefixed(self) -> None:
        key = scope_key(request("lane-a"))
        assert prerequisite_item_id(key).startswith("prereq-")
        assert prerequisite_item_id(key) == prerequisite_item_id(key)

    def test_different_input_revision_stays_separate(self) -> None:
        assert scope_key(request("lane-a")) != scope_key(request("lane-a", input_revision="rev-2"))

    def test_different_verifier_contract_stays_separate(self) -> None:
        assert scope_key(request("lane-a")) != scope_key(
            request("lane-a", verifier_contract="digest-v2")
        )

    def test_explicit_replication_stays_separate(self) -> None:
        assert scope_key(request("lane-a")) != scope_key(request("lane-a", replication=True))

    def test_different_goal_stays_separate(self) -> None:
        assert scope_key(request("lane-a")) != scope_key(request("lane-a", goal_id="goal-43"))

    def test_different_workspaces_stay_separate(self) -> None:
        other = request("lane-a").model_copy(update={"workspace_id": "ws-2"})
        assert scope_key(request("lane-a")) != scope_key(other)

    def test_requester_whitespace_and_priority_never_enter_the_key(self) -> None:
        """Who asks never changes what work it is."""
        assert scope_key(request("lane-a")) == scope_key(request("lane-z", priority=1))
        assert scope_key(request("lane-a", subject="  verify   the corpus  digest  ")) == (
            scope_key(request("lane-b", subject="verify the corpus digest"))
        )

    def test_blank_identity_fields_refused(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            request("lane-a", subject="   ")
        with pytest.raises(ValueError, match="non-empty"):
            request("   ")

    def test_tag_marks_the_item_for_its_scope(self) -> None:
        key = scope_key(request("lane-a"))
        assert prerequisite_tag(key) == f"prereq:{key}"
        assert prerequisite_tag(key).startswith("prereq:")


class TestSeamVerification:
    def seam(self, fields: tuple[str, ...] = ("schema_version",)) -> SeamContract:
        return SeamContract(seam_id="seam-under-test", fields=fields)

    def test_agreeing_complementary_lanes_pass_and_share_evidence(self) -> None:
        left = LaneOutput(
            lane="left",
            evidence_refs=("run-1/node-1",),
            seam_values={"schema_version": "v2"},
        )
        right = LaneOutput(
            lane="right",
            evidence_refs=("run-2/node-1",),
            seam_values={"schema_version": "v2"},
        )
        verdict = verify_complementary((left, right), self.seam())
        assert verdict.passed is True
        assert verdict.conflict is None
        assert verdict.evidence_refs == ("run-1/node-1", "run-2/node-1")
        assert verdict.lanes == ("left", "right")

    def test_disagreement_at_a_seam_fails_combined_verification(self) -> None:
        """Independently green outputs that disagree at a seam fail combined verification."""
        left = LaneOutput(
            lane="left", evidence_refs=("run-1/node-1",), seam_values={"schema_version": "v2"}
        )
        right = LaneOutput(
            lane="right", evidence_refs=("run-2/node-1",), seam_values={"schema_version": "v3"}
        )
        verdict = verify_complementary((left, right), self.seam())
        assert verdict.passed is False
        assert verdict.conflict is not None
        conflict = verdict.conflict
        assert isinstance(conflict, SeamConflict)
        assert conflict.seam_id == "seam-under-test"
        assert conflict.field == "schema_version"
        assert conflict.lanes == ("left", "right")
        assert conflict.values == {"left": "v2", "right": "v3"}
        assert "v2" in conflict.detail and "v3" in conflict.detail

    def test_conflict_routes_for_repair_without_discarding_evidence(self) -> None:
        left = LaneOutput(
            lane="left", evidence_refs=("run-1/node-1",), seam_values={"schema_version": "v2"}
        )
        right = LaneOutput(
            lane="right", evidence_refs=("run-2/node-1",), seam_values={"schema_version": "v3"}
        )
        verdict = verify_complementary((left, right), self.seam())
        assert verdict.conflict is not None
        routing = route_repair(verdict.conflict, repaired_by="coordinator")
        # The routing references the exact unchanged evidence of both lanes.
        assert routing.evidence_refs == ("run-1/node-1", "run-2/node-1")
        assert routing.seam_id == verdict.conflict.seam_id
        assert routing.field == verdict.conflict.field
        assert routing.lanes == ("left", "right")
        # The lane outputs themselves are untouched by the conflict.
        assert left.individually_green is True and left.evidence_refs == ("run-1/node-1",)
        assert right.individually_green is True and right.evidence_refs == ("run-2/node-1",)

    def test_lane_not_individually_green_is_a_lane_failure_not_a_seam_conflict(self) -> None:
        failed = LaneOutput(lane="left", evidence_refs=("run-1/node-1",), individually_green=False)
        green = LaneOutput(lane="right", evidence_refs=("run-2/node-1",))
        with pytest.raises(ValueError, match="not individually green"):
            verify_complementary((failed, green), self.seam())

    def test_one_lane_has_no_seam_to_disagree_at(self) -> None:
        solo = LaneOutput(lane="left", evidence_refs=("run-1/node-1",))
        with pytest.raises(ValueError, match="at least two"):
            verify_complementary((solo,), self.seam())

    def test_seam_contract_with_no_fields_refused(self) -> None:
        with pytest.raises(ValueError, match="at least 1 item"):
            SeamContract(seam_id="s", fields=())

    def test_blank_seam_field_refused_at_use(self) -> None:
        """A blank field names nothing, so the seam check refuses it at use time."""
        seam = SeamContract(seam_id="s", fields=("schema_version", "   "))
        left = LaneOutput(lane="left", evidence_refs=("a",), seam_values={"schema_version": "v"})
        right = LaneOutput(lane="right", evidence_refs=("b",), seam_values={"schema_version": "v"})
        with pytest.raises(ValueError, match="blank field name"):
            verify_complementary((left, right), seam)

    def test_multiple_seam_fields_all_must_agree(self) -> None:
        left = LaneOutput(
            lane="left", evidence_refs=("a",), seam_values={"schema_version": "v2", "units": "si"}
        )
        right = LaneOutput(
            lane="right", evidence_refs=("b",), seam_values={"schema_version": "v2", "units": "k"}
        )
        verdict = verify_complementary((left, right), self.seam(("schema_version", "units")))
        assert verdict.passed is False
        assert verdict.conflict is not None
        assert verdict.conflict.field == "units"


class TestLaneCoordination:
    def test_two_simultaneous_requests_admit_one_and_join_one(self) -> None:
        directives = coordinate_lanes((request("lane-a"), request("lane-b")))
        by_requester = {d.requester: d for d in directives}
        assert by_requester["lane-a"].action == "admit"
        assert by_requester["lane-b"].action == "join"
        assert by_requester["lane-a"].item_id == by_requester["lane-b"].item_id, (
            "joined lanes point at the same item"
        )

    def test_explicit_replication_competes_on_separate_items(self) -> None:
        directives = coordinate_lanes((request("lane-a"), request("lane-b", replication=True)))
        by_requester = {d.requester: d for d in directives}
        assert by_requester["lane-a"].action == "compete"
        assert by_requester["lane-b"].action == "compete"
        assert by_requester["lane-a"].item_id != by_requester["lane-b"].item_id

    def test_complementary_verifier_contracts_split_with_a_shared_seam(self) -> None:
        directives = coordinate_lanes(
            (request("lane-a"), request("lane-b", verifier_contract="digest-v2"))
        )
        by_requester = {d.requester: d for d in directives}
        assert by_requester["lane-a"].action == "split"
        assert by_requester["lane-b"].action == "split"
        assert by_requester["lane-a"].seam_id == by_requester["lane-b"].seam_id
        assert by_requester["lane-a"].item_id != by_requester["lane-b"].item_id
        assert by_requester["lane-a"].seam_id == seam_id_for_subject(
            request("lane-a").normalized_subject
        )

    def test_claimed_key_joins_without_spending_capacity(self) -> None:
        key = scope_key(request("lane-a"))
        directives = coordinate_lanes(
            (request("lane-a"), request("lane-z", subject="another prerequisite")),
            claimed_keys=(key,),
            capacity=1,
        )
        by_requester = {d.requester: d for d in directives}
        assert by_requester["lane-a"].action == "join"
        assert by_requester["lane-z"].action == "admit", (
            "joining an existing claim spends no capacity, so the other lane still admits"
        )

    def test_capacity_bottleneck_stops_the_lowest_priority_lane(self) -> None:
        directives = coordinate_lanes(
            (
                request("lane-high", subject="prereq one", priority=1),
                request("lane-low", subject="prereq two", priority=9),
            ),
            capacity=1,
        )
        by_requester = {d.requester: d for d in directives}
        assert by_requester["lane-high"].action == "admit"
        assert by_requester["lane-low"].action == "stop"
        assert "capacity bottleneck" in by_requester["lane-low"].reason

    def test_stopped_leader_takes_its_duplicates_down_with_it(self) -> None:
        """A follower cannot join a claim that was never admitted."""
        directives = coordinate_lanes(
            (request("lane-a"), request("lane-b")),
            capacity=0,
        )
        by_requester = {d.requester: d for d in directives}
        assert by_requester["lane-a"].action == "stop"
        assert by_requester["lane-b"].action == "stop"
        assert "duplicate work" in by_requester["lane-b"].reason

    def test_different_input_revisions_run_as_separate_admitted_lanes(self) -> None:
        directives = coordinate_lanes(
            (request("lane-a"), request("lane-b", input_revision="rev-2"))
        )
        by_requester = {d.requester: d for d in directives}
        assert by_requester["lane-a"].action == "admit"
        assert by_requester["lane-b"].action == "admit"
        assert by_requester["lane-a"].item_id != by_requester["lane-b"].item_id

    def test_directives_are_deterministic_for_equal_input(self) -> None:
        lanes = (request("lane-a"), request("lane-b"), request("lane-c", replication=True))
        first = coordinate_lanes(lanes)
        second = coordinate_lanes(
            (request("lane-a"), request("lane-b"), request("lane-c", replication=True))
        )
        assert first == second

    def test_negative_capacity_refused(self) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            coordinate_lanes((request("lane-a"),), capacity=-1)

    def test_join_directive_never_creates_a_second_item(self) -> None:
        """One claim: every join directive names the leader's item."""
        directives = coordinate_lanes((request("lane-a"), request("lane-b"), request("lane-c")))
        item_ids = {d.item_id for d in directives}
        assert len(item_ids) == 1
