"""M8-A research harness — the INCUBATE/WATCH next-evidence queue.

Issue #2973, slice ``m8a-next-evidence-queue`` (slice 6) of epic #880
(initiative #879, milestone tracker #878). Each M8-A leaf owns its own
experiment and terminal disposition; this module owns the *queue* the epic
needs to exit: one ranked, deduplicated list of the next evidence every
non-GRADUATE record names, so incubation cannot become indefinite.

What the queue is (the slice's acceptance, enforced by construction):

- Every non-GRADUATE leaf (#881, #883-#891, #892, #894, #896, #897 and the
  follow-up leaf #918 — 15 records) maps to exactly one entry carrying a
  written trigger and a cost note. "Exactly one" is the deduplication: two
  leaves asking the same question share one entry and the merge is recorded.
- Each entry states its exit proposal: ``close`` (no further M8 work —
  WATCH-by-default, or M8's part is complete and what remains is an owner's)
  or ``follow-up-leaf`` (a bounded experiment a future research epic should
  carry). Every queued leaf is in exactly one of those two groups.
- No entry schedules production adoption. ``adoption`` is a required field
  that only ever accepts ``None``; what an entry may name instead is
  ``owner_routing`` — a *routed defect* handed to its implementation owner
  per the epic contract (item 7), never the technique's promotion.

Trust boundary (unchanged from the assurance-matrix harness): this is a
RESEARCH ARTIFACT. It reads the research records under ``docs/`` and nothing
from ``maistro``; it cannot gate, authorize, schedule or adopt anything. The
canonical execution model ``Goal -> Graph -> Run -> NodeRun -> Attempt`` and
the quality ratchets in ``quality/*.json`` are untouched.

Ranking (slice dependency 3, reconciled): the slice plan says the assurance
matrix "drives the queue order", but at this head the matrix population is
six baseline rows plus one technique row, so a net-score ordering would be
one measured leaf and fourteen ties. The queue therefore uses an explicit,
reproducible *resolution* key instead — ``proposal`` (closures are decisions
the epic can take now), then ``readiness`` of the next evidence, then
``cost_band``, then ``entry_id`` — and the published document is rendered
from this data, never hand-copied. When slice 3 lands an all-leaf matrix the
key can be swapped for its net score and the document regenerated.

The human-readable queue is ``docs/research/880-next-evidence-queue.md``; the
test ``test_published_queue_document_is_rendered_from_this_data`` pins the
generated section of that file to ``render_queue`` output.
"""

from __future__ import annotations

import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar, Final, Literal

import pytest

#: Explicit evidence-only contract marker, asserted by a test so it cannot
#: silently rot (same marker as the assurance-matrix harness).
ADVISORY_ONLY: Final = True

#: ``packages/maistro-rsi/tests/<this file>`` -> repository root.
REPO_ROOT: Final = Path(__file__).resolve().parents[3]

#: The #878 terminal dispositions (closed vocabulary, same as the matrix harness).
DISPOSITIONS: Final[tuple[str, ...]] = ("GRADUATE", "INCUBATE", "REJECT", "WATCH")

#: Where each leaf's experiment record lives. #883's and #892's records are
#: under ``docs/testing/`` rather than ``docs/research/`` (the epic note's
#: "Scope and freshness" says so); #918 is the follow-up leaf the epic carries
#: beside its 16 direct leaves. #882 and #893 are listed so the disposition
#: check covers every record, but they are GRADUATE and never queued.
LEAF_RECORDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "#881": "docs/research/881-execution-lifecycle-state-machines.md",
        "#882": "docs/research/882-invocation-effect-idempotency-stateful-testing.md",
        "#883": "docs/testing/failpoint-matrix-evidence.md",
        "#884": "docs/research/884-tla-plus-model-checking-execution-concurrency.md",
        "#885": "docs/research/885-differential-reference-model-testing.md",
        "#886": "docs/research/886-workspace-noninterference.md",
        "#887": "docs/research/887-postgresql-concurrency-race-harness.md",
        "#888": "docs/research/888-replay-checkpoint-equivalence.md",
        "#889": "docs/research/889-metamorphic-testing.md",
        "#890": "docs/research/890-crosshair-symbolic-execution-pure-invariants.md",
        "#891": "docs/research/891-z3-smt-fire-decision.md",
        "#892": "docs/testing/conformance-suite-evidence.md",
        "#893": "docs/research/893-stateful-api-workflows.md",
        "#894": "docs/research/894-critical-zone-mutation-strategy.md",
        "#896": "docs/research/896-coverage-guided-fuzzing-parser-surfaces.md",
        "#897": "docs/research/897-lean-leanstral-rust-aeneas-correctness-kernel.md",
        "#918": "docs/research/918-concurrency-model-checking-tla-apalache.md",
    }
)

#: Each record's terminal disposition as this queue reads it. Pinned here so a
#: change is a reviewable diff; ``test_leaf_dispositions_match_their_records``
#: parses every record's ``## Disposition`` section and fails on any drift.
LEAF_DISPOSITIONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "#881": "INCUBATE",
        "#882": "GRADUATE",
        "#883": "INCUBATE",
        "#884": "INCUBATE",
        "#885": "INCUBATE",
        "#886": "WATCH",
        "#887": "INCUBATE",
        "#888": "INCUBATE",
        "#889": "INCUBATE",
        "#890": "INCUBATE",
        "#891": "WATCH",
        "#892": "INCUBATE",
        "#893": "GRADUATE",
        "#894": "INCUBATE",
        "#896": "INCUBATE",
        "#897": "WATCH",
        "#918": "WATCH",
    }
)

GRADUATED_LEAVES: Final[frozenset[str]] = frozenset(
    leaf for leaf, disposition in LEAF_DISPOSITIONS.items() if disposition == "GRADUATE"
)

#: The leaves this queue must cover, in record order.
QUEUED_LEAVES: Final[tuple[str, ...]] = tuple(
    leaf for leaf in LEAF_DISPOSITIONS if leaf not in GRADUATED_LEAVES
)

Proposal = Literal["close", "follow-up-leaf"]
ClosureReason = Literal["watch-by-default", "owner-handoff-complete"]
Readiness = Literal["runnable", "blocked-owner", "blocked-tooling"]
CostBand = Literal["low", "medium", "high"]

PROPOSALS: Final[tuple[str, ...]] = ("close", "follow-up-leaf")
CLOSURE_REASONS: Final[tuple[str, ...]] = ("watch-by-default", "owner-handoff-complete")
READINESSES: Final[tuple[str, ...]] = ("runnable", "blocked-owner", "blocked-tooling")
COST_BANDS: Final[tuple[str, ...]] = ("low", "medium", "high")

#: Resolution order: closures first (a decision ends incubation at zero cost),
#: then by how ready the next evidence is, then by cost band, then by id.
PROPOSAL_ORDER: Final[Mapping[str, int]] = MappingProxyType({"close": 0, "follow-up-leaf": 1})
READINESS_ORDER: Final[Mapping[str, int]] = MappingProxyType(
    {"runnable": 0, "blocked-owner": 1, "blocked-tooling": 2}
)
COST_ORDER: Final[Mapping[str, int]] = MappingProxyType({"low": 0, "medium": 1, "high": 2})

