"""SPEC-286 public surface — every export resolves and the facade composes."""

from __future__ import annotations

import pytest

import maistro.fleet_comms as fleet_comms

pytestmark = pytest.mark.contract("boundary")


def test_all_names_resolve() -> None:
    for name in fleet_comms.__all__:
        assert getattr(fleet_comms, name) is not None, name


def test_errors_form_a_family() -> None:
    from maistro.fleet_comms import RelayError, RelayProhibited, UnattributedRelay, UnknownRuling

    for error in (RelayProhibited, UnattributedRelay, UnknownRuling):
        assert issubclass(error, RelayError)


def test_facade_exposes_every_channel() -> None:
    from maistro.fleet_comms import FleetComms

    comms = FleetComms()
    for surface in (
        "observe_lane",
        "poll",
        "report_attention",
        "record_ruling",
        "relay_decision",
        "mark_owner_posted",
        "decide",
        "corrective_result",
        "decision_audit",
        "publish_handoff",
        "handoffs_to",
        "consume_handoff",
        "declare_dependency",
        "announce_prerequisite",
        "ready_for",
        "consume_announcement",
        "publish_cert_evidence",
        "cert_evidence_for",
        "daily_digest",
    ):
        assert callable(getattr(comms, surface)), surface
