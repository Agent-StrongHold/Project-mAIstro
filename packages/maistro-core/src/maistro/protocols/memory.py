"""Memory protocols: learnings, episodic, extraction, outcomes, sessions, audit."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from maistro.constants import THUMB_LIMIT, THUMB_WINDOW_DAYS
from maistro.types.memory import CONTRADICT_DELTA, REINFORCE_DELTA

if TYPE_CHECKING:
    from datetime import datetime

    from maistro.memory.learnings.lifecycle import StageTransition
    from maistro.memory.scopes import MemoryAccess
    from maistro.memory.user_model.types import UserModelFact
    from maistro.persistence.audit_pages import AuditPage
    from maistro.types.memory import (
        DecaySweep,
        EpisodicMemory,
        Learning,
        LearningStage,
        Outcome,
        SkillMutation,
    )
    from maistro.types.security import AuditEntry


@runtime_checkable
class LearningStore(Protocol):
    """Self-improving memory from tool call patterns."""

    async def store(self, learning: Learning) -> int:
        """Store a learning, dedup against existing. Returns learning ID."""
        ...

    async def find_relevant(
        self,
        user_text: str,
        *,
        agent_id: str | None = None,
        user_id: str | None = None,
        team_id: str | None = None,
        org_id: str = "",
        max_results: int = 10,
    ) -> list[Learning]:
        """Find learnings relevant to the user's message."""
        ...

    async def mark_used(self, learning_ids: list[int]) -> None:
        """Increment hit_count for used learnings."""
        ...

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[Learning]:
        """Return the learnings one Run produced.

        The read that makes producer provenance worth recording. A learning is a
        correction the system applies to future work, so when one turns out to
        be wrong the first question is which execution taught it -- and until
        #709 nothing could answer it. Scoped like every other read here: an
        `org_id` filters, and a blank one matches only rows that have none.
        """
        ...

    async def mark_outcome(
        self, learning_ids: list[int], success: bool, *, org_id: str = ""
    ) -> None:
        """Record whether each injected learning was followed by a successful request."""
        ...

    async def check_auto_promotions(
        self,
        threshold: int = 5,
        *,
        org_id: str = "",
        min_confidence: float = 0.5,
    ) -> list[Learning]:
        """Promote learnings that have been hit enough times *and* carry evidence.

        `min_confidence` mirrors `evidence.DEFAULT_MIN_PROMOTION_CONFIDENCE` as a
        plain default rather than an import so the protocol stays
        dependency-free; the stores and promoter share the real constant.
        """
        ...

    async def promote_learning(
        self,
        learning_id: int,
        *,
        org_id: str = "",
        validated_by: str = "",
        evaluator_version: str = "",
        validated_at: datetime | None = None,
        validation_run_ids: Sequence[str] = (),
        validation_content_hash: str = "",
    ) -> Learning | None:
        """Promote exactly one active learning, recording validation provenance.

        The per-candidate promotion seam the Gauntlet path needs (M4-B2): an
        independent validator decides per candidate, so the store must be able
        to promote one learning with the exact evaluation Runs, evaluator
        version and frozen-content hash that justified it. Only an `active`,
        in-scope row flips; anything else returns None untouched.
        """
        ...

    async def get_promoted(
        self,
        task_type: str | None = None,
        *,
        org_id: str = "",
        team_id: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
    ) -> list[Learning]:
        """Get promoted learnings for system prompt injection within scope."""
        ...

    async def list_all(self, org_id: str = "", limit: int = 200) -> list[Learning]:
        """List learnings for an org (candidate enumeration for promotion/admin)."""
        ...

    async def advance_stage(
        self,
        learning_id: int,
        *,
        to_stage: LearningStage,
        actor: str,
        reason: str = "",
        org_id: str = "",
    ) -> Learning:
        """Move a learning one rung up the knowledge ladder (ADR-103).

        Forward-only, single-step, actor-attributed; the transition is
        persisted together with its audit row. Raises the shared transition
        error on an illegal move instead of half-applying it.

        ADR-057: implementations gate the move as a write at the store
        boundary — `actor` credits the move in the ledger, the ADR-057
        principal (default agent) decides whether it may happen at all.
        """
        ...

    async def stage_history(self, learning_id: int, *, org_id: str = "") -> list[StageTransition]:
        """The durable audit trail of one learning's ladder transitions."""
        ...


