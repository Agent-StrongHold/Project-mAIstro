"""The Warden boundary for Conductor's chat and voice surfaces (#315).

Every external chat or voice message used to reach the model — and, on the
tool-capable internal loop, `_execute_tool` — without crossing the prompt
injection gate the webhook, harness, and HITL paths already use. This module
is that gate, and it deliberately owns no detector of its own: it wraps
`routes.agents.scan_config`, the same Warden walk the HITL door answers
through, so "what counts as hostile" cannot drift between surfaces.

Explicit failure policy — the point of the module. A gate must never
silently bypass, so every way a scan can end without a verdict is a refusal
with its own reason:

- `flagged`            the Warden found something; the turn is refused.
- `scanner_timeout`    the scan exceeded `SCAN_TIMEOUT_SECONDS`; refused.
- `scanner_error`      the scanner raised, or returned a shape that is not a
                       verdict; refused. Malformed scanner output is a
                       failure, not a pass.
- `budget_exceeded`    the payload is larger or deeper than the scanner walks
                       (re-exported from `routes.agents`); refused.

Tool policy — authorization independent of model judgment. Model-authored
tool selection crosses this boundary too, and the effect classes below are
what the backend requires before a tool with that effect may run:

- `destroy`/`mutate`  privileged effects: refused unless the caller presents
                      an approval the model cannot mint. Workflow execution
                      specifically consumes the shared capability approval.
- `network`           a principal is required: with no authenticated user
                      there is no authorization at all, so the call refuses.
- `read`              local, user-scoped reads; audited, allowed.

External chat and voice surfaces remain conversational-only under the M0
containment (#483/#484), so no model-driven tool call can originate there;
this policy is the enforcement point that governs the internal loop and any
future re-enablement.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from routes.agents import ScanBudgetExceeded, scan_config
from routes.audit import log_audit

from maistro.capabilities.authority import approval_signing_secret, verify_approval_authority
from maistro.capabilities.slots.approval import ApprovalDecision, ApprovalRequest

#: Bumped whenever the policy below changes shape — new refusal reason,
#: changed timeout, changed tool classification — so every recorded decision
#: names the rules it was judged by. chat-gate/4: every callable chat tool now
#: carries an explicit effect classification (#3133 census) and contributions
#: register through `register_tool_effect` instead of hand-editing the table.
POLICY_VERSION = "chat-gate/4"

#: How long one scan may run before the turn fails closed.
SCAN_TIMEOUT_SECONDS = 10.0

#: What a blocked caller is told. One fixed sentence on purpose: the findings
#: stay in the audit log rather than echoing attacker-controlled text back.
REFUSAL_TEXT = "I can't help with that request — it was flagged by the security scanner."
SCANNER_UNAVAILABLE_TEXT = (
    "I can't process requests right now: the security scanner is unavailable. "
    "Nothing was sent to the model."
)

REASON_CLEAN = "clean"
REASON_FLAGGED = "flagged"
REASON_SCANNER_TIMEOUT = "scanner_timeout"
REASON_SCANNER_ERROR = "scanner_error"
REASON_BUDGET_EXCEEDED = "budget_exceeded"
REASON_APPROVAL_REQUIRED = "approval_required"
REASON_INVALID_APPROVAL = "invalid_approval_evidence"

_BOUNDARY_USER_INPUT = "user_input"
_BOUNDARY_TOOL_RESULT = "tool_result"


def new_gate_id() -> str:
    """One id per turn, correlating every decision that turn produces."""
    return f"gate-{uuid.uuid4().hex[:12]}"


@dataclass(frozen=True)
class GateDecision:
    """One recorded verdict, with the provenance the audit row will carry."""

    allowed: bool
    reason: str
    findings: tuple[str, ...] = ()
    boundary: str = _BOUNDARY_USER_INPUT
    surface: str = ""
    gate_id: str = ""
    policy_version: str = POLICY_VERSION
    tool: str | None = None


def _record(decision: GateDecision, user_id: str) -> GateDecision:
    """Every decision — allow and refuse — lands in the audit log.

    'No path reaches `_execute_tool` without recorded gate decisions' means the
    allow rows exist too: a refusal proves the gate fired, but only a recorded
    allow proves a tool ran *through* one.
    """
    log_audit(
        "chat_gate_decision",
        user_id or "anonymous",
        detail={
            "gate_id": decision.gate_id,
            "surface": decision.surface,
            "boundary": decision.boundary,
            "reason": decision.reason,
            "allowed": decision.allowed,
            "findings": list(decision.findings[:20]),
            "tool": decision.tool,
            "policy_version": decision.policy_version,
        },
        severity="info" if decision.allowed else "warning",
    )
    return decision


async def gate_untrusted(
    payload: object,
    *,
    surface: str,
    user_id: str = "",
    boundary: str = _BOUNDARY_USER_INPUT,
    gate_id: str | None = None,
    tool: str | None = None,
    timeout: float | None = None,
) -> GateDecision:
    """Scan one untrusted payload, or refuse it with the reason it failed.

    `payload` is any JSON-ish structure; `scan_config` walks it and hands every
    string to the Warden at `boundary` (`user_input` for anything entering the
    process, `tool_result` for outputs re-fed to a model).
    """
    gid = gate_id or new_gate_id()
    # Read at call time, not as a defaulted argument: the timeout is policy,
    # and policy that a deployment or test can only change by editing source
    # is policy that never gets tuned.
    scan_timeout = SCAN_TIMEOUT_SECONDS if timeout is None else timeout

    def _decision(allowed: bool, reason: str, findings: tuple[str, ...] = ()) -> GateDecision:
        return GateDecision(
            allowed=allowed,
            reason=reason,
            findings=findings,
            boundary=boundary,
            surface=surface,
            gate_id=gid,
            tool=tool,
        )

    try:
        verdict = await asyncio.wait_for(
            scan_config(payload, boundary=boundary), timeout=scan_timeout
        )
    except TimeoutError:
        return _record(_decision(False, REASON_SCANNER_TIMEOUT), user_id)
    except ScanBudgetExceeded:
        return _record(_decision(False, REASON_BUDGET_EXCEEDED), user_id)
    except Exception:
        # The scanner failing is not a pass. Catching `Exception` broadly is
        # the policy: anything the detector raises means "no verdict", and no
        # verdict means the turn does not proceed.
        return _record(_decision(False, REASON_SCANNER_ERROR), user_id)

    if not isinstance(verdict, dict):
        return _record(_decision(False, REASON_SCANNER_ERROR), user_id)
    status = verdict.get("status")
    if status == "clean":
        return _record(_decision(True, REASON_CLEAN), user_id)
    if status == "flagged":
        findings = tuple(str(f) for f in verdict.get("findings", [])[:20])
        return _record(_decision(False, REASON_FLAGGED, findings), user_id)
    # A dict that is not a verdict is malformed scanner output: fail closed.
    return _record(_decision(False, REASON_SCANNER_ERROR), user_id)


def refusal_content(decision: GateDecision) -> str:
    """The assistant-visible text for a refused turn."""
    if decision.reason in (REASON_SCANNER_TIMEOUT, REASON_SCANNER_ERROR):
        return SCANNER_UNAVAILABLE_TEXT
    return REFUSAL_TEXT


def openai_refusal(decision: GateDecision) -> dict[str, Any]:
    """A refused turn as an ordinary OpenAI-shaped assistant answer.

    The engine's `/v1/chat/completions` (#150) answers a Gate block the same
    way: a refusal is a normal answer carrying `finish_reason="content_filter"`,
    not a 500, and it never reaches an agent. Conductor's chat surfaces use
    the same shape so clients read one refusal convention everywhere.
    """
    return {
        "choices": [
            {
                "message": {"role": "assistant", "content": refusal_content(decision)},
                "finish_reason": "content_filter",
            }
        ],
        "model": "chat-gate",
        "security": {
            "gate_id": decision.gate_id,
            "reason": decision.reason,
            "policy_version": decision.policy_version,
        },
    }


# ── Tool effect policy ───────────────────────────────────────────────────────
#
# Classification of the tools the chat loop can dispatch. Destinations,
# credentials, and side effects are owned server-side; what the model selects
# is only the name and declarative arguments.

#: Effects that remove or destroy state. Approval required, always.
TOOL_EFFECT_DESTROY = "destroy"
#: Effects that create or mutate durable state. Approval required.
TOOL_EFFECT_MUTATE = "mutate"
#: Effects that leave the process over the network (reads or subrequests).
#: Requires an authenticated principal.
TOOL_EFFECT_NETWORK = "network"
#: Local, user-scoped reads.
TOOL_EFFECT_READ = "read"

TOOL_EFFECTS: dict[str, str] = {
    # read
    "query_metrics": TOOL_EFFECT_READ,
    "list_agent_buttons": TOOL_EFFECT_READ,
    "memory_search": TOOL_EFFECT_READ,
    "profile_get": TOOL_EFFECT_READ,
    "list_workflows": TOOL_EFFECT_READ,
    "suggest_widgets": TOOL_EFFECT_READ,
    "suggest_workflows": TOOL_EFFECT_READ,
    # network — a principal is the authorization. `get_jira_issue` is gone:
    # the #3133 census retired it as a zero-consumer alias of get_issue.
    # `detect_blockers` stays: maistro-core's PM persona policy and fleet
    # template consume the name (AUTONOMOUS_CAPABILITIES, delivery persona).
    "poll_jira": TOOL_EFFECT_NETWORK,
    "fetch_program_state": TOOL_EFFECT_NETWORK,
    "search_jira": TOOL_EFFECT_NETWORK,
    "get_issue": TOOL_EFFECT_NETWORK,
    "check_blockers": TOOL_EFFECT_NETWORK,
    "detect_blockers": TOOL_EFFECT_NETWORK,
    "scan_risks": TOOL_EFFECT_NETWORK,
    "generate_exec_summary": TOOL_EFFECT_NETWORK,
    "search_confluence": TOOL_EFFECT_NETWORK,
    "airtable_query": TOOL_EFFECT_NETWORK,
    "airtable_describe": TOOL_EFFECT_NETWORK,
    "web_search": TOOL_EFFECT_NETWORK,
    "browse_url": TOOL_EFFECT_NETWORK,
    "analyze_dashboard": TOOL_EFFECT_NETWORK,
    # A workflow creates durable Run history and may execute mutating nodes;
    # transport is not the effect classification (#1094).
    "run_workflow": TOOL_EFFECT_MUTATE,
    # mutate — privileged effect, approval independent of the model required
    "save_as_action": TOOL_EFFECT_MUTATE,
    "create_agent_button": TOOL_EFFECT_MUTATE,
    "modify_agent_button": TOOL_EFFECT_MUTATE,
    "create_dashboard_widget": TOOL_EFFECT_MUTATE,
    "memory_add": TOOL_EFFECT_MUTATE,
    "memory_edit": TOOL_EFFECT_MUTATE,
    "profile_set": TOOL_EFFECT_MUTATE,
    "create_workflow": TOOL_EFFECT_MUTATE,
    "update_eval": TOOL_EFFECT_MUTATE,
    "favorite_model": TOOL_EFFECT_MUTATE,
    # hill_climb / mutate_workflow arrive through `register_tool_effect` at
    # chat-module import (they are substrate tools registered via the
    # #3133 contribution door), so the shipped table does not pre-classify
    # them — the door is the one place their classification lives.
    # Workspace Home (#1048): composing the unpinned space and recording an
    # adaptive dismissal both write durable Home state through the canonical
    # services, so they are mutations with the same authorization bar as the
    # other preference writes.
    "compose_home_adaptive": TOOL_EFFECT_MUTATE,
    "dismiss_home_adaptive": TOOL_EFFECT_MUTATE,
    # Project composition (#2556): the context tool only reads the Project's
    # manifest, layout, and recorded preferences; composing and recording a
    # module preference both write durable Project state through the canonical
    # services, so they are mutations with the same authorization bar as the
    # Home tools above.
    "project_composition_context": TOOL_EFFECT_READ,
    "compose_project_adaptive": TOOL_EFFECT_MUTATE,
    "record_project_module_preference": TOOL_EFFECT_MUTATE,
    # Workspace Agent persona (#2277): same write door as PUT …/agent. The
    # #3133 census found this callable handler missing from the table, so it
    # silently rode the strictest-class fallback; it is the same approval-
    # gated write the other preference writes are.
    "set_workspace_agent_persona": TOOL_EFFECT_MUTATE,
    # destroy — privileged effect, approval independent of the model required
    "remove_agent_button": TOOL_EFFECT_DESTROY,
    "memory_delete": TOOL_EFFECT_DESTROY,
    "profile_delete": TOOL_EFFECT_DESTROY,
}

#: The effect classes a dispatch policy can carry. `register_tool_effect`
#: refuses anything else, so a contribution can add a tool but cannot invent
#: a weaker class than the host ships.
TOOL_EFFECT_CLASSES: frozenset[str] = frozenset(
    {TOOL_EFFECT_DESTROY, TOOL_EFFECT_MUTATE, TOOL_EFFECT_NETWORK, TOOL_EFFECT_READ}
)

_TOOL_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def register_tool_effect(name: str, effect: str) -> None:
    """Classify one contributed tool name under the host dispatch policy.

    The single door by which `TOOL_EFFECTS` grows at runtime (#3133): the
    effect class must be one the host ships, the name must be a tool name,
    and an already-classified name is refused so a contribution can never
    re-classify a shipped tool. Unknown names keep the fail-closed
    strictest-class default in `tool_effect`.
    """
    if effect not in TOOL_EFFECT_CLASSES:
        raise ValueError(
            f"unknown tool effect class {effect!r}; expected one of {sorted(TOOL_EFFECT_CLASSES)}"
        )
    if not _TOOL_NAME_PATTERN.match(name):
        raise ValueError(f"invalid tool name {name!r}")
    if name in TOOL_EFFECTS:
        raise ValueError(f"tool {name!r} already carries a policy classification")
    TOOL_EFFECTS[name] = effect


def tool_effect(tool_name: str) -> str:
    """The effect class of one tool. Unknown tools carry the strictest class
    that exists, because the table is the registry: a name outside it is not
    a tool the chat loop was ever authorized to run."""
    return TOOL_EFFECTS.get(tool_name, TOOL_EFFECT_DESTROY)


def _workflow_request_digest(args: Mapping[str, Any]) -> str:
    """Digest the exact model-visible workflow arguments for approval scope."""
    import hashlib

    payload = json.dumps(dict(args), sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical_approval_matches(
    request: ApprovalRequest | None,
    decision: ApprovalDecision | None,
    *,
    user_id: str,
    workflow_id: str,
    request_digest: str,
) -> bool:
    """Accept only a decision returned by the canonical approval capability.

    The request and decision travel together from the capability provider; the
    model never receives either object. Exact action, principal, workflow, and
    argument digest binding prevents an approval for one run being replayed for
    another. The provider owns human/delegated authority and its audit record.
    """
    if not isinstance(request, ApprovalRequest) or not isinstance(decision, ApprovalDecision):
        return False
    authority = decision.authority
    authority_valid = bool(
        authority
        and authority.evidence_id == request.request_id
        and authority.scope == "run_workflow"
        and authority.principal == decision.actor
        and verify_approval_authority(authority, approval_signing_secret())
    )
    return bool(
        request.action == "run_workflow"
        and request.requester == user_id
        and request.params.get("workflow_id") == workflow_id
        and request.params.get("request_digest") == request_digest
        and decision.request_id == request.request_id
        and decision.approved
        and decision.actor
        and authority_valid
    )


def _approval_audit_details(
    request: ApprovalRequest | None, decision: ApprovalDecision | None
) -> dict[str, Any] | None:
    """Keep canonical approval evidence bounded to its exact scope."""
    if request is None and decision is None:
        return None
    return {
        "request_id": request.request_id if request else (decision.request_id if decision else ""),
        "action": request.action if request else "run_workflow",
        "principal": request.requester if request else None,
        "workflow_id": request.params.get("workflow_id") if request else None,
        "request_digest": request.params.get("request_digest") if request else None,
        "actor": decision.actor if decision else None,
        "authority_kind": (decision.authority.kind if decision and decision.authority else None),
        "authority_scope": (decision.authority.scope if decision and decision.authority else None),
        "source": "capability_approval",
    }


def gate_tool_dispatch(
    tool_name: str,
    user_id: str,
    *,
    approved: bool = False,
    approval_evidence: Mapping[str, Any] | None = None,
    approval_request: ApprovalRequest | None = None,
    approval_decision: ApprovalDecision | None = None,
    workflow_id: str | None = None,
    request_digest: str | None = None,
    gate_id: str | None = None,
) -> GateDecision | None:
    """The authorization decision for dispatching one tool, or None to run.

    This is the 'independent of model judgment' half of the gate: the model
    cannot mint an approval or a principal, so a refusal here cannot be
    prompted around. Scanning of the tool's own arguments is separate (they
    cross the user_input boundary in the loop).
    """
    effect = tool_effect(tool_name)
    if effect in (TOOL_EFFECT_DESTROY, TOOL_EFFECT_MUTATE):
        # Workflow approval must come from the canonical approval capability.
        # A model argument or caller-shaped metadata is not an authority boundary.
        if tool_name == "run_workflow" and (
            not request_digest
            or not _canonical_approval_matches(
                approval_request,
                approval_decision,
                user_id=user_id,
                workflow_id=workflow_id or "",
                request_digest=request_digest,
            )
        ):
            # Refusal naming: a caller that presented no approval evidence at
            # all is missing authorization; a caller that presented evidence
            # which failed verification gets the more precise invalid reason,
            # so the audit row distinguishes a missing grant from a bad one.
            presented_evidence = bool(approval_evidence or approval_decision is not None)
            decision = GateDecision(
                allowed=False,
                reason=(
                    REASON_INVALID_APPROVAL if presented_evidence else REASON_APPROVAL_REQUIRED
                ),
                boundary=_BOUNDARY_USER_INPUT,
                surface="chat_tool_dispatch",
                gate_id=gate_id or new_gate_id(),
                tool=tool_name,
            )
            evidence_detail = _approval_audit_details(approval_request, approval_decision)
            if evidence_detail is None and approval_evidence:
                evidence_detail = {
                    key: str(approval_evidence[key])[:512]
                    for key in (
                        "action",
                        "principal",
                        "workflow_id",
                        "request_digest",
                        "approval_id",
                        "issuer",
                        "delegated_for",
                    )
                    if approval_evidence.get(key) is not None
                }
            log_audit(
                "chat_tool_privilege_blocked",
                user_id or "anonymous",
                target=tool_name,
                detail={
                    "gate_id": decision.gate_id,
                    "principal": user_id or "anonymous",
                    "effect": effect,
                    "workflow_id": workflow_id,
                    "approval_evidence": evidence_detail,
                    "refusal_reason": decision.reason,
                    "policy_version": POLICY_VERSION,
                },
                severity="warning",
            )
            return decision
        if approved or tool_name == "run_workflow":
            # The workflow branch is reachable only after the canonical
            # approval provider returned the exact request/decision pair.
            evidence = _approval_audit_details(approval_request, approval_decision)
            log_audit(
                "chat_tool_privilege_approved",
                user_id or "anonymous",
                target=tool_name,
                detail={
                    "gate_id": gate_id or new_gate_id(),
                    "principal": user_id or "anonymous",
                    "effect": effect,
                    "workflow_id": workflow_id,
                    "approval_evidence": evidence,
                    "approval_scope": "tool_dispatch_only",
                    "policy_version": POLICY_VERSION,
                },
            )
            return None
        decision = GateDecision(
            allowed=False,
            reason="approval_required",
            boundary=_BOUNDARY_USER_INPUT,
            surface="chat_tool_dispatch",
            gate_id=gate_id or new_gate_id(),
            tool=tool_name,
        )
        log_audit(
            "chat_tool_privilege_blocked",
            user_id or "anonymous",
            target=tool_name,
            detail={
                "gate_id": decision.gate_id,
                "principal": user_id or "anonymous",
                "effect": effect,
                "workflow_id": workflow_id,
                "refusal_reason": decision.reason,
                "policy_version": POLICY_VERSION,
            },
            severity="warning",
        )
        return decision
    if effect == TOOL_EFFECT_NETWORK and not user_id:
        decision = GateDecision(
            allowed=False,
            reason="principal_required",
            boundary=_BOUNDARY_USER_INPUT,
            surface="chat_tool_dispatch",
            gate_id=gate_id or new_gate_id(),
            tool=tool_name,
        )
        log_audit(
            "chat_tool_no_principal",
            "anonymous",
            target=tool_name,
            detail={"gate_id": decision.gate_id, "policy_version": POLICY_VERSION},
            severity="warning",
        )
        return decision
    return None
