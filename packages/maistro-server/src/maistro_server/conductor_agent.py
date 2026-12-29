"""The roster a deployment with no agents still has (ADR-082426-2192, #142).

`Conduit.route_request` resolves an agent name and answers "No agents
available." when the map is empty. `maistro-server` has never built agents —
`settings.agents_dir` defaults to `""` — while `maistro.agents.conductor.run_task`
needs no roster at all: it picks a tier, resolves a model and calls the gateway.
That is why `/v1/chat/completions` works today on deployments that have
configured nothing, and why routing it naively through the Conduit would turn
every one of those turns into a refusal.

So the fallback is not a stub. It is the same executor the endpoint called
directly before, reached *through* the pipeline instead of around it, which is
the whole of what #142 asks for. What the turn gains on the way in is real: the
Gate scan, the session store, and a classifier whose tier now reaches `run_task`
rather than every turn running at the default.

This is meant to be outgrown. When a deployment can be expected to ship a
roster, `agents_dir` populates `Container.agents` and this stops being reached.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import structlog

from maistro.agents.conductor import run_task
from maistro.capabilities.model_chat import ModelChatEgress
from maistro.security._types import ANONYMOUS_AUTH, GateResult
from maistro.security.sentinel.policy import Sentinel
from maistro.security.warden.detector import Warden
from maistro.tasks.models import TaskCreate
from maistro.types.agent import AgentIdentity, AgentResponse

if TYPE_CHECKING:
    from maistro.providers.protocols import LLMRouter

logger = structlog.get_logger()

#: The name this agent is registered under. Deliberately not a task type: the
#: intent registry maps task types to agent *names*, and a name it cannot
#: resolve falls through to `next(iter(agents.values()))` — which is this one
#: whenever it is the only entry, and correctly is not once a roster exists.
CONDUCTOR_AGENT_NAME = "conductor"


class ConductorAgent:
    """Executes a turn through `run_task`, the conductor pipeline.

    Shaped to what `Conduit.route_request` actually uses — `handle(...)`, and a
    `priority_tier` it deliberately does not have — rather than subclassing
    `BaseAgent`. Subclassing would inherit a strategy stack, a tool loop and a
    learning path that `run_task` already contains its own versions of, and
    running both would mean two context builders and two extraction passes over
    one answer.

    **No `priority_tier` attribute, on purpose.** `determine_execution_tier`
    replaces the classifier's tier with the agent's whenever the attribute
    exists — `hasattr`, not truthiness, so `None` would override just as
    firmly as a number. Its absence is the only way to say "no opinion", and
    honouring the classification is the point.
    """

    def __init__(
        self,
        *,
        governed_egress: ModelChatEgress | None = None,
        workspace_id: str = "default",
        router: LLMRouter | None = None,
        warden: Any | None = None,
        sentinel: Any | None = None,
    ) -> None:
        self._governed_egress = governed_egress
        self._workspace_id = workspace_id
        # The container's cost-aware router (#1203): when a provider-scoped
        # circuit is open, `run_task` falls forward through its declared
        # fallback chain instead of failing the turn. `None` (no router wired)
        # keeps the previous fail-fast behavior.
        self._router = router
        # The roster-floor fallback is a real product path, not a stub: its
        # final answer crosses the same Sentinel output boundary as every other
        # agent's (#66). Inbound scanning stays the Conduit gate's job — a
        # second scan here would also rescan the projected-memory context block
        # the gate deliberately treats as context, not input (#776).
        self._warden = warden or Warden()
        self._sentinel = sentinel or Sentinel(warden=self._warden, permission_table={})
        self.identity = AgentIdentity(name=CONDUCTOR_AGENT_NAME)

    async def handle(
        self,
        messages: list[dict[str, Any]],
        auth: Any = None,
        *,
        intent: Any = None,
        session_id: str | None = None,
        classified_task_type: str = "",
        turn_id: str | None = None,
        **_unused: Any,
    ) -> AgentResponse:
        """Run the conductor over the last user message.

        `**_unused` absorbs the arguments a full agent takes and this one has no
        use for (`model_override`, `status_callback`, `_delegation_depth`).
        Accepting and ignoring them keeps the call site in `Conduit` uniform;
        declaring them individually would suggest they do something here.
        """
        auth = auth if auth is not None else ANONYMOUS_AUTH
        description = _last_user_message(messages)
        if not description:
            return AgentResponse(content="No message provided.", agent_name=CONDUCTOR_AGENT_NAME)

        task = TaskCreate(description=description, **_tier_kwargs(intent))
        try:
            result = await run_task(
                task,
                governed_egress=self._governed_egress,
                # No stand-in identity here: the turn runs inside its
                # Attempt's correlation scope (Container._execute_chat_turn),
                # so the conductor consumes the persisted Run/NodeRun/Attempt
                # the spine bound — never fixed node/attempt strings (#1084).
                invocation_identity=None,
                workspace_id=self._workspace_id,
                router=self._router,
            )
        except Exception as exc:
            # Raised rather than swallowed. `Conduit.route_request` catches
            # around this dispatch, and the endpoint above maps the exception
            # *type* to 502/504 — both need the exception, not a string
            # describing it.
            await logger.awarning(
                "conductor_agent_failed",
                task_type=classified_task_type or None,
                error_type=type(exc).__name__,
            )
            raise

        final = result.final_answer or "Task completed successfully."
        # compress_tool_result=False: this is the final-answer boundary, not a
        # tool result — optimize_result would cap the client's answer at 4,000
        # characters and append a tool-result truncation marker.
        outcome: GateResult = await self._sentinel.process_output(
            "assistant_response", final, auth, compress_tool_result=False
        )
        if outcome.blocked:
            return AgentResponse.blocked_response(
                outcome.block_reason or "Final response blocked by Warden"
            )
        return AgentResponse(
            content=outcome.sanitized_text,
            agent_name=CONDUCTOR_AGENT_NAME,
            intent_task_type=classified_task_type,
        )


def _last_user_message(messages: list[dict[str, Any]]) -> str:
    """The text the turn is about, or empty.

    The whole message list is what the classifier saw, but `run_task` takes a
    single description — so this applies the same last-user-message rule the
    endpoint applied before, in one place rather than restated.
    """
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str) and content:
            return content
    return ""


def _tier_kwargs(intent: Any) -> dict[str, Any]:
    """The classifier's tier, when it is one `TaskCreate` can carry.

    `TaskCreate.tier` is `int | None`, and `intent.tier` is not reliably an int
    at this seam: `determine_execution_tier` copies `agent.priority_tier` over
    it, and those are the `"P0"`-style labels. Checking rather than trusting
    keeps a classified turn from becoming a validation error — a worse outcome
    than the default tier, which is what every turn used before this existed.

    `bool` is excluded because it is an `int` in Python and `tier=True` would
    silently mean tier 1.
    """
    tier = getattr(intent, "tier", None)
    if isinstance(tier, bool) or not isinstance(tier, int):
        if tier is not None:
            logger.debug("conductor_agent_tier_not_numeric", tier=repr(tier))
        return {}
    return {"tier": tier}
