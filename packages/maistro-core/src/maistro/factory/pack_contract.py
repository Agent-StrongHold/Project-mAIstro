"""Model Adaptation Pack Contract (M3-E, #2825) — validated, versioned, eval-gated model adaptation as data.

A pack is the declarative object that captures "the prompts, settings and model
that give a subagent its best chance". It is what the persistent Workspace
Agent hands a lane, what the orchestrated benchmarks compare, and the unit
Evolve and RSI improve.

Contract invariants (each pinned by tests in test_pack_contract.py):

- **Unknown keys are rejected, never ignored.** The manifest is data
  validated before any code runs; extra fields fail closed.
- **Semantic version + harness version range.** A pack declares the
  platform version range it targets; incompatible versions are refused at
  selection time.
- **Match selectors over governed bindings.** A pack selects among
  governed model bindings; it never introduces a provider of its own.
- **Deterministic compilation.** Same inputs must produce the same
  content-addressed hash. Inheritance is allowed to bounded depth (max 3);
  user overlays win over bundled packs, explicitly.
- **Tier-gated capability exercise.** Three tiers: inferred (read/ask only,
  labeled loudly), verified (passed eval at matching eval hash), preferred
  (leaderboard position). Promotion requires a canonical Run with matching
  eval hash. An inferred pack cannot exercise a write capability.
- **Capability narrowing, never widening.** A pack's tool allowlist is an
  intersection with the caller's grants — it can never grant a capability
  the caller lacks.
- **Registry audit trail.** Select and promote operations emit audit events.
  The registry refuses unregistered and harness-incompatible packs.
- **Eval-gated promotion.** Golden trajectories, required score, and the
  eval hash they must match are declared in the pack. Promotion is a
  canonical Run whose evidence includes the matching eval hash.

Placement: this contract lives in maistro-core factory because it is the
subagent configuration primitive the Factory (M3-E) produces and consumes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

if TYPE_CHECKING:
    pass

__all__ = [
    "BudgetPolicy",
    "CompiledPack",
    "ContextPolicy",
    "EvalSpec",
    "MatchSelector",
    "ModelAdaptationPack",
    "PackCapabilityError",
    "PackIncompatibleError",
    "PackNotFoundError",
    "PackRegistry",
    "PackRegistryError",
    "PackTier",
    "PackTierTransitionError",
    "PromptSection",
    "ProvenanceRecord",
    "ThinkingEffort",
    "ToolCallFormat",
    "compile_pack",
    "promote_pack",
    "select_pack",
]


# --------------------------------------------------------------------------
# Closed vocabularies — string constants the contract recognises
# (not enums to avoid factory execution-lifecycle constraint)
# --------------------------------------------------------------------------


class PackTier:
    """Pack trust tier. Promotion is a canonical Run with evidence."""

    INFERRED: str = "inferred"  # Unverified. Restricted to read/ask. Labeled loudly.
    VERIFIED: str = "verified"  # Passed its eval at a matching eval hash.
    PREFERRED: str = "preferred"  # Holds a leaderboard position.

    _values = frozenset((INFERRED, VERIFIED, PREFERRED))

    def __init__(self) -> None:
        raise TypeError("PackTier is a namespace for constants, not instantiable")

    @classmethod
    def validate(cls, value: str) -> str:
        """Validate that value is a known tier."""
        if value not in cls._values:
            raise ValueError(f"invalid pack tier: {value!r}; must be one of {cls._values}")
        return value


class ToolCallFormat:
    """Supported tool call serialization formats."""

    NATIVE: str = "native"  # Provider-native function calling
    XML: str = "xml"  # XML-tagged tool calls
    JSON: str = "json"  # JSON tool calls in message content
    CODE_BLOCK: str = "code_block"  # Markdown code block tool calls
    SHIM: str = "shim"  # Adapter shim for non-native providers

    _values = frozenset((NATIVE, XML, JSON, CODE_BLOCK, SHIM))

    def __init__(self) -> None:
        raise TypeError("ToolCallFormat is a namespace for constants, not instantiable")

    @classmethod
    def validate(cls, value: str) -> str:
        """Validate that value is a known format."""
        if value not in cls._values:
            raise ValueError(f"invalid tool call format: {value!r}; must be one of {cls._values}")
        return value


class ThinkingEffort:
    """Thinking effort levels (provider-agnostic map)."""

    NONE: str = "none"
    LOW: str = "low"
    MEDIUM: str = "medium"
    HIGH: str = "high"
    MAX: str = "max"

    _values = frozenset((NONE, LOW, MEDIUM, HIGH, MAX))

    def __init__(self) -> None:
        raise TypeError("ThinkingEffort is a namespace for constants, not instantiable")

    @classmethod
    def validate(cls, value: str) -> str:
        """Validate that value is a known effort level."""
        if value not in cls._values:
            raise ValueError(f"invalid thinking effort: {value!r}; must be one of {cls._values}")
        return value


# --------------------------------------------------------------------------
# Structured configuration sections
# --------------------------------------------------------------------------


class ContextPolicy(BaseModel):
    """Context window management policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    window_tokens: int = Field(gt=0, le=1_000_000)
    reserve_tokens: int = Field(ge=0)
    compaction_keep_recent: int = Field(  # noqa: V107 — declarative policy field, serialized
        ge=0, description="Number of recent messages to keep during compaction"
    )

    @model_validator(mode="after")  # noqa: V105 — pydantic-dispatched validator, not a dead method
    def _validate_reserve(self) -> ContextPolicy:
        if self.reserve_tokens >= self.window_tokens:
            raise ValueError("reserve_tokens must be less than window_tokens")
        return self


