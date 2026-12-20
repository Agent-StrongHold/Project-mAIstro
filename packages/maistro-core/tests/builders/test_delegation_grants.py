"""Behavioral and Hypothesis property tests for Slice 2A delegation grants and approval gates."""

from __future__ import annotations

import asyncio
import math
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from maistro.builders.grants import (
    APPROVAL_REQUIRED_EFFECTS,
    DelegationGrant,
    EffectApprovalRecord,
    GrantCostBudget,
    GrantLease,
    GrantRejectedError,
    GrantScope,
    HmacGrantSignatureVerifier,
    check_effect_approval_gate,
    grant_digest,
    lease_heartbeat,
    requires_human_approval,
    sign_delegation_grant,
    validate_delegation_grant,
    verify_grant_signature,
)
from maistro.security._types import AuthContext
from maistro.security.sentinel.authz_types import Principal, Tier
from maistro.security.sentinel.policy import Sentinel
from maistro.security.sentinel.rlphd import RlphdModel, RlphdThresholdStore
from maistro.security.warden.detector import Warden

_BASE_NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)
_SIGNING_KEY = b"test-ephemeral-signing-key-not-production"


def _make_grant(**overrides: Any) -> DelegationGrant:
    payload: dict[str, Any] = {
        "grant_id": "grant-001",
        "run_id": "run-123",
        "attempt_id": "attempt-1",
        "worker_identity": "worker:mason:1",
        "allowed_tools": ("read_file", "edit_file"),
        "scope": GrantScope(
            repositories=("org/maistro-engine",),
            filesystem_roots=("/worktrees/run-123",),
        ),
        "max_cost": GrantCostBudget(amount=2.5, currency_or_unit="USD"),
        "max_runtime_s": 600,
        "lease": GrantLease(expires_at=_BASE_NOW + timedelta(minutes=15)),
        "signature": None,
    }
    payload.update(overrides)
    return DelegationGrant(**payload)


class _RecordingEventLog:
    def __init__(self, *, fail_on_gate: bool = False) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self._fail_on_gate = fail_on_gate

    async def append(
        self,
        event_type: str,
        *,
        entity_type: str = "",
        entity_id: str = "",
        source: str = "",
        payload: dict[str, Any] | None = None,
    ) -> None:
        if self._fail_on_gate and event_type == "gate.queued":
            raise RuntimeError("event log unavailable")
        self.events.append((event_type, dict(payload or {})))


class _AlwaysAutoRlphdModel(RlphdModel):
    def predict(self, features: dict[str, float]) -> float:
        return 1.0


class _AlwaysOptInStore(RlphdThresholdStore):
    async def opted_in(self, principal_id: str, action: str) -> bool:
        return True

    async def get_theta(self, principal_id: str, action: str, tier: str) -> float:
        return 0.5


