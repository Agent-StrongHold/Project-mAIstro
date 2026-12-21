"""Batch driver for the fleet communication layer.

``python -m maistro.fleet_comms [commands.json]`` reads a JSON command
envelope, applies every command in order against a fresh layer, and prints
the daily digest. This is the production entry point fleet tooling calls
from its scripts (and the path that keeps every facade method reachable from
real code, not only from tests).

Envelope shape::

    {
      "day": "2026-12-02",
      "commands": [
        {"op": "observe_lane", "lane": "L1572", "condition": "needs-deep-review",
         "detail": "verify phase inconclusive", "now": "2026-12-02T08:00:00"},
        {"op": "poll"}
      ]
    }

Stamps are ISO-8601 strings; one envelope is one clock. The digest for the
envelope's ``day`` is rendered after all commands are applied (a
``daily_digest`` command is accepted as a no-op marker for readability).

The #2828 decision-stream ops (``decide``, ``corrective_result``,
``decision_audit``) are the one place the caller of the envelope — the lane's
next turn — is the audience of the op's result, so their echoes are appended
after the digest under ``## Decision stream`` instead of being discarded: a
lane that asks for the corrective result of a rejected ask receives the
rejection reason verbatim in the driver's output.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, TextIO

from maistro.fleet_comms.attention import AttentionEvent
from maistro.fleet_comms.decision_relay import RelayError, Ruling
from maistro.fleet_comms.decision_store import SqliteDecisionStreamStore
from maistro.fleet_comms.decision_stream import DecisionStreamRegistry
from maistro.fleet_comms.escalation import LaneCondition, LaneSignal
from maistro.fleet_comms.handoffs import (
    CertEvidence,
    DependencyDeclaration,
    HandoffRecord,
    PrerequisiteLanded,
)
from maistro.fleet_comms.layer import FleetComms


class CommandError(Exception):
    """A malformed or unknown command in the envelope."""


#: The #2828 decision-stream ops. Their handler echo is the deliverable for
#: the caller that sent the envelope, so :func:`run_envelope` appends them to
#: its output rather than discarding them like the other echoes (those feed
#: the owner digest instead).
STREAM_ECHO_OPS: frozenset[str] = frozenset({"decide", "corrective_result", "decision_audit"})

#: The section :func:`run_envelope` appends its decision-stream echoes under.
STREAM_ECHO_SECTION = "## Decision stream"


@dataclass
class _Envelope:
    day: date
    commands: list[dict[str, Any]]


def _require_str(command: dict[str, Any], key: str) -> str:
    value = command.get(key)
    if not isinstance(value, str) or not value:
        raise CommandError(f"{command.get('op', '?')}: {key!r} must be a non-empty string")
    return value


def _require_str_list(command: dict[str, Any], key: str) -> tuple[str, ...]:
    value = command.get(key)
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise CommandError(f"{command.get('op', '?')}: {key!r} must be a list of strings")
    return tuple(value)


def _optional_str(command: dict[str, Any], key: str) -> str:
    value = command.get(key, "")
    if not isinstance(value, str):
        raise CommandError(f"{command.get('op', '?')}: {key!r} must be a string")
    return value


def _optional_int(command: dict[str, Any], key: str) -> int:
    value = command.get(key, 0)
    if not isinstance(value, int) or isinstance(value, bool):
        raise CommandError(f"{command.get('op', '?')}: {key!r} must be an integer")
    return value


def _parse_envelope(document: Any) -> _Envelope:
    if not isinstance(document, dict):
        raise CommandError("envelope must be a JSON object")
    raw_day = document.get("day")
    if not isinstance(raw_day, str):
        raise CommandError("envelope 'day' must be an ISO date string")
    try:
        day = date.fromisoformat(raw_day)
    except ValueError as exc:
        raise CommandError(f"envelope 'day' is not an ISO date: {raw_day}") from exc
    commands = document.get("commands", [])
    if not isinstance(commands, list) or any(not isinstance(c, dict) for c in commands):
        raise CommandError("envelope 'commands' must be a list of objects")
    return _Envelope(day=day, commands=commands)


def _apply_escalation(command: dict[str, Any], layer: FleetComms) -> str:
    condition_raw = _require_str(command, "condition")
    try:
        condition = LaneCondition(condition_raw)
    except ValueError as exc:
        raise CommandError(f"observe_lane: unknown condition {condition_raw!r}") from exc
    decision, _page = layer.observe_lane(
        LaneSignal(
            lane=_require_str(command, "lane"),
            condition=condition,
            detail=_optional_str(command, "detail"),
            recovery_attempts=_optional_int(command, "recovery_attempts"),
            attention_events=_optional_int(command, "attention_events"),
        ),
        now=_require_str(command, "now"),
    )
    return f"{decision.lane}: {decision.action.value} ({decision.rule})"


def _apply_attention(command: dict[str, Any], layer: FleetComms) -> str:
    entry = layer.report_attention(
        AttentionEvent(
            lane=_require_str(command, "lane"),
            kind=_require_str(command, "kind"),
            subject=_optional_str(command, "subject"),
            detail=_optional_str(command, "detail"),
        ),
        at=_require_str(command, "at"),
    )
    if entry is None:
        return "attention suppressed over cap"
    return f"attention recorded for {entry.lane}"


def _apply_decision(command: dict[str, Any], layer: FleetComms) -> str:
    op = _require_str(command, "op")
    if op == "relay_decision":
        relayed = layer.relay_decision(
            _require_str(command, "decision_id"),
            relayed_by=_require_str(command, "relayed_by"),
            relayed_at=_require_str(command, "relayed_at"),
        )
        return (
            f"relayed {relayed.decision_id} by {relayed.relayed_by} at {relayed.relayed_at} "
            f"with provenance: {relayed.provenance_text}"
        )
    if op == "record_ruling":
        ruling = layer.record_ruling(
            Ruling(
                decision_id=_require_str(command, "decision_id"),
                text=_require_str(command, "text"),
                owner=_require_str(command, "owner"),
                issue=_require_str(command, "issue"),
                scopes=_require_str_list(command, "scopes"),
                decided_at=_require_str(command, "decided_at"),
            )
        )
        verdict = layer.decisions.verdict_for(ruling.decision_id).value
        return f"ruling {ruling.decision_id} recorded ({verdict})"
    ruling = layer.mark_owner_posted(
        _require_str(command, "decision_id"),
        posted_at=_require_str(command, "posted_at"),
    )
    return f"owner posted {ruling.decision_id}"


def _apply_decision_stream(command: dict[str, Any], layer: FleetComms) -> str:
    op = _require_str(command, "op")
    if op == "decide":
        result = layer.decide(
            lane=_require_str(command, "lane"),
            kind=_require_str(command, "kind"),
            subject=_optional_str(command, "subject"),
            revision=_optional_str(command, "revision"),
            outcome=_require_str(command, "outcome"),
            reason=_optional_str(command, "reason"),
            at=_require_str(command, "at"),
        )
        status = "already decided" if result.already_decided else "recorded"
        return (
            f"decision {result.record.outcome} for {result.record.stream_id.kind}/"
            f"{result.record.stream_id.subject}@{result.record.stream_id.revision} {status}"
        )
    if op == "corrective_result":
        text = layer.corrective_result(
            _require_str(command, "kind"),
            _optional_str(command, "subject"),
            _optional_str(command, "revision"),
        )
        return text if text is not None else "no corrective result; nothing pending for this ask"
    if op == "decision_audit":
        events = layer.decision_audit()
        if not events:
            return "decision audit: 0 event(s)"
        trail = "; ".join(
            f"{event.event_type} {event.kind}/{event.subject}@{event.revision}"
            + (f" [decision {event.decision_id}]" if event.decision_id else "")
            for event in events
        )
        return f"decision audit: {len(events)} event(s); {trail}"
    raise CommandError(f"unknown decision-stream op {op!r}")


def _apply_handoff(command: dict[str, Any], layer: FleetComms) -> str:
    op = _require_str(command, "op")
    if op == "publish_handoff":
        record = layer.publish_handoff(
            HandoffRecord(
                handoff_id=_require_str(command, "handoff_id"),
                from_lane=_require_str(command, "from_lane"),
                to_lane=_require_str(command, "to_lane"),
                work_id=_require_str(command, "work_id"),
                artifacts=_require_str_list(command, "artifacts"),
                note=_optional_str(command, "note"),
                handed_at=_require_str(command, "handed_at"),
            )
        )
        return f"handoff {record.handoff_id} published ({len(record.artifacts)} artifact(s))"
    if op == "consume_handoff":
        record = layer.consume_handoff(
            _require_str(command, "handoff_id"), lane=_require_str(command, "lane")
        )
        return f"handoff {record.handoff_id} consumed by {record.to_lane}"
    if op == "declare_dependency":
        declaration = layer.declare_dependency(
            DependencyDeclaration(
                work_id=_require_str(command, "work_id"),
                dependent_lane=_require_str(command, "dependent_lane"),
                declared_at=_require_str(command, "declared_at"),
            )
        )
        return f"dependency declared ({declaration.declared_at})"
    if op == "announce_prerequisite":
        unblocked = layer.announce_prerequisite(
            PrerequisiteLanded(
                announcement_id=_require_str(command, "announcement_id"),
                work_id=_require_str(command, "work_id"),
                producer_lane=_require_str(command, "producer_lane"),
                evidence_ref=_optional_str(command, "evidence_ref"),
                landed_at=_require_str(command, "landed_at"),
            )
        )
        return f"unblocked {len(unblocked)} lane(s)"
    if op == "consume_announcement":
        landed = layer.consume_announcement(
            _require_str(command, "announcement_id"), lane=_require_str(command, "lane")
        )
        return f"{landed.work_id} announcement consumed by {_require_str(command, 'lane')}"
    if op == "publish_cert_evidence":
        evidence = layer.publish_cert_evidence(
            CertEvidence(
                work_id=_require_str(command, "work_id"),
                contract_ref=_require_str(command, "contract_ref"),
                sha=_require_str(command, "sha"),
                proof_ref=_require_str(command, "proof_ref"),
                published_at=_require_str(command, "published_at"),
            )
        )
        return f"cert evidence published for {evidence.work_id}"
    found = layer.cert_evidence_for(_require_str(command, "work_id"))
    return f"{len(found)} cert evidence record(s)"


def _apply_poll(command: dict[str, Any], layer: FleetComms) -> str:
    pending_before = layer.relay.pending_count()
    delivered = len(layer.poll())
    return f"poll delivered {delivered} page(s); {pending_before} were pending"


def _apply_digest_marker(command: dict[str, Any], layer: FleetComms) -> str:
    return "digest follows"


#: The command dispatch table. Every facade method is reachable from here,
#: which is what makes this driver the layer's production entry point.
OPS: dict[str, Callable[[dict[str, Any], FleetComms], str]] = {
    "observe_lane": _apply_escalation,
    "report_attention": _apply_attention,
    "record_ruling": _apply_decision,
    "relay_decision": _apply_decision,
    "mark_owner_posted": _apply_decision,
    "decide": _apply_decision_stream,
    "corrective_result": _apply_decision_stream,
    "decision_audit": _apply_decision_stream,
    "publish_handoff": _apply_handoff,
    "consume_handoff": _apply_handoff,
    "declare_dependency": _apply_handoff,
    "announce_prerequisite": _apply_handoff,
    "consume_announcement": _apply_handoff,
    "publish_cert_evidence": _apply_handoff,
    "cert_evidence_for": _apply_handoff,
    "poll": _apply_poll,
    "daily_digest": _apply_digest_marker,
}


def _apply(command: dict[str, Any], layer: FleetComms) -> str:
    """Apply one command; return a one-line human-readable echo.

    The digest is the owner-facing output. The #2828 decision-stream echoes
    are the caller's deliverable: :func:`run_envelope` appends them under
    ``## Decision stream``. The remaining echoes document what each step did
    and are readable where the handler is called directly.
    """
    op = _require_str(command, "op")
    handler = OPS.get(op)
    if handler is None:
        raise CommandError(f"unknown op {op!r}")
    return handler(command, layer)


def run_envelope(document: Any, layer: FleetComms | None = None) -> str:
    """Apply an envelope to a layer and return the rendered daily digest.

    Decision-stream echoes (#2828) are not discarded: the corrective result a
    lane fetches for its next turn, the decide echo that tells it whether the
    first decision won, and the audit trail are appended under
    ``## Decision stream`` after the digest, in command order. Envelopes that
    run no decision-stream op render exactly the digest, unchanged.
    """
    envelope = _parse_envelope(document)
    comms = layer if layer is not None else FleetComms()
    stream_echoes: list[str] = []
    for index, command in enumerate(envelope.commands):
        try:
            echo = _apply(command, comms)
        except RelayError as exc:
            raise CommandError(f"command {index}: {exc}") from exc
        op = command.get("op")
        if op in STREAM_ECHO_OPS:
            stream_echoes.append(f"- {op}: {echo}")
    digest = comms.daily_digest(envelope.day).render()
    if stream_echoes:
        return digest + "\n\n" + STREAM_ECHO_SECTION + "\n" + "\n".join(stream_echoes)
    return digest


def _read_input(path: str | None, stdin: TextIO) -> str:
    if path is None:
        return stdin.read()
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def main(argv: Sequence[str] | None = None, *, stdin: TextIO | None = None) -> int:
    """CLI entry point. Returns a process exit code."""
    parser = argparse.ArgumentParser(
        prog="python -m maistro.fleet_comms",
        description=(
            "Apply a fleet-comms command envelope and print the daily owner digest "
            "plus any decision-stream results the envelope fetched."
        ),
    )
    parser.add_argument("input", nargs="?", help="command envelope JSON file (default: stdin)")
    parser.add_argument(
        "--decision-store",
        default=None,
        help=(
            "path to a SQLite decision-stream store; every surface that opens the "
            "same file decides against the same rows, so the first decision wins "
            "across processes and the audit trail replays after a restart"
        ),
    )
    args = parser.parse_args(argv)
    stream = stdin if stdin is not None else sys.stdin
    try:
        raw = _read_input(args.input, stream)
    except OSError as exc:
        print(f"fleet_comms: cannot read input: {exc}", file=sys.stderr)
        return 2
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"fleet_comms: invalid JSON: {exc}", file=sys.stderr)
        return 2
    try:
        layer: FleetComms | None = None
        if args.decision_store:
            layer = FleetComms(
                decision_stream=DecisionStreamRegistry(
                    store=SqliteDecisionStreamStore(args.decision_store)
                )
            )
        print(run_envelope(document, layer))
    except CommandError as exc:
        print(f"fleet_comms: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