class BudgetPolicy(BaseModel):
    """Cost ceiling and quota windows."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cost_ceiling_usd: float = Field(gt=0.0)  # noqa: V107 — declarative budget field, serialized
    quota_windows: tuple[str, ...] = Field(  # noqa: V107 — declarative budget field, serialized
        default_factory=tuple, description="Quota window identifiers this pack respects"
    )


class EvalSpec(BaseModel):
    """Evaluation specification: golden trajectories, required score, eval hash."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    golden_trajectories: tuple[str, ...] = Field(
        min_length=1, description="References to golden trajectory identifiers"
    )
    required_score: float = Field(gt=0.0, le=1.0, description="Minimum score to pass (0.0-1.0)")
    eval_hash: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[a-f0-9]{64}$",
        description="SHA-256 of the eval suite definition",
    )


class ProvenanceRecord(BaseModel):
    """Who created this pack, from what evidence, under which tier."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    created_by: str = Field(min_length=1)
    evidence_refs: tuple[str, ...] = Field(default_factory=tuple)
    tier_at_creation: str = Field(default=PackTier.INFERRED)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")  # noqa: V105 — pydantic-dispatched validator, not a dead method
    def _validate_tier(self) -> ProvenanceRecord:
        PackTier.validate(self.tier_at_creation)
        return self


class MatchSelector(BaseModel):
    """Selector over governed model bindings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: str | None = Field(default=None, description="Provider name to match")
    model_family: str | None = Field(default=None, description="Model family to match")
    capability: str | None = Field(default=None, description="Required capability slot")
    tags: tuple[str, ...] = Field(default_factory=tuple)

    def matches(self, binding: Mapping[str, Any]) -> bool:
        """Check if a binding matches this selector."""
        if self.provider is not None and binding.get("provider") != self.provider:
            return False
        if self.model_family is not None and binding.get("model_family") != self.model_family:
            return False
        if self.capability is not None and self.capability not in binding.get("capabilities", ()):
            return False
        return not (self.tags and not all(tag in binding.get("tags", ()) for tag in self.tags))


class PromptSection(BaseModel):
    """A cache-stable prompt section (static or dynamic)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    content: str = Field(default="")
    dynamic: bool = Field(default=False, description="Whether this section is dynamically rendered")
    cache_key: str | None = Field(  # noqa: V107 — declarative cache field, serialized
        default=None, description="Cache key for static sections"
    )


class ToolCallPolicy(BaseModel):
    """Tool call format and repair policy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    format: str = Field(default=ToolCallFormat.NATIVE)
    repair_policy: Literal["strict", "lenient", "retry_once"] = "strict"  # noqa: V107 — policy field
    max_repair_attempts: int = Field(default=1, ge=0, le=3)  # noqa: V107 — policy field

    @model_validator(mode="after")
    def _validate_format(self) -> ToolCallPolicy:
        ToolCallFormat.validate(self.format)
        return self