_ENTRY_ID_RE: Final = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
_DISPOSITION_HEADING_RE: Final = re.compile(
    r"^##\s+Dispositions?\b.*$(.*?)(?=^##\s|\Z)", re.M | re.S
)
_DISPOSITION_WORD_RE: Final = re.compile(r"\b(GRADUATE|INCUBATE|REJECT|WATCH)\b")


def recorded_disposition(path: Path) -> str:
    """The first #878 disposition named inside a record's ``## Disposition`` section.

    Every M8-A record states its verdict as the first disposition word of that
    section (``## Disposition: INCUBATE``, ``**GRADUATE** — for this seam``,
    ``- **WATCH.** The property ...``); the remaining words are the conditions
    for moving to another disposition.
    """
    match = _DISPOSITION_HEADING_RE.search(path.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"{path}: no '## Disposition' section")
    words = _DISPOSITION_WORD_RE.findall(match.group(0))
    if not words:
        raise ValueError(f"{path}: disposition section names no #878 disposition")
    return words[0]


@dataclass(frozen=True)
class QueueEntry:
    """One next-evidence item: what would move its leaf(s) off the fence.

    ``trigger`` is the leaf record's own "next required evidence" prose,
    restated; ``graduate_if`` / ``reject_if`` are the evidence that would move
    the disposition; ``reassess_on`` is the observable event that should
    re-open the question; ``cost_note`` records the measured cost the record
    cites and an estimate band for the *next* evidence.
    """

    entry_id: str
    leaves: tuple[str, ...]
    technique: str
    target_seam: str
    trigger: str
    graduate_if: str
    reject_if: str
    reassess_on: str
    cost_band: CostBand
    cost_note: str
    readiness: Readiness
    proposal: Proposal
    closure_reason: ClosureReason | None
    #: Always ``None``. The field exists so every construction site says so:
    #: a queue item is evidence, never a production adoption (slice AC 4).
    adoption: None
    #: Defects routed to implementation owners per the epic contract item 7.
    #: Never the technique's adoption; ``None`` when the record routes nothing.
    owner_routing: str | None
    #: Repository paths the record's evidence lives in; each must resolve.
    artifacts: tuple[str, ...]
    #: The record(s) this entry was extracted from; each must resolve.
    sources: tuple[str, ...]
    #: Required exactly when ``leaves`` merges two or more records.
    merge_record: str | None = None

    #: Free-text fields that must be written, never blank.
    WRITTEN_FIELDS: ClassVar[tuple[str, ...]] = (
        "technique",
        "target_seam",
        "trigger",
        "graduate_if",
        "reject_if",
        "reassess_on",
        "cost_note",
    )

    def __post_init__(self) -> None:
        self._require_identity()
        self._require_written_evidence()
        self._require_exit()
        self._require_no_adoption()
        self._require_citations()
        self._require_merge_record()

    def _require_identity(self) -> None:
        if not _ENTRY_ID_RE.match(self.entry_id):
            raise ValueError(f"entry id {self.entry_id!r} must be kebab-case")
        if not self.leaves:
            raise ValueError(f"{self.entry_id}: an entry covers at least one leaf")
        for leaf in self.leaves:
            if leaf not in LEAF_DISPOSITIONS:
                raise ValueError(f"{self.entry_id}: unknown leaf {leaf!r}")
            if leaf in GRADUATED_LEAVES:
                raise ValueError(f"{self.entry_id}: {leaf} is GRADUATE and has nothing to queue")

    def _require_written_evidence(self) -> None:
        for name in self.WRITTEN_FIELDS:
            if not getattr(self, name).strip():
                raise ValueError(f"{self.entry_id}: {name} must be written, not empty")

    def _require_exit(self) -> None:
        if self.cost_band not in COST_BANDS:
            raise ValueError(f"{self.entry_id}: unknown cost band {self.cost_band!r}")
        if self.readiness not in READINESSES:
            raise ValueError(f"{self.entry_id}: unknown readiness {self.readiness!r}")
        if self.proposal not in PROPOSALS:
            raise ValueError(f"{self.entry_id}: unknown proposal {self.proposal!r}")
        if (self.proposal == "close") != (self.closure_reason is not None):
            raise ValueError(
                f"{self.entry_id}: proposal {self.proposal!r} and closure_reason "
                f"{self.closure_reason!r} must be given together"
            )
        if self.closure_reason is not None and self.closure_reason not in CLOSURE_REASONS:
            raise ValueError(f"{self.entry_id}: unknown closure reason {self.closure_reason!r}")

    def _require_no_adoption(self) -> None:
        if self.adoption is not None:
            raise ValueError(
                f"{self.entry_id}: adoption {self.adoption!r} - a queue item is evidence and "
                "never schedules production adoption; route defects via owner_routing"
            )
        if self.owner_routing is not None and not self.owner_routing.strip():
            raise ValueError(f"{self.entry_id}: owner_routing must be None or written")

    def _require_citations(self) -> None:
        if not self.artifacts or not self.sources:
            raise ValueError(f"{self.entry_id}: artifacts and sources must cite the record")

    def _require_merge_record(self) -> None:
        if (len(self.leaves) > 1) != (self.merge_record is not None):
            raise ValueError(
                f"{self.entry_id}: merging {len(self.leaves)} leaves requires a merge record, "
                "and a single-leaf entry carries none"
            )
        if self.merge_record is not None:
            for leaf in self.leaves:
                if leaf not in self.merge_record:
                    raise ValueError(f"{self.entry_id}: merge record must name {leaf}")


def validate_queue(entries: Sequence[QueueEntry]) -> None:
    """Raise unless the queue covers every non-GRADUATE leaf exactly once."""
    by_leaf: dict[str, str] = {}
    seen: set[str] = set()
    for entry in entries:
        if entry.entry_id in seen:
            raise ValueError(f"duplicate entry id {entry.entry_id!r}")
        seen.add(entry.entry_id)
        for leaf in entry.leaves:
            if leaf in by_leaf:
                raise ValueError(
                    f"{leaf} is queued twice ({by_leaf[leaf]} and {entry.entry_id}); "
                    "merge the entries and record the merge"
                )
            by_leaf[leaf] = entry.entry_id
    missing = [leaf for leaf in QUEUED_LEAVES if leaf not in by_leaf]
    if missing:
        raise ValueError(f"leaves without a queue entry: {', '.join(missing)}")


def leaf_coverage(entries: Sequence[QueueEntry]) -> Mapping[str, str]:
    """leaf -> entry id, for every queued leaf (validates first)."""
    validate_queue(entries)
    return MappingProxyType({leaf: e.entry_id for e in entries for leaf in e.leaves})


def rank_queue(entries: Sequence[QueueEntry]) -> tuple[QueueEntry, ...]:
    """Resolution order: proposal, readiness, cost band, then id (deterministic)."""
    return tuple(
        sorted(
            entries,
            key=lambda e: (
                PROPOSAL_ORDER[e.proposal],
                READINESS_ORDER[e.readiness],
                COST_ORDER[e.cost_band],
                e.entry_id,
            ),
        )
    )