class TestDelegationGrantModelsAndDigest:
    def test_extra_fields_forbidden_across_all_models(self) -> None:
        with pytest.raises(ValidationError):
            GrantScope(repositories=("org/repo",), extra_field="nope")  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            GrantCostBudget(amount=1.0, currency_or_unit="USD", rogue=True)  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            GrantLease(expires_at=_BASE_NOW + timedelta(minutes=5), rogue=1)  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            DelegationGrant.model_validate(
                {
                    "grant_id": "g1",
                    "run_id": "r1",
                    "attempt_id": "a1",
                    "worker_identity": "w1",
                    "allowed_tools": ["read_file"],
                    "scope": {"repositories": ["org/repo"], "filesystem_roots": []},
                    "max_cost": {"amount": 1.0, "currency_or_unit": "USD"},
                    "max_runtime_s": 30,
                    "lease": {"expires_at": "2026-12-16T12:30:00Z"},
                    "unexpected": "reject-me",
                }
            )

    def test_lease_parses_iso_tz_and_rejects_naive_or_numeric(self) -> None:
        lease_z = GrantLease.model_validate({"expires_at": "2026-12-16T12:30:00Z"})
        assert lease_z.expires_at == datetime(2026, 12, 16, 12, 30, 0, tzinfo=UTC)

        with pytest.raises(ValidationError):
            GrantLease.model_validate({"expires_at": "2026-12-16T12:30:00"})
        with pytest.raises(ValidationError):
            GrantLease.model_validate({"expires_at": ""})
        with pytest.raises(ValidationError):
            GrantLease.model_validate({"expires_at": "not-a-timestamp"})
        with pytest.raises(ValidationError):
            GrantLease.model_validate({"expires_at": 1765888200})
        with pytest.raises(ValidationError):
            GrantLease(expires_at=datetime(2026, 12, 16, 12, 30, 0))

    def test_cost_and_runtime_reject_booleans_nan_inf_negative(self) -> None:
        for bad_amount in (True, False, -0.01, math.nan, math.inf, -math.inf, "1.0"):
            with pytest.raises(ValidationError):
                GrantCostBudget(amount=bad_amount, currency_or_unit="USD")  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            GrantCostBudget(amount=1.0, currency_or_unit="   ")
        for bad_runtime in (0, -10, True, False, 1.5):
            with pytest.raises(ValidationError):
                _make_grant(max_runtime_s=bad_runtime)

    def test_digest_is_deterministic_timezone_invariant_and_excludes_signature(self) -> None:
        grant_utc = _make_grant(
            max_cost=GrantCostBudget(amount=-0.0, currency_or_unit="USD"),
            lease=GrantLease(expires_at=datetime(2026, 12, 16, 13, 0, 0, tzinfo=UTC)),
        )
        plus_two = timezone(timedelta(hours=2))
        grant_offset = _make_grant(
            max_cost=GrantCostBudget(amount=0.0, currency_or_unit="USD"),
            lease=GrantLease(expires_at=datetime(2026, 12, 16, 15, 0, 0, tzinfo=plus_two)),
            signature="hmac-sha256:ignored-for-digest",
        )
        assert grant_digest(grant_utc) == grant_digest(grant_offset)
        assert grant_digest(grant_utc).startswith("sha256:")

        mutated = _make_grant(
            max_cost=GrantCostBudget(amount=0.01, currency_or_unit="USD"),
            lease=GrantLease(expires_at=datetime(2026, 12, 16, 13, 0, 0, tzinfo=UTC)),
        )
        assert grant_digest(mutated) != grant_digest(grant_utc)