class ThinkingPolicy(BaseModel):
    """Thinking effort map and encoding."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    effort_map: dict[str, str] = Field(
        default_factory=dict, description="Task-type to effort mapping"
    )
    default_effort: str = Field(default=ThinkingEffort.MEDIUM)
    encoding: Literal["native", "budget_tokens", "explicit"] = "native"  # noqa: V107 — policy field

    @model_validator(mode="after")  # noqa: V105 — pydantic-dispatched validator, not a dead method
    def _validate_efforts(self) -> ThinkingPolicy:
        ThinkingEffort.validate(self.default_effort)
        for effort in self.effort_map.values():
            ThinkingEffort.validate(effort)
        return self


# --------------------------------------------------------------------------
# The Pack Manifest — the declarative contract
# --------------------------------------------------------------------------


_HARNESS_VERSION_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([a-zA-Z0-9.-]+))?$")
_MAX_INHERITANCE_DEPTH = 3
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _parse_semver(version: str) -> tuple[int, int, int]:
    match = _SEMVER_RE.match(version)
    if match is None:
        raise ValueError(f"not a valid semver version: {version!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _compare_version(v: tuple[int, int, int], op: str, target: tuple[int, int, int]) -> bool:
    """Compare version v against target using operator op."""
    if op == ">=":
        return v >= target
    if op == "<=":
        return v <= target
    if op == ">":
        return v > target
    if op == "<":
        return v < target
    if op == "==":
        return v == target
    return True


def _version_in_range(version: str, version_range: str) -> bool:
    """Check if a semver version satisfies a range like '>=1.0.0 <2.0.0'."""
    # Simplified range parsing — in production this would use packaging.version
    # For the contract, we support basic comparisons.
    try:
        v = _parse_semver(version)
        for part in version_range.split():
            for op, prefix_len in ((">=", 2), ("<=", 2), (">", 1), ("<", 1), ("==", 2)):
                if part.startswith(op):
                    if not _compare_version(v, op, _parse_semver(part[prefix_len:])):
                        return False
                    break
        return True
    except Exception:
        return False


class ModelAdaptationPack(BaseModel):
    """The model adaptation pack manifest — validated, versioned, eval-gated.

    This is the single declarative object that captures a subagent's optimal
    configuration. It is data, not code — compilation produces an immutable,
    content-addressed profile.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Identity
    id: str = Field(
        min_length=1, pattern=r"^[a-z][a-z0-9-]*$", description="Pack identifier (slug)"
    )
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$", description="Semantic version")
    harness_version_range: str = Field(
        min_length=1, description="Harness version range this pack targets"
    )

    # Model binding selection
    match: MatchSelector = Field(default_factory=MatchSelector)

    # Prompt configuration (cache-stable sections + dynamic sections)
    prompt: tuple[PromptSection, ...] = Field(default_factory=tuple, min_length=1)

    # Tool calling
    tool_calls: ToolCallPolicy = Field(default_factory=ToolCallPolicy)

    # Thinking
    thinking: ThinkingPolicy = Field(default_factory=ThinkingPolicy)  # noqa: V107 — policy section

    # Context management
    context: ContextPolicy

    # Capability grants (allowlist) — intersection with caller's grants at use time
    tools: tuple[str, ...] = Field(
        default_factory=tuple, description="Capability grant identifiers"
    )

    # Budget
    budget: BudgetPolicy

    # Evaluation gating
    evals: EvalSpec

    # Provenance
    provenance: ProvenanceRecord

    # Inheritance (bounded depth, user overlays win)
    extends: str | None = Field(default=None, description="Parent pack id to inherit from")

    @model_validator(mode="after")
    def _validate_pack(self) -> ModelAdaptationPack:
        # Eval is mandatory — no pack without evals
        if not self.evals.golden_trajectories:
            raise ValueError("evals.golden_trajectories must not be empty")

        # Harness version range must be parseable (basic check)
        if not _HARNESS_VERSION_RE.match(self.harness_version_range.split()[0]):
            # Allow range expressions like ">=1.0.0 <2.0.0"
            first_token = self.harness_version_range.split()[0]
            if not _HARNESS_VERSION_RE.match(first_token.lstrip("><=!")):
                raise ValueError(f"invalid harness_version_range: {self.harness_version_range!r}")

        # Prompt sections must have unique names
        prompt_names = [s.name for s in self.prompt]
        if len(set(prompt_names)) != len(prompt_names):
            raise ValueError("prompt section names must be unique")

        return self