# ---------------------------------------------------------------------------
# The queue, extracted from the records at head a2d6ae9cb1 (2026-12-21)
# ---------------------------------------------------------------------------


def _queue() -> tuple[QueueEntry, ...]:
    return (
        QueueEntry(
            entry_id="differential-reference-model-close",
            leaves=("#885",),
            technique="Differential reference-model testing (linear Run lifecycle)",
            target_seam=(
                "`maistro.runs.lifecycle.transition_run` against the independent reference model in "
                "`packages/maistro-core/tests/runs/test_m8a5_differential_reference_model_research.py`"
            ),
            trigger=(
                "Nothing a bounded experiment can produce: the record's two promotion paths are (a) the "
                "harness catching a real, non-injected implementation drift on a production seam, or "
                "(b) the runs owners adopting the differential property as a standing gate with an "
                "explicit maintenance grant for the oracle. Both accrue only while the harness keeps "
                "running; the 4-mutant detection advantage over the ordinary-assertion control group is "
                "already demonstrated."
            ),
            graduate_if="a real (non-injected) drift is caught on a production seam; (b) is an owner decision",
            reject_if=(
                "over a real evolution window, oracle transcription breaks on contract changes the ordinary "
                "suite plus mutation testing already catch while real finds stay at zero"
            ),
            reassess_on=(
                "the first real find or the first oracle-transcription breakage recorded against the "
                "harness; otherwise the M8 exit review"
            ),
            cost_band="low",
            cost_note=(
                "measured ~2 s per CI run; no further M8 compute — the next evidence is the harness's own "
                "running record over time"
            ),
            readiness="runnable",
            proposal="close",
            closure_reason="watch-by-default",
            adoption=None,
            owner_routing=(
                "adoption as a standing gate is the Run/NodeRun/Attempt owners' decision (the record says "
                "so explicitly) and belongs to the graduation-transfer slice, not to this queue"
            ),
            artifacts=(
                "packages/maistro-core/tests/runs/test_m8a5_differential_reference_model_research.py",
            ),
            sources=("docs/research/885-differential-reference-model-testing.md",),
        ),
        QueueEntry(
            entry_id="metamorphic-relations-close",
            leaves=("#889",),
            technique="Metamorphic testing (transformation invariance over unknown-oracle outputs)",
            target_seam=(
                "working-memory recall/projection, router filter/scorer, DAG validator — the relations in "
                "`packages/maistro-core/tests/research/test_m8a9_metamorphic_research.py`"
            ),
            trigger=(
                "Both promotion criteria are passive: (a) a live defect caught by a metamorphic relation on "
                "current code, or (b) an owner adopting the pattern for one seam family with the "
                "production-path mutants kept as regression probes. Zero live defects at this head; the "
                "relations cost ~nothing and caught 9/9 seeded regressions."
            ),
            graduate_if="a live defect is caught by a relation on current code, or (b) an owner adoption",
            reject_if=(
                "the record states no REJECT condition; one would need relations that add no detection "
                "beyond existing gates at material maintenance cost (none measured)"
            ),
            reassess_on="the first live find attributed to a metamorphic relation; otherwise the M8 exit review",
            cost_band="low",
            cost_note="measured ~nothing per run (relations are pure checks); no further M8 compute",
            readiness="runnable",
            proposal="close",
            closure_reason="watch-by-default",
            adoption=None,
            owner_routing=None,
            artifacts=("packages/maistro-core/tests/research/test_m8a9_metamorphic_research.py",),
            sources=("docs/research/889-metamorphic-testing.md",),
        ),
        QueueEntry(
            entry_id="conformance-suites-close",
            leaves=("#892",),
            technique="Adapter/store/provider conformance suites (contract/leg split)",
            target_seam=(
                "`packages/maistro-core/tests/conformance/test_invocation_store_conformance.py` and the "
                "next protocol with 2+ implementations (events-subsystem `InvocationStore`)"
            ),
            trigger=(
                "The record's four GRADUATE conditions are implementation/testing-owner actions, not "
                "experiments: route F3/F6 to the capability/invocation owner and F2/F5 to the "
                "durable-approval owner and retire the strict xfails as repairs land (F1/F4 already "
                "retired); fold ~30 near-duplicate per-implementation bodies into the shared matrix; add a "
                "real-backend CI leg (`MAISTRO_REQUIRE_PG_LEGS` + service container); extend the split to "
                "the next protocol. The Workshop composition stack (#2861) already adopted the shape."
            ),
            graduate_if="the strict xfails retire as repairs land and the PostgreSQL column stops skipping on PRs",
            reject_if=(
                "would have required the suite to find only artifacts of its own harness — contradicted by "
                "F1/F4, ledger-level guarantee gaps every durable-store caller inherits"
            ),
            reassess_on="the KNOWN_DIVERGENCES markers F2/F3/F5/F6 in the conformance suite change state",
            cost_band="low",
            cost_note="measured ~2.4 s wall, +72 nodes on an existing suite; remaining conditions are owner work",
            readiness="blocked-owner",
            proposal="close",
            closure_reason="owner-handoff-complete",
            adoption=None,
            owner_routing=(
                "F3/F6 -> capability/invocation owner; F2/F5 -> durable-approval owner (findings-to-owner "
                "ledger in the finding-owner-routing slice); fold/CI-leg/next-protocol -> testing owners"
            ),
            artifacts=(
                "packages/maistro-core/tests/conformance/test_invocation_store_conformance.py",
            ),
            sources=("docs/testing/conformance-suite-evidence.md",),
        ),
        QueueEntry(
            entry_id="z3-smt-close",
            leaves=("#891",),
            technique="Direct Z3/SMT modeling of a constraint-heavy decision",
            target_seam=(
                "the schedule fire decision (`packages/maistro-core/tests/scheduling/_z3_fire_contract.py`, "
                "`test_engine_z3_conformance.py`); a future target whose valid-answer space is not a point"
            ),
            trigger=(
                "Re-engage only when a constraint-heavy decision surface appears whose valid-answer space is "
                "not a single point — the record's unclaimed examples: agent/capability assignment under "
                "eligibility and policy combinations, ownership exclusivity, or graph/delegation legality. "
                "Then re-run the measurement table on that target before deciding."
            ),
            graduate_if=(
                "INCUBATE becomes live on such a target; GRADUATE would need a whole-space certificate on a "
                "target the functional tests do not already nearly duplicate"
            ),
            reject_if="the record states none for the current target ('duplication is nearly total' is why it is WATCH)",
            reassess_on="a constraint-interaction defect surfacing in assignment, ownership or graph-legality decisions",
            cost_band="low",
            cost_note=(
                "measured millisecond queries once encoded; encoding effort and a dev-only solver dependency "
                "are permanent costs — none spent until a target appears"
            ),
            readiness="blocked-owner",
            proposal="close",
            closure_reason="watch-by-default",
            adoption=None,
            owner_routing=None,
            artifacts=(
                "packages/maistro-core/tests/scheduling/_z3_fire_contract.py",
                "packages/maistro-core/tests/scheduling/test_engine_z3_conformance.py",
            ),
            sources=("docs/research/891-z3-smt-fire-decision.md",),
        ),
        QueueEntry(
            entry_id="lean-kernel-close",
            leaves=("#897",),
            technique="Lean/Leanstral + Rust/Aeneas correctness kernel",
            target_seam="`LEAN_KERNEL`'s five theorems over the extracted lifecycle kernel",
            trigger=(
                "All three reassessment triggers wait on tooling this repository's deterministic evidence "
                "path does not have: `elan` (Lean 4) in CI to check the five theorems and repair the "
                "sketches (under a day; a clean check is INCUBATE), then one evolution window with a "
                "checked kernel (GRADUATE only on measured yield), or REJECT if still no yield after it."
            ),
            graduate_if="a checked kernel finds or prevents a defect class the property/model suites do not",
            reject_if="a checked kernel still shows no yield after one real evolution window at acceptable maintenance cost",
            reassess_on="elan available in the CI image, or Charon/Aeneas able to translate the extracted kernel mechanically",
            cost_band="low",
            cost_note=(
                "measured ~0.4 s CI for the equivalence machinery; < 1 day to repair sketches once elan "
                "exists; adding a Lean toolchain to CI is a CI-capacity decision outside M8"
            ),
            readiness="blocked-tooling",
            proposal="close",
            closure_reason="watch-by-default",
            adoption=None,
            owner_routing=None,
            artifacts=("packages/maistro-rsi/tests/test_m8a16_lean_rust_kernel_research.py",),
            sources=("docs/research/897-lean-leanstral-rust-aeneas-correctness-kernel.md",),
        ),
        QueueEntry(
            entry_id="model-checking-store-conformance",
            leaves=("#884", "#918"),
            technique="Concurrency model checking (explicit-state / TLA+-style) — store-level conformance",
            target_seam=(
                "execution-concurrency protocol guards vs. store transactions: `InMemoryRunStore` / "
                "`SqliteRunStore` driven over the checker's bounded action vocabulary "
                "(`formal/models/test_run_lease_fence.py` pattern)"
            ),
            trigger=(
                "A store-level state machine over the same bounded action vocabulary as "
                "`scripts/model_check_consumer_claim.py`, replaying the checker's traces as store command "
                "sequences and comparing outcomes — differential conformance at trace granularity, the "
                "graduation gate #884 names. #918's own INCUBATE trigger (a real-subsystem abstraction with "
                "non-spurious counterexamples) is already met by #884's artifact."
            ),
            graduate_if=(
                "store transactions implement the atomicity the model assumes (traces agree), or a trace "
                "disagreement exposes a real defect routed to the execution-spine owner"
            ),
            reject_if="guard restatement drift makes the model unmaintainable, or trace replay finds only harness artifacts",
            reassess_on=(
                "any lease-semantics, recovery-cadence, second-claimant-class or new-terminal-disposition "
                "change to the spine; TLC/Apalache execution only if a protocol outgrows hand-rolled BFS"
            ),
            cost_band="low",
            cost_note=(
                "measured ~0.6-1.5 s per exploration, ~2.5 s full both-variant run, zero dependencies; the "
                "store executor is the real build — estimate low band (seconds per run, no new dependency)"
            ),
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=None,
            artifacts=(
                "scripts/model_check_consumer_claim.py",
                "tests/test_model_check_consumer_claim.py",
                "formal/models/test_run_lease_fence.py",
                "packages/maistro-rsi/tests/test_m8a_tlaplus_model_checking_research.py",
            ),
            sources=(
                "docs/research/884-tla-plus-model-checking-execution-concurrency.md",
                "docs/research/918-concurrency-model-checking-tla-apalache.md",
            ),
            merge_record=(
                "#884 (INCUBATE) and #918 (WATCH) are the same model-checking question. #918's INCUBATE "
                "trigger — a successful abstraction of a real MAIstro subsystem with non-spurious "
                "counterexamples — is what #884's explicit-state checker produced (consumer-claim model; "
                "both historically real bug shapes rediscovered in BFS-minimal form; zero violations in "
                "the guarded variant). Neither record holds #884's graduation gate, guard-level/store-"
                "transaction conformance. One entry carries both leaves; #918's GRADUATE wording (bugs "
                "that, when fixed, reduce escape defects in representative workloads) is the stronger "
                "outer condition."
            ),
        ),
        QueueEntry(
            entry_id="workspace-noninterference-vocabulary",
            leaves=("#886",),
            technique="Workspace noninterference property testing",
            target_seam=(
                "engine-backed legs — DAG-run execution, retry/replay, cross-service task delegation — or "
                "the durable store legs, through "
                "`packages/hive-conductor/backend/tests/test_m8a6_workspace_noninterference_research.py`"
            ),
            trigger=(
                "Extend the harness vocabulary to one engine-backed leg (DAG-run execution first) and "
                "re-run the cross-workspace noninterference property: these are the surfaces where a breach "
                "would be most damaging and scattered assertions weakest."
            ),
            graduate_if=(
                "the vocabulary covers the engine-backed legs and the property holds with pinpoint "
                "attribution (INCUBATE as a nightly-deep suite position); a breach found routes to the "
                "Workspace authority owner"
            ),
            reject_if=(
                "product state moves to a shape where a normalized B-side projection cannot be formulated, "
                "or the exception list grows faster than the covered vocabulary"
            ),
            reassess_on=(
                "any milestone touching the Workspace authority, the scoping owners "
                "(`authorized_workspace_ids`, `workspace_agents`, `OwnedStore`) or the delete cascade"
            ),
            cost_band="low",
            cost_note="measured cheap and deterministic; estimate low band (seconds per run in the backend suite)",
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=None,
            artifacts=(
                "packages/hive-conductor/backend/tests/test_m8a6_workspace_noninterference_research.py",
            ),
            sources=("docs/research/886-workspace-noninterference.md",),
        ),
        QueueEntry(
            entry_id="parser-fuzz-second-boundary",
            leaves=("#896",),
            technique="Coverage-guided fuzzing of parser / untrusted-input boundaries",
            target_seam=(
                "warden external-content parsing (the record's named next boundary); re-run against "
                "`inspect_manifest` and `import_gitagent` once the two routed escapes are fixed"
            ),
            trigger=(
                "(1) a campaign against one additional boundary — warden external-content parsing — to "
                "show escapes unit tests do not: breadth beyond one boundary is what would justify shared "
                "infrastructure; (2) re-run the same campaigns against the fixed boundaries — a clean "
                "campaign becomes the periodic harness, fixes that collapse into ordinary unit cases shrink "
                "the residual value toward REJECT. Leg (2) waits on the owners; leg (1) is runnable now."
            ),
            graduate_if="the second boundary shows escapes unit tests miss and a clean campaign is reproducible after the fixes",
            reject_if="the fixes collapse into ordinary unit cases and the second boundary shows no escapes beyond them",
            reassess_on=(
                "the owning surfaces fix the two routed escapes (fail-closed `inspect_manifest` on deep "
                "structures; typed rejection for container corruption in `import_gitagent`)"
            ),
            cost_band="low",
            cost_note="measured 0.25 s of campaign time for two escapes; deterministic and CI-cheap",
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=(
                "two routed escapes -> extensions-manifest owner (M9-B2 #953) and agent-store owner; CI "
                "placement of a periodic campaign is undecided and not scheduled here"
            ),
            artifacts=(
                "packages/maistro-core/tests/research/test_m8a15_fuzz_research.py",
                "packages/maistro-core/tests/research/_fuzzlab.py",
            ),
            sources=("docs/research/896-coverage-guided-fuzzing-parser-surfaces.md",),
        ),
        QueueEntry(
            entry_id="checkpoint-store-failpoint-replay",
            leaves=("#883", "#888"),
            technique="Deterministic crash/failpoint matrix + replay/checkpoint equivalence on real histories",
            target_seam=(
                "the task checkpoint stream (`maistro.tasks.checkpoint`) and its `replay()` fold, plus the "
                "durable event log with its invocation rows; `TaskRunner.stop` / `_settle_cancelled`"
            ),
            trigger=(
                "(1) extend the #883 failpoint lab to `tasks/checkpoint.py` and shutdown settlement; (2) #888 "
                "procedure steps 1-4: record representative live histories, replay each to canonical final "
                "state through the production seam and compare with the store's rows, inject crash windows "
                "at every durable-write boundary and replay from surviving state against the no-crash "
                "baseline, sweep checkpoint-at-every-prefix and the duplicate-delivery matrix with real "
                "leases; report holds/fails, defect counts, runtime at production sizes."
            ),
            graduate_if=(
                "a real recovery defect the existing suites miss (the runs owner may then gate the property "
                "suite — an owner decision), or a completed sweep with measured runtime and zero defects"
            ),
            reject_if=(
                "live-store replays agree with store state everywhere the in-memory harness already agrees "
                "and the only findings remain the three recorded latent constraints, at material runtime cost"
            ),
            reassess_on=(
                "production begins writing the currently-unwritten checkpoint kinds (notably "
                "`SPEND_UPDATE`) — re-measure before any replay-based spend feature ships"
            ),
            cost_band="medium",
            cost_note=(
                "measured: the failpoint matrix is in-process and seconds-scale; live-history recording and "
                "the prefix sweep need the migrated PostgreSQL service — estimate medium band (minutes per "
                "sweep on the existing PG service)"
            ),
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=(
                "promotion of the failpoint lab into `maistro.testing` is a two-merge grant/reachability "
                "decision for the architecture owners (graduation-transfer slice), not a queue item"
            ),
            artifacts=(
                "packages/maistro-core/tests/failpoints",
                "packages/maistro-core/tests/tasks/test_m8a8_replay_equivalence_research.py",
            ),
            sources=(
                "docs/testing/failpoint-matrix-evidence.md",
                "docs/research/888-replay-checkpoint-equivalence.md",
            ),
            merge_record=(
                "#883 (failpoint matrix) names extending its lab to the checkpoint store "
                "(`tasks/checkpoint.py`) and shutdown settlement as its next step; #888 (replay "
                "equivalence) names a live-store crash-injection harness on real histories — crash windows "
                "at every durable-write boundary of the same checkpoint stream, replayed from surviving "
                "state and compared with the no-crash baseline. Same seam, same machinery: one entry "
                "carries both leaves, with each record's own REJECT/GRADUATE conditions kept."
            ),
        ),
        QueueEntry(
            entry_id="execution-lifecycle-noderun-attempt-clock",
            leaves=("#881",),
            technique="Hypothesis state machines over the execution lifecycle",
            target_seam=(
                "`NodeRun`/`Attempt` transitions, the reclaim sweep (`reclaim_expired_attempts`), lease "
                "renewal and `recovered_attempt` parking on the canonical spine; SQLite backend for "
                "cross-store conformance (`formal/models/test_execution_lifecycle_state.py`)"
            ),
            trigger=(
                "Extend the PgRunStore lifecycle state machine with a clock-controlling rule set (lease "
                "TTLs, reclaim sweep, renewal, parking — the record's 'most plausible' home of a real "
                "sequencing defect) and model NodeRun/Attempt; run the same model against the SQLite "
                "backend as the spine conformance suite parametrizes; survive one nightly soak at "
                "`MAISTRO_FORMAL_PG_EXAMPLES` in the low hundreds (the nightly is wired at this head)."
            ),
            graduate_if=(
                "a real sequencing defect found by the clock-aware model, or the NodeRun/Attempt model "
                "holds across the nightly soak with a defect-finding yield observed"
            ),
            reject_if=(
                "the extended model holds with zero yield across a soak window while its maintenance "
                "(lifecycle-table coupling, clock rules) exceeds the formal-suite budget"
            ),
            reassess_on="each nightly formal-conformance run (`MAISTRO_FORMAL_PG_EXAMPLES=200`); any lifecycle-table change",
            cost_band="medium",
            cost_note=(
                "measured 34.2 s at 200 examples on the nightly profile (13.5 s at 60); the "
                "NodeRun/Attempt + clock extension multiplies state — estimate medium band (a few minutes "
                "nightly, under the 60-minute job budget)"
            ),
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=None,
            artifacts=("formal/models/test_execution_lifecycle_state.py",),
            sources=("docs/research/881-execution-lifecycle-state-machines.md",),
        ),
        QueueEntry(
            entry_id="pg-race-harness-multiprocess-leg",
            leaves=("#887",),
            technique="Real PostgreSQL race/invariant testing",
            target_seam=(
                "`PgRunStore` claim writes (`maistro.runs.consumer_claim`), invocation terminal exclusion, "
                "cursor fencing and event-log ordering under true multi-process actors "
                "(`packages/maistro-core/tests/runs/test_m8a7_pg_race_harness.py`)"
            ),
            trigger=(
                "A true multi-process leg (subprocess actors) closing the 'process-like' gap for the "
                "read-none window witness, plus a PG 14/16 matrix leg for version sensitivity; fold the "
                "witness helpers into the shared test spine only if a third suite needs them."
            ),
            graduate_if=(
                "the multi-process leg reproduces the duplicate-effect class across processes and new "
                "durable seams land with one independent-session race each (the incubation pattern)"
            ),
            reject_if=(
                "the multi-process leg shows only what the shared-loop races already catch, at the "
                "maintenance cost of a standing multi-actor framework per seam"
            ),
            reassess_on="every new FOR UPDATE / upsert guard on a durable seam; a PostgreSQL major-version bump",
            cost_band="medium",
            cost_note=(
                "measured ~2.3 s CI on a migrated PostgreSQL (3/3 mutations detected); subprocess actors "
                "and a version matrix multiply the service legs — estimate medium band"
            ),
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=None,
            artifacts=("packages/maistro-core/tests/runs/test_m8a7_pg_race_harness.py",),
            sources=("docs/research/887-postgresql-concurrency-race-harness.md",),
        ),
        QueueEntry(
            entry_id="crosshair-replay-triage-canary",
            leaves=("#890",),
            technique="CrossHair symbolic execution of pure invariants, with replay triage",
            target_seam=(
                "pure Python invariants (policies, builders) under CrossHair — "
                "`packages/maistro-rsi/tests/test_m8a_crosshair_research.py` — plus a "
                "counterexample -> replay -> verdict wrapper for one real seam"
            ),
            trigger=(
                "(1) a replay-triage wrapper and a bounded contract set for one real seam, run in CI for one "
                "release cycle with the false-positive rate measured on real PRs; (2) a reachability canary "
                "convention (a demonstrated `post: False`-style probe per contract) so vacuous greens are "
                "structurally impossible."
            ),
            graduate_if=(
                "the measured false-positive rate is low enough that findings need no manual triage and the "
                "canary convention holds for every contract"
            ),
            reject_if=(
                "the false-positive rate stays at the measured one-in-four or the vacuous-miss class "
                "persists under the canary convention"
            ),
            reassess_on="the two routed domain findings land (negative overage rate; the `/30.0` daily-budget rate, #1205)",
            cost_band="medium",
            cost_note=(
                "measured ~7 s per run, one dev dependency; the release-cycle evidence is duration, not "
                "compute — estimate medium band"
            ),
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=(
                "`compute_effective_cost` paid-overage invariant for negative overage rates -> "
                "router/scarcity owner; `/30.0` daily-budget rate test -> quota owner (#1205) — routed, "
                "not fixed in M8"
            ),
            artifacts=("packages/maistro-rsi/tests/test_m8a_crosshair_research.py",),
            sources=("docs/research/890-crosshair-symbolic-execution-pure-invariants.md",),
        ),
        QueueEntry(
            entry_id="critical-zone-mutation-second-zone",
            leaves=("#894",),
            technique="Critical-zone mutation-testing policy",
            target_seam=(
                "scheduler admission idempotency or Invocation retry protection (selected via "
                "`classify_zone`) under the cosmic-ray procedure with generation-time exclusion of "
                "annotation/identity equivalents (`packages/maistro-rsi/tests/test_m8a14_critical_zone_mutation_research.py`)"
            ),
            trigger=(
                "The record's five-step procedure: select the next zone with `classify_zone`; exclude "
                "annotation/identity equivalents at generation time so triage sees only meaningful mutants; "
                "run the same cosmic-ray procedure and classify survivors with the taxonomy; move "
                "actionable survivors to zero with zone-owner issues and hold the zone at zero for one "
                "milestone."
            ),
            graduate_if="a standing critical-zone job catches or kills a real regression at <= 30 min/night",
            reject_if=(
                "the second zone's actionable yield is dominated by equivalents even after exclusion (the "
                "WATCH trigger: the approach does not generalize beyond authorization-shaped code), or "
                "does not justify triage ownership"
            ),
            reassess_on="each nightly mutation run on the second zone; a triage owner standing up",
            cost_band="high",
            cost_note=(
                "measured 4 minutes of compute for one zone (19 actionable findings vs 58% equivalent "
                "noise under a broad policy); the <= 30 min/night bar is the graduation budget — estimate "
                "high band; `mutation-nightly.yml` now runs on hosted runners, triage is a human cost"
            ),
            readiness="runnable",
            proposal="follow-up-leaf",
            closure_reason=None,
            adoption=None,
            owner_routing=(
                "a standing critical-zone job and triage ownership are CI-capacity/owner decisions; this "
                "queue schedules only the one-off second-zone run and its survivor issues"
            ),
            artifacts=(
                "packages/maistro-rsi/tests/test_m8a14_critical_zone_mutation_research.py",
                "scripts/mutation_targets.py",
                "scripts/mutation_pr_gate.py",
            ),
            sources=("docs/research/894-critical-zone-mutation-strategy.md",),
        ),
    )


