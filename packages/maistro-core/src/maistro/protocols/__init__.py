"""Protocol contracts for maistro-engine dependency injection."""

from __future__ import annotations

# The archive boundary (#133, ADR-082226-f436) lives in its own module beside
# the two implementations that share it, and is re-exported here so the DI
# surface stays one place. The import is boto3-free by construction: the S3
# backend is reached only through `maistro.archive`'s lazy attribute, so
# `maistro.protocols` imports cleanly with the `[s3]` extra absent.
from maistro.archive.protocols import ArchiveStore
from maistro.protocols.agents import AgentStore
from maistro.protocols.auth import AuthError, AuthProvider, CredentialNotApplicable
from maistro.protocols.classifier import IntentClassifier
from maistro.protocols.codebase import CodeStructureIndex
from maistro.protocols.coins import CoinLedger, PrincipalWallet
from maistro.protocols.conductor_fee import (
    ConductorFeeLedger,
    ConductorFeeSchedule,
    FeeExceedsAmount,
    FeeLeg,
    FeeQuote,
    FeeTier,
    FeeTierRate,
    PlatformFeeLedger,
    PlatformFeePolicy,
    basis_points_to_ppm,
    price_with_outbound_fee,
    wallet_transfer_leg,
)
from maistro.protocols.embeddings import EmbeddingClient
from maistro.protocols.feedback import FeedbackExtractor, ViolationStore
from maistro.protocols.llm import LLMClient
from maistro.protocols.memory import (
    AuditLog,
    DecayableEpisodicStore,
    EpisodicStore,
    LearningExtractor,
    LearningLifecycleStore,
    LearningStore,
    OutcomeStore,
    RCAExtractor,
    SessionStore,
    SkillMutationStore,
)
from maistro.protocols.notification import Notification, NotificationClient
from maistro.protocols.prompts import PromptManager
from maistro.protocols.quota import QuotaTracker
from maistro.protocols.router import ModelRouter
from maistro.protocols.scorer import Score, Scorer
from maistro.protocols.secrets import SecretBackend, SecretResult
from maistro.protocols.skills import SkillForge, SkillLoader, SkillMarketplace
from maistro.protocols.spec import SpecStore, SpecVerifier
from maistro.protocols.strikes import StrikeTracker
from maistro.protocols.tools import ToolExecutor, ToolPlugin, ToolRegistry
from maistro.protocols.tracing import Span, Trace, TracingBackend
from maistro.protocols.workshop import (
    CompositionRuntime,
    WidgetRegistry,
    WorkspaceExporter,
    WorkspaceImporter,
    WorkspaceLayoutStore,
    WorkspaceTemplateStore,
)

__all__ = [
    "AgentStore",
    "ArchiveStore",
    "AuditLog",
    "AuthError",
    "AuthProvider",
    "CodeStructureIndex",
    "CoinLedger",
    "CompositionRuntime",
    "ConductorFeeLedger",
    "ConductorFeeSchedule",
    "CredentialNotApplicable",
    "DecayableEpisodicStore",
    "EmbeddingClient",
    "EpisodicStore",
    "FeeExceedsAmount",
    "FeeLeg",
    "FeeQuote",
    "FeeTier",
    "FeeTierRate",
    "FeedbackExtractor",
    "IntentClassifier",
    "LLMClient",
    "LearningExtractor",
    "LearningLifecycleStore",
    "LearningStore",
    "ModelRouter",
    "Notification",
    "NotificationClient",
    "OutcomeStore",
    "PlatformFeeLedger",
    "PlatformFeePolicy",
    "PrincipalWallet",
    "PromptManager",
    "QuotaTracker",
    "RCAExtractor",
    "Score",
    "Scorer",
    "SecretBackend",
    "SecretResult",
    "SessionStore",
    "SkillForge",
    "SkillLoader",
    "SkillMarketplace",
    "SkillMutationStore",
    "Span",
    "SpecStore",
    "SpecVerifier",
    "StrikeTracker",
    "ToolExecutor",
    "ToolPlugin",
    "ToolRegistry",
    "Trace",
    "TracingBackend",
    "ViolationStore",
    "WidgetRegistry",
    "WorkspaceExporter",
    "WorkspaceImporter",
    "WorkspaceLayoutStore",
    "WorkspaceTemplateStore",
    "basis_points_to_ppm",
    "price_with_outbound_fee",
    "wallet_transfer_leg",
]