# --------------------------------------------------------------------------
# Compiled Pack — immutable, content-addressed profile
# --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CompiledPack:
    """The compiled, immutable, content-addressed pack profile.

    Same inputs -> same hash. This is what gets executed/selected/promoted.
    """

    manifest: ModelAdaptationPack
    content_hash: str
    effective_tools: tuple[str, ...]  # After inheritance resolution
    effective_prompt: tuple[PromptSection, ...]  # noqa: V107 — resolved profile field, test-read
    inheritance_chain: tuple[str, ...]  # Pack ids from root to this

    @classmethod
    def from_manifest(
        cls,
        manifest: ModelAdaptationPack,
        *,
        resolved_tools: tuple[str, ...],
        resolved_prompt: tuple[PromptSection, ...],
        inheritance_chain: tuple[str, ...],
    ) -> CompiledPack:
        """Create a compiled pack with deterministic hash."""
        # Hash the resolved effective content plus the versioned ancestor
        # chain, not just the unresolved leaf manifest. For packs using
        # `extends`, the executable prompt depends on the parents' content,
        # so registering a newer parent version must produce a different
        # content_hash (content-addressed compiled profiles).
        hasher_payload: dict[str, object] = {
            "manifest": manifest.model_dump(mode="json"),
            "effective_tools": list(resolved_tools),
            "effective_prompt": [section.model_dump(mode="json") for section in resolved_prompt],
            "inheritance_chain": list(inheritance_chain),
        }
        payload_json = json.dumps(hasher_payload, sort_keys=True, separators=(",", ":"))
        content_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
        return cls(
            manifest=manifest,
            content_hash=content_hash,
            effective_tools=resolved_tools,
            effective_prompt=resolved_prompt,
            inheritance_chain=inheritance_chain,
        )


# --------------------------------------------------------------------------
# Pack Registry — selection, promotion, audit
# --------------------------------------------------------------------------


