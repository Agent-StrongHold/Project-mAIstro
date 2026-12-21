"""The batch driver end-to-end: JSON envelope in, daily digest out.

The CLI is the layer's production entry point (fleet tooling calls it from
scripts), so its happy path and every degenerate path are exercised here.
"""

from __future__ import annotations

import importlib
import io
import json
import pathlib
import runpy
import subprocess
import sys
from typing import Any

import pytest

from maistro.fleet_comms import cli
from maistro.fleet_comms.layer import FleetComms

pytestmark = pytest.mark.contract("boundary")

DAY = "2026-12-02"


def _run(envelope: dict[str, Any], layer: FleetComms | None = None) -> str:
    return cli.run_envelope(envelope, layer)


@pytest.mark.ac("SPEC-286/AC-7")
def test_envelope_end_to_end_renders_the_digest() -> None:
    envelope = {
        "day": DAY,
        "commands": [
            {
                "op": "report_attention",
                "lane": "L2311",
                "kind": "surface-overlap",
                "subject": "pkg/x",
                "at": f"{DAY}T08:00:00",
            },
            {
                "op": "observe_lane",
                "lane": "L2627",
                "condition": "needs-deep-review",
                "detail": "verify inconclusive",
                "now": f"{DAY}T08:10:00",
            },
            {
                "op": "publish_handoff",
                "handoff_id": "H-1",
                "from_lane": "A",
                "to_lane": "B",
                "work_id": "W-1",
                "artifacts": ["a.py"],
                "note": "seam",
                "handed_at": f"{DAY}T08:20:00",
            },
            {
                "op": "declare_dependency",
                "work_id": "W-1",
                "dependent_lane": "C",
                "declared_at": f"{DAY}T08:25:00",
            },
            {
                "op": "announce_prerequisite",
                "announcement_id": "AN-1",
                "work_id": "W-1",
                "producer_lane": "B",
                "evidence_ref": "PR #1",
                "landed_at": f"{DAY}T08:30:00",
            },
            {
                "op": "record_ruling",
                "decision_id": "D-1",
                "text": "rename it",
                "owner": "owner",
                "issue": "#2625",
                "scopes": ["status"],
                "decided_at": f"{DAY}T09:00:00",
            },
            {
                "op": "relay_decision",
                "decision_id": "D-1",
                "relayed_by": "fleet-assistant",
                "relayed_at": f"{DAY}T09:01:00",
            },
            {
                "op": "record_ruling",
                "decision_id": "D-2",
                "text": "tighten gates",
                "owner": "owner",
                "issue": "#2627",
                "scopes": ["gates"],
                "decided_at": f"{DAY}T09:05:00",
            },
            {"op": "mark_owner_posted", "decision_id": "D-2", "posted_at": f"{DAY}T09:30:00"},
            {
                "op": "publish_cert_evidence",
                "work_id": "W-1",
                "contract_ref": "SPEC-286",
                "sha": "abc",
                "proof_ref": "ci",
                "published_at": f"{DAY}T10:00:00",
            },
            {"op": "cert_evidence_for", "work_id": "W-1"},
            {"op": "consume_announcement", "announcement_id": "AN-1", "lane": "C"},
            {"op": "consume_handoff", "handoff_id": "H-1", "lane": "B"},
            {"op": "poll"},
            {"op": "daily_digest"},
        ],
    }
    rendered = _run(envelope)
    assert "# Owner digest — 2026-12-02" in rendered
    assert "needs-deep-review" in rendered  # the paged lane
    assert "suppressed (over cap): 0" in rendered
    assert "x1 (first 2026-12-02T08:00:00" in rendered  # deduped attention line


@pytest.mark.ac("SPEC-286/AC-7")
def test_dunder_main_module_is_the_batch_driver_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    """The `-m` module itself runs main: imported it guards, run it dispatches.

    Both arcs of `__main__.py`'s guard are exercised in-process (the
    maistro_rsi.__main__ precedent): a plain import takes the false branch,
    and runpy under run_name="__main__" is exactly what `python -m
    maistro.fleet_comms` executes.
    """
    importlib.import_module("maistro.fleet_comms.__main__")
    envelope: dict[str, Any] = {"day": DAY, "commands": [{"op": "poll"}]}
    monkeypatch.setattr("sys.argv", ["python -m maistro.fleet_comms"])
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(envelope)))
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("maistro.fleet_comms", run_name="__main__")
    assert excinfo.value.code == 0


@pytest.mark.ac("SPEC-286/AC-7")
def test_unknown_op_is_a_command_error() -> None:
    with pytest.raises(cli.CommandError, match="unknown op"):
        _run({"day": DAY, "commands": [{"op": "nuke_everything"}]})


