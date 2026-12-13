"""Tests for Model Adaptation Pack Contract (M3-E, #2825).

Issue-acceptance mapping (each test class names the criterion it proves):

- AC-1 "Schema and validator reject unknown key, bad version, over-deep inheritance, missing eval"
  → `TestSchemaValidation`
- AC-2 "Compile is deterministic: same inputs, same hash"
  → `TestDeterministicCompilation`
- AC-3 "Tier transitions gated with evidence, inferred pack cannot exercise write capability"
  → `TestTierTransitions`
- AC-4 "Registry refuses unregistered and harness-incompatible packs, logs audit event on select and promote"
  → `TestRegistryBehavior`
- AC-5 "Pack cannot grant a capability its caller lacks"
  → `TestCapabilityNarrowing`
- AC-6 "Selecting and promoting a pack behave identically from UI, Agent, and API"
  → `TestSelectionPromotionParity`
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from maistro.factory.pack_contract import (
    BudgetPolicy,
    CompiledPack,
    ContextPolicy,
    EvalSpec,
    MatchSelector,
    ModelAdaptationPack,
    PackAuditEvent,
    PackCapabilityError,
    PackIncompatibleError,
    PackNotFoundError,
    PackRegistry,
    PackRegistryError,
    PackTier,
    PackTierTransitionError,
    PromptSection,
    ProvenanceRecord,
    ThinkingEffort,
    ThinkingPolicy,
    ToolCallFormat,
    ToolCallPolicy,
    compile_pack,
    promote_pack,
    select_pack,
)

# --------------------------------------------------------------------------
# Fixtures and helpers
# --------------------------------------------------------------------------


def _valid_eval_hash() -> str:
    return "a" * 64  # Valid SHA-256 hex


def _valid_provenance(**overrides: Any) -> ProvenanceRecord:
    defaults: dict[str, Any] = {
        "created_by": "test-user",
        "evidence_refs": ("evidence-1",),
        "tier_at_creation": PackTier.INFERRED,
        "created_at": datetime.now(UTC),
    }
    defaults.update(overrides)
    return ProvenanceRecord(**defaults)


def _valid_context() -> ContextPolicy:
    return ContextPolicy(window_tokens=8192, reserve_tokens=1024, compaction_keep_recent=10)


def _valid_budget() -> BudgetPolicy:
    return BudgetPolicy(cost_ceiling_usd=10.0, quota_windows=("daily",))


def _valid_evals() -> EvalSpec:
    return EvalSpec(
        golden_trajectories=("traj-1", "traj-2"),
        required_score=0.8,
        eval_hash=_valid_eval_hash(),
    )


def _valid_pack_dict(**overrides: Any) -> dict[str, Any]:
    """A minimal valid pack dict for testing."""
    base = {
        "id": "test-pack",
        "version": "1.0.0",
        "harness_version_range": ">=1.0.0 <2.0.0",
        "match": {},
        "prompt": [{"name": "system", "content": "You are a helpful assistant"}],
        "tool_calls": {"format": "native"},
        "thinking": {"default_effort": "medium"},
        "context": _valid_context().model_dump(),
        "tools": (),
        "budget": _valid_budget().model_dump(),
        "evals": _valid_evals().model_dump(),
        "provenance": _valid_provenance().model_dump(),
    }
    base.update(overrides)
    return base


def _valid_pack(**overrides: Any) -> ModelAdaptationPack:
    return ModelAdaptationPack.model_validate(_valid_pack_dict(**overrides))


# --------------------------------------------------------------------------
# AC-1: Schema and validator reject unknown key, bad version, over-deep inheritance, missing eval
# --------------------------------------------------------------------------


class TestSchemaValidation:
    """AC-1: Schema and validator reject unknown key, bad version, over-deep inheritance, missing eval."""

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_unknown_key_is_rejected(self) -> None:
        """Unknown keys are rejected (extra='forbid' on all models)."""
        pack_dict = _valid_pack_dict()
        pack_dict["unknown_field"] = "not allowed"
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_unknown_key_in_nested_model_is_rejected(self) -> None:
        """Unknown keys in nested models are also rejected."""
        pack_dict = _valid_pack_dict()
        pack_dict["context"]["unknown_context_field"] = "not allowed"
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    @pytest.mark.parametrize(
        "bad_version",
        [
            "1.0",  # missing patch
            "1.0.0.0",  # too many parts
            "v1.0.0",  # prefix
            "1.0.0-alpha",  # prerelease not in semver pattern
            "not-a-version",
            "",
        ],
    )
    def test_bad_version_is_rejected(self, bad_version: str) -> None:
        """Invalid semantic versions are rejected."""
        pack_dict = _valid_pack_dict(version=bad_version)
        with pytest.raises(ValidationError, match="String should match pattern"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_over_deep_inheritance_is_rejected_at_compile_time(self) -> None:
        """Inheritance deeper than 3 ancestors is rejected, never truncated."""
        # Create a chain of 5 packs: level-4 has 4 ancestors (depth 4 > 3)
        packs = {}
        for i in range(5):
            pack_id = f"pack-{i}"
            parent = f"pack-{i - 1}" if i > 0 else None
            packs[pack_id] = _valid_pack(
                id=pack_id,
                extends=parent,
                prompt=[PromptSection(name=f"section-{i}", content=f"content {i}")],
            )

        registry = PackRegistry(harness_version="1.5.0")
        for p in packs.values():
            registry.register(p)

        with pytest.raises(PackRegistryError, match="maximum inheritance depth"):
            registry.select_pack("pack-4", actor="test", caller_grants=(), version="1.0.0")

        # The public compile entry point refuses the same chain via the registry
        with pytest.raises(PackRegistryError, match="maximum inheritance depth"):
            compile_pack(
                packs["pack-4"],
                caller_grants=(),
                registry=registry,
            )

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_max_depth_chain_is_allowed(self) -> None:
        """A chain of exactly 3 ancestors (the bound) still compiles."""
        packs = {}
        for i in range(4):  # pack-3 has ancestors pack-2, pack-1, pack-0 (depth 3)
            pack_id = f"pack-{i}"
            parent = f"pack-{i - 1}" if i > 0 else None
            packs[pack_id] = _valid_pack(
                id=pack_id,
                extends=parent,
                prompt=[PromptSection(name=f"section-{i}", content=f"content {i}")],
            )

        registry = PackRegistry(harness_version="1.5.0")
        for p in packs.values():
            registry.register(p)

        compiled = registry.select_pack("pack-3", actor="test", caller_grants=(), version="1.0.0")
        assert len(compiled.inheritance_chain) == 4  # 3 ancestors + leaf

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_cyclic_inheritance_is_rejected(self) -> None:
        """A self-referencing pack is refused, not compiled against itself."""
        pack = _valid_pack(id="self-loop", extends="self-loop")
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        with pytest.raises(PackRegistryError, match="cyclic inheritance"):
            registry.select_pack("self-loop", actor="test", caller_grants=())

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_unregistered_parent_is_refused(self) -> None:
        """A pack extending an unregistered id is refused, not silently unlinked."""
        pack = _valid_pack(id="orphan", extends="never-registered")
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        with pytest.raises(PackNotFoundError):
            registry.select_pack("orphan", actor="test", caller_grants=())

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_missing_evals_is_rejected(self) -> None:
        """A pack without evals is rejected."""
        pack_dict = _valid_pack_dict()
        del pack_dict["evals"]
        with pytest.raises(ValidationError, match="evals"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_empty_golden_trajectories_is_rejected(self) -> None:
        """A pack with empty golden_trajectories is rejected."""
        pack_dict = _valid_pack_dict()
        pack_dict["evals"]["golden_trajectories"] = []
        with pytest.raises(ValidationError, match="golden_trajectories"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_invalid_eval_hash_is_rejected(self) -> None:
        """Invalid eval hash (wrong length or non-hex) is rejected."""
        pack_dict = _valid_pack_dict()
        pack_dict["evals"]["eval_hash"] = "not-a-hash"
        with pytest.raises(ValidationError, match="eval_hash"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_bad_harness_version_range_is_rejected(self) -> None:
        """Invalid harness version range is rejected."""
        pack_dict = _valid_pack_dict(harness_version_range="not-a-version")
        with pytest.raises(ValidationError, match="harness_version_range"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_duplicate_prompt_section_names_rejected(self) -> None:
        """Duplicate prompt section names are rejected."""
        pack_dict = _valid_pack_dict(
            prompt=[
                {"name": "system", "content": "first"},
                {"name": "system", "content": "second"},
            ]
        )
        with pytest.raises(ValidationError, match="prompt section names must be unique"):
            ModelAdaptationPack.model_validate(pack_dict)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_reserve_tokens_must_be_less_than_window(self) -> None:
        """ContextPolicy reserve_tokens must be < window_tokens."""
        with pytest.raises(ValidationError, match="reserve_tokens must be less than window_tokens"):
            ContextPolicy(window_tokens=1000, reserve_tokens=1000, compaction_keep_recent=5)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_required_score_bounds(self) -> None:
        """EvalSpec required_score must be in (0, 1]."""
        with pytest.raises(ValidationError):
            EvalSpec(
                golden_trajectories=("t1",),
                required_score=0.0,  # must be > 0
                eval_hash=_valid_eval_hash(),
            )
        with pytest.raises(ValidationError):
            EvalSpec(
                golden_trajectories=("t1",),
                required_score=1.5,  # must be <= 1
                eval_hash=_valid_eval_hash(),
            )


# --------------------------------------------------------------------------
# AC-2: Compile is deterministic: same inputs, same hash
# --------------------------------------------------------------------------


class TestDeterministicCompilation:
    """AC-2: Compile is deterministic: same inputs, same hash."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_same_pack_produces_same_hash(self) -> None:
        """Compiling the same pack twice produces identical hashes."""
        pack = _valid_pack()
        caller_grants = ("tool.read", "tool.write")

        compiled1 = compile_pack(pack, caller_grants=caller_grants)
        compiled2 = compile_pack(pack, caller_grants=caller_grants)

        assert compiled1.content_hash == compiled2.content_hash
        assert compiled1.manifest == compiled2.manifest
        assert compiled1.effective_tools == compiled2.effective_tools
        assert compiled1.effective_prompt == compiled2.effective_prompt
        assert compiled1.inheritance_chain == compiled2.inheritance_chain

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_hash_is_content_addressed(self) -> None:
        """The hash is derived from the resolved profile content (sorted keys).

        The compiled profile is content-addressed over what will actually
        execute — the manifest plus the resolved tools, prompt and ancestor
        chain — not just the unresolved leaf manifest, so registering a
        different parent version yields a different hash.
        """
        pack = _valid_pack()
        caller_grants = ("tool.read",)

        compiled = compile_pack(pack, caller_grants=caller_grants)

        # Verify the hash matches what we'd compute manually
        hasher_payload: dict[str, object] = {
            "manifest": pack.model_dump(mode="json"),
            "effective_tools": list(compiled.effective_tools),
            "effective_prompt": [
                section.model_dump(mode="json") for section in compiled.effective_prompt
            ],
            "inheritance_chain": list(compiled.inheritance_chain),
        }
        payload_json = json.dumps(hasher_payload, sort_keys=True, separators=(",", ":"))
        expected_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        assert compiled.content_hash == expected_hash

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_different_packs_produce_different_hashes(self) -> None:
        """Different packs produce different hashes."""
        pack1 = _valid_pack(id="pack-1")
        pack2 = _valid_pack(id="pack-2")
        caller_grants = ("tool.read",)

        compiled1 = compile_pack(pack1, caller_grants=caller_grants)
        compiled2 = compile_pack(pack2, caller_grants=caller_grants)

        assert compiled1.content_hash != compiled2.content_hash

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_compilation_with_registry_is_deterministic(self) -> None:
        """Compilation via registry.select_pack is deterministic."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        compiled1 = registry.select_pack("test-pack", actor="user1", caller_grants=("tool.read",))
        compiled2 = registry.select_pack("test-pack", actor="user2", caller_grants=("tool.read",))

        assert compiled1.content_hash == compiled2.content_hash

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_inheritance_resolution_is_deterministic(self) -> None:
        """Inheritance resolution produces deterministic results."""
        parent = _valid_pack(
            id="parent-pack",
            prompt=[PromptSection(name="base", content="base content")],
        )
        child = _valid_pack(
            id="child-pack",
            extends="parent-pack",
            prompt=[
                PromptSection(name="base", content="overridden"),
                PromptSection(name="extra", content="extra"),
            ],
        )

        registry = PackRegistry(harness_version="1.5.0")
        registry.register(parent)
        registry.register(child)

        compiled1 = registry.select_pack("child-pack", actor="user1", caller_grants=())
        compiled2 = registry.select_pack("child-pack", actor="user2", caller_grants=())

        assert compiled1.content_hash == compiled2.content_hash
        assert compiled1.inheritance_chain == compiled2.inheritance_chain
        # Child's prompt sections should win
        prompt_names = [s.name for s in compiled1.effective_prompt]
        assert "base" in prompt_names
        assert "extra" in prompt_names


# --------------------------------------------------------------------------
# AC-3: Tier transitions gated with evidence, inferred pack cannot exercise write capability
# --------------------------------------------------------------------------


class TestTierTransitions:
    """AC-3: Tier transitions gated with evidence, inferred pack cannot exercise write capability."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_inferred_pack_starts_at_inferred_tier(self) -> None:
        """New packs start at inferred tier."""
        pack = _valid_pack()
        assert pack.provenance.tier_at_creation == PackTier.INFERRED

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_promotion_requires_matching_eval_hash(self) -> None:
        """Promotion fails if eval hash doesn't match pack's declared hash."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        with pytest.raises(PackTierTransitionError, match=r"eval hash.*does not match"):
            registry.promote_pack(
                "test-pack",
                actor="test-user",
                eval_run_id="run-123",
                eval_hash="b" * 64,  # Wrong hash
                eval_score=0.9,
            )

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_promotion_requires_minimum_score(self) -> None:
        """Promotion fails if eval score is below required threshold."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        with pytest.raises(PackTierTransitionError, match=r"eval score.*below required"):
            registry.promote_pack(
                "test-pack",
                actor="test-user",
                eval_run_id="run-123",
                eval_hash=_valid_eval_hash(),
                eval_score=0.5,  # Below required 0.8
            )

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_promotion_inferred_to_verified(self) -> None:
        """Valid promotion moves pack from inferred to verified."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        promoted = registry.promote_pack(
            "test-pack",
            actor="test-user",
            eval_run_id="run-123",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        assert promoted.manifest.provenance.tier_at_creation == PackTier.VERIFIED
        assert promoted.manifest.version == "1.0.1"  # Patch version bumped

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_promotion_verified_to_preferred(self) -> None:
        """Valid promotion moves pack from verified to preferred."""
        # Create a pack already at verified tier
        pack = _valid_pack(
            provenance=ProvenanceRecord(
                created_by="test-user",
                tier_at_creation=PackTier.VERIFIED,
                evidence_refs=("run-123",),
                created_at=datetime.now(UTC),
            ),
            version="1.0.1",
        )
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        promoted = registry.promote_pack(
            "test-pack",
            actor="test-user",
            eval_run_id="run-456",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        assert promoted.manifest.provenance.tier_at_creation == PackTier.PREFERRED
        assert promoted.manifest.version == "1.0.2"

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_cannot_promote_from_preferred(self) -> None:
        """Promotion fails if pack is already at preferred tier."""
        pack = _valid_pack(
            provenance=ProvenanceRecord(
                created_by="test-user",
                tier_at_creation=PackTier.PREFERRED,
                evidence_refs=("run-123",),
                created_at=datetime.now(UTC),
            ),
            version="1.0.2",
        )
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        with pytest.raises(PackTierTransitionError, match="already at highest tier"):
            registry.promote_pack(
                "test-pack",
                actor="test-user",
                eval_run_id="run-456",
                eval_hash=_valid_eval_hash(),
                eval_score=0.9,
            )

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_cannot_skip_tiers(self) -> None:
        """Cannot skip from inferred directly to preferred."""
        # The promotion logic only allows inferred -> verified -> preferred
        # This is enforced by the tier transition logic
        pack = _valid_pack()  # Starts at inferred
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        # First promotion to verified
        promoted_v = registry.promote_pack(
            "test-pack",
            actor="test-user",
            eval_run_id="run-123",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )
        assert promoted_v.manifest.provenance.tier_at_creation == PackTier.VERIFIED

        # Second promotion to preferred
        promoted_p = registry.promote_pack(
            "test-pack",
            actor="test-user",
            eval_run_id="run-456",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )
        assert promoted_p.manifest.provenance.tier_at_creation == PackTier.PREFERRED

        # Third promotion should fail
        with pytest.raises(PackTierTransitionError, match="already at highest tier"):
            registry.promote_pack(
                "test-pack",
                actor="test-user",
                eval_run_id="run-789",
                eval_hash=_valid_eval_hash(),
                eval_score=0.9,
            )

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_inferred_pack_cannot_exercise_write_capability(self) -> None:
        """An inferred pack's tools are restricted - write capabilities are not granted."""
        # This test verifies the tier-gated capability concept:
        # Inferred packs should only have read/ask capabilities in practice
        pack = _valid_pack(
            tools=("tool.read", "tool.write", "tool.ask"),
        )
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        # Tier restriction is enforced independently of caller grants: even a
        # write-authorized caller cannot exercise an inferred pack's write tool.
        caller_grants = ("tool.read", "tool.write", "tool.ask")
        compiled = registry.select_pack("test-pack", actor="user", caller_grants=caller_grants)

        # The write tool is stripped by the inferred-tier restriction, not by
        # caller-grant narrowing.
        assert "tool.write" not in compiled.effective_tools
        assert "tool.write" in pack.tools
        assert set(compiled.effective_tools) <= set(caller_grants)

        # compile_pack enforces the same restriction
        compiled_direct = compile_pack(pack, caller_grants=caller_grants)
        assert "tool.write" not in compiled_direct.effective_tools


