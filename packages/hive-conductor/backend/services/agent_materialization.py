"""The single write path for hive-conductor's `stores.agents`.

`stores.agents` is a durable product projection -- a card index the Conductor
shows and the pulse resolves against, not an execution authority (the runtime
roster is `container.agents`, built by maistro's factory). This module is the
ONLY place permitted to mutate it; `scripts/check-agent-store-writes.py`
enforces that in CI. Every producer funnels through here:

  - `materialize_workspace_agents`  -- persona spawns → workspace-scoped rows
  - `materialize_manifest_roster`   -- the canonical factory roster → global rows
  - `upsert_agent_definition` / `update_agent_definition` /
    `delete_agent_definition` -- the CRUD, Forge, and chat-tool fronts
  - `materialize_runtime`           -- a stored definition → a real Agent in
    the bridge container's wired `agents` map (registered at boot via
    `register_runtime_source`)
  - `delete_workspace_agents`       -- the workspace-delete cascade
  - the `_seed*` demo roster        -- demo mode only, at the store's own
    definition site (`stores.py`)

Centralizing the writers is what lets the invariants only Forge used to
enforce become shared: a Warden scan before store (fail-closed), stable
collision-safe ids, `workspace_id` tagging, and a uniform provenance stamp.
It started as the narrower piece connecting `maistro.personas.expander.
expand_persona()` (persona -> named agent roster) to the roster
`GET/POST /v1/agents` reads. Every persona is treated identically here:
`pm_fleet` is just one premade template like any other -- whichever persona a
workspace adopts, its own declared `spawns` become real, visible agents
through the exact same path, no special-casing.

`expand_persona()`'s `ExpandedAgent.active` governance flag ("flipped by
the review gate") has no reviewer anywhere in the codebase to flip it --
that comment describes a mechanism that was never built. A workspace's own
agents are usable as soon as the workspace exists, same as everything else
a persona declares (tools, checklist, theme) -- there's nothing to wait on.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import threading
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import stores
from config import get_settings
from models.schemas import Agent

from maistro.personas.expander import expand_persona
from maistro.personas.schema import PersonaTemplate
from maistro.security.warden.detector import (
    WARDEN_POLICY_VERSION,
    Warden,
    context_from_messages,
    message_to_scan_text,
)
from maistro.workspaces.agent_delegation.model import workspace_agent_principal_id

from .model_store import register_pop_hook

logger = logging.getLogger("hive.agents")

#: `config["provenance"]["source"]` for rows projected from the canonical
#: roster. The reap in `materialize_manifest_roster` removes exactly the
#: global rows carrying this stamp whose name the current roster no longer
#: declares -- user-created rows (CRUD uuid4 ids, `forge-*`, `chat-*`,
#: workspace-scoped `{workspace}.{spawn}`) are never touched by it.
MANIFEST_ROSTER_SOURCE = "manifest-roster"


class AgentDefinitionRejected(ValueError):
    """A definition write was refused: the Warden scan flagged it.

    Fail-closed by construction: the caller raised this before anything was
    stored, so a flagged definition can never surface as a stored row."""


class AgentScannerUnavailable(RuntimeError):
    """The Warden scanner could not run; nothing was stored.

    The same rule Forge set: a scan that did not complete can never surface
    as a stored state, so a broken scanner refuses the write instead of
    waving it through."""


# ─── Warden config scan ────────────────────────────────────────────────────
#
# Lives here rather than in a route module because scan-before-store is this
# service's write invariant, and services must not import routes. The route
# module re-exports `scan_config` / `ScanBudgetExceeded` so the HITL door and
# the chat gate -- which predate this move -- keep their import paths.

MAX_SCAN_DEPTH = 32
MAX_SCAN_NODES = 4096
MAX_SCAN_TEXT = 64 * 1024


class ScanBudgetExceeded(Exception):
    """The config is larger or deeper than the scanner will walk."""


def _text_leaves(value: object, *, path: str = "", depth: int = 0) -> Iterator[tuple[str, str]]:
    """Yield every (dotted path, string) pair in a config, in a bounded walk."""
    if depth > MAX_SCAN_DEPTH:
        raise ScanBudgetExceeded(f"config nests deeper than {MAX_SCAN_DEPTH} levels")
    if isinstance(value, str):
        yield path or "<root>", value
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            # Mapping keys are part of a JSON result too (Airtable field names
            # are a common attacker-controlled example), so scan them before
            # walking their values rather than treating them as paths only.
            yield f"{child}<key>", str(key)
            yield from _text_leaves(item, path=child, depth=depth + 1)
        return
    if isinstance(value, list | tuple):
        for index, item in enumerate(value):
            yield from _text_leaves(item, path=f"{path}[{index}]", depth=depth + 1)


def _warden() -> Warden:
    """One detector for the process: the canonical one (#66/#1171).

    `scan_config` is the walk Conductor chat, voice and the HITL agent door
    share, so the detector it judges with has to be the process's canonical
    Warden rather than one this module constructs. A local `Warden()` here
    would judge the same inbound text with a different pipeline than the
    surfaces next door, and would never inherit configured layers.

    Resolved per call rather than cached: a replaced Container (re-boot, or a
    new composition) takes effect on the next scan. `_warden_instance` stays as
    the explicit override seam — tests install a broken detector through it to
    prove the fail-closed path — and is never written by production code.
    """
    if _warden_instance is not None:
        return _warden_instance
    from services.engine import process_warden

    return process_warden()


_warden_instance: Warden | None = None


def _scan_provenance(
    *, boundary: str, target: Mapping[str, Any] | None, scanned_values: int
) -> dict[str, Any]:
    """The self-describing fields every scan result carries (#288).

    `scanner` names the detector and its policy version, `target` names what
    was scanned, `scanned_at` is the completion timestamp, and `scanned_values`
    is how many values the walk judged -- the evidence that distinguishes a
    completed analysis from one that never ran.
    """
    return {
        "scanner": {
            "name": "warden",
            "policy_version": WARDEN_POLICY_VERSION,
            "boundary": boundary,
        },
        "target": dict(target) if target is not None else {"kind": "config", "id": None},
        "scanned_at": datetime.now(UTC).isoformat(),
        "scanned_values": scanned_values,
    }


def _looks_like_chat_messages(payload: object) -> bool:
    if not isinstance(payload, list) or not payload:
        return False
    return all(isinstance(item, Mapping) and "role" in item for item in payload)


async def scan_messages(
    messages: Sequence[Mapping[str, object]],
    *,
    boundary: str = "user_input",
    target: Mapping[str, Any] | None = None,
) -> dict:
    """Scan every forwarded message with bounded, ordered prior context.

    A caller can supply assistant/tool history after its latest user turn, or
    no user turn at all. Those messages still reach the model and must not be
    omitted. Each current message is untrusted input; context provenance and
    its bounded window remain the canonical Warden helper's responsibility.

    The result carries the same self-describing provenance as `scan_config`
    (#288), so a clean chat payload is never mistaken for an unexecuted scan.
    """
    # Keep the generic config walk's budgets before serializing chat metadata.
    # Checking only the latest user turn or Warden's truncated context would
    # silently exempt trailing/older text, nested content and oversized lists.
    for scanned, (path, text) in enumerate(_text_leaves(messages), start=1):
        if scanned > MAX_SCAN_NODES:
            raise ScanBudgetExceeded(f"config holds more than {MAX_SCAN_NODES} values")
        if len(text) > MAX_SCAN_TEXT:
            raise ScanBudgetExceeded(f"{path} is longer than {MAX_SCAN_TEXT} characters")
    warden = _warden()
    findings: list[str] = []
    for index, message in enumerate(messages):
        content = message_to_scan_text(message)
        if len(content) > MAX_SCAN_TEXT:
            raise ScanBudgetExceeded(f"messages[{index}] is longer than {MAX_SCAN_TEXT} characters")
        context = context_from_messages(messages[:index])
        verdict = await warden.scan(content, boundary, context=context)
        if not verdict.clean:
            findings.extend(f"messages[{index}]: {flag}" for flag in verdict.flags)
    return {
        "findings": findings,
        "status": "clean" if not findings else "flagged",
        **_scan_provenance(boundary=boundary, target=target, scanned_values=len(messages)),
    }


async def scan_config(
    config: object,
    *,
    boundary: str = "user_input",
    target: Mapping[str, Any] | None = None,
) -> dict:
    """Scan every string in a configuration at a Warden boundary.

    The default boundary is the one inbound configurations cross; `tool_result`
    selects the detector's second boundary (#315) so tool outputs that will be
    re-fed to a model are judged by the same detector, not a second check.

    OpenAI-shaped chat message lists scan every forwarded message with prior
    conversation context instead of walking structural fields such as ``role``.

    The result is self-describing (#288): `scanner` names the detector and its
    policy version, `target` names what was scanned, `scanned_at` is the
    completion timestamp, and `scanned_values` is how many strings the walk
    judged -- the evidence that distinguishes a completed analysis from one
    that never ran. `status` is only ever `clean` or `flagged`, and only on a
    completed walk: a scanner that raises raises, and the routes translate
    that into an explicit unknown state (503) rather than a clean bill.
    """
    if _looks_like_chat_messages(config):
        return await scan_messages(config, boundary=boundary, target=target)
    warden = _warden()
    findings: list[str] = []
    scanned_values = 0
    for scanned, (path, text) in enumerate(_text_leaves(config), start=1):
        scanned_values = scanned
        if scanned > MAX_SCAN_NODES:
            raise ScanBudgetExceeded(f"config holds more than {MAX_SCAN_NODES} values")
        if len(text) > MAX_SCAN_TEXT:
            raise ScanBudgetExceeded(f"{path} is longer than {MAX_SCAN_TEXT} characters")
        verdict = await warden.scan(text, boundary)
        if not verdict.clean:
            findings.extend(f"{path}: {flag}" for flag in verdict.flags)
    return {
        "findings": findings,
        "status": "clean" if not findings else "flagged",
        **_scan_provenance(boundary=boundary, target=target, scanned_values=scanned_values),
    }


#: Hard wall-clock ceiling for one scan surfaced over HTTP (#288). Warden's
#: reject phase already bounds each pattern at 0.5s (`_PATTERN_TIMEOUT_S`,
#: fail-closed), but its heuristic fallback has no internal timeout -- so the
#: scan routes bound the whole walk here, the same way the chat gate bounds
#: its pre-turn scan (`chat_gate.SCAN_TIMEOUT_SECONDS`). A scan that outlives
#: this budget is an *unknown* state: `TimeoutError` to the caller, which the
#: routes translate into 503 -- never a truncated result, and never clean.
SCAN_TIMEOUT_SECONDS = 10.0


async def _run_scan_off_loop(
    factory: Callable[[], Awaitable[dict]],
) -> dict:
    """Run one scan on a daemon thread so its deadline is enforceable.

    Warden's `user_input` layers do normalization, regex, heuristics, and
    semantic checks synchronously; awaiting that walk on the request loop
    keeps the loop from running the `wait_for` timer, so a CPU-bound scan could
    outlive `SCAN_TIMEOUT_SECONDS` and hang the endpoint (Codex P1 on #2235).
    The worker gets its own loop and the request loop stays free to enforce the
    deadline. On timeout the daemon thread is abandoned rather than joined --
    the response is already the explicit unknown, and a hung scan must not keep
    the process alive at shutdown.
    """
    loop = asyncio.get_running_loop()
    result: asyncio.Future[dict] = loop.create_future()

    def deliver(value: dict | None, error: BaseException | None) -> None:
        # A delivery that arrives after the deadline finds the request already
        # resolved: `set_result`/`set_exception` on a cancelled future raise
        # `InvalidStateError`, and that is the whole point of the guard -- the
        # response is already the explicit unknown, so a late delivery is a
        # no-op rather than a crash.
        with contextlib.suppress(asyncio.InvalidStateError):
            if error is not None:
                result.set_exception(error)
            else:
                assert value is not None
                result.set_result(value)

    def worker() -> None:
        try:
            value = asyncio.run(factory())
        except BaseException as exc:  # re-raised on the request loop
            with contextlib.suppress(RuntimeError):
                # The request loop may have closed after the deadline; the
                # response is already the explicit unknown, so a late deliver
                # is a no-op rather than a crash.
                loop.call_soon_threadsafe(deliver, None, exc)
        else:
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(deliver, value, None)

    threading.Thread(target=worker, name="warden-scan", daemon=True).start()
    return await result


async def scan_config_bounded(
    config: object,
    *,
    boundary: str = "user_input",
    target: Mapping[str, Any] | None = None,
) -> dict:
    """`scan_config` under a hard time budget (#288): no verdict or `TimeoutError`.

    The HTTP scan routes use this so a detector that hangs cannot hang the
    request: past `SCAN_TIMEOUT_SECONDS` the caller gets `TimeoutError` -- an
    explicit unknown, the same state a raising detector produces. The walk runs
    off the request event loop (`_run_scan_off_loop`) because Warden's CPU-bound
    layers otherwise starve the `wait_for` timer; the constant is read at call
    time so tests (and deployments) can tighten it.
    """
    return await asyncio.wait_for(
        _run_scan_off_loop(lambda: scan_config(config, boundary=boundary, target=target)),
        timeout=SCAN_TIMEOUT_SECONDS,
    )


# ─── Definition writes: the CRUD / Forge / chat-tool fronts ───────────────


def _provenance(source: str, scan: dict | None, when: datetime) -> dict[str, Any]:
    """The uniform provenance stamp every stored definition carries.

    Records which producer wrote the row and the Warden verdict that gated the
    write -- so a row's validation history is readable off the row itself, the
    way Forge's `config["forge"]["scan"]` already reads. A caller-supplied
    verdict (Forge scans before it calls) is recorded as-is; the service ran
    the scan itself otherwise."""
    entry: dict[str, Any] = {"source": source, "timestamp": when.isoformat()}
    if scan is not None:
        # Carry the scan's OWN self-describing stamp forward (#288): the same
        # fields the HTTP scan routes return -- scanner identity/policy, the
        # target it walked, when the analysis completed, and how many values it
        # judged -- so a stored row's validation history is as self-describing
        # as the live result. A "clean" row can then always show the completed
        # analysis behind it (SECURITY.md's stored-definition claim); the
        # fallbacks keep a caller-supplied partial verdict honest rather than
        # inventing a field it never computed.
        scanner = scan.get("scanner", {"name": "warden", "policy_version": WARDEN_POLICY_VERSION})
        entry["scan"] = {
            "scanner": scanner,
            "boundary": scanner.get("boundary", "user_input"),
            "status": scan.get("status", "flagged" if scan.get("findings") else "clean"),
            "findings": list(scan.get("findings", [])),
            "target": scan.get("target", {"kind": "config", "id": None}),
            "scanned_at": scan.get("scanned_at", when.isoformat()),
            "scanned_values": scan.get("scanned_values", 0),
        }
    return entry


def _reject_if_flagged(scan: dict) -> None:
    if scan.get("findings"):
        raise AgentDefinitionRejected("; ".join(str(f) for f in scan["findings"]))


async def upsert_agent_definition(
    agent: Agent,
    *,
    source: str,
    scan: dict | None = None,
) -> Agent:
    """Store one Agent definition -- the only way a row enters the store.

    Scan before store, fail-closed: a flagged definition raises
    `AgentDefinitionRejected`, a scanner that cannot run raises
    `AgentScannerUnavailable`, and a scan budget that cannot be met raises
    `ScanBudgetExceeded` -- in all three cases nothing is stored. A caller
    that already scanned (Forge) may pass its verdict through; the service
    still refuses to record anything but a clean one. The stored row carries
    the provenance stamp either way, so a caller cannot forge one through
    `config`.
    """
    stored = await _scanned_definition(agent, source=source, scan=scan)
    stores.agents[stored.id] = stored
    return stored


async def insert_agent_definition_once(agent: Agent, *, source: str) -> Agent:
    """Store a definition only while its id is free; return the row holding it.

    The same scan-before-store gate as `upsert_agent_definition`, but a row
    that already holds the id -- including one another process wrote after
    this one loaded its roster -- is returned untouched rather than replaced.
    """
    stored = await _scanned_definition(agent, source=source, scan=None)
    stores.agents.put_if_absent(stored.id, stored)
    held: Agent = stores.agents[stored.id]
    return held


async def _scanned_definition(agent: Agent, *, source: str, scan: dict[str, Any] | None) -> Agent:
    t = datetime.now(UTC)
    if scan is None:
        try:
            scan = await scan_config(
                agent.model_dump(mode="json"),
                target={"kind": "agent_definition", "id": agent.id},
            )
        except ScanBudgetExceeded:
            raise
        except Exception as exc:
            logger.warning("agent store scan failed closed for %s: %s", agent.id, exc)
            raise AgentScannerUnavailable(
                "the security scan could not run; nothing was stored"
            ) from exc
    _reject_if_flagged(scan)
    config = dict(agent.config)
    config["provenance"] = _provenance(source, scan, t)
    return agent.model_copy(update={"config": config})


async def update_agent_definition(
    agent_id: str,
    updates: dict[str, Any],
    *,
    source: str,
) -> Agent:
    """Apply a patch to a stored definition through the same gate as a create.

    Raises `KeyError` when no such row exists; raises the same scan refusals
    `upsert_agent_definition` raises, judging the merged record -- an update
    is a new stored state, not a delta that escapes the scan.
    """
    existing = stores.agents.get(agent_id)
    if existing is None:
        raise KeyError(agent_id)
    merged = existing.model_copy(update=updates)
    return await upsert_agent_definition(merged, source=source)


def delete_agent_definition(agent_id: str) -> bool:
    """Remove one definition. Returns whether a row was actually removed."""
    return stores.agents.pop(agent_id, None) is not None


# ─── Stable ids ────────────────────────────────────────────────────────────


def agent_id_for(workspace_id: str, spawn_agent: str) -> str:
    """Deterministic, workspace-scoped agent id. Stable across
    re-materialization: creating/updating the same workspace's agents again
    overwrites the same records rather than piling up duplicates."""
    return f"{workspace_id}.{spawn_agent}"


def workspace_agent_id(workspace_id: str) -> str:
    """The Workspace Agent's stable id; a pure function of the Workspace id.

    Its own `workspace-agent:` namespace, so no other producer can mint it
    (#1037)."""
    return workspace_agent_principal_id(workspace_id)


def slugify_agent_name(text: str, *, limit: int = 32) -> str:
    """A readable, stable, id-safe slug for an agent name or description."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "agent"


def chat_agent_id(workspace_id: str | None, name: str) -> str:
    """The deterministic id a chat-created action gets.

    Workspace-scoped rows key exactly like materialized persona spawns --
    `agent_id_for` over the name the roster resolves (the spawn name, i.e.
    everything after the last dot), so the row is reachable by its own name
    through `resolve_agent`'s scoped-first lookup, and re-saving the same
    action in a workspace upserts that workspace's agent instead of piling up
    random-suffixed duplicates. Unscoped rows carry a `chat-` prefix so they
    can neither collide with a canonical roster name, a `forge-*` artifact,
    nor a demo `agent-N` row; they resolve by the id the tool returns."""
    name = str(name).strip()
    if workspace_id:
        return agent_id_for(workspace_id, name.rsplit(".", 1)[-1])
    return f"chat-{slugify_agent_name(name)}"


# ─── Persona materialization ───────────────────────────────────────────────


def materialize_workspace_agents(workspace_id: str, template: PersonaTemplate) -> list[Agent]:
    """Expand `template` and write one real Agent record per declared spawn
    into `stores.agents`, tagged with `workspace_id`. Returns the created
    records. A `kind: department` template (no spawns) materializes to an
    empty list -- nothing to do, not an error."""
    expanded = expand_persona(template)
    default_model = get_settings().chat_default_model
    now = datetime.now(UTC)
    agents: list[Agent] = []
    for expanded_agent in expanded.agents:
        recipe = expanded_agent.recipe
        spawn_agent = recipe.name.split(".", 1)[-1]
        aid = agent_id_for(workspace_id, spawn_agent)
        agent = Agent(
            id=aid,
            workspace_id=workspace_id,
            name=recipe.name,
            description=recipe.description,
            model=default_model,
            status="idle",
            capabilities=list(recipe.tools),
            skills=list(expanded_agent.skills),
            created_at=now,
            last_active=now,
        )
        stores.agents[aid] = agent
        agents.append(agent)
    return agents


def workspace_agents(workspace_id: str) -> list[Agent]:
    """Every agent materialized for this workspace."""
    return [a for a in stores.agents.values() if a.workspace_id == workspace_id]


def delete_workspace_agents(workspace_id: str) -> None:
    """Delete every materialized agent owned by ``workspace_id``.

    Called as a pre-delete lifecycle hook for the workspaces store so both the
    in-memory and persisted agent records disappear before their ownership
    record does. Iterating over a snapshot avoids mutating the store while its
    values view is live.
    """
    for agent in list(workspace_agents(workspace_id)):
        stores.agents.pop(agent.id, None)
    # The Workspace Agent's id is known without a cache hit: another process
    # may have materialized it after this one loaded its roster (#1037).
    stores.agents.discard(workspace_agent_id(workspace_id))


# ─── Canonical roster materialization (#840) ──────────────────────────────


def _is_manifest_row(agent: Agent) -> bool:
    """Whether this row was projected from the canonical roster by us."""
    provenance = agent.config.get("provenance") if isinstance(agent.config, dict) else None
    return agent.workspace_id is None and (
        isinstance(provenance, dict) and provenance.get("source") == MANIFEST_ROSTER_SOURCE
    )


def materialize_manifest_roster(
    roster: Mapping[str, Any] | None,
    *,
    dispatchable: bool = True,
) -> list[Agent]:
    """Project the canonical roster -- the agents maistro's factory builds
    from the shipped manifests -- into `stores.agents` as GLOBAL rows.

    Rows are keyed by the roster's own names (`workspace_id=None`, so they
    land in `pulse_roster`'s global tail and can never shadow a workspace's
    own agent, and can never collide with `{workspace}.{spawn}` keys or
    `forge-*` fingerprints). `capabilities` come from the identity's tools,
    exactly as persona materialization maps a spawn's tools, so the capability
    union `resolve_agent_task`/`pulse_roster` read keeps one contract.

    Idempotent, per boot: upserting again refreshes the projection-owned
    fields of an existing projection in place (keeping `created_at` and the
    row's counters) rather than duplicating it, and reaps projected rows the
    current roster no longer declares -- the store is SQLite-durable, so a
    stale name would otherwise outlive its manifest forever. Rows the roster
    does not declare but did not project (user-created rows) are never reaped.

    `dispatchable=False` marks the rows honestly as carrying no runtime that
    could execute them (no embedded maistro-core bridge) -- the same
    no-fabricated-success rule StubAgentPort encodes.
    """
    now = datetime.now(UTC)
    projected: list[Agent] = []
    for key, runtime_agent in (roster or {}).items():
        identity = getattr(runtime_agent, "identity", None)
        if identity is None:
            continue
        aid = str(getattr(identity, "name", "") or key)
        if not aid:
            continue
        existing = stores.agents.get(aid)
        base = existing if existing is not None and _is_manifest_row(existing) else None
        config = dict(base.config) if base is not None else {}
        config["dispatchable"] = bool(dispatchable)
        config["provenance"] = _provenance(MANIFEST_ROSTER_SOURCE, None, now)
        row = Agent(
            id=aid,
            workspace_id=None,
            name=aid,
            description=str(getattr(identity, "description", "") or ""),
            model=str(getattr(identity, "model", "") or "auto"),
            status=base.status if base is not None else "idle",
            capabilities=list(getattr(identity, "tools", ()) or ()),
            skills=list(getattr(identity, "skills", ()) or ()),
            current_mission=base.current_mission if base is not None else None,
            tasks_completed=base.tasks_completed if base is not None else 0,
            avg_response_time_ms=base.avg_response_time_ms if base is not None else 0.0,
            last_active=base.last_active if base is not None else now,
            created_at=base.created_at if base is not None else now,
            config=config,
        )
        stores.agents[aid] = row
        projected.append(row)

    kept = {row.id for row in projected}
    reaped = 0
    for agent in list(stores.agents.values()):
        if agent.workspace_id is None and _is_manifest_row(agent) and agent.id not in kept:
            stores.agents.pop(agent.id, None)
            reaped += 1
    if projected or reaped:
        logger.info(
            "manifest roster materialized rows=%d reaped=%d dispatchable=%s",
            len(projected),
            reaped,
            dispatchable,
        )
    return projected


async def materialize_boot_roster(settings: Any, agent_port: Any) -> list[Agent] | None:
    """Boot projection of the canonical roster, or None where it does not run.

    Runs on EVERY boot in non-demo, non-POC modes -- not only when the store
    happens to be empty: the store is durable, so the when-empty branch alone
    would silently skip both re-materialization and stale-row reap after the
    first boot. Demo and PM-POC modes keep exactly the seeding they had.

    The roster comes from the bridge's container when one exists; without a
    bridge it is built the same way the bridge builds it (fail-closed:
    `require_agents=True`), and rows are stamped `dispatchable=False` because
    there is no runtime behind them. A roster that cannot be built at all
    produces NO rows and a loud boot error -- never the fabricated demo rows
    as a side effect.
    """
    from settings_defaults import is_pm_poc_mode

    if getattr(settings, "hive_mode", "production") == "demo" or is_pm_poc_mode():
        return None

    container = getattr(agent_port, "container", None)
    if container is not None and getattr(container, "agents", None):
        return materialize_manifest_roster(container.agents, dispatchable=True)

    from adapters.maistro_core import build_canonical_roster

    try:
        roster = await build_canonical_roster(settings)
    except Exception as exc:
        logger.error(
            "AGENT ROSTER NOT MATERIALIZED: the canonical roster could not be built "
            "from %s (%s: %s). stores.agents carries no manifest roster; the fabricated "
            "demo roster is demo-mode-only and will not substitute for it.",
            settings.maistro_agents_dir,
            type(exc).__name__,
            exc,
        )
        return []
    return materialize_manifest_roster(roster, dispatchable=False)


# ─── Runtime materialization (#840 Slice 4) ───────────────────────────────


@dataclass(frozen=True)
class RuntimeSource:
    """The embedded runtime definitions materialize into, registered at boot.

    The bridge hands over what agent construction needs and nothing else: the
    wired Container (wiring deps + the `agents` dict to mutate), the LLM client
    the roster runs on, and the versioned PREAMBLE template the factory renders
    every soul behind. No registration at all is the stub deployment's honesty
    signal (StubAgentPort): definitions are stored and stamped
    non-dispatchable, never faked into a runtime that does not exist.
    """

    container: Any
    llm: Any
    preamble: str


_runtime_source: RuntimeSource | None = None


def register_runtime_source(*, container: Any, llm: Any, preamble: str) -> None:
    """Register the embedded runtime `materialize_runtime` materializes into.

    Called by the bridge once its container is wired (boot); re-registration
    replaces, so an engine restart re-points the seam at the runtime it now
    owns. The registration seam (rather than each caller reaching into the
    engine) keeps this module importable without the adapters and lets tests
    register a container-shaped fake.
    """
    global _runtime_source
    _runtime_source = RuntimeSource(container=container, llm=llm, preamble=preamble)


def reset_runtime_source() -> None:
    """Forget the registered runtime.

    Test isolation, and since #1181 the engine-start unwind: a boot that
    fails after the bridge registered the runtime must not leave the
    materialization seam pointing at a container nothing published.
    """
    global _runtime_source
    _runtime_source = None


def _record_dispatchability(defn: Agent, *, dispatchable: bool) -> Agent:
    """Stamp `config["dispatchable"]` on the stored row and return it.

    The stamp is the row's honest claim about whether a runtime stands behind
    it in THIS process -- the same stamp the manifest roster's boot
    materialization writes. Rows resolve as roster members either way;
    `resolve_agent_task`/`pulse_roster` semantics are unchanged.
    """
    config = dict(defn.config)
    config["dispatchable"] = bool(dispatchable)
    stored = defn.model_copy(update={"config": config})
    stores.agents[stored.id] = stored
    return stored


async def _build_runtime_agent(defn: Agent, source: RuntimeSource) -> Any:
    """Construct the real maistro Agent one stored definition describes.

    The identity carries what the row durably declares: name, description,
    model, tools from the declared capabilities, and the reasoning strategy
    from `config["strategy"]` (the forge contract; chat rows carry none and
    get `direct`). The soul prompt is upserted under the factory's own name
    (`agent.<name>.soul`) with the PREAMBLE rendered in front of it, so a
    materialized agent stands behind the same versioned safety context the
    manifest roster was seeded with. Construction goes through the factory's
    single path (`instantiate_agent`) -- strategy registry and tool-executor
    wiring rule included -- not a second one that drifts.
    """
    from maistro.agents.factory import _render_preamble, instantiate_agent
    from maistro.types.agent import AgentIdentity
    from services.tool_binding import binding_prompt_fragment, binding_tools_override

    config = defn.config if isinstance(defn.config, dict) else {}
    name = defn.name
    spawn = name.rsplit(".", 1)[-1]
    # #2276: Workspace sticky bindings win at runtime construction — the same
    # authority `agent_invocation` consults — so UI/API-saved bindings hit one
    # dispatch path without rematerializing the durable row.
    override = binding_tools_override(defn.workspace_id, spawn)
    tools = tuple(override) if override is not None else tuple(defn.capabilities or ())
    identity = AgentIdentity(
        name=name,
        description=defn.description or "",
        soul_prompt_name=f"agent.{name}.soul",
        model=defn.model or "auto",
        tools=tools,
        reasoning_strategy=str(config.get("strategy") or "direct"),
    )
    fragment = binding_prompt_fragment(defn.workspace_id, spawn)
    soul_body = str(config.get("soul") or identity.description)
    if fragment:
        soul_body = f"{soul_body}\n\n{fragment}"
    full_soul = (
        _render_preamble(
            source.preamble,
            {
                "name": name,
                "description": identity.description,
                "capabilities": ", ".join(identity.tools),
            },
        )
        + soul_body
    )
    container = source.container
    await container.prompt_manager.upsert(
        identity.soul_prompt_name,
        full_soul,
        label="production",
    )
    from maistro.capabilities.model_chat import GovernedLLMClient

    llm = source.llm
    # Later-materialized Agents retain definition-Workspace restriction while
    # sharing the bridge's one AdmittedModelCalls helper with the boot roster.
    if isinstance(llm, GovernedLLMClient):
        llm = GovernedLLMClient(llm._calls, workspace_id=defn.workspace_id)
    return instantiate_agent(
        identity,
        agent_resolver=container.agents.get,
        llm=llm,
        context_builder=container.context_builder,
        prompt_manager=container.prompt_manager,
        warden=container.warden,
        sentinel=container.sentinel,
        learning_store=container.learning_store,
        context_assembly_policy=container.context_assembly_policy,
        learning_extractor=container.learning_extractor,
        outcome_store=container.outcome_store,
        session_store=container.session_store,
        quota_tracker=container.quota_tracker,
        tracer=None,
    )


async def materialize_runtime(defn: Agent) -> Agent:
    """Give a stored definition its runtime half: a real Agent in the bridge
    container's wired `agents` map. Returns the (re-stamped) stored row.

    The Forge route and the chat-tool creators call this right after a
    successful `upsert_agent_definition`, so a definition that enters the
    product roster also enters the runtime the conduit actually dispatches --
    "loadable agent artifacts" made literal. The map is MUTATED in place
    (keyed by the agent's own name, like the manifest roster); it is never
    rebound -- `create_container` handed `_wire_hierarchy` this same dict
    object, and the hierarchy closure captures the object, not its contents.

    Two honest failure shapes, both fail-closed:

    - No registered runtime (StubAgentPort deployments): no Agent is
      fabricated; the row is stamped `config["dispatchable"] = False` and
      stays a plain roster member.
    - A runtime exists but THIS definition cannot become one (e.g. a strategy
      that needs sub-agents none of which it declares): construction raises
      before anything is wired; the row is stamped non-dispatchable and the
      reason logged loudly. Narrow by design -- a dispatchable agent is never
      fabricated out of a definition the runtime refused.
    """
    source = _runtime_source
    if source is None:
        logger.info(
            "definition %s stored without a runtime; stamped non-dispatchable",
            defn.id,
        )
        return _record_dispatchability(defn, dispatchable=False)
    try:
        agent = await _build_runtime_agent(defn, source)
    except Exception as exc:
        logger.error(
            "RUNTIME MATERIALIZATION FAILED for %s (%s: %s); the definition stays "
            "stored as a roster member and is stamped non-dispatchable -- no "
            "dispatchable agent is fabricated",
            defn.id,
            type(exc).__name__,
            exc,
        )
        return _record_dispatchability(defn, dispatchable=False)
    container = source.container
    # Mutate the dict the container wired; never rebind the attribute (the
    # Slice 1 contract, pinned by the bridge tests and the write-path gate).
    container.agents[agent.identity.name] = agent
    return _record_dispatchability(defn, dispatchable=True)


# Register once when the workspace routes import this module. Keeping the
# cascade at the store lifecycle boundary means future non-HTTP deletion paths
# cannot accidentally recreate permanent orphan agents.
register_pop_hook("workspaces", delete_workspace_agents)
