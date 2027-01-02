"""Domain packs (M7-A4, #793) — product, game, and book as bundles of one Run.

Public surface:

- `PackRegistry` — the one registry; `builtin()` loads the in-repo YAML
  manifests, `summaries()` is the Design Studio selector payload.
- `DomainPack` / `PackId` / `PackGraphShape` / `RubricDimension` — the pack
  contract (`types`).
- `GoalRubricCatalog` — a pack's default Rubric dimensions instantiated onto
  a canonical Goal, identity minted per instantiation (`rubric`).
- `pack_graph_template` — a pack's Graph shape as a canonical
  `GraphTemplate`, executable by the canonical durable executor (`graphs`).
- The M9-F3 (#968) Workspace lifecycle (`lifecycle` + `service`):
  `PackLifecycleService` over a `PackLifecycleStore` — per-Workspace
  activation/configuration/upgrade/disable/removal with audited, atomic
  transitions and snapshot-anchored new-use gates.

Import shape mirrors the package's own layering: `types` (contract) ←
`rubric` (Goal-scoped instance) and ← `graphs` (canonical template
projection), with `registry` composing them and `lifecycle`/`service`
layering the Workspace lifecycle over all of it.
"""

from __future__ import annotations

from maistro.graph.definitions import Node
from maistro_design.packs.artifacts import (
    BookPages,
    BookSpread,
    Curriculum,
    ForeignArtifactKindError,
    GameLoop,
    InteractionLoop,
    NovelOutline,
    OperationsPlan,
    PackArtifactError,
    PackArtifactKind,
    PackArtifactRecord,
    ProductSpec,
    SiteSpec,
    parse_pack_artifact,
    parse_thesis_artifact,
    payload_model,
    persist_thesis_artifact,
)
from maistro_design.packs.graphs import pack_graph_template
from maistro_design.packs.lifecycle import (
    InMemoryPackLifecycleStore,
    InvalidLifecycleOperation,
    PackActivationRecord,
    PackConcurrentWriteConflict,
    PackConfigurationInvalid,
    PackIdentityConflict,
    PackLifecycleError,
    PackLifecycleState,
    PackLifecycleStore,
    PackManifestSnapshot,
    PackNotEnabled,
    PackRegistryUpgradeUnavailable,
    PackTransition,
    PackTransitionKind,
    PackUpgradeBlocked,
    PackUpgradePreflight,
    SnapshotIntegrityError,
    WorkspacePackConfiguration,
    pack_from_snapshot,
    parse_pack_version,
    snapshot_pack,
)
from maistro_design.packs.registry import (
    PackManifestError,
    PackRegistry,
    PackRegistryError,
    UnknownPackError,
    parse_manifest,
)
from maistro_design.packs.rubric import GoalRubricCatalog, GoalRubricDimension
from maistro_design.packs.service import PackLifecycleService
from maistro_design.packs.types import (
    DomainPack,
    ExecuteBackend,
    FencePoint,
    PackGraphShape,
    PackId,
    PackPhase,
    PackPhaseName,
    PackSummary,
    RubricDimension,
)

