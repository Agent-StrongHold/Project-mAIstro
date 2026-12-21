"""Auto-promotion logic for learnings.

When a learning's hit_count crosses the promotion threshold,
it graduates to 'promoted' status and optionally triggers
skill mutation via the SkillForge protocol.

Three promotion postures, most-governed first:

- **Gauntlet** (`gauntlet=`): a threshold-crossing learning is only a
  *candidate*. An independent Gauntlet evaluates it across contexts other than
  the one that produced it, and only an accepted candidate promotes — with the
  exact evaluation Runs, evaluator version and frozen-content hash recorded on
  the promoted learning. Local success alone cannot create shared
  institutional knowledge (M4-B2). Rejected candidates stay active and local,
  evidence intact.
- **Approval gate** (`approval_gate=`): learnings queue for human approval.
- **Legacy**: threshold-crossing learnings auto-promote (unchanged behavior
  for existing callers).

Failure knowledge is retained, not discarded: :meth:`capture_anti_patterns`
(#121, M4-B5) turns repeatedly-followed-into-failure learnings into retained
``ANTI_PATTERN`` rows — still promotable through the same Gauntlet.

Ported from Stronghold.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from maistro.governance.promotion import (
    CandidateChange,
    DuplicateEffect,
    EffectMeasurement,
    EvaluationEvidence,
    PromotionApproval,
    PromotionContract,
    PromotionLedger,
    PromotionRecord,
    PromotionRefused,
    PromotionScope,
    PromotionTrace,
)
from maistro.memory.learnings.evidence import DEFAULT_MIN_PROMOTION_CONFIDENCE, promotion_blockers
from maistro.memory.learnings.lifecycle import effectiveness
from maistro.persistence.learning_scope import matches_learning_scope
from maistro.protocols.memory import AntiPatternSink, IneffectiveLearningSource
from maistro.types.memory import (
    ANTI_PATTERN_CONFIDENCE_FLOOR,
    EpistemicType,
)

if TYPE_CHECKING:
    from maistro.memory.learnings.approval import LearningApprovalGate
    from maistro.memory.learnings.gauntlet import GauntletVerdict, LearningGauntlet
    from maistro.memory.mutations import InMemorySkillMutationStore
    from maistro.protocols.memory import LearningStore
    from maistro.protocols.skills import SkillForge
    from maistro.types.memory import Learning

logger = logging.getLogger(__name__)


# --- the learning family's mapping onto the canonical promotion ledger -------
#
# ADR-100126-a9c4 (as amended for #2942) adopts the canonical promotion ledger
# for learnings: a REPERTOIRE commit maps onto a :class:`PromotionRecord`
# whose evidence is the Gauntlet verdict's validation Run ids and evaluator
# versions, and whose later effect measurements attach through
# :meth:`PromotionLedger.attach_effect`. What follows is that mapping — not a
# second ledger. It owns the vocabulary the mapping needs and nothing else:
#
# * :func:`learning_subject` / :func:`parse_learning_subject` — the canonical
#   ledger subject for one learning row, carrying the org so a trace read can
#   enforce the org boundary without a side table;
# * :func:`learning_version_payload` — the family's versioned content: the
#   frozen candidate content hash qualified by the stage it is committed at.
#   A repertoire commitment changes the stage, never the frozen content the
#   Gauntlet judged, so the payload makes the stage move the "change" a
#   version mints (the contract's no-op fence stays meaningful for a family
#   whose promotions are commitments rather than content edits);
# * :func:`learning_promotion_candidate` / :func:`learning_promotion_approval`
#   — the candidate and approval the Gauntlet door's verdict maps onto. The
#   producing path (``author="learning"``) never decides its own promotion:
#   the deciding authority is the independent Gauntlet acting as
#   ``Actor.SYSTEM`` (ADR-057), so the self-approval fence holds by
#   construction;
# * :class:`LearningEffectSnapshot` — one org-scoped read row of the measured
#   effect: the learning's ``effectiveness`` (``None`` = unmeasured, never
#   conflated with "no effect") joined with the record id and the exact
#   validation and effect Run ids.
#
# The records live in the canonical :class:`PromotionLedger` wired at
# composition time; nothing here stores, caches or re-derives them. The
# mapping lives beside its only consumer — the promoter is the one object
# that mints records and attaches effects until the container wiring lands —
# so the promotion surface stays one module until a second consumer exists.

#: The authoring path a learning candidate records. The enum of provenance
#: paths the contract's docstring names ("rsi", "evolve", "learning",
#: "human:<id>") already reserved this name; the self-approval fence reads it,
#: and the Gauntlet's SYSTEM authority is what keeps it from approving itself.
LEARNING_AUTHOR = "learning"

#: The approval policy a Gauntlet-gated learning promotion records. A record
#: that cannot say what policy allowed it cannot be audited (ADR-100126-a9c4);
#: the learning family's policy is the independent Gauntlet, not a human queue.
LEARNING_APPROVAL_POLICY = "learning-gauntlet-validation"

#: The repertoire stage a promotion commits, as spelled in the version
#: payload. Literal rather than the ``LearningStage`` enum so the mapping
#: stays import-light (the payload is a hash input, not a type).
REPERTOIRE_STAGE = "repertoire"


def learning_subject(org_id: str, learning_id: int) -> str:
    """The canonical-ledger subject for one learning row.

    The org is part of the subject, not an afterthought: a trace read can
    then enforce the org boundary from the record itself, and two orgs never
    share a subject even for a coincidentally equal numeric id. ``#`` is the
    separator because an org id containing one would be indistinguishable
    from a different (org, id) pair — org ids with ``#`` are therefore not
    ledger-addressable, which the parse refuses rather than mis-resolving.
    """
    return f"{org_id}#{learning_id}"


def parse_learning_subject(subject: str) -> tuple[str, int] | None:
    """Split a ledger subject back into ``(org_id, learning_id)``.

    ``None`` for any subject that is not a learning subject: the caller's
    fallback is "not ours", never a guessed identity.
    """
    name, sep, raw_id = subject.rpartition("#")
    if not sep or not raw_id.isdigit():
        return None
    learning_id = int(raw_id)
    if learning_id <= 0:
        return None
    return name, learning_id


def learning_version_payload(frozen_content_hash: str, stage: str) -> str:
    """Hash the family's versioned payload: frozen content *at a stage*.

    The frozen half is exactly the hash the Gauntlet minted for the candidate
    (``learning_content_hash``), so a payload names one frozen content and one
    commitment stage — the two facts a repertoire commitment actually
    changes. The frozen content hash itself remains recoverable verbatim from
    the promoted row's ``validation_content_hash``; this payload is the
    ledger's version identity, not a re-hash of the text.
    """
    payload = json.dumps({"frozen": frozen_content_hash, "stage": stage}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def learning_promotion_candidate(
    learning: object,
    verdict: object,
    *,
    base_version: int,
    base_content_hash: str,
    stage: str,
) -> CandidateChange:
    """Map one Gauntlet-accepted verdict onto the contract's candidate.

    ``stage`` is the version the candidate is cut from — the row's stage
    BEFORE the store flips it (a store may hand back the live row, whose
    stage the promotion just moved, so the caller pins the pre-promotion
    stage explicitly rather than re-reading the row). ``verdict`` is the
    accepted :class:`~maistro.memory.learnings.gauntlet.GauntletVerdict`.
    The evidence is the verdict's own provenance: the exact validation Runs
    and the evaluator version that judged them — the contract refuses
    evidence citing no Runs, which is precisely the fail-closed posture the
    Gauntlet door already enforces.
    """
    evaluator_name = str(getattr(verdict, "evaluator_name", "") or getattr(verdict, "gauntlet", ""))
    evaluator_version = str(getattr(verdict, "evaluator_version", ""))
    subject = learning_subject(
        str(getattr(learning, "org_id", "") or ""), int(getattr(learning, "id", None) or 0)
    )
    return CandidateChange(
        scope=PromotionScope.LEARNING,
        subject=subject,
        base_version=base_version,
        base_content_hash=base_content_hash,
        proposed_content_hash=learning_version_payload(
            str(getattr(verdict, "content_hash", "")), REPERTOIRE_STAGE
        ),
        changed_refs=(f"learning/{subject}",),
        author=LEARNING_AUTHOR,
        evidence=EvaluationEvidence(
            evaluation_run_ids=tuple(getattr(verdict, "evaluation_run_ids", ()) or ()),
            evaluator_versions={evaluator_name: evaluator_version} if evaluator_name else {},
        ),
    )


def learning_promotion_approval(verdict: object) -> PromotionApproval:
    """The approval a Gauntlet-accepted verdict carries.

    The approver and deciding authority are the independent evaluator
    acting as ``Actor.SYSTEM`` — the only reading of "the evaluator, not the
    producer, promotes" that also holds the self-approval fence (the
    producing path is ``learning``; the authority is not).
    """
    evaluator_name = str(getattr(verdict, "evaluator_name", "") or getattr(verdict, "gauntlet", ""))
    reason = str(getattr(verdict, "reason", "") or "")
    return PromotionApproval(
        approver=evaluator_name or "independent-gauntlet",
        reason=reason or "Gauntlet-accepted independent validation",
        policy_id=LEARNING_APPROVAL_POLICY,
        authority="system",
    )


@dataclass(frozen=True)
class LearningEffectSnapshot:
    """One org-scoped read row of a repertoire learning's measured effect.

    ``effectiveness`` follows the lifecycle's rule: ``None`` when no later
    Run has used the learning yet — zero uses is "no measurement", not "no
    effect". ``record_id`` is ``None`` when the composition has no canonical
    ledger wired (or the promotion predates it): the counters still measure,
    the ledger just cannot trace them. ``validation_run_ids`` prefers the
    record's evidence (the canonical trace) and falls back to the row's
    recorded provenance.
    """

    learning_id: int
    org_id: str
    status: str
    stage: str
    effectiveness: float | None
    record_id: str | None
    validation_run_ids: tuple[str, ...]
    effect_run_ids: tuple[str, ...]


# --- end of the canonical-ledger mapping ------------------------------------


class LearningPromoter:
    """Checks and executes promotions with an optional approval gate or Gauntlet.

    A configured Gauntlet takes precedence over the approval gate: the
    question "has this measurably helped independent Runs?" decides
    promotion, and the human queue answers a different one. Without a
    Gauntlet, an approval gate (if configured) queues candidates for a
    human; with neither, promotion is automatic (legacy behavior).
    """

    def __init__(
        self,
        learning_store: LearningStore,
        *,
        threshold: int = 5,
        min_confidence: float = DEFAULT_MIN_PROMOTION_CONFIDENCE,
        skill_forge: SkillForge | None = None,
        mutation_store: InMemorySkillMutationStore | None = None,
        approval_gate: LearningApprovalGate | None = None,
        gauntlet: LearningGauntlet | None = None,
        promotion_contract: PromotionContract | None = None,
    ) -> None:
        self._store = learning_store
        self._threshold = threshold
        self._min_confidence = min_confidence
        self._forge = skill_forge
        self._mutation_store = mutation_store
        self._approval_gate = approval_gate
        self._gauntlet = gauntlet
        # The canonical promotion contract (ADR-100126-a9c4): when wired, a
        # Gauntlet-accepted repertoire commit maps onto a PromotionRecord in
        # the contract's ledger and later Run outcomes attach as effect
        # measurements. Never a parallel learning ledger — the contract's
        # ledger is the record store, this promoter only writes through the
        # contract's promotion path.
        self._promotion_contract = promotion_contract

    async def check_and_promote(self, org_id: str = "") -> list[Learning]:
        """Check for learnings that should be promoted.

        With a Gauntlet: only Gauntlet-accepted candidates promote, carrying
        their validation provenance.
        With an approval gate: creates approval requests (pending state).
        Without either: auto-promotes immediately (legacy behavior).

        Returns the list of newly promoted learnings.
        """
        if self._gauntlet:
            return await self._check_with_gauntlet(org_id)
        if self._approval_gate:
            return await self._check_with_gate(org_id)
        return await self._check_auto(org_id)

    async def record_effect(
        self,
        learning_ids: list[int],
        *,
        run_id: str,
        success: bool,
        org_id: str = "",
    ) -> None:
        """Attach one later Run's outcome to the canonical promotion record.

        The turn path records the counters (``mark_outcome``) and then names
        the exact canonical Run that produced them here, so a repertoire
        learning's measured effect is traceable: the record cites the Runs
        that measured it, exactly as it cites the Runs that validated it
        (ADR-100126-a9c4's traceability shape — record id → evaluation Run
        ids → effect Run ids).

        Only learnings with a standing promotion record measure through the
        ledger: a recall-injected row still moves its counters, but without a
        record there is nothing to trace and nothing is fabricated. A blank
        ``run_id`` records no effect at all — an effect measurement that
        cannot name its Runs is precisely what the contract refuses.
        """
        if not learning_ids or not run_id.strip():
            return
        ledger = self._promotion_ledger()
        if ledger is None:
            return
        summary = "success-after-use" if success else "failure-after-use"
        for learning_id in learning_ids:
            record = self._newest_standing_record(
                learning_subject(org_id, learning_id), ledger=ledger
            )
            if record is None:
                continue
            effect = EffectMeasurement(
                measurement_id=f"{record.record_id}:{run_id}",
                run_ids=(run_id,),
                summary=summary,
            )
            try:
                ledger.attach_effect(record.record_id, effect)
            except DuplicateEffect:
                # The same Run reporting the same outcome twice records one
                # measurement, not two: attaching is idempotent per Run.
                continue
            except PromotionRefused as exc:
                logger.warning(
                    "Effect measurement for learning #%d against %s refused: %s",
                    learning_id,
                    record.record_id,
                    exc,
                )

    async def effect_report(
        self,
        *,
        org_id: str = "",
        limit: int = 200,
    ) -> list[LearningEffectSnapshot]:
        """The measured effect of every promoted learning in scope, org-scoped.

        The read is the supported surface for "what did promotion buy us":
        per repertoire learning, the ``effectiveness`` read (``None`` stays
        distinguishable from ``0.0`` — unmeasured is not neutral) joined with
        the canonical record id and the exact validation and effect Run ids.
        Scope follows the store's own rule: ``org_id`` is exact, so a caller
        sees only its org's learnings and a blank org only the no-org pool.
        Reads mutate nothing — this is a report, never a write path.
        """
        promoted = await self._store.get_promoted(org_id=org_id)
        ledger = self._promotion_ledger()
        snapshots: list[LearningEffectSnapshot] = []
        for lr in promoted[:limit]:
            record = (
                self._newest_standing_record(learning_subject(lr.org_id, lr.id or 0), ledger=ledger)
                if ledger is not None
                else None
            )
            trace = (
                ledger.trace(PromotionScope.LEARNING, record.subject, record.new_version)
                if ledger is not None and record is not None
                else None
            )
            snapshots.append(
                LearningEffectSnapshot(
                    learning_id=lr.id or 0,
                    org_id=lr.org_id,
                    status=lr.status,
                    stage=lr.stage.value,
                    effectiveness=effectiveness(lr),
                    record_id=record.record_id if record is not None else None,
                    validation_run_ids=(
                        tuple(record.evidence.evaluation_run_ids)
                        if record is not None
                        else tuple(lr.validation_run_ids)
                    ),
                    effect_run_ids=(
                        tuple(
                            run_id
                            for effect in (trace.effects if trace is not None else ())
                            for run_id in effect.run_ids
                        )
                    ),
                )
            )
        return snapshots

    def promotion_trace(self, record_id: str, *, org_id: str = "") -> PromotionTrace | None:
        """The canonical trace for one promotion record id, org-checked.

        ``None`` when the record does not exist *or* belongs to another org —
        a caller must not be able to use a refused read as an existence
        oracle for another org's records. The trace carries everything the
        end-to-end question needs: the record (whose evidence cites the
        validation Run ids) and the appended effect measurements (each
        citing the later Run ids that produced it).
        """
        ledger = self._promotion_ledger()
        if ledger is None or not record_id.strip():
            return None
        for record in ledger.records():
            if record.record_id != record_id or record.scope is not PromotionScope.LEARNING:
                continue
            parsed = parse_learning_subject(record.subject)
            if parsed is None or parsed[0] != org_id:
                return None
            return ledger.trace(record.scope, record.subject, record.new_version)
        return None

    def _promotion_ledger(self) -> PromotionLedger | None:
        """The canonical ledger this composition records into, if any."""
        return self._promotion_contract.ledger if self._promotion_contract else None

    def _newest_standing_record(
        self, subject: str, *, ledger: PromotionLedger
    ) -> PromotionRecord | None:
        """The newest promotion record for *subject* that no reversal has undone.

        Later outcomes measure the promotion that is standing, not one a
        reversal already retired; a reversed newest record leaves older
        records unrevived — the family's reversal is a demotion, not a
        rotation back through history.
        """
        records = [
            record
            for record in ledger.records()
            if record.scope is PromotionScope.LEARNING and record.subject == subject
        ]
        for record in reversed(records):  # ledger.records() is oldest-first
            trace = ledger.trace(record.scope, record.subject, record.new_version)
            if trace is not None and not trace.reversals:
                return record
        return None

    def _record_promotion(self, promoted: Learning, verdict: Any, *, prior_stage: str) -> None:
        """Map a Gauntlet-accepted repertoire commit onto the canonical ledger.

        The contract is the only promotion path: the verdict's evidence and
        the SYSTEM authority the approval records pass its fences (the
        producing path never approves itself), and the minted record is what
        later effect measurements attach to. A refusal or a ledger failure is
        contained to this candidate and logged — the store's promotion already
        happened, so the row's own provenance remains the fallback audit
        trail and the ledger must never break the caller's turn.
        """
        if self._promotion_contract is None:
            return
        subject = learning_subject(promoted.org_id, promoted.id or 0)
        try:
            ledger = self._promotion_contract.ledger
            prior_version = ledger.latest_version(PromotionScope.LEARNING, subject) or 0
            if prior_version > 0:
                prior_trace = ledger.trace(PromotionScope.LEARNING, subject, prior_version)
                if prior_trace is not None:
                    current_content_hash = prior_trace.record.content_hash
                else:
                    current_content_hash = learning_version_payload(
                        str(verdict.content_hash), prior_stage
                    )
            else:
                current_content_hash = learning_version_payload(
                    str(verdict.content_hash), prior_stage
                )
            record = self._promotion_contract.promote(
                learning_promotion_candidate(
                    promoted,
                    verdict,
                    base_version=prior_version,
                    base_content_hash=current_content_hash,
                    stage=prior_stage,
                ),
                learning_promotion_approval(verdict),
                current_version=prior_version,
                current_content_hash=current_content_hash,
            )
        except PromotionRefused as exc:
            logger.warning(
                "Canonical promotion record for learning #%s refused (%s); the row's "
                "own validation provenance remains the audit trail",
                promoted.id,
                exc.rule,
            )
            return
        except Exception:
            logger.exception(
                "Canonical promotion record for learning #%s failed; the row's own "
                "validation provenance remains the audit trail",
                promoted.id,
            )
            return
        logger.info(
            "Canonical promotion record %s minted for learning #%d (validation runs=%d)",
            record.record_id,
            promoted.id,
            len(record.evidence.evaluation_run_ids),
        )

    async def _check_auto(self, org_id: str = "") -> list[Learning]:
        """Legacy auto-promotion (no gate)."""
        promoted = await self._store.check_auto_promotions(
            self._threshold, org_id=org_id, min_confidence=self._min_confidence
        )
        for learning in promoted:
            logger.info(
                "Auto-promoted learning #%s (hits=%d): %s",
                learning.id,
                learning.hit_count,
                learning.learning[:80],
            )
            if learning.tool_name and self._forge:
                await self._try_mutate_skill(learning)
        return promoted

    async def _check_with_gauntlet(self, org_id: str = "") -> list[Learning]:
        """Gauntlet-gated promotion: evaluate candidates, promote only the accepted.

        The threshold makes a learning a candidate; it does not promote. Each
        candidate is evaluated independently (the Gauntlet freezes the
        candidate and judges evaluation Runs the producer did not take part
        in). A rejected candidate's row is left exactly as it is — `active`,
        scoped where it was learned, outcome counters intact — so failure
        keeps its evidence while the collective repertoire stays closed to
        it. On acceptance, `promote_learning` flips the row and writes the
        verdict's provenance: the exact evaluation Run ids, the evaluator
        version, and the frozen-content hash that was validated.
        """
        assert self._gauntlet is not None
        promoted: list[Learning] = []

        # Same candidate enumeration as the gate path: find_relevant("")
        # scores nothing, so list_all plus the org scoping that
        # check_auto_promotions applies is the honest candidate set.
        all_candidates = await self._store.list_all(org_id=org_id, limit=10_000)
        candidates = [lr for lr in all_candidates if org_id or not lr.org_id]
        for lr in candidates:
            updated = await self._evaluate_candidate(lr)
            if updated is not None:
                promoted.append(updated)

        return promoted

    async def _evaluate_candidate(self, lr: Learning) -> Learning | None:
        """Run one candidate through the Gauntlet; promote it only on acceptance.

        Returns the promoted Learning, or None when the candidate is not due
        (below threshold, not active), was rejected, could not be evaluated,
        or raced away before its row could be flipped. Each outcome is logged
        with its own reason; none raises — a failed candidate costs its own
        promotion, never the caller's pass.
        """
        assert self._gauntlet is not None
        if lr.hit_count < self._threshold or lr.status != "active":
            return None
        # A candidate whose evaluation cannot complete (transient trial
        # Run or evaluator failure) is not a rejected candidate: it stays
        # active here and is re-evaluated on a later pass. The failure is
        # contained to this candidate so the remaining candidates are
        # still considered and promotion never breaks the caller, which
        # awaits this inline before persisting the Run.
        try:
            verdict = await self._gauntlet.evaluate(lr)
        except Exception:
            logger.exception(
                "Gauntlet evaluation failed for learning #%s; leaves it active for retry",
                lr.id,
            )
            return None
        if not verdict.ok:
            logger.info(
                "Gauntlet rejected learning #%s (%s): stays active and local",
                lr.id,
                verdict.reason,
            )
            return None
        return await self._promote_validated(lr, verdict)

    async def _promote_validated(self, lr: Learning, verdict: GauntletVerdict) -> Learning | None:
        """Promote one Gauntlet-accepted candidate, stamping the verdict's provenance.

        Writes the verdict's audit trail onto the promoted row: the exact
        evaluation Run ids, the evaluator version, and the frozen-content
        hash that was validated. Returns None when the row raced away or
        left scope between enumeration and promotion — not ours to resurrect.
        """
        # Pin the pre-promotion stage BEFORE the store call: the in-memory
        # store hands back the live row, whose stage the promotion flips
        # underneath it — reading it afterwards would mint the payload the
        # no-op fence refuses.
        prior_stage = lr.stage.value
        updated = await self._store.promote_learning(
            lr.id or 0,
            org_id=lr.org_id,
            validated_by=verdict.evaluator_name or verdict.gauntlet,
            evaluator_version=verdict.evaluator_version,
            validated_at=datetime.now(UTC),
            validation_run_ids=verdict.evaluation_run_ids,
            validation_content_hash=verdict.content_hash,
        )
        if updated is None:
            return None
        # The canonical ledger (ADR-100126-a9c4, as amended): the repertoire
        # commit maps onto a PromotionRecord whose evidence is the verdict's
        # validation Run ids and evaluator versions. Contained — the store's
        # own provenance stays the audit trail if the ledger refuses.
        self._record_promotion(updated, verdict, prior_stage=prior_stage)
        logger.info(
            "Gauntlet-validated promotion: learning #%d (runs=%d, evaluator=%s@%s)",
            updated.id,
            len(verdict.evaluation_run_ids),
            verdict.evaluator_name,
            verdict.evaluator_version,
        )
        if updated.tool_name and self._forge:
            await self._try_mutate_skill(updated)
        return updated

    async def capture_anti_patterns(
        self,
        org_id: str = "",
        *,
        min_uses: int = 3,
    ) -> list[Learning]:
        """Turn repeatedly-followed-into-failure learnings into anti-patterns (#121).

        Failure knowledge is retained, not discarded: the learning is
        reclassified ``ANTI_PATTERN`` and its confidence is lifted to the
        anti-pattern floor, because it cost real failures to learn and a later
        Run must not re-buy them. The row stays ``active`` at its captured
        stage (``MEMORY`` under ADR-103: reclassification is not assertion) --
        joining the repertoire still requires the Gauntlet like any other
        learning.

        Requires a store that can name its ineffective learnings; one that
        cannot simply yields nothing to capture. A store that also implements
        :class:`AntiPatternSink` has the reclassification written back: the
        SQL twins return detached row copies, so without the write the
        decision would evaporate with the copy and the next process would
        re-learn the anti-pattern by re-buying the failure.
        """
        source = self._store if isinstance(self._store, IneffectiveLearningSource) else None
        if source is None:
            return []
        sink = self._store if isinstance(self._store, AntiPatternSink) else None
        captured: list[Learning] = []
        for lr in await source.list_ineffective(min_uses):
            if not matches_learning_scope(lr, org_id=org_id):
                continue
            if lr.epistemic_type is EpistemicType.ANTI_PATTERN:
                continue
            lr.epistemic_type = EpistemicType.ANTI_PATTERN
            # An unmeasured row lifts from 0.0: the capture itself is the
            # measurement (the failures it cost are the evidence) (M4-B3).
            lr.confidence = max(lr.confidence or 0.0, ANTI_PATTERN_CONFIDENCE_FLOOR)
            if sink is not None and lr.id is not None:
                await sink.mark_anti_pattern(lr.id, ANTI_PATTERN_CONFIDENCE_FLOOR, org_id=lr.org_id)
            captured.append(lr)
        return captured

    async def _check_with_gate(self, org_id: str = "") -> list[Learning]:
        """Gate-aware promotion: queue for approval + process approved."""
        assert self._approval_gate is not None
        promoted: list[Learning] = []

        # Enumerate real candidates. find_relevant("") scores 0 for every
        # learning (no trigger key can match an empty query), so it returns an
        # empty list and nothing ever reaches pending_approval. Use list_all and
        # apply the same org scoping as check_auto_promotions: an empty org_id
        # means "only learnings without an org".
        all_candidates = await self._store.list_all(org_id=org_id, limit=10_000)
        candidates = [lr for lr in all_candidates if org_id or not lr.org_id]
        for lr in candidates:
            # The threshold is this promoter's knob; the evidence half is the
            # shared verdict (M4-B3): a learning without validation evidence
            # never reaches the queue, however often it was hit.
            if lr.hit_count >= self._threshold and self._promotable_candidate(lr):
                self._approval_gate.request_approval(
                    learning_id=lr.id or 0,
                    org_id=lr.org_id,
                    learning_preview=lr.learning[:200],
                    tool_name=lr.tool_name,
                    hit_count=lr.hit_count,
                )

        approved_ids = self._approval_gate.get_approved_ids()
        for lid in approved_ids:
            for lr in candidates:
                # The evidence verdict is re-evaluated at consumption time, not
                # only when the request was queued: outcomes recorded while an
                # approval sat pending can sink confidence below the floor, and
                # a stale approval must not bypass the rule the queue enforces
                # (M4-B3). Candidates were re-enumerated from the store this
                # pass, so _promotable_candidate sees the current measured
                # confidence.
                if lr.id == lid and self._promotable_candidate(lr):
                    logger.info(
                        "Gate-approved promotion: learning #%d (hits=%d)",
                        lid,
                        lr.hit_count,
                    )
                    if lr.tool_name and self._forge:
                        await self._try_mutate_skill(lr)
                    self._approval_gate.mark_promoted(lid)
                    promoted.append(lr)

        return promoted

    def _promotable_candidate(self, lr: Learning) -> bool:
        """Whether the learning may reach the approval queue at all.

        Status first, then the shared evidence verdict (M4-B3): the gate
        queues candidates for a human, but the human is the second check,
        not the only one.
        """
        return lr.status == "active" and not promotion_blockers(
            lr, min_confidence=self._min_confidence
        )

    async def _try_mutate_skill(self, learning: Learning) -> None:
        """Attempt to mutate a skill based on a promoted learning."""
        if not self._forge:
            return

        try:
            result = await self._forge.mutate(learning.tool_name, learning)
            if result.get("status") == "mutated" and self._mutation_store:
                from maistro.types.memory import SkillMutation

                mutation = SkillMutation(
                    skill_name=learning.tool_name,
                    learning_id=learning.id or 0,
                    old_prompt_hash=result.get("old_hash", ""),
                    new_prompt_hash=result.get("new_hash", ""),
                )
                await self._mutation_store.record(mutation)
                logger.info(
                    "Skill mutated: %s from learning #%s (%s -> %s)",
                    learning.tool_name,
                    learning.id,
                    result.get("old_hash", ""),
                    result.get("new_hash", ""),
                )
            elif result.get("status") == "error":
                logger.warning(
                    "Skill mutation failed for %s: %s",
                    learning.tool_name,
                    result.get("error"),
                )
        except Exception as e:
            logger.warning("Skill mutation exception for %s: %s", learning.tool_name, e)
