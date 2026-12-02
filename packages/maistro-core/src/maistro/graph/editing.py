"""The canonical Graph editing tool (M4 #783).

The root Agent modifies Graphs through this module — one versioned Graph
authority, one mutation boundary — never through privileged hidden mutation.
Three modes share the same boundary:

* **direct** — bounded explicit Node/edge/config edits;
* **evolve** — evolutionary candidate generation/evaluation, where a pluggable
  producer proposes candidates and a pluggable objective scores them;
* **hill-climb** — iterative local improvement from measured evidence.

Every *accepted* mutation appends a new immutable
:class:`GraphVersion` to the store for future eligible work; historical Runs
are untouched because they never pointed here — :class:`maistro.runs.model.GraphSnapshot`
captured their exact definition at admission. A rejected candidate mints
nothing: candidates are proposals, not versions.

Two scopes keep tactical adaptation from leaking into production behavior:

* ``GOAL`` — a Goal-local tactical edit, recorded with its ``goal_id``. It is
  never resolvable as reusable workspace material (see
  :meth:`GraphVersionStore.current_reusable`).
* ``WORKSPACE`` — a workspace-local reusable definition. This is still *not*
  promotion: durable harness behavior that must hold beyond this Workspace
  flows through the governed candidate/evaluation/promotion door (#21/#116)
  via :meth:`GraphEditor.to_promotion_candidate`, and the PromotionContract's
  own fences (independent evidence, no self-approval) decide it from there.

Authorization never expands implicitly: a Node edit that introduces a
capability binding outside the caller-supplied authorized set is refused
(:class:`ImplicitAuthorizationExpansion`). The envelope above this module
(``maistro.agents.self_edit``) decides which domains are open; this module
decides what a mutation *is*.

This module contains no scheduler, reconciler, or second Run system. It is a
tool the #804 root Agent (or a human editor) calls; physical work remains
canonical ``Goal -> Graph -> Run -> NodeRun -> Attempt``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from maistro.graph.definitions import Graph

if TYPE_CHECKING:  # pragma: no cover - typing only
    from maistro.governance.promotion import CandidateChange


#: Hard bound on explicit ops in one direct edit request. An unbounded op list
#: is not an "explicit edit", it is a rewrite of the Graph wearing an edit's
#: clothes; the bound keeps direct mode bounded by construction.
MAX_DIRECT_OPS = 32


class GraphEditMode(StrEnum):
    """How a mutation was produced. Recorded on the version it minted."""

    DIRECT = "direct"
    EVOLVE = "evolve"
    HILL_CLIMB = "hill_climb"


class GraphEditScope(StrEnum):
    """Who a minted version is eligible for.

    ``GOAL`` versions are tactical: they exist so one Goal's current work can
    adapt its Graph, and they resolve for nothing else. ``WORKSPACE`` versions
    are reusable inside their Workspace. Neither is production promotion —
    that door is #116's, reached through :meth:`GraphEditor.to_promotion_candidate`.
    """

    GOAL = "goal"
    WORKSPACE = "workspace"


class GraphEditError(ValueError):
    """A mutation was refused before anything was minted."""


class GraphEditRefused(GraphEditError):
    """The request violated a boundary of the mode or scope it named."""


class NoOpEdit(GraphEditRefused):
    """The edit produced content identical to the incumbent — nothing to mint."""


class ImplicitAuthorizationExpansion(GraphEditRefused):
    """An edit introduced capability bindings outside the authorized set.

    Self-edit never widens what the caller was authorized to use: bindings
    arrive as explicit caller-supplied facts, and an edit that reaches past
    them is refused here, not silently allowed.
    """


class UnknownVersion(GraphEditError):
    """No version under that graph/version identity."""


class MissingEvidence(GraphEditRefused):
    """Evolve/hill-climb produced no usable measurement.

    Missing measurements are pessimistic: an unevaluated candidate scores
    below every evaluated one and can never be selected over an incumbent,
    so an empty selection is this refusal, never a silent keep-old.
    """


# --- edit operations ----------------------------------------------------------


@dataclass(frozen=True)
class AddNode:
    """Append one Node definition to the Graph."""

    node: Any  # maistro.graph.definitions.Node


@dataclass(frozen=True)
class UpdateNode:
    """Merge a patch into one Node's mutable fields.

    ``parameters`` merges per-key; ``name`` replaces. Structural fields the
    definition owns (``node_type``, ``node_id``) are not patchable here — a
    different node_type is a different position, so remove and add instead.
    """

    node_id: str
    name: str | None = None
    parameters_patch: dict[str, Any] | None = None


@dataclass(frozen=True)
class RemoveNode:
    """Remove a Node and its incident edges, keeping the Graph valid."""

    node_id: str


@dataclass(frozen=True)
class AddEdge:
    """Append one directed Edge definition."""

    edge: Any  # maistro.graph.definitions.Edge


@dataclass(frozen=True)
class RemoveEdge:
    edge_id: str


@dataclass(frozen=True)
class SetGraphMetadata:
    """Set one Graph-local configuration key."""

    key: str
    value: Any


GraphEditOp = AddNode | UpdateNode | RemoveNode | AddEdge | RemoveEdge | SetGraphMetadata


def _add_node(draft: Graph, op: AddNode) -> None:
    if any(existing.node_id == op.node.node_id for existing in draft.nodes):
        raise GraphEditRefused(
            "direct", f"node {op.node.node_id!r} already exists in {draft.graph_id}"
        )
    draft.nodes.append(op.node.model_copy(deep=True))


def _update_node(draft: Graph, op: UpdateNode) -> None:
    target = next((n for n in draft.nodes if n.node_id == op.node_id), None)
    if target is None:
        raise GraphEditRefused(
            "direct", f"no node {op.node_id!r} in graph {draft.graph_id} to update"
        )
    if op.name is not None:
        target.name = op.name
    if op.parameters_patch:
        target.parameters.update(op.parameters_patch)


def _remove_node(draft: Graph, op: RemoveNode) -> None:
    """Drop the Node and its incident edges, keeping the Graph valid."""
    if not any(n.node_id == op.node_id for n in draft.nodes):
        raise GraphEditRefused(
            "direct", f"no node {op.node_id!r} in graph {draft.graph_id} to remove"
        )
    draft.nodes = [n for n in draft.nodes if n.node_id != op.node_id]
    draft.edges = [e for e in draft.edges if e.from_node != op.node_id and e.to_node != op.node_id]


def _apply_node_op(draft: Graph, op: AddNode | UpdateNode | RemoveNode) -> None:
    if isinstance(op, AddNode):
        _add_node(draft, op)
    elif isinstance(op, UpdateNode):
        _update_node(draft, op)
    elif isinstance(op, RemoveNode):
        _remove_node(draft, op)
    else:  # pragma: no cover - type narrowing exhausts the union
        raise GraphEditRefused("direct", f"unsupported node op {op!r}")


def _apply_edge_op(draft: Graph, op: AddEdge | RemoveEdge) -> None:
    if isinstance(op, AddEdge):
        if any(existing.edge_id == op.edge.edge_id for existing in draft.edges):
            raise GraphEditRefused(
                "direct", f"edge {op.edge.edge_id!r} already exists in {draft.graph_id}"
            )
        draft.edges.append(op.edge.model_copy(deep=True))
        return
    if not any(e.edge_id == op.edge_id for e in draft.edges):
        raise GraphEditRefused(
            "direct", f"no edge {op.edge_id!r} in graph {draft.graph_id} to remove"
        )
    draft.edges = [e for e in draft.edges if e.edge_id != op.edge_id]


def _apply_ops(base: Graph, ops: Sequence[GraphEditOp]) -> Graph:
    """Apply explicit ops to a deep copy of ``base``.

    Pure function over the definition: no store access, no admission. The
    resulting Graph is re-validated through construction, so a malformed op
    sequence fails validation rather than minting a broken version.
    """
    draft = base.model_copy(deep=True)
    for op in ops:
        if isinstance(op, (AddNode, UpdateNode, RemoveNode)):
            _apply_node_op(draft, op)
        elif isinstance(op, (AddEdge, RemoveEdge)):
            _apply_edge_op(draft, op)
        elif isinstance(op, SetGraphMetadata):
            draft.metadata[op.key] = op.value
        else:
            raise GraphEditRefused("direct", f"unsupported edit op {op!r}")
    # Re-validate through construction: list/dict mutations above do not
    # trigger pydantic validators, so referential integrity (edges naming
    # real nodes, unique ids) must be re-checked before anything can mint.
    return Graph.model_validate(draft.model_dump())


def _revalidated(graph: Graph) -> Graph:
    """Re-validate a produced candidate through construction.

    Direct mode already round-trips via ``_apply_ops``, but a search-mode
    producer can hand back a Graph it mutated in place (or built with
    ``model_copy(update=...)``), which bypasses pydantic validators.
    Revalidating before the candidate is scored or minted keeps a
    high-scoring malformed graph (duplicate node ids, dangling edges) out
    of the store, where it would break every later ``materialize()``.
    """
    return Graph.model_validate(graph.model_dump())


# --- versions -----------------------------------------------------------------


@dataclass(frozen=True)
class GraphVersion:
    """One immutable, content-addressed revision of a Graph.

    Identity is ``(graph_id, version)``; ``content_hash`` pins the exact
    definition. A version is never edited — a mutation appends the next one —
    so a hash pointing at a version always resolves to the bytes it named.
    """

    graph_id: str
    workspace_id: str
    project_id: str
    version: int
    content_hash: str
    definition_json: str
    scope: GraphEditScope
    mode: GraphEditMode
    author: str
    parent_version: int | None
    goal_id: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def materialize(self) -> Graph:
        return Graph.model_validate_json(self.definition_json)


@runtime_checkable
class GraphVersionStore(Protocol):
    """The one versioned Graph authority editors append to.

    Append-only by contract: the reference implementation refuses a version
    number that is not exactly ``current + 1`` (or the first ``1``), so
    history cannot be rewritten and two writers cannot silently fork a
    version line.
    """

    def append(self, version: GraphVersion) -> GraphVersion: ...

    def versions(self, graph_id: str) -> Sequence[GraphVersion]: ...

    def get(self, graph_id: str, version: int) -> GraphVersion: ...

    def current(self, graph_id: str) -> GraphVersion | None: ...

    def current_reusable(self, graph_id: str) -> GraphVersion | None:
        """The newest version eligible for reuse beyond one Goal.

        Goal-scoped tactical versions never resolve here — that is the
        structural guarantee that a tactical adaptation cannot silently
        become reusable production behavior.
        """
        ...


class InMemoryGraphVersionStore:
    """Reference append-only store. Production backends implement the Protocol."""

    def __init__(self) -> None:
        self._by_graph: dict[str, list[GraphVersion]] = {}

    def append(self, version: GraphVersion) -> GraphVersion:
        chain = self._by_graph.setdefault(version.graph_id, [])
        expected = len(chain) + 1
        if version.version != expected:
            raise GraphEditError(
                f"version {version.version} is not the next version of graph "
                f"{version.graph_id!r} (expected {expected}); history is append-only"
            )
        chain.append(version)
        return version

    def versions(self, graph_id: str) -> Sequence[GraphVersion]:
        return tuple(self._by_graph.get(graph_id, ()))

    def get(self, graph_id: str, version: int) -> GraphVersion:
        chain = self._by_graph.get(graph_id)
        if not chain or not (1 <= version <= len(chain)):
            raise UnknownVersion(f"no version {version} of graph {graph_id!r}")
        found = chain[version - 1]
        if found.version != version:  # pragma: no cover - append() enforces ordering
            raise UnknownVersion(f"no version {version} of graph {graph_id!r}")
        return found

    def current(self, graph_id: str) -> GraphVersion | None:
        chain = self._by_graph.get(graph_id)
        return chain[-1] if chain else None

    def current_reusable(self, graph_id: str) -> GraphVersion | None:
        for version in reversed(self._by_graph.get(graph_id, ())):
            if version.scope is GraphEditScope.WORKSPACE:
                return version
        return None


# --- candidate production and evaluation --------------------------------------


@dataclass(frozen=True)
class GraphCandidate:
    """A proposed Graph that is not a version until the editor commits it.

    Carries its own content hash so the commitment step can verify the
    candidate it evaluated is the candidate it mints.
    """

    graph: Graph
    origin: str = ""
    """What produced this candidate (operator/producer name), for provenance."""

    @property
    def content_hash(self) -> str:
        return self.graph.content_hash


# Real Callable aliases, not ``= Any`` placeholders: the core compatibility
# fitness gate (test_import_boundaries) refuses unreviewed public ``X = Any``
# aliases, and these types carry the actual protocol shape the modes rely on.
CandidateProducer = Callable[[Graph, int], Sequence[GraphCandidate]]
"""``(incumbent, n) -> candidates``: pluggable generation for evolve/hill-climb."""

Objective = Callable[[Graph], float]
"""``(graph) -> score``: pluggable evaluation. Higher is better."""


# --- the editor ----------------------------------------------------------------


@dataclass(frozen=True)
class GraphEditRequest:
    """One mutation request against one Graph.

    ``authorized_binding_ids`` is the caller's explicit authorization fact:
    the exact capability bindings this actor may reference. The editor
    refuses any edit that introduces a binding outside it, so self-edit can
    never widen authorization by sneaking a Node past a wider default. An
    empty set is a real fact (this actor may reference nothing), not a
    request to skip checking: only ``unrestricted_bindings=True`` lifts the
    fence, for the human-editor path that needs it explicitly.
    """

    graph_id: str
    workspace_id: str
    project_id: str
    author: str
    scope: GraphEditScope = GraphEditScope.WORKSPACE
    goal_id: str | None = None
    authorized_binding_ids: frozenset[str] = field(default_factory=frozenset)
    unrestricted_bindings: bool = False
    """Explicit opt-out from the binding fence (the human-editor path)."""

    def __post_init__(self) -> None:
        if not self.author.strip():
            raise ValueError("a Graph edit must name the path that authored it")
        if self.scope is GraphEditScope.GOAL and not self.goal_id:
            raise ValueError("a Goal-scoped edit must name its goal_id")
        if self.scope is GraphEditScope.WORKSPACE and self.goal_id:
            raise ValueError("a Workspace-scoped edit is not Goal-local; goal_id must be empty")


@dataclass(frozen=True)
class GraphEditOutcome:
    """What one accepted mutation produced (and what it improved, if measured)."""

    version: GraphVersion
    prior_version: int | None
    score_before: float | None = None
    score_after: float | None = None
    steps: int = 1
    """Accepted hill-climb steps this outcome covers (one, except hill-climb)."""


class GraphEditor:
    """The one mutation boundary over the versioned Graph authority.

    Instantiated with the store and (optionally) the producer/objective pair
    used by evolve and hill-climb modes. Holds no execution state and owns no
    scheduler: callers with a Goal call it, the resulting version is what the
    next admission picks up, and physical work stays ``Goal -> Graph -> Run
    -> NodeRun -> Attempt``.
    """

    def __init__(
        self,
        store: GraphVersionStore,
        *,
        candidate_producer: CandidateProducer | None = None,
        objective: Objective | None = None,
        max_direct_ops: int = MAX_DIRECT_OPS,
        max_hill_climb_steps: int = 8,
    ) -> None:
        self._store = store
        self._producer = candidate_producer
        self._objective = objective
        self._max_direct_ops = max_direct_ops
        self._max_hill_climb_steps = max_hill_climb_steps

    def expand_operation_bound(self, max_direct_ops: int) -> GraphEditor:
        """Raise this editor's per-edit direct-op bound; return self.

        The one legitimate caller is an install path that expands the *same*
        editor's depth (Turing's self-edit expansion), so the editor the
        root Agent already holds picks up the expanded bound without being
        replaced by a second one. The method can only ever raise a bound:
        an install must never silently tighten what the wiring already
        granted, so a value at or below the current bound is a no-op, not a
        change.
        """
        if max_direct_ops < 1:
            raise GraphEditError("an operation bound must be at least 1")
        if max_direct_ops > self._max_direct_ops:
            self._max_direct_ops = max_direct_ops
        return self

    # -- shared internals ------------------------------------------------------

    def _check_bindings(self, candidate: Graph, request: GraphEditRequest) -> None:
        # An empty authorized set is a real fact: this actor may reference no
        # bindings at all, so any binding the candidate introduces is outside
        # its authorization. Only unrestricted_bindings=True may bypass.
        if request.unrestricted_bindings:
            return
        for node in candidate.nodes:
            outside = [
                binding
                for binding in node.binding_ids
                if binding not in request.authorized_binding_ids
            ]
            if outside:
                raise ImplicitAuthorizationExpansion(
                    f"node {node.node_id!r} references capability bindings outside the "
                    f"authorized set: {', '.join(sorted(outside))}. Self-edit does not "
                    "expand authorization; widen the authorized set explicitly at the "
                    "authorization surface instead."
                )

    def _mint(
        self,
        request: GraphEditRequest,
        graph: Graph,
        *,
        mode: GraphEditMode,
        score_before: float | None,
        score_after: float | None,
        steps: int = 1,
    ) -> GraphEditOutcome:
        prior = self._store.current(request.graph_id)
        version = GraphVersion(
            graph_id=request.graph_id,
            workspace_id=request.workspace_id,
            project_id=request.project_id,
            version=(prior.version + 1) if prior else 1,
            content_hash=graph.content_hash,
            definition_json=graph.model_dump_json(),
            scope=request.scope,
            mode=mode,
            author=request.author,
            parent_version=prior.version if prior else None,
            goal_id=request.goal_id,
        )
        stored = self._store.append(version)
        return GraphEditOutcome(
            version=stored,
            prior_version=prior.version if prior else None,
            score_before=score_before,
            score_after=score_after,
            steps=steps,
        )

    def _current_graph(self, request: GraphEditRequest) -> Graph | None:
        incumbent = self._incumbent_version(request)
        return incumbent.materialize() if incumbent else None

    def _incumbent_version(self, request: GraphEditRequest) -> GraphVersion | None:
        """The version this edit inherits, scoped to the request.

        ``current()`` alone would let one Goal's tactical version become the
        base of the next edit: a Workspace edit would mint the Goal's
        parameter changes as reusable behavior, and a second Goal would
        inherit the first Goal's tactics. A Workspace edit therefore starts
        from the latest reusable version; a Goal edit starts from its own
        Goal-local line, falling back to the reusable baseline — never from
        another Goal's tactical version.
        """
        if request.scope is GraphEditScope.WORKSPACE:
            return self._store.current_reusable(request.graph_id)
        own_goal_line: GraphVersion | None = None
        reusable: GraphVersion | None = None
        for version in self._store.versions(request.graph_id):
            if version.scope is GraphEditScope.WORKSPACE:
                reusable = version
            elif version.goal_id == request.goal_id:
                own_goal_line = version
        return own_goal_line or reusable

    def _score(self, graph: Graph) -> float:
        """Evaluate, pessimistically.

        A configured objective that raises, or a missing one, is not a pass:
        missing measurements remain pessimistic per #783's governed-lifecycle
        note, so no score aggregation can rescue an unevaluated candidate.
        """
        if self._objective is None:
            raise MissingEvidence("evolve", "no objective is configured for evaluation")
        try:
            return float(self._objective(graph))
        except Exception as exc:
            raise MissingEvidence("evolve", f"objective evaluation failed: {exc}") from exc

    # -- direct / manual mode ---------------------------------------------------

    def apply_direct(
        self, request: GraphEditRequest, ops: Sequence[GraphEditOp]
    ) -> GraphEditOutcome:
        """Bounded explicit Node/edge/config edits, appended as the next version."""
        if not ops:
            raise GraphEditRefused("direct", "an edit request with no ops mutates nothing")
        if len(ops) > self._max_direct_ops:
            raise GraphEditRefused(
                "direct",
                f"{len(ops)} ops exceed the bounded direct edit limit "
                f"({self._max_direct_ops}); split the request",
            )
        incumbent = self._current_graph(request)
        if incumbent is None:
            raise UnknownVersion(
                f"no filed Graph {request.graph_id!r} to edit; file the Graph first"
            )
        candidate = _apply_ops(incumbent, ops)
        self._check_bindings(candidate, request)
        if candidate.content_hash == incumbent.content_hash:
            raise NoOpEdit("direct", "the ops produced content identical to the incumbent version")
        return self._mint(
            request, candidate, mode=GraphEditMode.DIRECT, score_before=None, score_after=None
        )

    # -- shared search-mode scaffolding ---------------------------------------

    def _search_incumbent(
        self,
        request: GraphEditRequest,
        *,
        mode: GraphEditMode,
        adjective: str,
        verb: str,
    ) -> tuple[Graph, CandidateProducer]:
        """Precondition fence shared by the Workspace-scoped search modes.

        Both search modes refuse Goal-scoped work, need a filed Graph to
        improve, and need a configured producer; this states each refusal
        once, so the modes cannot drift apart on what a search requires.
        Returns the incumbent and the producer — the producer because a
        search without one is refused here, never attempted.
        """
        if request.scope is GraphEditScope.GOAL:
            raise GraphEditRefused(
                mode.value,
                f"{adjective} search is not Goal-local: run it Workspace-scoped, or "
                "make a bounded direct edit for the Goal's tactical need",
            )
        incumbent = self._current_graph(request)
        if incumbent is None:
            raise UnknownVersion(f"no filed Graph {request.graph_id!r} to {verb}")
        if self._producer is None:
            raise GraphEditRefused(mode.value, "no candidate producer is configured")
        return incumbent, self._producer

    def _best_strict_improvement(
        self, candidates: Sequence[GraphCandidate], floor: float
    ) -> tuple[GraphCandidate, float] | None:
        """Score every candidate; return the strictly best improver over ``floor``.

        ``None`` means nothing evaluated above the floor — the caller keeps
        its incumbent. Missing measurements stay pessimistic: the objective
        raises through :meth:`_score` rather than contributing a value.
        """
        best: GraphCandidate | None = None
        best_score = floor
        for candidate in candidates:
            score = self._score(candidate.graph)
            if score > best_score:
                best, best_score = candidate, score
        return (best, best_score) if best is not None else None

    # -- evolve mode ------------------------------------------------------------

    def apply_evolve(self, request: GraphEditRequest, *, population: int = 4) -> GraphEditOutcome:
        """Evolutionary candidate generation/evaluation over the same authority.

        The configured producer proposes ``population`` candidates from the
        incumbent; the configured objective scores each. Only a candidate that
        strictly beats the incumbent's measured score is committed, and the
        candidate committed is byte-for-byte the one evaluated (hash-checked).
        """
        incumbent, producer = self._search_incumbent(
            request, mode=GraphEditMode.EVOLVE, adjective="evolutionary", verb="evolve"
        )
        base_score = self._score(incumbent)
        candidates = [
            GraphCandidate(graph=_revalidated(c.graph), origin=c.origin)
            for c in producer(incumbent, population)
        ]
        if not candidates:
            raise MissingEvidence("evolve", "the producer proposed no candidates to evaluate")
        selected = self._best_strict_improvement(candidates, base_score)
        if selected is None:
            raise MissingEvidence(
                "evolve",
                "no candidate beat the incumbent's measured score; nothing committed",
            )
        best, best_score = selected
        self._check_bindings(best.graph, request)
        if best.graph.content_hash == incumbent.content_hash:
            raise NoOpEdit("evolve", "the selected candidate is byte-identical to the incumbent")
        outcome = self._mint(
            request,
            best.graph,
            mode=GraphEditMode.EVOLVE,
            score_before=base_score,
            score_after=best_score,
        )
        if outcome.version.content_hash != best.content_hash:  # pragma: no cover - defensive
            raise GraphEditError("committed version does not match the evaluated candidate")
        return outcome

    # -- hill-climb mode ----------------------------------------------------------

    def apply_hill_climb(
        self, request: GraphEditRequest, *, max_steps: int | None = None
    ) -> GraphEditOutcome:
        """Iterative local improvement from measured evidence.

        Each step asks the producer for neighbors of the current incumbent and
        commits the best strictly-improving one; every accepted step mints its
        own version so each measured improvement stays addressable. Stops at
        the step bound, at a local optimum, or when evidence runs out — the
        incumbent is kept, never degraded.
        """
        incumbent, producer = self._search_incumbent(
            request, mode=GraphEditMode.HILL_CLIMB, adjective="iterative", verb="improve"
        )
        limit = min(
            max_steps if max_steps is not None else self._max_hill_climb_steps,
            self._max_hill_climb_steps,
        )
        score = self._score(incumbent)
        first_score = score
        steps = 0
        outcome: GraphEditOutcome | None = None
        for _ in range(limit):
            step = self._hill_climb_step(request, incumbent, producer, score)
            if step is None:
                break  # local optimum (or no usable evidence): keep the incumbent
            incumbent, score, outcome = step
            steps += 1
        if outcome is None:
            raise MissingEvidence(
                "hill_climb",
                "no measured improvement found within the step bound; incumbent kept",
            )
        return GraphEditOutcome(
            version=outcome.version,
            prior_version=outcome.prior_version,
            score_before=first_score,
            score_after=score,
            steps=steps,
        )

    def _hill_climb_step(
        self,
        request: GraphEditRequest,
        incumbent: Graph,
        producer: CandidateProducer,
        floor: float,
    ) -> tuple[Graph, float, GraphEditOutcome] | None:
        """One accepted hill-climb step: the best strictly-improving neighbor.

        ``None`` means the producer offered nothing that measured above the
        incumbent — a local optimum; the caller keeps the incumbent. An
        accepted step is minted here so every measured improvement stays
        addressable as its own version.
        """
        neighbors = [
            GraphCandidate(graph=_revalidated(n.graph), origin=n.origin)
            for n in producer(incumbent, 1)
        ]
        selected = self._best_strict_improvement(neighbors, floor)
        if selected is None:
            return None
        best, best_score = selected
        self._check_bindings(best.graph, request)
        outcome = self._mint(
            request,
            best.graph,
            mode=GraphEditMode.HILL_CLIMB,
            score_before=floor,
            score_after=best_score,
        )
        return best.graph, best_score, outcome

    # -- the promotion door (#21/#116) --------------------------------------------

    def to_promotion_candidate(
        self,
        graph_id: str,
        version: int,
        *,
        subject: str,
        evaluator_run_ids: Sequence[str],
        evaluator_versions: dict[str, str],
    ) -> CandidateChange:
        """Present a Workspace version as a governed candidate (#116 contract).

        This is the only door from a Workspace-local definition toward
        durable reusable harness behavior, and walking through it changes
        nothing by itself: the returned ``CandidateChange`` must still pass a
        ``PromotionContract`` — independent evaluation Runs, an authority
        distinct from the authoring path, staleness and no-op fences — before
        any store activates it. Activation itself stays with the canonical
        template machinery (#25's ``materialize_candidate`` /
        ``apply_harness_proposal`` → ``templates.promote_audited``); this
        module mints no active reusable version and owns no promotion ledger.
        """
        from maistro.governance.promotion import CandidateChange, EvaluationEvidence, PromotionScope

        found = self._store.get(graph_id, version)
        if found.scope is GraphEditScope.GOAL:
            raise GraphEditRefused(
                "promotion",
                "a Goal-scoped tactical version is not a reusable candidate; promote "
                "the Workspace version it was derived from instead",
            )
        # The candidate's base is the newest reusable version *before* it —
        # the definition production currently resolves — so presenting the
        # current definition itself is a no-op promotion the contract refuses.
        base: GraphVersion | None = None
        for earlier in reversed(self._store.versions(graph_id)):
            if earlier.version >= version:
                continue
            if earlier.scope is GraphEditScope.WORKSPACE:
                base = earlier
                break
        base_version = base.version if base else 0
        base_hash = base.content_hash if base else ""
        # The candidate names the authoring principal verbatim so the
        # contract's self-approval fence compares like with like: wrapping
        # it in an editor prefix would let the same principal approve its
        # own work. Editor/mode provenance travels separately.
        return CandidateChange(
            scope=PromotionScope.TEMPLATE,
            subject=subject,
            base_version=base_version,
            base_content_hash=base_hash,
            proposed_content_hash=found.content_hash,
            changed_refs=(f"graph/{graph_id}",),
            author=found.author,
            provenance=f"graph-editor:{found.mode.value}",
            evidence=EvaluationEvidence(
                evaluation_run_ids=tuple(evaluator_run_ids),
                evaluator_versions=dict(evaluator_versions),
            ),
        )


__all__ = [
    "MAX_DIRECT_OPS",
    "AddEdge",
    "AddNode",
    "CandidateProducer",
    "GraphCandidate",
    "GraphEditError",
    "GraphEditMode",
    "GraphEditOp",
    "GraphEditOutcome",
    "GraphEditRefused",
    "GraphEditRequest",
    "GraphEditScope",
    "GraphEditor",
    "GraphVersion",
    "GraphVersionStore",
    "ImplicitAuthorizationExpansion",
    "InMemoryGraphVersionStore",
    "MissingEvidence",
    "NoOpEdit",
    "Objective",
    "RemoveEdge",
    "RemoveNode",
    "SetGraphMetadata",
    "UnknownVersion",
    "UpdateNode",
]