# Vulture scan input, hosted in this reachable module rather than a loose
# ``_vulture_whitelist.py`` sibling (the reachability baseline may only grow
# behind a prior landed authorization, and a second loose file would collide
# with maistro-core's). Mirrors packages/maistro-core/src/_vulture_whitelist.py:
# the closed enums' members are the #793 pack contract — manifests name them by
# YAML value and the registry iterates the enum dynamically, so no scanned call
# site names a member literally — and the registry methods, pydantic validators,
# the A2 Goal-instantiation seam, and the canonical binding_ids field are
# framework- or route-consumed surfaces (packages/hive-conductor's Design
# Studio route sits outside the ``packages/*/src`` scan).
_VULTURE_PACK_IDS = (
    PackId.PRODUCT,
    PackId.GAME,
    PackId.BOOK,
    # M7-A15 (#1614) open cohort — named by YAML manifest values, iterated by
    # the registry, never named literally at a scanned call site.
    PackId.WEBSITE,
    PackId.NOVEL,
    PackId.TRAINING_PROGRAM,
    PackId.INTERACTIVE,
    PackId.SMALL_BUSINESS,
    # M3-E workshop patterns as data — new packs
    PackId.PLANT_SHOP,
    PackId.DOG_TRAINING,
    PackId.SOCIAL_MEDIA_WORKSHOP,
    PackId.NOVEL_WORKSHOP,
)
_VULTURE_EXECUTE_BACKENDS = (
    ExecuteBackend.CANVAS,
    ExecuteBackend.BUILDERS,
    ExecuteBackend.FILE_ARTIFACT_WRITER,
    ExecuteBackend.TEXT_ARTIFACT_TREE,
    ExecuteBackend.MEDIA,
    # M7-A15 (#1614): bound by the `interactive` manifest; the harness seam
    # itself is proven to exist by test (the #1613 landed slots/node).
    ExecuteBackend.FOREIGN_HARNESS,
)
# M7-A9 (#985): the payload-kind enum's members are named by YAML manifest
# values and resolved dynamically through `payload_model`, so no scanned call
# site names a member literally — same shape as the pack id/backend enums.
_VULTURE_PACK_ARTIFACT_KINDS = (
    PackArtifactKind.PRODUCT_SPEC,
    PackArtifactKind.GAME_LOOP,
    PackArtifactKind.BOOK_PAGES,
    # M7-A15 (#1614) cohort payload kinds — same manifest-named shape.
    PackArtifactKind.SITE_SPEC,
    PackArtifactKind.NOVEL_OUTLINE,
    PackArtifactKind.CURRICULUM,
    PackArtifactKind.INTERACTION_LOOP,
    PackArtifactKind.OPERATIONS_PLAN,
    # M3-E workshop cohort payload kinds (#2867) — same manifest-named
    # shape: the kinds are declared by YAML value and resolved dynamically
    # through `payload_model`, so no scanned call site names a member.
    PackArtifactKind.INVENTORY_SNAPSHOT,
    PackArtifactKind.CURRICULUM_OUTLINE,
    PackArtifactKind.MANUSCRIPT,
)
_VULTURE_WHITELIST = (
    PackRegistry.builtin,
    PackRegistry.summaries,
    DomainPack._validate_pack,
    PackGraphShape._validate_shape,
    DomainPack.instantiate_rubric_catalog,
    # M7-A9 (#985) artifact surface: the payload models are constructed by
    # pydantic validation and their fields read by tests/consumers outside
    # the src scan; `read_record` is the read-back seam of the persisted
    # form. Vulture counts attribute loads only — model_construct keyword
    # names are never counted — so each carried field name is an attribute
    # load on a constructed instance (the scan-input repair for the
    # exact-debt-ledger gate, #985: the previous kwargs form banked
    # nothing). Names vulture sees used elsewhere in the scan (
    # `metrics`, `surfaces`, `verb`, `loop`, `session`, `fail`, `n`,
    # `text`, `spreads`; cohort names the scan already carries —
    # `constraints`, `sections`, `audience`, `objective`, `modules`) need no
    # entry; the rest of the cohort payload fields do.
    ProductSpec.model_construct(job="", metrics=(), surfaces=(), non_goals=()).job,
    ProductSpec.model_construct(job="", metrics=(), surfaces=(), non_goals=()).non_goals,
    BookSpread.model_construct(n=1, text="", art="").art,
    GameLoop.model_construct(verb="", loop="", session="", fail="", feel=()).feel,
    BookPages.model_construct(spreads=())._ordered_from_one,
    # M7-A15 (#1614) cohort payload fields (site/novel/curriculum/interactive/
    # small_business) — judged payloads whose fields are read by tests and
    # consumers outside the src scan, same shape as the #985 entries above.
    SiteSpec.model_construct(
        job_to_be_done="", constraints=(), sections=(), accessibility=(), conversion_claims=()
    ).job_to_be_done,
    SiteSpec.model_construct(
        job_to_be_done="", constraints=(), sections=(), accessibility=(), conversion_claims=()
    ).conversion_claims,
    SiteSpec.model_construct(
        job_to_be_done="", constraints=(), sections=(), accessibility=(), conversion_claims=()
    ).accessibility,
    NovelOutline.model_construct(
        premise="", audience="", length_target="", structure=(), promise="", payoff=""
    ).premise,
    NovelOutline.model_construct(
        premise="", audience="", length_target="", structure=(), promise="", payoff=""
    ).structure,
    NovelOutline.model_construct(
        premise="", audience="", length_target="", structure=(), promise="", payoff=""
    ).length_target,
    NovelOutline.model_construct(
        premise="", audience="", length_target="", structure=(), promise="", payoff=""
    ).promise,
    NovelOutline.model_construct(
        premise="", audience="", length_target="", structure=(), promise="", payoff=""
    ).payoff,
    Curriculum.model_construct(
        objective="", audience="", hours=1, modules=(), assessments=()
    ).assessments,
    Curriculum.model_construct(
        objective="", audience="", hours=1, modules=(), assessments=()
    ).hours,
    InteractionLoop.model_construct(
        participant="", loop="", failure_recovery="", conversation_contract=()
    ).participant,
    InteractionLoop.model_construct(
        participant="", loop="", failure_recovery="", conversation_contract=()
    ).failure_recovery,
    InteractionLoop.model_construct(
        participant="", loop="", failure_recovery="", conversation_contract=()
    ).conversation_contract,
    OperationsPlan.model_construct(
        offer="", owner_time_budget="", weekly_cadence=(), customer_path=(), next_actions=()
    ).offer,
    OperationsPlan.model_construct(
        offer="", owner_time_budget="", weekly_cadence=(), customer_path=(), next_actions=()
    ).owner_time_budget,
    OperationsPlan.model_construct(
        offer="", owner_time_budget="", weekly_cadence=(), customer_path=(), next_actions=()
    ).weekly_cadence,
    OperationsPlan.model_construct(
        offer="", owner_time_budget="", weekly_cadence=(), customer_path=(), next_actions=()
    ).customer_path,
    OperationsPlan.model_construct(
        offer="", owner_time_budget="", weekly_cadence=(), customer_path=(), next_actions=()
    ).next_actions,
    PackArtifactRecord.read,
    PackArtifactRecord.persist,
    parse_pack_artifact,
    parse_thesis_artifact,
    persist_thesis_artifact,
    payload_model,
    GoalRubricCatalog.weight_sum,
    # M9-F3 (#968) lifecycle surface: the service and store methods are the
    # governed seams deployments and the conformance tests consume; the
    # Design Studio route sits outside the ``packages/*/src`` scan, so the
    # names stay referenced here the same way the #793 contract names are.
    # Method names are deliberately suffixed (``enable_pack`` not ``enable``):
    # vulture's used-name matching is scan-global, and an unsuffixed name
    # would mark unrelated same-named methods elsewhere in the tree as used,
    # silently shrinking banked debt the ledger rightly demands back.
    PackLifecycleService.enable_pack,
    PackLifecycleService.disable_pack,
    PackLifecycleService.remove_pack,
    PackLifecycleService.upgrade_pack,
    PackLifecycleService.configure_pack,
    PackLifecycleService.preflight_upgrade,
    PackLifecycleService.record,
    PackLifecycleService.workspace_records,
    PackLifecycleService.transitions,
    PackLifecycleService.require_enabled,
    PackLifecycleService.materialize_template,
    PackLifecycleService.instantiate_catalog,
    InMemoryPackLifecycleStore.commit,
    InMemoryPackLifecycleStore.get_record,
    InMemoryPackLifecycleStore.records_for_workspace,
    InMemoryPackLifecycleStore.transitions_for,
    InMemoryPackLifecycleStore.next_seq,
    WorkspacePackConfiguration._no_duplicate_dimension_ids,
    PackUpgradePreflight.target_version,
    PackUpgradePreflight.unauthorized_backends,
    PackUpgradePreflight.dropped_rubric_dimensions,
    pack_from_snapshot,
    snapshot_pack,
    parse_pack_version,
    # A pydantic field has no class-level attribute (pydantic v2), so the
    # reference goes through an unvalidated instance: the field is the
    # canonical binding-reference surface pack_graph_template writes.
    # `node_type` is the one required Node field, so `model_construct` needs
    # it named even though nothing here validates or executes the instance.
    Node.model_construct(node_type="").binding_ids,
)