class TestSignaturesAndValidation:
    def test_hmac_sign_and_verify_round_trip(self) -> None:
        grant = _make_grant()
        signed = sign_delegation_grant(grant, key=_SIGNING_KEY)
        assert signed.signature is not None
        assert signed.signature.startswith("hmac-sha256:")
        assert verify_grant_signature(signed, key=_SIGNING_KEY) is True
        assert verify_grant_signature(signed, key=b"wrong-key") is False
        assert verify_grant_signature(grant, key=_SIGNING_KEY) is False

        tampered = signed.model_copy(update={"max_runtime_s": 9999})
        assert verify_grant_signature(tampered, key=_SIGNING_KEY) is False

        verifier = HmacGrantSignatureVerifier(_SIGNING_KEY)
        validated = validate_delegation_grant(signed, now=_BASE_NOW, signature_verifier=verifier)
        assert validated == signed

        with pytest.raises(GrantRejectedError, match="signature verification failed"):
            validate_delegation_grant(tampered, now=_BASE_NOW, signature_verifier=verifier)
        with pytest.raises(GrantRejectedError, match="missing required signature"):
            validate_delegation_grant(grant, now=_BASE_NOW, signature_verifier=verifier)
        with pytest.raises(ValueError, match="non-empty bytes"):
            sign_delegation_grant(grant, key=b"")
        with pytest.raises(ValueError, match="non-empty bytes"):
            HmacGrantSignatureVerifier(b"")

    def test_custom_verifier_exception_and_bad_prefix_fail_closed(self) -> None:
        class _ExplodingVerifier:
            def verify(self, grant: DelegationGrant, digest: str) -> bool:
                raise RuntimeError("HSM offline")

        signed = sign_delegation_grant(_make_grant(), key=_SIGNING_KEY)
        with pytest.raises(GrantRejectedError, match="HSM offline"):
            validate_delegation_grant(
                signed, now=_BASE_NOW, signature_verifier=_ExplodingVerifier()
            )

        bad_sig = _make_grant(signature="not-hmac:deadbeef")
        verifier = HmacGrantSignatureVerifier(_SIGNING_KEY)
        assert verifier.verify(bad_sig, grant_digest(bad_sig)) is False

    def test_validate_mapping_and_model_construct_bypasses_fail_closed(self) -> None:
        valid_dict = {
            "grant_id": "g-map",
            "run_id": "r-map",
            "attempt_id": "a-map",
            "worker_identity": "worker:1",
            "allowed_tools": ["read_file"],
            "scope": {"repositories": ["org/repo"], "filesystem_roots": ["/tmp/work"]},
            "max_cost": {"amount": 0.5, "currency_or_unit": "USD"},
            "max_runtime_s": 120,
            "lease": {"expires_at": "2026-12-16T12:10:00Z"},
        }
        parsed = validate_delegation_grant(valid_dict, now=_BASE_NOW)
        assert parsed.grant_id == "g-map"

        with pytest.raises(GrantRejectedError, match="schema"):
            validate_delegation_grant({**valid_dict, "extra": 1}, now=_BASE_NOW)
        with pytest.raises(GrantRejectedError, match="DelegationGrant or mapping"):
            validate_delegation_grant("not-a-grant", now=_BASE_NOW)  # type: ignore[arg-type]
        with pytest.raises(GrantRejectedError, match="timezone-aware"):
            validate_delegation_grant(parsed, now=datetime(2026, 12, 16, 12, 0, 0))

        # Model-independent checks catch instances built via model_construct.
        bad_grants = [
            DelegationGrant.model_construct(**{**parsed.model_dump(), "grant_id": "   "}),
            DelegationGrant.model_construct(**{**parsed.model_dump(), "allowed_tools": ()}),
            DelegationGrant.model_construct(
                **{**parsed.model_dump(), "allowed_tools": ("read_file", " read_file ")}
            ),
            DelegationGrant.model_construct(
                **{**parsed.model_dump(), "allowed_tools": ("read_file", "")}
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "scope": GrantScope.model_construct(repositories=(), filesystem_roots=()),
                }
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "scope": GrantScope.model_construct(
                        repositories=(), filesystem_roots=("/safe/../escape",)
                    ),
                }
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "scope": "not-a-scope",
                }
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "scope": GrantScope.model_construct(
                        repositories="not-seq", filesystem_roots=()
                    ),
                }
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "max_cost": GrantCostBudget.model_construct(
                        amount=math.nan, currency_or_unit="USD"
                    ),
                }
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "max_cost": GrantCostBudget.model_construct(
                        amount=True, currency_or_unit="USD"
                    ),
                }
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "max_cost": "not-a-cost",
                }
            ),
            DelegationGrant.model_construct(**{**parsed.model_dump(), "max_runtime_s": 0}),
            DelegationGrant.model_construct(**{**parsed.model_dump(), "max_runtime_s": True}),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "lease": GrantLease.model_construct(expires_at=_BASE_NOW),
                }
            ),
            DelegationGrant.model_construct(
                **{
                    **parsed.model_dump(),
                    "lease": GrantLease.model_construct(expires_at=datetime(2026, 12, 16, 13, 0)),
                }
            ),
            DelegationGrant.model_construct(**{**parsed.model_dump(), "lease": "bad-lease"}),
            DelegationGrant.model_construct(**{**parsed.model_dump(), "signature": "   "}),
        ]
        for bad in bad_grants:
            with pytest.raises(GrantRejectedError):
                validate_delegation_grant(bad, now=_BASE_NOW)

        # Bad constructed grant also fails verify_grant_signature cleanly instead of crashing.
        bad_for_sig = DelegationGrant.model_construct(
            **{
                **parsed.model_dump(),
                "max_cost": GrantCostBudget.model_construct(
                    amount=math.nan, currency_or_unit="USD"
                ),
                "signature": "hmac-sha256:0000",
            }
        )
        assert verify_grant_signature(bad_for_sig, key=_SIGNING_KEY) is False
        with pytest.raises(GrantRejectedError):
            grant_digest(
                DelegationGrant.model_construct(**{**parsed.model_dump(), "max_cost": "bad"})
            )
        with pytest.raises(GrantRejectedError):
            grant_digest(DelegationGrant.model_construct(**{**parsed.model_dump(), "lease": "bad"}))
        with pytest.raises(GrantRejectedError):
            grant_digest(DelegationGrant.model_construct(**{**parsed.model_dump(), "scope": "bad"}))