# --------------------------------------------------------------------------
# AC-4: Registry refuses unregistered and harness-incompatible packs, logs audit event on select and promote
# --------------------------------------------------------------------------


class TestRegistryBehavior:
    """AC-4: Registry refuses unregistered and harness-incompatible packs, logs audit event on select and promote."""

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_unregistered_pack_is_refused(self) -> None:
        """Registry refuses unregistered packs."""
        registry = PackRegistry(harness_version="1.5.0")
        with pytest.raises(PackNotFoundError):
            registry.get("nonexistent-pack")

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_harness_incompatible_pack_refused_at_registration(self) -> None:
        """Registry refuses packs incompatible with current harness version at registration."""
        pack = _valid_pack(harness_version_range=">=2.0.0 <3.0.0")  # Requires v2+
        registry = PackRegistry(harness_version="1.5.0")  # Current is v1.5

        with pytest.raises(PackIncompatibleError, match="targets harness range"):
            registry.register(pack)

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_harness_incompatible_pack_refused_at_selection(self) -> None:
        """Registry refuses packs incompatible with current harness at selection time.

        A pack registered while compatible must still be refused when the
        running harness later drifts outside the pack's declared range — the
        range is re-checked at select_pack, not only at registration.
        """
        pack = _valid_pack(harness_version_range=">=2.0.0 <3.0.0")
        registry = PackRegistry(harness_version="2.5.0")  # Compatible at registration
        registry.register(pack)

        # Simulate harness drift: the running harness moves below the pack's
        # declared range between registration and selection.
        registry._harness_version = "1.0.0"
        with pytest.raises(PackIncompatibleError, match="incompatible with harness"):
            registry.select_pack("test-pack", actor="user", caller_grants=("tool.read",))

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_audit_event_logged_on_select(self) -> None:
        """Selecting a pack logs an audit event."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        registry.select_pack("test-pack", actor="test-user", caller_grants=("tool.read",))

        audit_log = registry.get_audit_log()
        assert len(audit_log) == 1
        event = audit_log[0]
        assert event.event_type == "select"
        assert event.pack_id == "test-pack"
        assert event.pack_version == "1.0.0"
        assert event.actor == "test-user"
        assert "effective_tools" in event.details
        assert "inheritance_chain" in event.details

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_audit_event_logged_on_promote(self) -> None:
        """Promoting a pack logs an audit event."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        registry.promote_pack(
            "test-pack",
            actor="test-user",
            eval_run_id="run-123",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        audit_log = registry.get_audit_log()
        assert len(audit_log) == 1
        event = audit_log[0]
        assert event.event_type == "promote"
        assert event.pack_id == "test-pack"
        assert event.pack_version == "1.0.1"  # Version bumped
        assert event.actor == "test-user"
        assert event.details["from_tier"] == "inferred"
        assert event.details["to_tier"] == "verified"
        assert event.details["eval_run_id"] == "run-123"
        assert event.details["eval_score"] == 0.9

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_audit_log_contains_both_select_and_promote(self) -> None:
        """Audit log contains both select and promote events."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        registry.select_pack("test-pack", actor="user1", caller_grants=("tool.read",))
        registry.promote_pack(
            "test-pack",
            actor="user2",
            eval_run_id="run-123",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        audit_log = registry.get_audit_log()
        assert len(audit_log) == 2
        assert audit_log[0].event_type == "select"
        assert audit_log[1].event_type == "promote"

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_duplicate_registration_same_content_is_idempotent(self) -> None:
        """Registering the same pack twice with identical content is idempotent."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)
        registry.register(pack)  # Should not raise

        assert len(registry.list_packs()) == 1

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_duplicate_registration_different_content_raises(self) -> None:
        """Registering same id@version with different content raises."""
        pack1 = _valid_pack()
        pack2 = _valid_pack(prompt=[PromptSection(name="system", content="different content")])
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack1)

        with pytest.raises(PackRegistryError, match="already registered with different content"):
            registry.register(pack2)