__all__ = [
    "BookPages",
    "BookSpread",
    "Curriculum",
    "DomainPack",
    "ExecuteBackend",
    "FencePoint",
    "ForeignArtifactKindError",
    "GameLoop",
    "GoalRubricCatalog",
    "GoalRubricDimension",
    "InMemoryPackLifecycleStore",
    "InteractionLoop",
    "InvalidLifecycleOperation",
    "NovelOutline",
    "OperationsPlan",
    "PackActivationRecord",
    "PackArtifactError",
    "PackArtifactKind",
    "PackArtifactRecord",
    "PackConcurrentWriteConflict",
    "PackConfigurationInvalid",
    "PackGraphShape",
    "PackId",
    "PackIdentityConflict",
    "PackLifecycleError",
    "PackLifecycleService",
    "PackLifecycleState",
    "PackLifecycleStore",
    "PackManifestError",
    "PackManifestSnapshot",
    "PackNotEnabled",
    "PackPhase",
    "PackPhaseName",
    "PackRegistry",
    "PackRegistryError",
    "PackRegistryUpgradeUnavailable",
    "PackSummary",
    "PackTransition",
    "PackTransitionKind",
    "PackUpgradeBlocked",
    "PackUpgradePreflight",
    "ProductSpec",
    "RubricDimension",
    "SiteSpec",
    "SnapshotIntegrityError",
    "UnknownPackError",
    "WorkspacePackConfiguration",
    "pack_from_snapshot",
    "pack_graph_template",
    "parse_manifest",
    "parse_pack_artifact",
    "parse_pack_version",
    "parse_thesis_artifact",
    "payload_model",
    "persist_thesis_artifact",
    "snapshot_pack",
]
