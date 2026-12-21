"""The RSI activation contract: the operator-recorded decision that turns RSI on
(epic #552, slice ``rsi-activation-contract``).

Why this exists
---------------
RSI is *disabled until contained*. #509's container dispatch already proves a
run *can* be contained — but a green docker probe only says the backend is
present, not that the deployment has decided to run candidate code. Under the
old gate, a supported-profile HTTP attempt started RSI the moment Docker and
the runner image were available: the containment probe was the activation
decision, which conflates "the sandbox works here" with "this deployment has
accepted what running means". Epic #552's exit criteria put RSI behind an
explicit, governed re-enable: containment is necessary, activation is a
separate, recorded operator decision.

The contract is that decision. It is a JSON file the operator records and
points at via ``rsi_activation_contract_file``; an unset path means RSI is
disabled, full stop. The file must record every decision re-enable depends on,
each as an exact token from the set this build understands:

- ``backend`` — the isolation backend runs are dispatched to. Must equal
  ``rsi_execution_policy.REQUIRED_ISOLATION``: a contract recorded for a
  backend this build no longer requires refuses, so a policy tightening
  invalidates standing activations instead of honoring stale ones.
- ``topology`` — where the loop executes. ``conductor-dispatches-ephemeral-runner``:
  candidate code never runs as the Conductor process; the dispatch backend
  launches an ephemeral runner container per run.
- ``cancellation`` — how a run stops. ``bounded-docker-stop``: stopping means a
  bounded ``docker stop`` (the container may outlive the HTTP request; the
  monitor reaps its exit code), not an asyncio-task cancel alone.
- ``restart`` — what survives a Conductor restart. ``run-state-not-durable``:
  run records are in-memory and are lost on restart; a container from a
  previous process life is visible only to Docker. Activating means accepting
  that reconciliation gap, not pretending it away.
- ``report_trust`` — what run reports are. ``reports-untrusted-until-validated``:
  report files are candidate-adjacent, bounded, untrusted inputs validated
  before any trusted re-entry.

Plus provenance: ``version`` (this build's contract schema — a *newer* version
refuses, because a contract this build cannot fully understand must not count
as a decision), ``activated_by`` (the accountable operator), ``activated_at``
and a required ``expires_at`` — activation is bounded, so a forgotten contract
goes stale and refuses rather than standing forever.

Fail closed, everywhere
-----------------------
Every default is the refusing one, mirroring ``rsi_execution_policy``: no
contract is disabled; a malformed file is disabled; a contract missing any
decision, naming a decision this build does not recognize, or past its expiry
is disabled. Nothing in source grants activation: there is no boolean, only
the operator's recorded file.

Refusals ride ``rsi_execution_policy.RsiPolicyError`` — the same single,
kind-only observability shape every other execution-policy gate uses — so a
caller sees one refusal contract for one policy surface. Which prerequisite
failed lives in the message (server logs); ``activation_report()`` surfaces a
kind-only disabled state for status surfaces so host paths, ``OSError`` text,
and recorded values never cross ``GET /v1/rsi/status``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from services.rsi_execution_policy import RsiPolicyError

logger = logging.getLogger(__name__)

#: The contract schema this build parses. A contract carrying a different
#: version — older, or newer — refuses: an unknown schema may hold decisions
#: this build cannot see, and "mostly understood" is not a decision.
CONTRACT_VERSION: Final = 1

#: The topology decision: the loop executes in an ephemeral runner container
#: dispatched by the Conductor, never as the Conductor process.
TOPOLOGY_TOKEN: Final = "conductor-dispatches-ephemeral-runner"

#: The cancellation decision: stopping a run is a bounded ``docker stop`` whose
#: exit code a monitor reaps — cancellation targets the container, not just an
#: asyncio task.
CANCELLATION_TOKEN: Final = "bounded-docker-stop"

#: The restart decision: run records are in-memory; a Conductor restart loses
#: them and surviving containers are visible only to Docker.
RESTART_TOKEN: Final = "run-state-not-durable"

#: The report-trust decision: run reports are bounded, untrusted inputs that
#: are validated before any trusted re-entry.
REPORT_TRUST_TOKEN: Final = "reports-untrusted-until-validated"

#: Decision fields that must carry exactly the documented token.
DECISION_TOKENS: Final[dict[str, str]] = {
    "topology": TOPOLOGY_TOKEN,
    "cancellation": CANCELLATION_TOKEN,
    "restart": RESTART_TOKEN,
    "report_trust": REPORT_TRUST_TOKEN,
}


@dataclass(frozen=True)
class ActivationContract:
    """One valid, non-expired activation contract as the operator recorded it.

    Everything here is the recorded decision; the gate re-reads it on every
    run-starting call, so revoking the file (or letting it expire) disables
    RSI on the next attempt without a process restart.
    """

    version: int
    backend: str
    topology: str
    cancellation: str
    restart: str
    report_trust: str
    activated_by: str
    activated_at: str
    expires_at: str


def _settings() -> Any:
    """The Conductor's settings, imported at call time.

    Same deferral as ``rsi_execution_policy._settings``: ``backend/`` is a flat
    layout resolved by ``sys.path``, and importing ``config`` at module scope
    would make this module unimportable from anywhere else.
    """
    from config import get_settings

    return get_settings()


def _contract_path() -> str:
    """The configured contract path, or ``""`` when none is recorded."""
    return (getattr(_settings(), "rsi_activation_contract_file", "") or "").strip()


def _read_contract_file() -> str | None:
    """The raw contract text, or None when no contract is configured.

    An unreadable configured file raises rather than degrading to "no
    contract": a deployment that *tried* to activate and got the path wrong
    must not look identical to one that deliberately never activated.
    """
    path = _contract_path()
    if not path:
        return None
    from pathlib import Path

    try:
        return Path(path).expanduser().read_text(encoding="utf-8")
    except OSError as exc:
        raise RsiPolicyError(f"the RSI activation contract could not be read: {exc}") from exc


def _parse_timestamp(field: str, raw: Any) -> str:
    """Validate one contract timestamp and return its recorded spelling.

    Must be an ISO-8601 datetime *with* an offset: a naive timestamp cannot
    answer "has this expired?" without guessing a zone, and guessing is how a
    stale contract passes.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise RsiPolicyError(
            f"activation contract decision {field!r} must be an ISO-8601 timestamp string"
        )
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise RsiPolicyError(
            f"activation contract decision {field!r} is not a valid ISO-8601 timestamp: {exc}"
        ) from exc
    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        raise RsiPolicyError(
            f"activation contract decision {field!r} must carry a UTC offset — "
            "a naive timestamp cannot answer whether the contract has expired"
        )
    return raw.strip()