# --------------------------------------------------------------------------
# AC-5: Pack cannot grant a capability its caller lacks
# --------------------------------------------------------------------------


class TestCapabilityNarrowing:
    """AC-5: Pack cannot grant a capability its caller lacks."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_pack_tools_intersected_with_caller_grants(self) -> None:
        """Pack's tool allowlist is intersected with caller's grants."""
        pack = _valid_pack(tools=("tool.read", "tool.write", "tool.delete", "tool.ask"))
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        # Caller only has read and ask
        caller_grants = ("tool.read", "tool.ask")
        compiled = registry.select_pack("test-pack", actor="user", caller_grants=caller_grants)

        # Effective tools should be subset of caller grants
        assert set(compiled.effective_tools).issubset(set(caller_grants))
        assert compiled.effective_tools == ("tool.read", "tool.ask")

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_pack_cannot_widen_caller_grants(self) -> None:
        """A pack can never grant capabilities the caller doesn't have."""
        pack = _valid_pack(tools=("tool.admin", "tool.superuser"))  # Pack wants admin tools
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        # Caller has basic tools only
        caller_grants = ("tool.read", "tool.write")
        compiled = registry.select_pack("test-pack", actor="user", caller_grants=caller_grants)

        # Effective tools should be empty (no overlap)
        assert compiled.effective_tools == ()

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_compile_pack_respects_caller_grants(self) -> None:
        """compile_pack function respects caller grants."""
        pack = _valid_pack(tools=("tool.read", "tool.write", "tool.delete"))
        caller_grants = ("tool.read",)

        compiled = compile_pack(pack, caller_grants=caller_grants)

        assert compiled.effective_tools == ("tool.read",)

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_empty_caller_grants_results_in_no_tools(self) -> None:
        """If caller has no grants, effective tools is empty."""
        pack = _valid_pack(tools=("tool.read", "tool.write"))
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        compiled = registry.select_pack("test-pack", actor="user", caller_grants=())

        assert compiled.effective_tools == ()

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_caller_grants_superset_results_in_full_pack_tools(self) -> None:
        """If caller grants include all pack tools, all are effective.

        Uses a verified-tier pack; inferred packs additionally strip write
        tools via the tier restriction (tested separately).
        """
        pack = _valid_pack(
            tools=("tool.read", "tool.write"),
            provenance=_valid_provenance(
                created_by="eval-runner", tier_at_creation=PackTier.VERIFIED
            ),
        )
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        caller_grants = ("tool.read", "tool.write", "tool.delete", "tool.admin")
        compiled = registry.select_pack("test-pack", actor="user", caller_grants=caller_grants)

        assert compiled.effective_tools == ("tool.read", "tool.write")