QUEUE: Final[tuple[QueueEntry, ...]] = _queue()
RANKED_QUEUE: Final[tuple[QueueEntry, ...]] = rank_queue(QUEUE)


# ---------------------------------------------------------------------------
# Rendering (the published document's generated section)
# ---------------------------------------------------------------------------

QUEUE_BEGIN: Final = "<!-- next-evidence-queue:begin -->"
QUEUE_END: Final = "<!-- next-evidence-queue:end -->"


def _cell(text: str) -> str:
    """Markdown table cell: single line, pipes escaped."""
    return " ".join(text.split()).replace("|", "\\|")


def render_queue(entries: Sequence[QueueEntry]) -> str:
    """The generated section of ``docs/research/880-next-evidence-queue.md``.

    A ranked summary table, one detail block per entry, then the merge and
    closure records. Everything between ``QUEUE_BEGIN`` and ``QUEUE_END`` in
    the published document must equal this output.
    """
    validate_queue(entries)
    ranked = rank_queue(entries)
    lines: list[str] = [QUEUE_BEGIN, "", "### Ranked queue", ""]
    lines.append(
        "| Rank | Entry | Leaves (disposition) | Proposal | Readiness | Cost band | Next evidence (trigger) |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for rank, entry in enumerate(ranked, start=1):
        leaves = ", ".join(f"{leaf} ({LEAF_DISPOSITIONS[leaf]})" for leaf in entry.leaves)
        proposal = (
            entry.proposal
            if entry.closure_reason is None
            else f"{entry.proposal} ({entry.closure_reason})"
        )
        lines.append(
            f"| {rank} | `{entry.entry_id}` | {leaves} | {proposal} | {entry.readiness} | "
            f"{entry.cost_band} | {_cell(entry.trigger)} |"
        )
    lines.append("")
    lines.append("### Entries")
    for entry in ranked:
        leaves = ", ".join(f"{leaf} ({LEAF_DISPOSITIONS[leaf]})" for leaf in entry.leaves)
        proposal = (
            f"**{entry.proposal} ({entry.closure_reason})** — no further M8 work; the reassessment "
            "trigger below re-opens it."
            if entry.closure_reason is not None
            else f"**{entry.proposal}** — a bounded experiment a future research epic should carry as a new leaf."
        )
        lines.append("")
        lines.append(f"#### `{entry.entry_id}` — {entry.technique}")
        lines.append("")
        lines.append(f"- **Leaves:** {leaves}")
        lines.append(f"- **Target seam:** {entry.target_seam}")
        lines.append(f"- **Next evidence (trigger):** {entry.trigger}")
        lines.append(f"- **Graduate if:** {entry.graduate_if}")
        lines.append(f"- **Reject if:** {entry.reject_if}")
        lines.append(f"- **Reassess on:** {entry.reassess_on}")
        lines.append(f"- **Cost:** {entry.cost_band} — {entry.cost_note}")
        lines.append(f"- **Readiness:** {entry.readiness}")
        lines.append(f"- **Proposal:** {proposal}")
        lines.append(
            "- **Production adoption:** none. This entry is advisory evidence; it schedules no gate, "
            "no CI job and no promotion."
        )
        routed = (
            entry.owner_routing
            if entry.owner_routing is not None
            else "none recorded by the record."
        )
        lines.append(f"- **Owner routing (routed findings, never the technique):** {routed}")
        if entry.merge_record is not None:
            lines.append(f"- **Merge record:** {entry.merge_record}")
        lines.append("- **Artifacts:** " + ", ".join(f"`{p}`" for p in entry.artifacts))
        lines.append("- **Sources:** " + ", ".join(f"`{p}`" for p in entry.sources))
    lines.append("")
    lines.append("### Merges (duplicates removed)")
    lines.append("")
    for entry in ranked:
        if entry.merge_record is not None:
            lines.append(
                f"- `{entry.entry_id}` merges {', '.join(entry.leaves)}: {entry.merge_record}"
            )
    lines.append("")
    lines.append("### Exit proposals")
    lines.append("")
    closed = [e for e in ranked if e.proposal == "close"]
    follow_up = [e for e in ranked if e.proposal == "follow-up-leaf"]
    closed_leaves = [leaf for e in closed for leaf in e.leaves]
    follow_up_leaves = [leaf for e in follow_up for leaf in e.leaves]
    lines.append(
        f"- **Proposed for closure with no further M8 work ({len(closed_leaves)} leaves: "
        f"{', '.join(closed_leaves)}):** "
        + "; ".join(f"`{e.entry_id}` ({e.closure_reason})" for e in closed)
        + "."
    )
    lines.append(
        f"- **Justify a new follow-up leaf in a future research epic ({len(follow_up_leaves)} leaves in "
        f"{len(follow_up)} entries: {', '.join(follow_up_leaves)}):** "
        + "; ".join(f"`{e.entry_id}`" for e in follow_up)
        + "."
    )
    lines.append(
        "- **Production adoption scheduled by any entry:** none. Every `adoption` is `None`; what the "
        "entries name under owner routing are routed defects and owner decisions, per the epic contract."
    )
    lines.append("")
    lines.append(QUEUE_END)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Contract tests
# ---------------------------------------------------------------------------


def replace_leaves(entry: QueueEntry, leaves: tuple[str, ...]) -> QueueEntry:
    """A copy of ``entry`` with different leaves (test helper)."""
    from dataclasses import replace

    merge_record = entry.merge_record if len(leaves) > 1 else None
    return replace(entry, leaves=leaves, merge_record=merge_record)


def test_advisory_only_marker_is_true() -> None:
    """The evidence-only contract marker must be explicit and asserted."""
    assert ADVISORY_ONLY is True


@pytest.mark.parametrize("leaf", LEAF_RECORDS.keys())
def test_leaf_dispositions_match_their_records(leaf: str) -> None:
    """The disposition this queue reads is the one the record states, verbatim."""
    path = REPO_ROOT / LEAF_RECORDS[leaf]
    assert path.is_file(), f"{leaf}: record {LEAF_RECORDS[leaf]} is missing"
    assert recorded_disposition(path) == LEAF_DISPOSITIONS[leaf]


def test_graduated_leaves_are_exactly_the_two_transfer_leaves() -> None:
    """#882 and #893 are the GRADUATE records; everything else is queued (15)."""
    assert set(GRADUATED_LEAVES) == {"#882", "#893"}
    assert len(QUEUED_LEAVES) == 15
    assert "#918" in QUEUED_LEAVES


def test_every_non_graduated_leaf_maps_to_exactly_one_entry() -> None:
    """Slice AC 1 coverage + dedup: each queued leaf appears in one entry only."""
    coverage = leaf_coverage(QUEUE)
    assert set(coverage) == set(QUEUED_LEAVES)
    assert len(set(coverage.values())) == len(QUEUE)


def test_validate_queue_rejects_an_uncovered_leaf() -> None:
    """Regression: dropping #918 from the merged model-checking entry leaves it unqueued."""
    broken = tuple(
        e if e.entry_id != "model-checking-store-conformance" else replace_leaves(e, ("#884",))
        for e in QUEUE
    )
    with pytest.raises(ValueError, match="leaves without a queue entry: #918"):
        validate_queue(broken)


def test_validate_queue_rejects_a_leaf_queued_twice() -> None:
    """Regression: a second entry claiming #884 (e.g. a separate TLC-execution item) is the
    duplicate the slice forbids — overlapping items must merge and record the merge."""
    from dataclasses import replace

    merged = next(e for e in QUEUE if e.entry_id == "model-checking-store-conformance")
    carve_out = replace(
        merged,
        entry_id="model-checking-tlc-execution",
        leaves=("#884",),
        merge_record=None,
        sources=("docs/research/884-tla-plus-model-checking-execution-concurrency.md",),
    )
    with pytest.raises(ValueError, match=r"#884 is queued twice.*model-checking-tlc-execution"):
        validate_queue((*QUEUE, carve_out))


def test_splitting_the_884_918_merge_passes_coverage_but_fails_the_merge_assertion() -> None:
    """Coverage alone cannot see the merge; the slice-specific assertion can."""
    from dataclasses import replace

    merged = next(e for e in QUEUE if e.entry_id == "model-checking-store-conformance")
    rest = tuple(e for e in QUEUE if e.entry_id != merged.entry_id)
    split = (
        *rest,
        replace(merged, entry_id="model-checking-884-only", leaves=("#884",), merge_record=None),
        replace(merged, entry_id="model-checking-918-only", leaves=("#918",), merge_record=None),
    )
    validate_queue(split)  # every leaf still covered exactly once
    coverage = leaf_coverage(split)
    assert coverage["#884"] != coverage["#918"], (
        "an un-merged queue is what test_model_checking_merge_is_recorded_for_884_and_918 rejects"
    )
    with pytest.raises(AssertionError):
        assert coverage["#884"] == coverage["#918"]


def test_validate_queue_rejects_a_duplicate_entry_id() -> None:
    with pytest.raises(ValueError, match="duplicate entry id"):
        validate_queue((*QUEUE, QUEUE[0]))


def test_model_checking_merge_is_recorded_for_884_and_918() -> None:
    """Slice AC 2 (the named merge): one entry, both leaves, the merge written."""
    coverage = leaf_coverage(QUEUE)
    assert coverage["#884"] == coverage["#918"]
    entry = next(e for e in QUEUE if e.entry_id == coverage["#884"])
    assert set(entry.leaves) == {"#884", "#918"}
    assert entry.merge_record is not None
    assert "#884" in entry.merge_record and "#918" in entry.merge_record
    assert LEAF_DISPOSITIONS["#884"] == "INCUBATE" and LEAF_DISPOSITIONS["#918"] == "WATCH"


def test_checkpoint_store_overlap_883_and_888_is_merged_too() -> None:
    """The second duplicate found while extracting: the same checkpoint-store seam."""
    coverage = leaf_coverage(QUEUE)
    assert coverage["#883"] == coverage["#888"]
    entry = next(e for e in QUEUE if e.entry_id == coverage["#883"])
    assert entry.merge_record is not None
    assert "tasks/checkpoint.py" in entry.merge_record


def test_only_merged_entries_carry_a_merge_record() -> None:
    for entry in QUEUE:
        assert (len(entry.leaves) > 1) == (entry.merge_record is not None), entry.entry_id


def test_multi_leaf_entry_requires_a_merge_record_naming_every_leaf() -> None:
    """A merge without its record — or with a record that omits a leaf — is refused."""
    from dataclasses import replace

    merged = next(e for e in QUEUE if e.merge_record is not None)
    with pytest.raises(ValueError, match="requires a merge record"):
        replace(merged, merge_record=None)
    with pytest.raises(ValueError, match="merge record must name #918"):
        replace(merged, merge_record="merges #884 with the follow-up leaf")
    single = next(e for e in QUEUE if len(e.leaves) == 1)
    with pytest.raises(ValueError, match="single-leaf entry carries none"):
        replace(single, merge_record="not a merge")


@pytest.mark.parametrize(
    "field", ("trigger", "cost_note", "graduate_if", "reject_if", "reassess_on")
)
def test_entry_requires_a_written_trigger_and_cost_note(field: str) -> None:
    """Slice AC 1: the trigger and the cost note must be written, not blank."""
    from dataclasses import replace

    with pytest.raises(ValueError, match=f"{field} must be written"):
        replace(QUEUE[0], **{field: "   "})


def test_every_entry_has_a_written_trigger_and_cost_note() -> None:
    for entry in QUEUE:
        assert len(entry.trigger.split()) >= 20, entry.entry_id
        assert entry.cost_note.strip(), entry.entry_id
        assert entry.cost_band in COST_BANDS, entry.entry_id


def test_queue_states_closure_and_follow_up_proposals() -> None:
    """Slice AC 3: every queued leaf is proposed for closure or for a follow-up leaf."""
    closed = {leaf for e in QUEUE if e.proposal == "close" for leaf in e.leaves}
    follow_up = {leaf for e in QUEUE if e.proposal == "follow-up-leaf" for leaf in e.leaves}
    assert closed, "the queue must propose some leaves for closure"
    assert follow_up, "the queue must justify some follow-up leaves"
    assert closed | follow_up == set(QUEUED_LEAVES)
    assert not closed & follow_up
    for entry in QUEUE:
        if entry.proposal == "close":
            assert entry.closure_reason in CLOSURE_REASONS, entry.entry_id
        else:
            assert entry.closure_reason is None, entry.entry_id


def test_no_entry_schedules_production_adoption() -> None:
    """Slice AC 4: adoption is structurally None; anything else is refused at construction."""
    assert all(entry.adoption is None for entry in QUEUE)
    from dataclasses import replace

    with pytest.raises(ValueError, match="never schedules production adoption"):
        replace(QUEUE[0], adoption="nightly gate")
    # Owner routing names defects/decisions, and is the only routing channel.
    for entry in QUEUE:
        if entry.owner_routing is not None:
            assert "owner" in entry.owner_routing.lower(), entry.entry_id


def test_graduated_leaf_cannot_be_queued() -> None:
    from dataclasses import replace

    with pytest.raises(ValueError, match="#882 is GRADUATE and has nothing to queue"):
        replace(QUEUE[0], leaves=("#882",), merge_record=None)
    with pytest.raises(ValueError, match="unknown leaf"):
        replace(QUEUE[0], leaves=("#999",), merge_record=None)


def test_ranking_is_deterministic_and_input_order_independent() -> None:
    """The published order is a function of the data, not of how it is listed."""
    shuffled = list(QUEUE)
    random.Random(2973).shuffle(shuffled)
    assert rank_queue(shuffled) == rank_queue(QUEUE) == RANKED_QUEUE
    assert rank_queue(reversed(QUEUE)) == RANKED_QUEUE


def test_ranking_orders_by_proposal_then_readiness_then_cost_then_id() -> None:
    """The stated resolution key, exercised on controlled rows."""
    from dataclasses import replace

    template = QUEUE[0]

    def entry(
        entry_id: str, *, proposal: str, readiness: str, cost: str, closure: str | None
    ) -> QueueEntry:
        return replace(
            template,
            entry_id=entry_id,
            proposal=proposal,
            readiness=readiness,
            cost_band=cost,
            closure_reason=closure,
        )

    rows = (
        entry(
            "b-follow-up-runnable-high",
            proposal="follow-up-leaf",
            readiness="runnable",
            cost="high",
            closure=None,
        ),
        entry(
            "a-follow-up-blocked-owner-low",
            proposal="follow-up-leaf",
            readiness="blocked-owner",
            cost="low",
            closure=None,
        ),
        entry(
            "z-close-blocked-tooling-high",
            proposal="close",
            readiness="blocked-tooling",
            cost="high",
            closure="watch-by-default",
        ),
        entry(
            "c-follow-up-runnable-low",
            proposal="follow-up-leaf",
            readiness="runnable",
            cost="low",
            closure=None,
        ),
        entry(
            "d-close-runnable-high",
            proposal="close",
            readiness="runnable",
            cost="high",
            closure="owner-handoff-complete",
        ),
    )
    ranked = rank_queue(rows)
    assert [e.entry_id for e in ranked] == [
        "d-close-runnable-high",
        "z-close-blocked-tooling-high",
        "c-follow-up-runnable-low",
        "b-follow-up-runnable-high",
        "a-follow-up-blocked-owner-low",
    ]
    # Ties on every key break by id.
    twin = replace(rows[2], entry_id="a-close-blocked-tooling-high")
    assert [e.entry_id for e in rank_queue((rows[2], twin))] == [
        "a-close-blocked-tooling-high",
        "z-close-blocked-tooling-high",
    ]


def test_ranked_queue_puts_every_closure_before_every_follow_up() -> None:
    proposals = [e.proposal for e in RANKED_QUEUE]
    first_follow_up = proposals.index("follow-up-leaf")
    assert all(p == "close" for p in proposals[:first_follow_up])
    assert all(p == "follow-up-leaf" for p in proposals[first_follow_up:])


def test_every_cited_artifact_and_source_resolves() -> None:
    """Every path the queue cites exists at this head (a path scan, not eyeballing)."""
    for entry in QUEUE:
        for path in (*entry.artifacts, *entry.sources):
            assert (REPO_ROOT / path).exists(), f"{entry.entry_id}: {path} does not resolve"


def test_sources_are_the_merged_leaves_own_records() -> None:
    """An entry's sources are exactly its leaves' records (so the trigger is traceable)."""
    for entry in QUEUE:
        expected = {LEAF_RECORDS[leaf] for leaf in entry.leaves}
        assert set(entry.sources) == expected, entry.entry_id


def test_published_queue_document_is_rendered_from_this_data() -> None:
    """The generated section of the published queue equals ``render_queue`` output."""
    doc = REPO_ROOT / "docs" / "research" / "880-next-evidence-queue.md"
    text = doc.read_text(encoding="utf-8")
    assert text.count(QUEUE_BEGIN) == 1 and text.count(QUEUE_END) == 1
    generated = text.split(QUEUE_BEGIN, 1)[1].split(QUEUE_END, 1)[0]
    expected = render_queue(QUEUE).removeprefix(QUEUE_BEGIN).removesuffix(QUEUE_END)
    assert generated.strip("\n") == expected.strip("\n")


def test_epic_note_and_research_index_point_at_the_queue() -> None:
    """The epic note and the research index link the queue (discoverability)."""
    epic_note = (
        REPO_ROOT / "docs" / "research" / "880-advanced-verification-assurance.md"
    ).read_text(encoding="utf-8")
    assert "880-next-evidence-queue.md" in epic_note
    index = (REPO_ROOT / "docs" / "research" / "README.md").read_text(encoding="utf-8")
    assert "880-next-evidence-queue.md" in index