def _decision(payload: dict[str, Any], field: str, expected: str) -> str:
    """Read one exact-token decision, or refuse naming the decision."""
    value = payload.get(field)
    if not isinstance(value, str):
        raise RsiPolicyError(
            f"activation contract decision {field!r} is missing — record it as {expected!r}"
        )
    if value != expected:
        raise RsiPolicyError(
            f"activation contract decision {field!r} is {value!r}; "
            f"this build requires exactly {expected!r}"
        )
    return value


def parse_contract(raw: str | None, *, now: datetime | None = None) -> ActivationContract:
    """Validate raw contract text into an ``ActivationContract``, or refuse.

    ``now`` is injectable so expiry tests do not depend on wall-clock timing;
    the default is the process's current UTC time.
    """
    if raw is None:
        raise RsiPolicyError(
            "RSI is not activated: no activation contract is recorded — set "
            "rsi_activation_contract_file to the operator-recorded contract file. "
            "RSI stays disabled until the activation prerequisites are recorded"
        )

    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise RsiPolicyError(f"the activation contract is malformed JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise RsiPolicyError("the activation contract must hold a JSON object of decisions")

    version = payload.get("version")
    if version != CONTRACT_VERSION:
        raise RsiPolicyError(
            f"activation contract version {version!r} is not supported by this build "
            f"(requires exactly {CONTRACT_VERSION}) — a contract this build cannot "
            "fully understand is not a decision this build can honor"
        )

    from services.rsi_execution_policy import REQUIRED_ISOLATION

    backend = _decision(payload, "backend", REQUIRED_ISOLATION)
    for field, token in DECISION_TOKENS.items():
        _decision(payload, field, token)

    activated_by = payload.get("activated_by")
    if not isinstance(activated_by, str) or not activated_by.strip():
        raise RsiPolicyError(
            "activation contract decision 'activated_by' must name the accountable operator"
        )

    activated_at = _parse_timestamp("activated_at", payload.get("activated_at"))
    expires_at = _parse_timestamp("expires_at", payload.get("expires_at"))

    current = now or datetime.now(UTC)
    try:
        expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    except ValueError as exc:  # pragma: no cover - already validated above
        raise RsiPolicyError(
            f"activation contract decision 'expires_at' is invalid: {exc}"
        ) from exc
    if expiry <= current:
        raise RsiPolicyError(
            f"the activation contract expired at {expires_at} — activation is bounded; "
            "record a fresh contract to re-enable"
        )

    return ActivationContract(
        version=version,
        backend=backend,
        topology=payload["topology"],
        cancellation=payload["cancellation"],
        restart=payload["restart"],
        report_trust=payload["report_trust"],
        activated_by=activated_by.strip(),
        activated_at=activated_at,
        expires_at=expires_at,
    )


def require_activation(now: datetime | None = None) -> ActivationContract:
    """The deployment's valid activation contract, or ``RsiPolicyError``.

    Every entry path that can start RSI work or land RSI output resolves this
    first, so the gate cannot be reached around: a green Docker probe no more
    starts a run than an importable package does.
    """
    return parse_contract(_read_contract_file(), now=now)


def activation_report() -> dict[str, Any]:
    """The truthful, path-free activation state for status surfaces.

    Disabled is a state, not an error: the public reason is kind-only fixed
    text (never ``str(exc)``, matching ``routes/rsi.py`` and
    ``services/engine.py`` for CodeQL ``py/stack-trace-exposure``) so host
    paths, unreadable-file ``OSError`` messages, and recorded values never
    cross ``GET /v1/rsi/status``. Full refusal detail stays in the server log.
    """
    try:
        require_activation()
    except RsiPolicyError as refused:
        logger.debug("rsi activation disabled: %s", refused)
        return {
            "activated": False,
            "reason": f"{type(refused).__name__}: RSI is not activated; see server logs",
        }
    return {"activated": True, "reason": None}