def test_unknown_lane_condition_is_rejected() -> None:
    with pytest.raises(cli.CommandError, match="unknown condition"):
        _run(
            {
                "day": DAY,
                "commands": [
                    {
                        "op": "observe_lane",
                        "lane": "L",
                        "condition": "DEPENDENCY_BLOCKED",
                        "now": "t",
                    }
                ],
            }
        )


def test_bad_day_is_rejected() -> None:
    with pytest.raises(cli.CommandError, match="not an ISO date"):
        _run({"day": "tomorrow", "commands": []})


def test_non_object_envelope_is_rejected() -> None:
    with pytest.raises(cli.CommandError, match="JSON object"):
        _run([1, 2, 3])


def test_missing_required_field_is_rejected() -> None:
    with pytest.raises(cli.CommandError, match="must be a non-empty string"):
        _run({"day": DAY, "commands": [{"op": "observe_lane", "condition": "blocked"}]})


@pytest.mark.ac("SPEC-286/AC-7")
def test_relay_prohibition_surfaces_as_command_error() -> None:
    with pytest.raises(cli.CommandError, match="owner-must-post"):
        _run(
            {
                "day": DAY,
                "commands": [
                    {
                        "op": "record_ruling",
                        "decision_id": "D-9",
                        "text": "merge it",
                        "owner": "owner",
                        "issue": "#1",
                        "scopes": ["merge"],
                        "decided_at": "t",
                    },
                    {
                        "op": "relay_decision",
                        "decision_id": "D-9",
                        "relayed_by": "assistant",
                        "relayed_at": "t",
                    },
                ],
            }
        )


def test_main_reads_stdin_and_prints_the_digest(
    capsys: pytest.CaptureFixture[str],
) -> None:
    envelope = json.dumps({"day": DAY, "commands": [{"op": "poll"}]})

    class _FakeStdin:
        def read(self) -> str:
            return envelope

    assert cli.main([], stdin=_FakeStdin()) == 0  # type: ignore[arg-type]
    out = capsys.readouterr().out
    assert "# Owner digest — 2026-12-02" in out


@pytest.mark.ac("SPEC-286/AC-7")
def test_main_rejects_invalid_json_with_exit_two(
    capsys: pytest.CaptureFixture[str],
) -> None:
    class _FakeStdin:
        def read(self) -> str:
            return "{not json"

    assert cli.main([], stdin=_FakeStdin()) == 2  # type: ignore[arg-type]
    assert "invalid JSON" in capsys.readouterr().err


def test_main_rejects_bad_commands_with_exit_two(
    capsys: pytest.CaptureFixture[str],
) -> None:
    envelope = json.dumps({"day": DAY, "commands": [{"op": "observe_lane"}]})

    class _FakeStdin:
        def read(self) -> str:
            return envelope

    assert cli.main([], stdin=_FakeStdin()) == 2  # type: ignore[arg-type]
    assert "observe_lane" in capsys.readouterr().err


def test_empty_commands_still_produce_a_digest() -> None:
    rendered = _run({"day": DAY, "commands": []})
    assert "(nothing)" in rendered


def test_decide_op_records_and_repeats_are_already_decided() -> None:
    """#2828: the decide op is the batch surface of the shared decision
    stream; a repeat decision echoes the first outcome as already decided."""
    layer = FleetComms()
    ask = {
        "lane": "chat",
        "kind": "infra-effect",
        "subject": "deploy/db-migration",
        "revision": "rev-41",
        "outcome": "approved",
        "reason": "staging verified",
    }
    first = cli._apply({**ask, "op": "decide", "at": f"{DAY}T09:00:00"}, layer)
    assert "recorded" in first
    second = cli._apply({**ask, "op": "decide", "at": f"{DAY}T09:10:00"}, layer)
    assert "already decided" in second


def test_corrective_result_op_carries_the_rejection_reason() -> None:
    """#2828: the corrective_result op is how a lane's next turn fetches the
    rejection reason — the reason reaches the surface verbatim."""
    layer = FleetComms()
    _run(
        {
            "day": DAY,
            "commands": [
                {
                    "op": "decide",
                    "lane": "chat",
                    "kind": "tool-permission",
                    "subject": "shell.exec",
                    "revision": "rev-3",
                    "outcome": "rejected",
                    "reason": "unreviewed command",
                    "at": f"{DAY}T09:00:00",
                },
            ],
        },
        layer,
    )
    correction = cli._apply(
        {
            "op": "corrective_result",
            "kind": "tool-permission",
            "subject": "shell.exec",
            "revision": "rev-3",
        },
        layer,
    )
    assert "unreviewed command" in correction
    assert "retry differently" in correction

    # An ask with no decision has nothing corrective to say.
    nothing = cli._apply(
        {
            "op": "corrective_result",
            "kind": "tool-permission",
            "subject": "shell.exec",
            "revision": "rev-9",
        },
        layer,
    )
    assert "nothing pending" in nothing


