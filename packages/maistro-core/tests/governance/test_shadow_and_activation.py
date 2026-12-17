"""Behavioral tests for Slice 2F shadow-mode harness and activation-gated promotion."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from maistro.governance.promotion import (
    ActivationReceipt,
    ActivationStatus,
    CandidateChange,
    EvaluationEvidence,
    PromotionApproval,
    PromotionContract,
    PromotionLedger,
    PromotionScope,
    UnknownPromotion,
)
from maistro.governance.shadow import ShadowRecorder

_NOW = datetime(2026, 12, 16, 16, 0, 0, tzinfo=UTC)

_PROTECTED = {scope: frozenset[str]() for scope in PromotionScope}


class TestShadowRecorder:
    def test_in_memory_recording_window_stats_and_cutover_readiness(self) -> None:
        recorder = ShadowRecorder()

        # Expired sample outside 1h window should not affect stats
        recorder.record(
            "router.select",
            input_data={"task": "old"},
            live="model-a",
            candidate="model-b",
            now=_NOW - timedelta(hours=2),
        )

        for idx in range(10):
            sample = recorder.record(
                "router.select",
                input_data={"task": f"code-{idx}"},
                live="model-a",
                candidate="model-a",
                now=_NOW - timedelta(minutes=10 - idx),
            )
            assert sample is not None
            assert sample.agree is True
            assert sample.input_hash.startswith("sha256:")

        stats = recorder.agreement_stats(
            "router.select",
            window_s=3600.0,
            min_samples=10,
            now=_NOW,
        )
        assert stats.total == 10
        assert stats.agree == 10
        assert stats.rate == pytest.approx(1.0)
        assert stats.candidate_errors == 0
        assert stats.ready_for_cutover is True

        # Empty point is never ready for cutover
        empty = recorder.agreement_stats("unknown.point", min_samples=1, now=_NOW)
        assert empty.total == 0
        assert empty.rate == 0.0
        assert empty.ready_for_cutover is False

    def test_swallow_exceptions_contract_never_disrupts_live_path(self, tmp_path: Path) -> None:
        recorder = ShadowRecorder()

        def live_fn() -> str:
            return "live-answer"

        def exploding_candidate() -> str:
            raise RuntimeError("candidate crashed hard")

        result = recorder.observe(
            "policy.gate",
            input_data={"req": 1},
            live_fn=live_fn,
            candidate_fn=exploding_candidate,
            now=_NOW,
        )
        assert result == "live-answer"

        samples = recorder.samples("policy.gate")
        assert len(samples) == 1
        assert samples[0].agree is False
        assert samples[0].candidate is None
        assert samples[0].candidate_error == "RuntimeError: candidate crashed hard"

        # Any candidate error blocks cutover readiness even when min_samples=1
        stats = recorder.agreement_stats(
            "policy.gate", min_samples=1, min_agreement_rate=0.0, now=_NOW
        )
        assert stats.candidate_errors == 1
        assert stats.ready_for_cutover is False

        # Exploding comparator and broken equality object also swallowed
        def bad_comparator(_a: object, _b: object) -> bool:
            raise ValueError("comparator broke")

        s2 = recorder.record(
            "policy.gate",
            input_data={"req": 2},
            live=1,
            candidate=1,
            comparator=bad_comparator,
            now=_NOW,
        )
        assert s2 is not None
        assert s2.agree is False
        assert s2.candidate_error is not None and "comparator:" in s2.candidate_error

        class _ExplodingEq:
            def __eq__(self, _other: object) -> bool:
                raise TypeError("cannot compare")

        s3 = recorder.record(
            "policy.gate",
            input_data={"req": 3},
            live=_ExplodingEq(),
            candidate=1,
            now=_NOW,
        )
        assert s3 is not None
        assert s3.agree is False
        assert s3.candidate_error is not None and "equality:" in s3.candidate_error

        # Unwritable SQLite path degrades cleanly without crashing live calls
        bad_db_parent = tmp_path / "file_as_dir"
        bad_db_parent.write_text("not a directory", encoding="utf-8")
        degraded = ShadowRecorder(db_path=bad_db_parent / "shadow.db")
        assert degraded.record("p", input_data={}, live=1, candidate=1, now=_NOW) is not None

    def test_sqlite_persistence_and_closed_connection_swallow(self, tmp_path: Path) -> None:
        db = tmp_path / "shadow.sqlite"
        with ShadowRecorder(db_path=db) as rec:
            rec.record(
                "pack.select",
                input_data={"k": "v"},
                live="pack-v1",
                candidate="pack-v1",
                now=_NOW,
            )
            rec.record(
                "pack.select",
                input_data={"k": "v2"},
                live="pack-v1",
                candidate="pack-v2",
                now=_NOW,
            )
            all_samples = rec.samples()
            assert len(all_samples) == 2

        # Re-open in fresh recorder to verify durable SQLite readback
        with ShadowRecorder(db_path=db) as reopened:
            stats = reopened.agreement_stats(
                "pack.select", min_samples=2, min_agreement_rate=0.5, now=_NOW
            )
            assert stats.total == 2
            assert stats.agree == 1
            assert stats.rate == pytest.approx(0.5)
            assert stats.ready_for_cutover is True

            # Force closed connection to test insert/read exception swallowing
            assert reopened._conn is not None
            reopened._conn.close()
            sample = reopened.record(
                "pack.select",
                input_data={"after_close": True},
                live="ok",
                candidate="ok",
                now=_NOW,
            )
            assert sample is not None
            # Falls back to memory when SQLite read fails
            assert len(reopened.samples("pack.select")) == 1

    def test_swallows_broken_serialization_naive_timestamps_and_unexpected_record_errors(
        self, tmp_path: Path
    ) -> None:
        class _Unserializable:
            def __str__(self) -> str:
                raise RuntimeError("str exploded")

            def __repr__(self) -> str:
                return "<unserializable>"

        db = tmp_path / "edge.sqlite"
        rec = ShadowRecorder(db_path=db)
        naive_now = datetime(2026, 12, 16, 16, 0, 0)
        sample = rec.record(
            "edge.point",
            input_data=_Unserializable(),
            live=_Unserializable(),
            candidate=_Unserializable(),
            comparator=lambda _a, _b: True,
            now=naive_now,
        )
        assert sample is not None
        assert sample.ts.tzinfo is UTC
        assert sample.agree is True

        # Insert raw non-JSON row directly to test _safe_json_loads fallback
        assert rec._conn is not None
        rec._conn.execute(
            "INSERT INTO shadow_samples "
            "(ts, point, input_hash, live_json, candidate_json, agree, candidate_error) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_NOW.isoformat(), "edge.point", "sha256:raw", "{not-json", "plain", 1, None),
        )
        rec._conn.commit()
        loaded = rec.samples("edge.point")
        assert loaded[-1].live == "{not-json"

        stats = rec.agreement_stats("edge.point", min_samples=2, now=naive_now)
        assert stats.total == 2
        assert stats.ready_for_cutover is True

        # In-memory samples(point=None)
        mem = ShadowRecorder()
        mem.record("a", input_data=1, live=1, candidate=1, now=_NOW)
        assert len(mem.samples()) == 1

        # Unexpected exception inside record() is swallowed and returns None
        class _BadPoint:
            def __str__(self) -> str:
                raise RuntimeError("point str exploded")

        assert mem.record(_BadPoint(), input_data=1, live=1, candidate=1, now=_NOW) is None  # type: ignore[arg-type]

        # close() swallows driver errors cleanly
        class _ExplodingConn:
            def close(self) -> None:
                raise RuntimeError("close exploded")

        rec.close()
        rec._conn = _ExplodingConn()  # type: ignore[assignment]
        rec.close()
        assert rec._conn is None


class TestActivationGatedPromotion:
    def _make_contract(self) -> PromotionContract:
        return PromotionContract(_PROTECTED, PromotionLedger())

    def _make_candidate(
        self,
        *,
        activation_criteria: tuple[str, ...] = (),
        subject: str = "pack.engineering",
    ) -> CandidateChange:
        return CandidateChange(
            scope=PromotionScope.POLICY,
            subject=subject,
            base_version=1,
            base_content_hash="hash-v1",
            proposed_content_hash="hash-v2",
            changed_refs=("policy/engineering.yaml",),
            author="pack-refinery",
            evidence=EvaluationEvidence(
                evaluation_run_ids=("run-eval-1",),
                evaluator_versions={"shadow-judge": "v1"},
            ),
            activation_criteria=activation_criteria,
        )

    def _make_approval(self) -> PromotionApproval:
        return PromotionApproval(
            approver="human:maintainer",
            reason="shadow agreement passed",
            policy_id="activation-gated-v1",
        )

    def test_record_without_criteria_reports_not_declared(self) -> None:
        contract = self._make_contract()
        record = contract.promote(
            self._make_candidate(activation_criteria=()),
            self._make_approval(),
            current_version=1,
            current_content_hash="hash-v1",
        )
        assert record.activation_status is ActivationStatus.NOT_DECLARED
        assert contract.ledger.activation_status(record.record_id) is ActivationStatus.NOT_DECLARED

    @pytest.mark.ac("SPEC-121626-52fd/AC-15")
    def test_activation_lifecycle_criteria_pending_to_unproven_to_verified(self) -> None:
        contract = self._make_contract()
        record = contract.promote(
            self._make_candidate(
                activation_criteria=("shadow_agreement>=0.95", "canary_error_rate==0"),
            ),
            self._make_approval(),
            current_version=1,
            current_content_hash="hash-v1",
        )
        assert record.activation_status is ActivationStatus.CRITERIA_PENDING
        assert (
            contract.ledger.activation_status(record.record_id) is ActivationStatus.CRITERIA_PENDING
        )

        # 1 of 2 criteria passed -> ACTIVATED_UNPROVEN (missing second criterion)
        r1 = ActivationReceipt(
            criterion="shadow_agreement>=0.95",
            outcome="pass",
            evidence="run-shadow-100: 100/100 agree",
            recorded_at=_NOW,
            recorded_by="verifier-bot",
        )
        status1 = contract.ledger.record_activation_receipt(record.record_id, r1)
        assert status1 is ActivationStatus.ACTIVATED_UNPROVEN

        # Second criterion fails -> still ACTIVATED_UNPROVEN
        r2_fail = ActivationReceipt(
            criterion="canary_error_rate==0",
            outcome="fail",
            evidence="canary-1: 1 timeout",
            recorded_at=_NOW + timedelta(minutes=5),
            recorded_by="verifier-bot",
        )
        status2 = contract.ledger.record_activation_receipt(record.record_id, r2_fail)
        assert status2 is ActivationStatus.ACTIVATED_UNPROVEN

        # Re-run of second criterion passes -> VERIFIED (never auto-promoted a new version!)
        r2_pass = ActivationReceipt(
            criterion="canary_error_rate==0",
            outcome="pass",
            evidence="canary-2: 0 errors over 50 runs",
            recorded_at=_NOW + timedelta(minutes=15),
            recorded_by="verifier-bot",
        )
        status3 = contract.ledger.record_activation_receipt(record.record_id, r2_pass)
        assert status3 is ActivationStatus.VERIFIED
        assert contract.ledger.activation_status(record.record_id) is ActivationStatus.VERIFIED
        assert len(contract.ledger.records()) == 1  # never auto-promoted

        trace = contract.ledger.trace(PromotionScope.POLICY, "pack.engineering", 2)
        assert trace is not None
        assert trace.activation_status is ActivationStatus.VERIFIED
        assert trace.activation_receipts == (r1, r2_fail, r2_pass)

        # Direct derived property on PromotionRecord also matches
        with_receipts = dataclasses.replace(record, activation_receipts=(r1, r2_pass))
        assert with_receipts.activation_status is ActivationStatus.VERIFIED
        partial_record = dataclasses.replace(record, activation_receipts=(r1,))
        assert partial_record.activation_status is ActivationStatus.ACTIVATED_UNPROVEN

    def test_validation_rejects_undeclared_criteria_unknown_record_and_blank_fields(self) -> None:
        contract = self._make_contract()
        with pytest.raises(ValueError, match="activation_criteria"):
            self._make_candidate(activation_criteria=("   ",))

        with pytest.raises(ValueError):
            ActivationReceipt(" ", "pass", "ev", _NOW, "op")
        with pytest.raises(ValueError):
            ActivationReceipt("c1", "maybe", "ev", _NOW, "op")  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            ActivationReceipt("c1", "pass", " ", _NOW, "op")
        with pytest.raises(ValueError):
            ActivationReceipt("c1", "pass", "ev", _NOW, " ")

        receipt = ActivationReceipt("undeclared", "pass", "ev", _NOW, "op")
        with pytest.raises(UnknownPromotion):
            contract.ledger.record_activation_receipt("missing:id:v1", receipt)
        with pytest.raises(UnknownPromotion):
            contract.ledger.activation_status("missing:id:v1")
        with pytest.raises(UnknownPromotion):
            contract.ledger.activation_receipts("missing:id:v1")

        record = contract.promote(
            self._make_candidate(activation_criteria=("only_declared",)),
            self._make_approval(),
            current_version=1,
            current_content_hash="hash-v1",
        )
        with pytest.raises(ValueError, match="not in declared activation_criteria"):
            contract.ledger.record_activation_receipt(record.record_id, receipt)