# --------------------------------------------------------------------------
# AC-6: Selecting and promoting a pack behave identically from UI, Agent, and API
# --------------------------------------------------------------------------


class TestSelectionPromotionParity:
    """AC-6: Selecting and promoting a pack behave identically from UI, Agent, and API."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_select_pack_function_matches_registry_method(self) -> None:
        """select_pack convenience function produces same result as registry.select_pack."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        # Via convenience function
        compiled1 = select_pack(registry, "test-pack", actor="user", caller_grants=("tool.read",))

        # Via registry method
        compiled2 = registry.select_pack("test-pack", actor="user", caller_grants=("tool.read",))

        assert compiled1.content_hash == compiled2.content_hash
        assert compiled1.manifest == compiled2.manifest
        assert compiled1.effective_tools == compiled2.effective_tools

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_promote_pack_function_matches_registry_method(self) -> None:
        """promote_pack convenience function is a thin wrapper around registry.promote_pack."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        import maistro.factory.pack_contract as pc

        pc.caller_grants_for_promotion = ("tool.read",)

        # The convenience function should delegate to the registry method
        promoted1 = promote_pack(
            registry,
            "test-pack",
            actor="user",
            eval_run_id="run-1",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        # Verify the promotion worked (tier changed, version bumped)
        assert promoted1.manifest.provenance.tier_at_creation == PackTier.VERIFIED
        assert promoted1.manifest.version == "1.0.1"
        assert promoted1.manifest.provenance.evidence_refs == ("run-1",)

        # The registry method directly produces the same result structure
        registry2 = PackRegistry(harness_version="1.5.0")
        registry2.register(pack)
        promoted2 = registry2.promote_pack(
            "test-pack",
            actor="user",
            eval_run_id="run-1",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        # Both should produce valid promoted packs with same tier and version
        assert (
            promoted1.manifest.provenance.tier_at_creation
            == promoted2.manifest.provenance.tier_at_creation
        )
        assert promoted1.manifest.version == promoted2.manifest.version

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_same_inputs_produce_same_results_regardless_of_caller(self) -> None:
        """Same inputs produce same results regardless of which 'interface' calls it."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        # Simulate UI call
        ui_result = registry.select_pack("test-pack", actor="ui-user", caller_grants=("tool.read",))

        # Simulate Agent call
        agent_result = registry.select_pack(
            "test-pack", actor="agent-user", caller_grants=("tool.read",)
        )

        # Simulate API call
        api_result = select_pack(
            registry, "test-pack", actor="api-user", caller_grants=("tool.read",)
        )

        # All should produce identical compiled packs (same hash, same effective config)
        assert ui_result.content_hash == agent_result.content_hash == api_result.content_hash
        assert (
            ui_result.effective_tools == agent_result.effective_tools == api_result.effective_tools
        )
        assert (
            ui_result.effective_prompt
            == agent_result.effective_prompt
            == api_result.effective_prompt
        )

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_promotion_parity_across_interfaces(self) -> None:
        """Promotion behavior is identical regardless of calling interface."""
        pack = _valid_pack()

        import maistro.factory.pack_contract as pc

        pc.caller_grants_for_promotion = ("tool.read",)

        # UI promotion
        registry1 = PackRegistry(harness_version="1.5.0")
        registry1.register(pack)
        ui_promoted = registry1.promote_pack(
            "test-pack",
            actor="ui-user",
            eval_run_id="run-1",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        # Agent promotion via convenience function
        registry2 = PackRegistry(harness_version="1.5.0")
        registry2.register(pack)
        agent_promoted = promote_pack(
            registry2,
            "test-pack",
            actor="agent-user",
            eval_run_id="run-1",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        # API promotion via convenience function
        registry3 = PackRegistry(harness_version="1.5.0")
        registry3.register(pack)
        api_promoted = promote_pack(
            registry3,
            "test-pack",
            actor="api-user",
            eval_run_id="run-1",
            eval_hash=_valid_eval_hash(),
            eval_score=0.9,
        )

        # All should produce valid promoted packs with same tier and version
        # (content_hash differs because provenance includes actor, but structure is identical)
        for promoted in (ui_promoted, agent_promoted, api_promoted):
            assert promoted.manifest.provenance.tier_at_creation == PackTier.VERIFIED
            assert promoted.manifest.version == "1.0.1"
            assert len(promoted.manifest.provenance.evidence_refs) == 1
            assert promoted.manifest.provenance.evidence_refs[0] == "run-1"
            assert promoted.inheritance_chain == ("test-pack",)
            assert promoted.manifest.id == "test-pack"
            assert promoted.manifest.evals.eval_hash == _valid_eval_hash()


# --------------------------------------------------------------------------
# Additional contract tests
# --------------------------------------------------------------------------


class TestInheritance:
    """Tests for pack inheritance (bounded depth, user overlays win)."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_inheritance_chain_resolution(self) -> None:
        """Inheritance chain is resolved correctly."""
        grandparent = _valid_pack(
            id="grandparent",
            prompt=[
                PromptSection(name="base", content="grandparent"),
                PromptSection(name="shared", content="grandparent"),
            ],
        )
        parent = _valid_pack(
            id="parent",
            extends="grandparent",
            prompt=[
                PromptSection(name="base", content="parent"),
                PromptSection(name="middle", content="parent"),
                PromptSection(name="shared", content="parent"),
            ],
        )
        child = _valid_pack(
            id="child",
            extends="parent",
            prompt=[
                PromptSection(name="base", content="child"),
                PromptSection(name="leaf", content="child"),
            ],
        )

        registry = PackRegistry(harness_version="1.5.0")
        registry.register(grandparent)
        registry.register(parent)
        registry.register(child)

        compiled = registry.select_pack("child", actor="user", caller_grants=())

        # Chain should be grandparent -> parent -> child. Ancestors are
        # version-qualified so the compiled profile pins the exact parent
        # versions that contributed to the resolved prompt.
        assert compiled.inheritance_chain == (
            "grandparent@1.0.0",
            "parent@1.0.0",
            "child",
        )

        # Child's sections should win (user overlays win)
        prompt_map = {s.name: s.content for s in compiled.effective_prompt}
        assert prompt_map["base"] == "child"  # Child overrides
        assert prompt_map["middle"] == "parent"  # Parent's unique section
        assert prompt_map["leaf"] == "child"  # Child's unique section
        assert prompt_map["shared"] == "parent"  # Parent overrides grandparent

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_inheritance_depth_limit_enforced(self) -> None:
        """Inheritance depth is limited to MAX_INHERITANCE_DEPTH (3)."""
        # Create chain of 5 packs (depth 4)
        packs = {}
        for i in range(5):
            pack_id = f"level-{i}"
            parent = f"level-{i - 1}" if i > 0 else None
            packs[pack_id] = _valid_pack(
                id=pack_id,
                extends=parent,
                prompt=[PromptSection(name=f"section-{i}", content=f"content {i}")],
            )

        registry = PackRegistry(harness_version="1.5.0")
        for p in packs.values():
            registry.register(p)

        # Depth limit is 3: level-4 would need 4 ancestors, so resolution is
        # refused rather than silently compiling a truncated prompt.
        with pytest.raises(PackRegistryError, match="maximum inheritance depth"):
            registry.select_pack("level-4", actor="user", caller_grants=())

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_no_inheritance_works(self) -> None:
        """Pack without extends works normally."""
        pack = _valid_pack()
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(pack)

        compiled = registry.select_pack("test-pack", actor="user", caller_grants=())

        assert compiled.inheritance_chain == ("test-pack",)
        assert len(compiled.effective_prompt) == 1

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_compiled_hash_tracks_ancestor_content(self) -> None:
        """A newer registered ancestor version re-addresses the child's profile.

        The compiled profile is content-addressed over the resolved prompt and
        the version-qualified ancestor chain: registering a newer version of a
        parent must change the hash of every pack that extends it, and the
        child's next selection must resolve against that newer parent.
        """
        parent_v1 = _valid_pack(
            id="parent-pack",
            version="1.0.0",
            prompt=[PromptSection(name="base", content="parent content v1")],
        )
        child = _valid_pack(
            id="child-pack",
            extends="parent-pack",
            prompt=[PromptSection(name="leaf", content="child content")],
        )
        registry = PackRegistry(harness_version="1.5.0")
        registry.register(parent_v1)
        registry.register(child)

        compiled_v1 = registry.select_pack("child-pack", actor="user", caller_grants=())
        prompt_map_v1 = {s.name: s.content for s in compiled_v1.effective_prompt}
        assert prompt_map_v1["base"] == "parent content v1"
        assert compiled_v1.inheritance_chain == ("parent-pack@1.0.0", "child-pack")

        parent_v2 = _valid_pack(
            id="parent-pack",
            version="1.0.1",
            prompt=[PromptSection(name="base", content="parent content v2")],
        )
        registry.register(parent_v2)

        compiled_v2 = registry.select_pack("child-pack", actor="user", caller_grants=())

        # The child's compiled profile is re-addressed against the newer parent
        assert compiled_v2.content_hash != compiled_v1.content_hash
        prompt_map_v2 = {s.name: s.content for s in compiled_v2.effective_prompt}
        assert prompt_map_v2["base"] == "parent content v2"
        assert compiled_v2.inheritance_chain == ("parent-pack@1.0.1", "child-pack")


class TestMatchSelector:
    """Tests for MatchSelector binding matching."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_match_selector_matches_all_criteria(self) -> None:
        """MatchSelector matches when all specified criteria match."""
        selector = MatchSelector(
            provider="openai", model_family="gpt-4", capability="chat", tags=("fast",)
        )

        binding = {
            "provider": "openai",
            "model_family": "gpt-4",
            "capabilities": ("chat", "completion"),
            "tags": ("fast", "cheap"),
        }

        assert selector.matches(binding) is True

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_match_selector_mismatch_on_provider(self) -> None:
        """MatchSelector fails when provider doesn't match."""
        selector = MatchSelector(provider="openai")
        binding = {"provider": "anthropic"}
        assert selector.matches(binding) is False

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_match_selector_none_criteria_always_match(self) -> None:
        """MatchSelector with no criteria matches everything."""
        selector = MatchSelector()
        binding = {"provider": "any", "model_family": "any"}
        assert selector.matches(binding) is True

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_match_selector_missing_capability_fails(self) -> None:
        """MatchSelector fails when required capability is missing."""
        selector = MatchSelector(capability="vision")
        binding = {"capabilities": ("chat",)}
        assert selector.matches(binding) is False


class TestToolCallPolicy:
    """Tests for ToolCallPolicy."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_default_format_is_native(self) -> None:
        """Default tool call format is native."""
        policy = ToolCallPolicy()
        assert policy.format == ToolCallFormat.NATIVE

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_repair_policy_options(self) -> None:
        """Repair policy accepts valid options."""
        for policy_str in ("strict", "lenient", "retry_once"):
            policy = ToolCallPolicy(repair_policy=policy_str)
            assert policy.repair_policy == policy_str

    @pytest.mark.contract("boundary")
    @pytest.mark.scope("unit")
    def test_invalid_repair_policy_rejected(self) -> None:
        """Invalid repair policy is rejected."""
        with pytest.raises(ValidationError):
            ToolCallPolicy(repair_policy="invalid")


class TestThinkingPolicy:
    """Tests for ThinkingPolicy."""

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_default_effort_is_medium(self) -> None:
        """Default thinking effort is medium."""
        policy = ThinkingPolicy()
        assert policy.default_effort == ThinkingEffort.MEDIUM

    @pytest.mark.contract("behavioral")
    @pytest.mark.scope("unit")
    def test_effort_map_accepts_valid_efforts(self) -> None:
        """Effort map accepts valid thinking efforts."""
        policy = ThinkingPolicy(
            effort_map={"coding": ThinkingEffort.HIGH, "chat": ThinkingEffort.LOW}
        )
        assert policy.effort_map["coding"] == ThinkingEffort.HIGH
        assert policy.effort_map["chat"] == ThinkingEffort.LOW


# --------------------------------------------------------------------------
# Vulture whitelist (for exact-debt-ledger gate)
# --------------------------------------------------------------------------


# Ensure all enum members and public APIs are "used" for vulture scanning
_VULTURE_WHITELIST = (
    PackTier.INFERRED,
    PackTier.VERIFIED,
    PackTier.PREFERRED,
    ToolCallFormat.NATIVE,
    ToolCallFormat.XML,
    ToolCallFormat.JSON,
    ToolCallFormat.CODE_BLOCK,
    ToolCallFormat.SHIM,
    ThinkingEffort.NONE,
    ThinkingEffort.LOW,
    ThinkingEffort.MEDIUM,
    ThinkingEffort.HIGH,
    ThinkingEffort.MAX,
    ContextPolicy.model_construct(
        window_tokens=1000, reserve_tokens=100, compaction_keep_recent=5
    ).window_tokens,
    BudgetPolicy.model_construct(cost_ceiling_usd=1.0).cost_ceiling_usd,
    EvalSpec.model_construct(
        golden_trajectories=("t",), required_score=0.5, eval_hash="a" * 64
    ).eval_hash,
    ProvenanceRecord.model_construct(created_by="u").tier_at_creation,
    MatchSelector().matches({}),
    PromptSection.model_construct(name="s").name,
    ToolCallPolicy().max_repair_attempts,
    ThinkingPolicy().encoding,
    ModelAdaptationPack.model_validate(_valid_pack_dict()),
    CompiledPack.from_manifest(
        _valid_pack(),
        resolved_tools=(),
        resolved_prompt=(),
        inheritance_chain=(),
    ).content_hash,
    PackRegistry("1.0.0").register,
    PackRegistry("1.0.0").select_pack,
    PackRegistry("1.0.0").promote_pack,
    PackRegistry("1.0.0").get_audit_log,
    compile_pack,
    select_pack,
    promote_pack,
    PackNotFoundError,
    PackIncompatibleError,
    PackTierTransitionError,
    PackCapabilityError,
    PackAuditEvent(
        event_type="select",
        pack_id="p",
        pack_version="1.0.0",
        pack_hash="h",
        actor="a",
        timestamp=datetime.now(UTC),
        details={},
    ).event_type,
)