def test_decision_audit_op_replays_the_trail() -> None:
    """#2828: the audit op is the owner's replayable record of decisions."""
    layer = FleetComms()
    empty = cli._apply({"op": "decision_audit"}, layer)
    assert "decision audit: 0 event(s)" in empty
    cli._apply(
        {
            "op": "decide",
            "lane": "chat",
            "kind": "tool-permission",
            "subject": "browser.fetch",
            "revision": "rev-7",
            "outcome": "approved",
            "reason": "read-only",
            "at": f"{DAY}T09:00:00",
        },
        layer,
    )
    trail = cli._apply({"op": "decision_audit"}, layer)
    assert "decision audit: 1 event(s)" in trail
    assert "decision_recorded tool-permission/browser.fetch@rev-7" in trail


def test_corrective_result_reaches_the_envelope_caller() -> None:
    """#2828 AC-2: the corrective result a lane fetches for its next turn is
    delivered in the driver's output — the rejection reason verbatim — not
    discarded like the other handler echoes. Before this test existed, the
    real CLI's output was byte-identical with and without the
    ``corrective_result`` op: the reason never reached the caller."""
    envelope = {
        "day": DAY,
        "commands": [
            {
                "op": "decide",
                "lane": "chat",
                "kind": "tool-permission",
                "subject": "shell.exec",
                "revision": "rev-3",
                "outcome": "rejected",
                "reason": "unreviewed command",
                "at": f"{DAY}T09:00:00",
            },
            {
                "op": "corrective_result",
                "kind": "tool-permission",
                "subject": "shell.exec",
                "revision": "rev-3",
            },
        ],
    }
    rendered = _run(envelope)
    assert "## Decision stream" in rendered
    assert "unreviewed command" in rendered
    assert "retry differently" in rendered


def test_envelope_without_stream_ops_renders_only_the_digest() -> None:
    """Envelopes that run no decision-stream op render exactly the digest —
    the ``## Decision stream`` section is appended only when a stream op ran."""
    rendered = _run(
        {
            "day": DAY,
            "commands": [
                {
                    "op": "report_attention",
                    "lane": "L2828",
                    "kind": "surface-overlap",
                    "subject": "pkg/x",
                    "at": f"{DAY}T08:00:00",
                }
            ],
        }
    )
    assert "# Owner digest" in rendered
    assert "## Decision stream" not in rendered


def test_two_real_cli_processes_decide_one_ask(tmp_path: pathlib.Path) -> None:
    """#2828 AC-1 and AC-2 across real process boundaries: two
    ``python -m maistro.fleet_comms`` invocations sharing one
    ``--decision-store`` SQLite file decide the same ask — the second
    process's later decision is already-decided with the first outcome
    echoed, and the rejection reason reaches the second process verbatim.
    Without the shared store each process kept a private dict and both
    decisions were recorded."""
    store = tmp_path / "decision-stream.sqlite3"

    def _cli(envelope: dict[str, Any]) -> str:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "maistro.fleet_comms",
                "--decision-store",
                str(store),
            ],
            input=json.dumps(envelope),
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        return proc.stdout

    ask = {
        "lane": "chat",
        "kind": "tool-permission",
        "subject": "shell.exec",
        "revision": "rev-3",
        "outcome": "rejected",
        "reason": "unreviewed command",
        "at": f"{DAY}T09:00:00",
    }
    first = _cli({"day": DAY, "commands": [{**ask, "op": "decide"}]})
    assert "decision rejected for tool-permission/shell.exec@rev-3 recorded" in first

    # A second, independent process decides the same ask differently: the
    # first decision wins, and the echo carries the original outcome.
    second = _cli(
        {
            "day": DAY,
            "commands": [
                {
                    **ask,
                    "op": "decide",
                    "lane": "worksurface",
                    "outcome": "approved",
                    "reason": "second opinion",
                    "at": f"{DAY}T09:10:00",
                }
            ],
        }
    )
    assert "already decided" in second
    assert "decision rejected for tool-permission/shell.exec@rev-3 already decided" in second

    # The rejection reason reaches the second process's next turn verbatim.
    third = _cli(
        {
            "day": DAY,
            "commands": [
                {
                    "op": "corrective_result",
                    "kind": "tool-permission",
                    "subject": "shell.exec",
                    "revision": "rev-3",
                }
            ],
        }
    )
    assert "unreviewed command" in third
    assert "retry differently" in third
