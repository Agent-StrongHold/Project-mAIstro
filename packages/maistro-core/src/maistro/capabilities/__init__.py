"""Capability framework: slots, providers, bindings, invocations, and discovery."""

from __future__ import annotations

from maistro.capabilities.approval_store import (
    ApprovalPolicyViolation,
    ApprovalStatus,
    DurableApproval,
    InMemoryApprovalStore,
    SqliteApprovalStore,
    approval_policy_violation,
)
from maistro.capabilities.authority import (
    ApprovalAuthority,
    ApprovalEvidence,
    Assurance,
    approval_evidence_authority,
    approval_signing_secret,
    assurance_satisfies,
    parse_assurance,
    sign_approval_authority,
    verify_approval_authority,
    verify_approval_evidence,
)
from maistro.capabilities.binding import Binding, ResolvedBinding
from maistro.capabilities.binding_store import BindingDisabled, PgBindingStore, SqliteBindingStore
from maistro.capabilities.bootstrap import default_capability_registry
from maistro.capabilities.discovery import discover_into
from maistro.capabilities.governed_invocation import (
    GovernedInvocationExecutionService,
    InvocationApprovalPending,
    InvocationApprovalRequired,
    InvocationDenied,
    InvocationPolicyContext,
)
from maistro.capabilities.harness_manager import HarnessSessionManager
from maistro.capabilities.http import AsyncHttp
from maistro.capabilities.http_client import HttpxAsyncHttp
from maistro.capabilities.image_generation import (
    IMAGE_GENERATE_CAPABILITY,
    ImageBlobStore,
    ImageBlobUnavailable,
    ImageGenerationEgress,
    ImageGenerationRequest,
    ImageGenerationResult,
    ImageStorageError,
    InMemoryImageBlobStore,
)
from maistro.capabilities.invocation import (
    CapabilityUnavailable,
    EffectNotApplied,
    ExpectedEffectEvidence,
    InMemoryInvocationStore,
    Invocation,
    InvocationExecutionService,
    InvocationReconciliation,
    InvocationReconciliationEvidence,
    InvocationStatus,
    ProviderReconciliationAdapter,
    ReconciliationDisposition,
    StaleInvocationUpdate,
    UnsafeEffectRetry,
)
from maistro.capabilities.invocation_store import SqliteInvocationStore
from maistro.capabilities.invocation_telemetry import (
    ModelEntryMetrics,
    ReplayFixtureRow,
    extract_replay_corpus,
    percentile,
    read_corpus,
    report_per_model_entry,
    write_corpus,
)
from maistro.capabilities.pg_invocation_store import PgInvocationStore
from maistro.capabilities.protocols import CapabilityProvider
from maistro.capabilities.providers.codex_app_server import (
    CODEX_APP_SERVER_BINARY,
    PREFERRED_CODEX_PROVIDER,
    CodexAppServerHarnessRunner,
    CodexTurnError,
    codex_app_server_microvm_factory,
    codex_app_server_microvm_runner,
)
from maistro.capabilities.providers.harness_safety import (
    ActionGate,
    DenyAllGate,
    SafeHarnessRunner,
)
from maistro.capabilities.providers.openclaw import (
    OpenClawHarnessRunner,
    openclaw_microvm_factory,
    openclaw_microvm_runner,
)
from maistro.capabilities.providers.opencode import (
    OpencodeHarnessRunner,
    opencode_microvm_factory,
    opencode_microvm_runner,
)
from maistro.capabilities.providers.pi import (
    PiHarnessRunner,
    pi_microvm_factory,
    pi_microvm_runner,
)
from maistro.capabilities.providers.subprocess_harness import (
    SandboxExec,
    SubprocessHarnessRunner,
)
from maistro.capabilities.registry import CapabilityRegistry, ProviderReplacementDecision
from maistro.capabilities.slots.harness import (
    HARNESS_RUNNER_SLOT,
    GuardedHarnessRunner,
    resolve_harness_runner,
)
from maistro.capabilities.slots.harness_runner import (
    HarnessInputBlocked,
    HarnessRunner,
)
from maistro.capabilities.types import (
    FallbackPolicy,
    ProviderHealth,
    SlotSpec,
    Unavailable,
)

__all__ = [
    "CODEX_APP_SERVER_BINARY",
    "HARNESS_RUNNER_SLOT",
    "IMAGE_GENERATE_CAPABILITY",
    "PREFERRED_CODEX_PROVIDER",
    "ActionGate",
    "ApprovalAuthority",
    "ApprovalEvidence",
    "ApprovalPolicyViolation",
    "ApprovalStatus",
    "Assurance",
    "AsyncHttp",
    "Binding",
    "BindingDisabled",
    "CapabilityProvider",
    "CapabilityRegistry",
    "CapabilityUnavailable",
    "CodexAppServerHarnessRunner",
    "CodexTurnError",
    "DenyAllGate",
    "DurableApproval",
    "EffectNotApplied",
    "ExpectedEffectEvidence",
    "FallbackPolicy",
    "GovernedInvocationExecutionService",
    "GuardedHarnessRunner",
    "HarnessInputBlocked",
    "HarnessRunner",
    "HarnessSessionManager",
    "HttpxAsyncHttp",
    "ImageBlobStore",
    "ImageBlobUnavailable",
    "ImageGenerationEgress",
    "ImageGenerationRequest",
    "ImageGenerationResult",
    "ImageStorageError",
    "InMemoryApprovalStore",
    "InMemoryImageBlobStore",
    "InMemoryInvocationStore",
    "Invocation",
    "InvocationApprovalPending",
    "InvocationApprovalRequired",
    "InvocationDenied",
    "InvocationExecutionService",
    "InvocationPolicyContext",
    "InvocationReconciliation",
    "InvocationReconciliationEvidence",
    "InvocationStatus",
    "ModelEntryMetrics",
    "OpenClawHarnessRunner",
    "OpencodeHarnessRunner",
    "PgBindingStore",
    "PgInvocationStore",
    "PiHarnessRunner",
    "ProviderHealth",
    "ProviderReconciliationAdapter",
    "ProviderReplacementDecision",
    "ReconciliationDisposition",
    "ReplayFixtureRow",
    "ResolvedBinding",
    "SafeHarnessRunner",
    "SandboxExec",
    "SlotSpec",
    "SqliteApprovalStore",
    "SqliteBindingStore",
    "SqliteInvocationStore",
    "StaleInvocationUpdate",
    "SubprocessHarnessRunner",
    "Unavailable",
    "UnsafeEffectRetry",
    "approval_evidence_authority",
    "approval_policy_violation",
    "approval_signing_secret",
    "assurance_satisfies",
    "codex_app_server_microvm_factory",
    "codex_app_server_microvm_runner",
    "default_capability_registry",
    "discover_into",
    "extract_replay_corpus",
    "openclaw_microvm_factory",
    "openclaw_microvm_runner",
    "opencode_microvm_factory",
    "opencode_microvm_runner",
    "parse_assurance",
    "percentile",
    "pi_microvm_factory",
    "pi_microvm_runner",
    "read_corpus",
    "report_per_model_entry",
    "resolve_harness_runner",
    "sign_approval_authority",
    "verify_approval_authority",
    "verify_approval_evidence",
    "write_corpus",
]