class TestHypothesisDelegationGrants:
    @settings(max_examples=40, deadline=None)
    @given(
        amount=st.one_of(
            st.just(math.nan),
            st.just(math.inf),
            st.just(-math.inf),
            st.floats(max_value=-1e-9, allow_nan=False, allow_infinity=False),
        )
    )
    def test_invalid_costs_always_rejected_even_when_model_bypassed(self, amount: float) -> None:
        base = _make_grant()
        bypassed = DelegationGrant.model_construct(
            **{
                **base.model_dump(),
                "max_cost": GrantCostBudget.model_construct(amount=amount, currency_or_unit="USD"),
            }
        )
        with pytest.raises(GrantRejectedError):
            validate_delegation_grant(bypassed, now=_BASE_NOW)

    @settings(max_examples=40, deadline=None)
    @given(delta_seconds=st.integers(min_value=-86_400, max_value=86_400))
    def test_lease_expiry_boundary_exact(self, delta_seconds: int) -> None:
        grant = _make_grant(
            lease=GrantLease(expires_at=_BASE_NOW + timedelta(seconds=delta_seconds))
        )
        if delta_seconds <= 0:
            with pytest.raises(GrantRejectedError, match="expired"):
                validate_delegation_grant(grant, now=_BASE_NOW)
        else:
            assert validate_delegation_grant(grant, now=_BASE_NOW) == grant

    @settings(max_examples=30, deadline=None)
    @given(
        tools=st.lists(
            st.text(
                alphabet=st.characters(min_codepoint=97, max_codepoint=122),
                min_size=1,
                max_size=10,
            ),
            min_size=1,
            max_size=6,
            unique=True,
        ),
        cost=st.floats(min_value=0.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
        runtime=st.integers(min_value=1, max_value=86_400),
    )
    def test_valid_grants_sign_verify_and_hash_deterministically(
        self, tools: list[str], cost: float, runtime: int
    ) -> None:
        grant = _make_grant(
            allowed_tools=tuple(tools),
            max_cost=GrantCostBudget(amount=cost, currency_or_unit="USD"),
            max_runtime_s=runtime,
        )
        signed = sign_delegation_grant(grant, key=_SIGNING_KEY)
        assert grant_digest(grant) == grant_digest(signed)
        assert verify_grant_signature(signed, key=_SIGNING_KEY) is True
        validated = validate_delegation_grant(
            signed,
            now=_BASE_NOW,
            signature_verifier=HmacGrantSignatureVerifier(_SIGNING_KEY),
        )
        assert validated.grant_id == grant.grant_id


class TestMandatoryApprovalEffectsAndSentinel:
    @pytest.mark.ac("SPEC-121626-52fd/AC-10")
    def test_all_seven_mandatory_effects_require_human_approval(self) -> None:
        expected = {
            "privilege_expansion",
            "spend_ceiling_raise",
            "policy_change",
            "adr_change",
            "risk_exception",
            "requirements_change",
            "protected_merge",
        }
        assert expected == APPROVAL_REQUIRED_EFFECTS
        for effect in expected:
            assert requires_human_approval(effect) is True
            assert requires_human_approval(f"  {effect.upper()} ") is True
        assert requires_human_approval("read_file") is False
        assert requires_human_approval("") is False

    @pytest.mark.parametrize("effect_class", sorted(APPROVAL_REQUIRED_EFFECTS))
    def test_autonomous_mode_still_pauses_without_matching_approval(
        self, effect_class: str
    ) -> None:
        decision = check_effect_approval_gate(
            effect_class,
            approval_record=None,
            autonomy_mode="autonomous",
            run_id="run-123",
            grant_digest="sha256:abc",
        )
        assert decision.allowed is False
        assert decision.requires_hitl is True
        assert decision.gate_event is not None
        assert decision.gate_event["event"] == "gate.queued"
        assert decision.gate_event["effect_class"] == effect_class

    def test_approval_gate_binding_and_edge_cases(self) -> None:
        assert check_effect_approval_gate("   ").allowed is False
        assert check_effect_approval_gate("read_file").allowed is True

        grant = _make_grant()
        digest = grant_digest(grant)

        with pytest.raises(ValueError):
            EffectApprovalRecord(effect_class=" ", approved_by="alice", reason="ok")
        with pytest.raises(ValueError):
            EffectApprovalRecord(effect_class="adr_change", approved_by=" ", reason="ok")
        with pytest.raises(ValueError):
            EffectApprovalRecord(effect_class="adr_change", approved_by="alice", reason=" ")

        # Wrong effect class
        wrong_effect = EffectApprovalRecord(
            effect_class="adr_change",
            approved_by="alice",
            reason="reviewed",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert (
            check_effect_approval_gate(
                "protected_merge",
                approval_record=wrong_effect,
                run_id=grant.run_id,
                grant_digest=digest,
            ).allowed
            is False
        )

        # Unbound record (neither run_id nor grant_digest)
        unbound = EffectApprovalRecord(
            effect_class="protected_merge",
            approved_by="alice",
            reason="reviewed",
        )
        assert (
            check_effect_approval_gate("protected_merge", approval_record=unbound).allowed is False
        )

        # Blank approver/reason via mapping
        assert (
            check_effect_approval_gate(
                "protected_merge",
                approval_record={
                    "effect_class": "protected_merge",
                    "approved_by": "",
                    "reason": "ok",
                    "run_id": grant.run_id,
                },
            ).allowed
            is False
        )

        # Mismatched run_id and mismatched grant_digest
        valid_rec = EffectApprovalRecord(
            effect_class="protected_merge",
            approved_by="alice",
            reason="approved PR #42",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert (
            check_effect_approval_gate(
                "protected_merge",
                approval_record=valid_rec,
                run_id="run-other",
                grant_digest=digest,
            ).allowed
            is False
        )
        assert (
            check_effect_approval_gate(
                "protected_merge",
                approval_record=valid_rec,
                run_id=grant.run_id,
                grant_digest="sha256:wrong",
            ).allowed
            is False
        )

        # Exact match via dataclass and via mapping clears gate
        cleared = check_effect_approval_gate(
            "protected_merge",
            approval_record=valid_rec,
            autonomy_mode="autonomous",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert cleared.allowed is True
        assert cleared.requires_hitl is False

        cleared_map = check_effect_approval_gate(
            "protected_merge",
            approval_record={
                "effect_class": "protected_merge",
                "approved_by": "bob",
                "reason": "signed off",
                "run_id": grant.run_id,
                "grant_digest": digest,
            },
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert cleared_map.allowed is True

    async def test_sentinel_authorize_and_pre_call_enforce_mandatory_effects(self) -> None:
        event_log = _RecordingEventLog()
        sentinel = Sentinel(
            warden=Warden(),
            permission_table={"merge_pr": frozenset({"user"})},
            tier_policy={("merge_pr", "user:u1"): Tier.OPEN},
            rlphd_model=_AlwaysAutoRlphdModel(),
            rlphd_threshold_store=_AlwaysOptInStore(),
            event_log=event_log,  # type: ignore[arg-type]
        )
        principal = Principal(id="u1", kind="human", roles=("user",), scopes=("user:u1",))
        auth = AuthContext(user_id="u1", roles=frozenset({"user"}))
        grant = _make_grant()
        digest = grant_digest(grant)

        # Even with Tier.OPEN + RLPHD auto-act + autonomy_mode="autonomous", Sentinel blocks!
        blocked = await sentinel.authorize(
            "merge_pr",
            principal,
            effect_class="protected_merge",
            autonomy_mode="autonomous",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert blocked.authorized is False
        assert blocked.tier == Tier.DELEGATED
        assert blocked.needs == "delegated"
        assert any(kind == "gate.queued" for kind, _ in event_log.events)

        pre_blocked = await sentinel.pre_call(
            "merge_pr",
            {},
            auth,
            schema={},
            effect_class="protected_merge",
            autonomy_mode="autonomous",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert pre_blocked.allowed is False
        assert any(v.rule == "approval_required_effect" for v in pre_blocked.violations)

        # Supplying an explicit matching approval record clears both authorize and pre_call.
        rec = EffectApprovalRecord(
            effect_class="protected_merge",
            approved_by="maintainer:1",
            reason="all checks green",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        allowed = await sentinel.authorize(
            "merge_pr",
            principal,
            effect_class="protected_merge",
            approval_record=rec,
            autonomy_mode="autonomous",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert allowed.authorized is True
        assert allowed.needs == "none"

        pre_allowed = await sentinel.pre_call(
            "merge_pr",
            {},
            auth,
            schema={},
            effect_class="protected_merge",
            approval_record=rec,
            autonomy_mode="autonomous",
            run_id=grant.run_id,
            grant_digest=digest,
        )
        assert pre_allowed.allowed is True

    async def test_sentinel_gate_event_log_failure_still_denies_fail_closed(self) -> None:
        failing_log = _RecordingEventLog(fail_on_gate=True)
        sentinel = Sentinel(
            warden=Warden(),
            permission_table={"change_policy": frozenset({"admin"})},
            tier_policy={("change_policy", "user:a1"): Tier.ADMIN},
            event_log=failing_log,  # type: ignore[arg-type]
        )
        principal = Principal(id="a1", kind="human", roles=("admin",), scopes=("user:a1",))
        decision = await sentinel.authorize(
            "change_policy",
            principal,
            effect_class="policy_change",
            autonomy_mode="autonomous",
        )
        assert decision.authorized is False
        assert decision.tier == Tier.ADMIN
        assert decision.needs == "admin"


class TestLeaseHeartbeat:
    async def test_heartbeat_ticks_and_cancels_cleanly_on_exit(self) -> None:
        tick_event = asyncio.Event()
        calls = 0

        async def renew() -> None:
            nonlocal calls
            calls += 1
            if calls >= 2:
                tick_event.set()

        async with lease_heartbeat(renew, interval_s=0.01) as state:
            await asyncio.wait_for(tick_event.wait(), timeout=1.0)
            assert state.ticks >= 2
            assert state.stopped is False

        assert state.stopped is True
        count_after_exit = calls
        await asyncio.sleep(0.05)
        assert calls == count_after_exit

    async def test_heartbeat_sync_renew_and_error_recovery_and_body_exception(self) -> None:
        seen_errors: list[str] = []
        done = asyncio.Event()
        attempts = 0

        def renew_sync() -> None:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("transient network blip")
            done.set()

        async def on_error(exc: Exception) -> None:
            seen_errors.append(str(exc))

        with pytest.raises(ValueError, match="turn crashed"):
            async with lease_heartbeat(renew_sync, interval_s=0.01, on_error=on_error) as state:
                await asyncio.wait_for(done.wait(), timeout=1.0)
                raise ValueError("turn crashed")

        assert state.stopped is True
        assert state.errors == 1
        assert state.ticks >= 1
        assert seen_errors == ["transient network blip"]

    async def test_heartbeat_without_on_error_and_with_exploding_on_error(self) -> None:
        seen = asyncio.Event()

        def bad_renew() -> None:
            seen.set()
            raise RuntimeError("renew broke")

        async with lease_heartbeat(bad_renew, interval_s=0.01) as state_no_cb:
            await asyncio.wait_for(seen.wait(), timeout=1.0)
            await asyncio.sleep(0.02)
        assert state_no_cb.errors >= 1
        assert state_no_cb.stopped is True

        seen2 = asyncio.Event()

        def bad_renew2() -> None:
            seen2.set()
            raise RuntimeError("renew broke 2")

        def bad_cb(_exc: Exception) -> None:
            raise RuntimeError("callback broke")

        async with lease_heartbeat(bad_renew2, interval_s=0.01, on_error=bad_cb) as state_bad_cb:
            await asyncio.wait_for(seen2.wait(), timeout=1.0)
            await asyncio.sleep(0.02)
        assert state_bad_cb.errors >= 1
        assert state_bad_cb.stopped is True

    async def test_heartbeat_rejects_invalid_interval(self) -> None:
        for bad in (0.0, -1.0, math.nan, math.inf, True):
            with pytest.raises(ValueError, match="interval_s"):
                async with lease_heartbeat(lambda: None, interval_s=bad):  # type: ignore[arg-type]
                    pass