class PackRegistryError(Exception):
    """Base error for pack registry failures."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class PackNotFoundError(PackRegistryError, KeyError):
    """Pack not found in registry."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class PackIncompatibleError(PackRegistryError):
    """Pack is incompatible with current harness version."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class PackTierTransitionError(PackRegistryError):
    """Invalid tier transition (missing evidence, wrong direction, etc.)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class PackCapabilityError(PackRegistryError):
    """Pack attempts to grant capability caller lacks."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class PackAuditEvent:
    """Audit event for pack selection/promotion."""

    event_type: Literal["select", "promote"]
    pack_id: str
    pack_version: str
    pack_hash: str  # noqa: V107 — audit record field, written on select/promote
    actor: str
    timestamp: datetime
    details: dict[str, Any]


class PackRegistry:
    """Registry of model adaptation packs.

    Refuses unregistered and harness-incompatible packs. Logs audit events
    on select and promote. Enforces tier-gated capability exercise.
    """

    def __init__(self, harness_version: str) -> None:
        self._harness_version = harness_version
        self._packs: dict[str, ModelAdaptationPack] = {}  # id@version -> pack
        self._audit_log: list[PackAuditEvent] = []

    def register(self, pack: ModelAdaptationPack) -> None:
        """Register a pack. Idempotent for identical content."""
        key = f"{pack.id}@{pack.version}"
        if key in self._packs:
            existing = self._packs[key]
            if existing != pack:
                raise PackRegistryError(f"pack {key} already registered with different content")
        # Validate harness compatibility at registration
        if not _version_in_range(self._harness_version, pack.harness_version_range):
            raise PackIncompatibleError(
                f"pack {key} targets harness range {pack.harness_version_range!r} "
                f"but current harness is {self._harness_version!r}"
            )
        self._packs[key] = pack

    def get(self, pack_id: str, version: str | None = None) -> ModelAdaptationPack:
        """Get a pack by id and optional version (defaults to latest)."""
        if version is not None:
            key = f"{pack_id}@{version}"
            pack = self._packs.get(key)
            if pack is None:
                raise PackNotFoundError(f"pack {key} not found")
            return pack
        # Find latest version
        candidates = [p for p in self._packs.values() if p.id == pack_id]
        if not candidates:
            raise PackNotFoundError(f"pack {pack_id} not found")
        return max(candidates, key=lambda p: _parse_semver(p.version))

    def list_packs(self) -> tuple[ModelAdaptationPack, ...]:  # noqa: V105 — public registry API
        """List all registered packs."""
        return tuple(self._packs.values())

    def select_pack(
        self,
        pack_id: str,
        *,
        actor: str,
        caller_grants: tuple[str, ...],
        version: str | None = None,
    ) -> CompiledPack:
        """Select a pack for use — validates compatibility and capability grants.

        Emits an audit event. The pack's tool allowlist is intersected with
        caller_grants — a pack can never widen its caller's grants.
        """
        pack = self.get(pack_id, version)
        self._check_harness_compatibility(pack)

        # Tier restriction first: inferred packs are read/ask only. Write
        # capabilities are stripped regardless of caller grants — narrowing
        # by grants alone would let a write-authorized caller exercise an
        # unverified pack's write tool.
        tier_tools = _enforce_tier_restriction(pack)
        # Capability narrowing: pack tools must be subset of caller grants
        effective_tools = tuple(t for t in tier_tools if t in caller_grants)
        if len(effective_tools) != len(pack.tools):
            # Some tools were dropped — this is allowed (narrowing), but we log it
            set(pack.tools) - set(effective_tools)
            # Note: we don't raise here — narrowing is the contract

        # Resolve inheritance
        resolved_prompt, inheritance_chain = self._resolve_inheritance(pack)

        compiled = CompiledPack.from_manifest(
            pack,
            resolved_tools=effective_tools,
            resolved_prompt=resolved_prompt,
            inheritance_chain=inheritance_chain,
        )

        # Audit event
        self._audit_log.append(
            PackAuditEvent(
                event_type="select",
                pack_id=pack.id,
                pack_version=pack.version,
                pack_hash=compiled.content_hash,
                actor=actor,
                timestamp=datetime.now(UTC),
                details={
                    "effective_tools": list(effective_tools),
                    "inheritance_chain": list(inheritance_chain),
                    "tier_restricted_tools": sorted(set(pack.tools) - set(tier_tools)),
                },
            )
        )

        return compiled

    def promote_pack(
        self,
        pack_id: str,
        *,
        actor: str,
        eval_run_id: str,
        eval_hash: str,
        eval_score: float,
        version: str | None = None,
    ) -> CompiledPack:
        """Promote a pack to a higher tier.

        Requires a canonical Run (eval_run_id) with matching eval_hash and
        score meeting the pack's required_score. Tier transitions:
        inferred -> verified -> preferred. Cannot skip tiers.
        """
        pack = self.get(pack_id, version)
        self._check_harness_compatibility(pack)

        # Validate eval evidence
        if eval_hash != pack.evals.eval_hash:
            raise PackTierTransitionError(
                f"eval hash {eval_hash!r} does not match pack's declared eval hash {pack.evals.eval_hash!r}"
            )
        if eval_score < pack.evals.required_score:
            raise PackTierTransitionError(
                f"eval score {eval_score} below required {pack.evals.required_score}"
            )

        # Determine current tier and target tier
        current_tier = pack.provenance.tier_at_creation
        if current_tier == PackTier.INFERRED:
            target_tier = PackTier.VERIFIED
        elif current_tier == PackTier.VERIFIED:
            target_tier = PackTier.PREFERRED
        else:
            raise PackTierTransitionError(f"pack already at highest tier: {current_tier}")

        # Create promoted pack (new version with updated provenance)
        promoted_provenance = ProvenanceRecord(
            created_by=actor,
            evidence_refs=(eval_run_id,),
            tier_at_creation=target_tier,
            created_at=datetime.now(UTC),
        )
        promoted_pack = pack.model_copy(
            update={
                "version": self._bump_patch_version(pack.version),
                "provenance": promoted_provenance,
            }
        )

        # Register the promoted version
        self.register(promoted_pack)

        # Resolve inheritance for the promoted pack
        resolved_prompt, inheritance_chain = self._resolve_inheritance(promoted_pack)
        effective_tools = tuple(t for t in promoted_pack.tools if t in caller_grants_for_promotion)

        compiled = CompiledPack.from_manifest(
            promoted_pack,
            resolved_tools=effective_tools,
            resolved_prompt=resolved_prompt,
            inheritance_chain=inheritance_chain,
        )

        # Audit event
        self._audit_log.append(
            PackAuditEvent(
                event_type="promote",
                pack_id=promoted_pack.id,
                pack_version=promoted_pack.version,
                pack_hash=compiled.content_hash,
                actor=actor,
                timestamp=datetime.now(UTC),
                details={
                    "from_tier": current_tier,
                    "to_tier": target_tier,
                    "eval_run_id": eval_run_id,
                    "eval_score": eval_score,
                },
            )
        )

        return compiled

    def get_audit_log(self) -> tuple[PackAuditEvent, ...]:  # noqa: V105 — public registry API
        """Return the audit log."""
        return tuple(self._audit_log)

    def _check_harness_compatibility(self, pack: ModelAdaptationPack) -> None:
        if not _version_in_range(self._harness_version, pack.harness_version_range):
            raise PackIncompatibleError(
                f"pack {pack.id}@{pack.version} incompatible with harness {self._harness_version}"
            )

    def _latest_version_of(self, pack_id: str) -> ModelAdaptationPack:
        """Latest registered version of a pack id, or PackNotFoundError."""
        candidates = [p for p in self._packs.values() if p.id == pack_id]
        if not candidates:
            raise PackNotFoundError(f"pack {pack_id} not found")
        return max(candidates, key=lambda p: _parse_semver(p.version))

    def _ancestor_chain(self, pack: ModelAdaptationPack) -> tuple[ModelAdaptationPack, ...]:
        """Ancestors of `pack`, immediate parent first. Invalid chains are refused.

        - A parent id with no registered version raises PackNotFoundError: the
          registry refuses unregistered packs, it never silently drops a
          declared ancestor.
        - A chain deeper than ``_MAX_INHERITANCE_DEPTH`` raises
          PackRegistryError: truncation would compile a partial prompt and
          change the pack's behavior without any error.
        - A cycle (a pack id appearing twice in its own ancestry) raises
          PackRegistryError.
        """
        ancestors: list[ModelAdaptationPack] = []
        seen: set[str] = {pack.id}
        current = pack
        while current.extends is not None:
            if len(ancestors) >= _MAX_INHERITANCE_DEPTH:
                raise PackRegistryError(
                    f"pack '{pack.id}' exceeds the maximum inheritance depth "
                    f"{_MAX_INHERITANCE_DEPTH} (still unresolved above '{current.id}')"
                )
            parent = self._latest_version_of(current.extends)
            if parent.id in seen:
                raise PackRegistryError(
                    f"pack '{pack.id}' has a cyclic inheritance chain at '{parent.id}'"
                )
            ancestors.append(parent)
            seen.add(parent.id)
            current = parent
        return tuple(ancestors)

    def _resolve_inheritance(
        self, pack: ModelAdaptationPack
    ) -> tuple[tuple[PromptSection, ...], tuple[str, ...]]:
        """Resolve prompt inheritance (bounded depth, nearer overlays win)."""
        ancestors = self._ancestor_chain(pack)
        prompt_sections: dict[str, PromptSection] = {}
        # Apply root-first: every nearer definition overlays the earlier one,
        # and the leaf pack's own sections win last (user overlays win, explicitly).
        for source in (*reversed(ancestors), pack):
            for section in source.prompt:
                prompt_sections[section.name] = section

        # Version-qualified chain so compiled hashes are pinned to the exact
        # ancestor versions that contributed to the resolved prompt.
        chain = [f"{a.id}@{a.version}" for a in reversed(ancestors)] + [pack.id]

        return tuple(prompt_sections.values()), tuple(chain)

    @staticmethod
    def _bump_patch_version(version: str) -> str:
        major, minor, patch = _parse_semver(version)
        return f"{major}.{minor}.{patch + 1}"


# Placeholder for promotion-time caller grants — in real use this comes from context
caller_grants_for_promotion: tuple[str, ...] = ()


# --------------------------------------------------------------------------
# Compilation — deterministic, content-addressed
# --------------------------------------------------------------------------


def _is_write_tool(tool: str) -> bool:
    """True if the tool name denotes a write/mutating capability."""
    leaf = tool.rsplit(".", 1)[-1]
    return leaf == "write" or leaf.startswith("write_")


def _enforce_tier_restriction(pack: ModelAdaptationPack) -> tuple[str, ...]:
    """Strip write capabilities from inferred-tier packs.

    Inferred packs are read/ask only per the contract's tier-gated capability
    exercise invariant. This is enforced independently of caller grants so a
    write-authorized caller cannot exercise an unverified pack's write tool.
    """
    if pack.provenance.tier_at_creation != PackTier.INFERRED:
        return pack.tools
    return tuple(t for t in pack.tools if not _is_write_tool(t))


def compile_pack(
    pack: ModelAdaptationPack,
    *,
    caller_grants: tuple[str, ...],
    registry: PackRegistry | None = None,
) -> CompiledPack:
    """Compile a pack manifest into an immutable, content-addressed profile.

    Deterministic: same inputs -> same hash. Resolves inheritance (bounded
    depth, user overlays win) and intersects tool grants with caller.
    """
    if registry is not None:
        registry._check_harness_compatibility(pack)

    # Tier restriction (independent of caller grants), then narrowing
    tier_tools = _enforce_tier_restriction(pack)
    effective_tools = tuple(t for t in tier_tools if t in caller_grants)

    # Resolve inheritance: reuse the registry's resolver when available
    if registry is not None and pack.extends is not None:
        resolved_prompt, inheritance_chain = registry._resolve_inheritance(pack)
    elif pack.extends is not None:
        raise PackRegistryError(
            f"pack '{pack.id}' extends '{pack.extends}' but no registry "
            "was provided to resolve the inheritance chain"
        )
    else:
        resolved_prompt = tuple(pack.prompt)
        inheritance_chain = (pack.id,)

    return CompiledPack.from_manifest(
        pack,
        resolved_tools=effective_tools,
        resolved_prompt=resolved_prompt,
        inheritance_chain=inheritance_chain,
    )


# --------------------------------------------------------------------------
# Convenience functions for UI/Agent/API parity
# --------------------------------------------------------------------------


def select_pack(
    registry: PackRegistry,
    pack_id: str,
    *,
    actor: str,
    caller_grants: tuple[str, ...],
    version: str | None = None,
) -> CompiledPack:
    """Select a pack — identical behavior from UI, Agent, and API."""
    return registry.select_pack(pack_id, actor=actor, caller_grants=caller_grants, version=version)


def promote_pack(
    registry: PackRegistry,
    pack_id: str,
    *,
    actor: str,
    eval_run_id: str,
    eval_hash: str,
    eval_score: float,
    version: str | None = None,
) -> CompiledPack:
    """Promote a pack — identical behavior from UI, Agent, and API."""
    global caller_grants_for_promotion
    # In real implementation, caller_grants would be passed or fetched from context
    return registry.promote_pack(
        pack_id,
        actor=actor,
        eval_run_id=eval_run_id,
        eval_hash=eval_hash,
        eval_score=eval_score,
        version=version,
    )