@runtime_checkable
class LearningLifecycleStore(LearningStore, Protocol):
    """A learning store that runs the M4-B lifecycle on its rows (#117/#120).

    Split from :class:`LearningStore` so a plain store stays a valid one: the
    lifecycle methods are the validated/repertoire machinery, and a backend
    that has not grown them is still a functioning learning store, not a
    broken one.
    """

    async def get(self, learning_id: int, *, org_id: str = "") -> Learning | None:
        """Point read by id, or None. Blank ``org_id`` means no org filter."""
        ...

    async def reinforce(
        self, learning_id: int, delta: float = REINFORCE_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """A later Run confirmed the learning; confidence rises, never past 1."""
        ...

    async def contradict(
        self, learning_id: int, delta: float = CONTRADICT_DELTA, *, org_id: str = ""
    ) -> Learning | None:
        """A later Run showed the learning wrong; confidence falls to its floor."""
        ...

    async def supersede(self, old_id: int, replacement: Learning, *, org_id: str = "") -> int:
        """Retire the old row in favour of the stored replacement; both survive.

        Raises ``KeyError`` when the old id is not in scope: a silent no-op
        would leave both rows active and the lineage unrecorded.

        ADR-057: implementations gate superseding as a write at the store
        boundary — a denied call retires nothing and stores nothing.
        """
        ...

    async def apply_decay(
        self,
        *,
        now: datetime | None = None,
        half_life_days: float | None = None,
    ) -> int:
        """One time-decay sweep over live rows; returns how many moved."""
        ...

    async def consolidate(
        self,
        *,
        org_id: str = "",
        tool_name: str | None = None,
    ) -> list[Learning]:
        """Merge near-duplicate active rows, folding their evidence; returns survivors.

        ADR-057: implementations gate consolidation as a write at the store
        boundary — consolidation retires rows.
        """
        ...


@runtime_checkable
class IneffectiveLearningSource(Protocol):
    """Names learnings whose failures outnumber successes (M4-B #121).

    The read that turns losses into retained anti-pattern knowledge. Read-only
    by contract: converting what it names into anti-patterns is the caller's
    decision, so a store can never silently rewrite its rows' epistemics.
    """

    async def list_ineffective(self, min_uses: int) -> list[Learning]:
        """Learnings with at least ``min_uses`` recorded outcomes and more failures."""
        ...


@runtime_checkable
class AntiPatternSink(Protocol):
    """Durably records a caller-decided anti-pattern reclassification (#121).

    The write half of :class:`IneffectiveLearningSource`. The decision stays
    with the caller; what this adds is durability for backends whose reads
    return detached row copies -- without it, a reclassification the promoter
    made on a copy would evaporate with the copy and the next process would
    re-learn the anti-pattern by re-buying the failure.
    """

    async def mark_anti_pattern(
        self, learning_id: int, confidence_floor: float, *, org_id: str = ""
    ) -> bool:
        """Reclassify one row as ``anti_pattern`` at least at the floor.

        Org is an exact boundary, like every other scoped write. Returns
        whether a row in scope was updated.
        """
        ...


@runtime_checkable
class LearningExtractor(Protocol):
    """Extracts learnings from tool call histories. Pure function, no I/O."""

    def extract_corrections(
        self,
        user_text: str,
        tool_history: list[dict[str, Any]],
    ) -> list[Learning]:
        """Extract fail→succeed correction patterns."""
        ...

    def extract_positive_patterns(
        self,
        user_text: str,
        tool_history: list[dict[str, Any]],
    ) -> list[Learning]:
        """Extract first-try success patterns on ambiguous queries."""
        ...


@runtime_checkable
class EpisodicStore(Protocol):
    """7-tier episodic memory with weight-bounded tiers.

    W1 (#3231, spec §4.2/§4.3): reads answer one resolved
    :class:`~maistro.memory.scopes.MemoryAccess` -- owner AND scope, never
    widened. A caller with no access context gets ``[]``; there is no
    unscoped read. Writes without an authoritative ``agent_id`` owner are
    refused at the store boundary (AC-52).
    """

    async def store(self, memory: EpisodicMemory) -> str:
        """Store a memory. Returns memory_id.

        A memory with a blank ``agent_id`` is refused
        (:class:`~maistro.types.memory.MemoryOwnerRequired`), never assigned
        an owner by guesswork (AC-52).
        """
        ...

    async def retrieve(
        self,
        query: str,
        *,
        access: MemoryAccess | None = None,
        limit: int = 5,
    ) -> list[EpisodicMemory]:
        """Retrieve the memories inside `access`, ranked against `query`.

        Scope runs before ranking (§4.2), so relevance cannot expand access
        (AC-28); an absent or unresolved access context retrieves nothing.
        """
        ...

    async def reinforce(self, memory_id: str, delta: float = REINFORCE_DELTA) -> None:
        """Reinforce a memory (increase weight, clamped to tier ceiling)."""
        ...

    async def list_by_scope(
        self,
        *,
        access: MemoryAccess | None = None,
        min_weight: float = 0.0,
        limit: int = 50,
    ) -> list[EpisodicMemory]:
        """The memories inside `access` at or above min_weight, no content
        matching -- what a reranker wants.

        The access context composes owner AND scope (§4.3): the owning
        agent's global memory, the system namespace, and project-scoped
        memory under the same project id. An absent or unresolved context
        returns nothing -- there is no unscoped read and no identity-less
        widening (#622's axis list is superseded by the ownership model).
        """
        ...

    async def list_owned(
        self, agent_id: str, *, min_weight: float = 0.0, limit: int = 1000
    ) -> list[EpisodicMemory]:
        """Every live memory this agent owns, across all of its scopes.

        The owner-wide read — the retrieval-side twin of ``claim_unowned``
        — and the one legitimate way to read an agent's *whole* memory set:
        its global rows plus every project's. Authorization is by ownership
        (the caller names the owner), not by an access context, because this
        is a derived-artifact hydration source (spec §4.4: a working-memory
        projection carries its owner and is filled from what the owner may
        read), not a retrieval. Per-read scope still applies on top: what a
        *recall* may surface is decided by ``matches_scope`` against the
        caller's access, never by this set. A blank agent id returns nothing.
        """
        ...

    async def claim_unowned(
        self, agent_id: str, *, project_id: str | None = None, limit: int = 1000
    ) -> int:
        """Maintenance: give unowned rows an authoritative owner.

        The row-level answer to migration 084's "rows with neither user nor
        agent are left NULL": a maintenance caller claims them. Authorization
        is the caller's responsibility. Returns how many rows were claimed.
        """
        ...

    async def delete_contributions(self, principal_id: str) -> int:
        """Remove one principal's attribution from every row citing them.

        The §4.5 data-subject path: contributions gone, records intact.
        Returns how many rows were touched.
        """
        ...

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[EpisodicMemory]:
        """The memories this Run stored, newest first (#64).

        The same contract `LearningStore.produced_by` set (#709): a blank
        `run_id` returns nothing rather than every unattributed memory, and the
        read is org-scoped so the producer's name cannot widen visibility.
        """
        ...


@runtime_checkable
class DecayableEpisodicStore(Protocol):
    """An :class:`EpisodicStore` that can apply periodic decay to itself.

    Split out from ``EpisodicStore`` so a store that cannot sweep (e.g. a
    read-only or remote projection) stays a valid ``EpisodicStore`` and the
    decay driver reports "no decayable store" loudly instead of crashing.
    """

    async def apply_decay(self, *, now: datetime | None = None) -> DecaySweep:
        """Apply one pass of time-based decay to every live memory.

        Returns what the sweep touched, so a driver can report it (SPEC-080126-9e42).
        """
        ...


@runtime_checkable
class OutcomeStore(Protocol):
    """Tracks request outcomes for task completion rate and experience-augmented prompts."""

    async def record(self, outcome: Outcome) -> int:
        """Record an outcome. Returns outcome ID."""
        ...

    async def get_task_completion_rate(
        self,
        task_type: str = "",
        days: int = 7,
        org_id: str = "",
        project_id: str = "",
    ) -> dict[str, Any]:
        """Get completion rate stats within the optional org/project scope."""
        ...

    async def get_experience_context(
        self,
        task_type: str,
        tool_name: str = "",
        limit: int = 5,
        org_id: str = "",
        project_id: str = "",
    ) -> str:
        """Get recent failure patterns as a prompt section for experience-augmented context."""
        ...

    async def get_usage_breakdown(
        self,
        group_by: str = "user_id",
        days: int = 7,
        org_id: str = "",
        project_id: str = "",
    ) -> list[dict[str, Any]]:
        """Aggregate token usage within the optional org/project scope."""
        ...

    async def get_daily_timeseries(
        self,
        group_by: str = "",
        days: int = 7,
        org_id: str = "",
        project_id: str = "",
    ) -> list[dict[str, Any]]:
        """Daily token usage timeseries within the optional org/project scope."""
        ...

    async def list_outcomes(
        self,
        task_type: str = "",
        days: int = 7,
        limit: int = 50,
        org_id: str = "",
        project_id: str = "",
    ) -> list[Outcome]:
        """List recent outcomes within the optional org/project scope."""
        ...

    async def list_thumbs(
        self,
        *,
        dag_id: str = "",
        days: int = THUMB_WINDOW_DAYS,
        limit: int = THUMB_LIMIT,
        org_id: str = "",
        project_id: str = "",
    ) -> list[Outcome]:
        """Outcomes carrying a thumb, most recent first.

        The optimizer's user-satisfaction signal. It exists as a protocol
        method because the only reader used to be
        `getattr(store, "_outcomes", [])` -- a private list that
        `InMemoryOutcomeStore` has and the two durable stores do not, so
        wiring a durable store would have emptied the signal and raised
        nothing (#696).

        `dag_id` scoping keeps the reader's original rule: a thumb whose own
        `dag_id` is empty matches every DAG. Those are thumbs recorded before
        the attribution wire existed, and dropping them would discard real
        user feedback to tidy a filter.
        """
        ...


@runtime_checkable
class SkillMutationStore(Protocol):
    """Tracks skill mutations triggered by promoted learnings."""

    async def record(self, mutation: SkillMutation) -> int:
        """Record a skill mutation. Returns mutation ID."""
        ...

    async def list_mutations(self, limit: int = 50) -> list[SkillMutation]:
        """List recent mutations."""
        ...


@runtime_checkable
class RCAExtractor(Protocol):
    """Generates root cause analysis when tool loops exhaust max rounds."""

    async def extract_rca(
        self,
        user_text: str,
        tool_history: list[dict[str, Any]],
    ) -> Learning | None:
        """Diagnose why the tool loop failed. Returns a learning or None."""
        ...


@runtime_checkable
class SessionStore(Protocol):
    """Conversation history storage, owned by the principal that created it.

    Every method takes optional keywords ``owner_id`` and ``workspace_id`` —
    the authenticated principal's ``user_id`` and the Workspace the turn runs
    in (empty for an anonymous caller / no Workspace). A session is bound to
    that pair on first write and never re-bound: reads filter on the owner
    so a foreign session id answers exactly like a missing one (the read is
    never an existence oracle), and a later append under a different owner is
    refused with ``SessionNotOwned`` rather than silently attaching a
    stranger's history to someone else's conversation. Until this contract
    landed, ``get_history(session_id)`` took no caller at all and a client-
    supplied id injected any user's retained messages into the caller's turn.
    """

    async def get_history(
        self,
        session_id: str,
        max_messages: int | None = None,
        ttl_seconds: int | None = None,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Retrieve conversation history, pruning expired messages.

        With ``owner_id`` the read is scoped to that owner; a session the owner
        did not create returns ``[]``.
        """
        ...

    async def transcript(
        self,
        session_id: str,
        ttl_seconds: int | None = None,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Return every retained message, oldest first.

        Not clipped to the model-context ``max_messages`` window: retention
        is the TTL alone. Search/aggregation callers (ADR-048) read this
        rather than the bounded context history. ``owner_id`` scopes as on
        :meth:`get_history`.
        """
        ...

    async def append_messages(
        self,
        session_id: str,
        messages: list[dict[str, str]],
        turn_id: str | None = None,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> None:
        """Append messages to session history, at most once per turn identity.

        `turn_id` names the turn the batch belongs to (ADR-083026-5fab). It is
        opaque to the store, and a batch appended under an identity already
        recorded for the session is a retry: nothing is written, nothing is
        raised. Omitting it leaves the append unchanged, which is what every
        caller that does not know it is retrying should do.

        ``owner_id``/``workspace_id`` bind the session on its first write. A
        subsequent append naming a different pair raises ``SessionNotOwned``:
        the session already belongs to someone, and a client-supplied id must
        not become a way to write into their history either.
        """
        ...

    async def produced_runs(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> list[str]:
        """The canonical Runs that produced this session's turns, oldest first.

        The session-to-Run direction, which until ADR-083026-56ee existed only
        as a coincidence of one call site passing a Run id as an opaque turn
        identity. Distinct, and never blank: a turn appended with no execution
        in scope contributes nothing rather than an empty name.
        """
        ...

    async def delete_session(
        self,
        session_id: str,
        *,
        owner_id: str | None = None,
        workspace_id: str | None = None,
    ) -> None:
        """Delete a session. With the owner pair, a foreign session is a no-op
        (the caller learns nothing about whether it exists)."""
        ...


@runtime_checkable
class ContextAssemblyPolicy(Protocol):
    """Assembles Level-1 storage types into Layer 0-4 LLM-prompt text (ADR-091)."""

    async def layer0(self, project_id: str) -> str:
        """Pinned project constraints text. Always included; drives KV cache key."""
        ...

    async def layer1(
        self,
        run_id: str,
        agent_id: str,
        session_id: str,
        query: str = "",
        budget_tokens: int | None = None,
        *,
        project_id: str = "",
    ) -> str:
        """Active task context: high-confidence episodic memories scoped to this agent.

        `query` and `budget_tokens` were added by #622. Without a query no
        implementation of this protocol can rank by relevance, so "high
        confidence" could only ever mean "above a weight floor, in store order";
        without the budget here, packing happens on joined text, where a whole
        memory is no longer a unit and ADR-091's always-include band cannot be
        honoured. Both default so an existing caller keeps its behaviour: no
        query means no ranking, and no budget means unbounded, not zero.

        A nonempty `project_id` restricts recall to memories attributed to
        that Project, so one agent id serving several Workspaces does not carry
        memories between them (#1047). An empty string keeps agent-wide recall;
        nonempty values, including whitespace, are exact filters.
        """
        ...

    async def layer2(self, session_id: str, budget_tokens: int) -> str:
        """Compressed conversation history (SPEC-189 rolling window)."""
        ...

    async def layer3(
        self,
        project_id: str,
        n: int = 20,
        budget_tokens: int | None = None,
        org_id: str = "",
    ) -> str:
        """Project changelog, scoped to the caller's org and project."""
        ...

    async def layer4(self, project_id: str) -> str:
        """Knowledge graph context. Returns '' until implemented."""
        ...

    async def assemble(
        self,
        project_id: str,
        run_id: str,
        agent_id: str,
        session_id: str,
        budget_tokens: int,
        query: str = "",
        org_id: str = "",
    ) -> str:
        """Concatenate layers 0-4 in order, respecting budget_tokens total."""
        ...


@runtime_checkable
class AuditLog(Protocol):
    """Immutable audit log for boundary crossings."""

    async def get_page(
        self,
        *,
        org_id: str = "",
        user_id: str | None = None,
        boundary: str | None = None,
        denied: bool | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> AuditPage:
        """Exact-scope keyset page, ordered by timestamp and immutable row ID."""
        ...

    async def log(self, entry: AuditEntry) -> None:
        """Record an audit entry."""
        ...

    async def get_entries(
        self,
        *,
        user_id: str | None = None,
        agent_id: str | None = None,
        org_id: str = "",
        limit: int = 100,
    ) -> list[AuditEntry]:
        """Retrieve audit entries with optional filtering."""
        ...


@runtime_checkable
class UserModelStore(Protocol):
    """Durable, owner-keyed lineages of UserModelFact revisions (#1047).

    Facts are never decayed or updated in place: every change appends a
    revision, and a tombstoned lineage can never be written again.
    """

    async def append_revision(self, fact: UserModelFact) -> UserModelFact:
        """Append the next revision; it must directly follow the current one."""
        ...

    async def current(self, lineage_or_fact_key: str) -> UserModelFact | None:
        """The latest revision of a lineage, found by its id or any statement key it held."""
        ...

    async def history(self, lineage_id: str) -> list[UserModelFact]:
        """Every retained revision of a lineage, oldest first."""
        ...

    async def list_for_user(self, owner_user_id: str) -> list[UserModelFact]:
        """Current revisions of one owner's live lineages; never another owner's."""
        ...

    async def tombstone(
        self, lineage_id: str, *, acting_user_id: str, reason: str
    ) -> UserModelFact:
        """Delete a lineage's content for good, keeping who deleted it and why."""
        ...

    async def is_tombstoned(self, lineage_or_fact_key: str) -> bool:
        """Whether the lineage (by id or any statement key it held) was tombstoned."""
        ...
