"""The learning family's mapping onto the canonical promotion ledger.

ADR-100126-a9c4 (as amended for #2942) adopts the canonical promotion ledger
for learnings: a REPERTOIRE commit maps onto a :class:`PromotionRecord`
whose evidence is the Gauntlet verdict's validation Run ids and evaluator
versions, and whose later effect measurements attach through
:meth:`PromotionLedger.attach_effect`. This module is that mapping — not a
second ledger. It owns the vocabulary the mapping needs and nothing else:

* :func:`learning_subject` / :func:`parse_learning_subject` — the canonical
  ledger subject for one learning row, carrying the org so a trace read can
  enforce the org boundary without a side table;
* :func:`learning_version_payload` — the family's versioned content: the
  frozen candidate content hash qualified by the stage it is committed at.
  A repertoire commitment changes the stage, never the frozen content the
  Gauntlet judged, so the payload makes the stage move the "change" a
  version mints (the contract's no-op fence stays meaningful for a family
  whose promotions are commitments rather than content edits);
* :func:`learning_promotion_candidate` / :func:`learning_promotion_approval`
  — the candidate and approval the Gauntlet door's verdict maps onto. The
  producing path (``author="learning"``) never decides its own promotion:
  the deciding authority is the independent Gauntlet acting as
  ``Actor.SYSTEM`` (ADR-057), so the self-approval fence holds by
  construction;
* :class:`LearningEffectSnapshot` — one org-scoped read row of the measured
  effect: the learning's ``effectiveness`` (``None`` = unmeasured, never
  conflated with "no effect") joined with the record id and the exact
  validation and effect Run ids.

The records live in the canonical :class:`PromotionLedger` wired at
composition time; nothing here stores, caches or re-derives them.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from maistro.governance.promotion import (
    CandidateChange,
    EvaluationEvidence,
    PromotionApproval,
    PromotionScope,
)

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
#: payload. Literal rather than the ``LearningStage`` enum so this module
#: stays import-light (governance must not pull the memory stack).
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
) -> CandidateChange:
    """Map one Gauntlet-accepted verdict onto the contract's candidate.

    ``learning`` is the pre-promotion row (its stage names the version the
    candidate is cut from) and ``verdict`` the accepted
    :class:`~maistro.memory.learnings.gauntlet.GauntletVerdict`. The evidence
    is the verdict's own provenance: the exact validation Runs and the
    evaluator version that judged them — the contract refuses evidence
    citing no Runs, which is precisely the fail-closed posture the Gauntlet
    door already enforces.
    """
    evaluator_name = str(getattr(verdict, "evaluator_name", "") or getattr(verdict, "gauntlet", ""))
    evaluator_version = str(getattr(verdict, "evaluator_version", ""))
    stage = str(getattr(learning, "stage", "").value if getattr(learning, "stage", None) else "memory")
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


__all__ = [
    "LEARNING_APPROVAL_POLICY",
    "LEARNING_AUTHOR",
    "REPERTOIRE_STAGE",
    "LearningEffectSnapshot",
    "learning_promotion_approval",
    "learning_promotion_candidate",
    "learning_subject",
    "learning_version_payload",
    "parse_learning_subject",
]
