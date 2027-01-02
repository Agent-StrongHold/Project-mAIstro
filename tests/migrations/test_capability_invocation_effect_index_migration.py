"""Migration conformance for the capability Invocation effect claim (#42, #1194).

The deployment schema truth for `capability_invocations` is revision `035`:
the #1194 effect-claim scope corrections were folded into it at the 55be1459
develop sync — the persisted ``effect_scope`` column and the scope-keyed
``uq_capability_invocation_active_effect`` partial unique index — replacing
this branch's earlier standalone revisions. Those earlier revisions are gone
from the chain by recorded resolution
(``auto-42-develop-sync-55be1459-reconciliation``): ``043`` realigned
``idx_capability_invocation_effect`` without ``node_run_id``, but the durable
stores kept the physical-visit lookup index (the logical-effect read is
served through the ``run_id`` prefix), so the reshape was superseded, not
folded; ``045``'s ``logical_effect`` boolean discriminator lost to the
``effect_scope`` design and its DDL exists in no store. Keeping the file (now
asserting the surviving shape) rather than deleting it preserves the offline
half of the guard: ``test_migration_chain.py`` proves the claim schema on a
live PostgreSQL, and the stores' own suites prove the stores against their
own DDL — this is the no-server check that migration 035 and both durable
stores still describe one schema.

The chain history below is the same renumbering chronicle the revisions
themselves carry: 043 followed 042 when written, then re-parented onto
develop's ``039_quota_usage_event_identity`` (#1204), then onto #286's
``044_canvas_store_tables`` (PR #1620); 046 (`#72`), 047 (`#1133`), 048
(`#398`), 049 (`#780`), 050 (`#774`), 051 (#792's eval-score evidence), 052
(develop's knowledge-stage ladder, M4-B1/ADR-103) and 053 (this branch's
learning-lifecycle columns, M4-B) each claimed the tip in turn. Develop's
#1756 learning-applicability migration (M4-B3, #119) then claimed that tip
as ``054_learning_applicability_epistemics``, and #1892's forward
admission-generation representation — numbered ``053`` when written on the
``052`` base, re-parented onto this chain's ``053`` tip at the previous
develop sync — re-numbers to ``055`` on top of it. Develop's #55 effect-path
sync then lands its ``043_invocation_quota_door`` (#1196/#718) on that
``055`` tip, and this sync's #1047 user-model tables — re-parented past
develop's ``054`` and ``055`` as ``056`` in their own two collisions — revise
the quota door; #863's planner-stability revision — numbered ``052`` when
written, re-parented onto each tip in the earlier collisions — follows the
``056_user_model_facts`` tip as ``057``, so the planner-stability revision follows it. The Gauntlet provenance
revision continues that chain as ``058_learning_validation_provenance``;
the backlog pair (#98/#102) claims the next two slots as ``059``/``060``;
and #1109's pause-kind projection — ``059`` when written on that same
``058`` tip — landed on develop as ``061_hitl_pause_kind_index``. Develop's
#358 audit cursor indexes then appended past it as ``062``, and the
canonical Goal store appends as ``063`` without reassigning any of those
merged identities.
"""

from __future__ import annotations

import ast
import importlib.util
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
MIGRATION = ROOT / "alembic" / "versions" / "035_capability_invocations.py"
STORES = (
    ROOT / "packages" / "maistro-core" / "src" / "maistro" / "capabilities" / "invocation_store.py",
    ROOT
    / "packages"
    / "maistro-core"
    / "src"
    / "maistro"
    / "capabilities"
    / "pg_invocation_store.py",
)

#: The claim-index columns and predicate every copy of the truth must spell.
CLAIM_COLUMNS = ["run_id", "effect_scope", "binding_id", "effect_key"]
CLAIM_PREDICATE = "WHERE status IN ('created', 'running', 'completed', 'unknown')"
#: The physical-visit lookup index keeps node_run_id: the logical-effect read
#: (``list_effect(node_run_id=None)``) is served through the ``run_id`` prefix,
#: which is why 043's reshape was superseded rather than folded into 035.
LOOKUP_COLUMNS = [
    "run_id",
    "node_run_id",
    "binding_id",
    "effect_key",
    "created_at",
    "invocation_id",
]


@pytest.fixture
def migration() -> ModuleType:
    spec = importlib.util.spec_from_file_location("invocation_effect_index_migration", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Operations:
    def __init__(self) -> None:
        self.created_indexes: list[tuple[str, str, list[str]]] = []
        self.dropped_indexes: list[tuple[str, str]] = []
        self.executed: list[str] = []
        self.table: Any = None
        self.dropped_tables: list[str] = []

    def create_table(self, name: str, *columns: Any) -> None:
        self.table_name = name
        self.columns = list(columns)

    def create_index(self, name: str, table: str, columns: list[str], **_kw: Any) -> None:
        self.created_indexes.append((name, table, list(columns)))

    def drop_index(self, name: str, table_name: str) -> None:
        self.dropped_indexes.append((name, table_name))

    def execute(self, statement: str) -> None:
        self.executed.append(statement)

    def drop_table(self, name: str, *_columns: Any, **_kw: Any) -> None:
        self.dropped_tables.append(name)


def _normalized(statement: str) -> str:
    return " ".join(statement.split())


def _ddl_string_constants(path: Path, names: tuple[str, ...]) -> dict[str, str]:
    """Read module-level string constants out of a store module without importing it.

    Importing the stores would drag the whole capability stack into a migration
    conformance test; the DDL is a literal assignment, so the AST is the whole
    truth. Finding none of the names fails the caller loudly instead of
    comparing air.
    """
    tree = ast.parse(path.read_text(), filename=str(path))
    found: dict[str, str] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id in names
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            found[node.targets[0].id] = node.value.value
    if not found:
        msg = f"{path.name} declares none of the string constant(s) {list(names)}; the comparison would be vacuous"
        raise AssertionError(msg)
    return found


def _store_claim_statements(path: Path) -> list[str]:
    ddl = _ddl_string_constants(path, ("_CLAIM_DDL",))["_CLAIM_DDL"]
    statements = [_normalized(s) for s in ddl.split(";") if s.strip()]
    assert len(statements) == 3, f"{path.name} _CLAIM_DDL is not the backfill/drop/create trio"
    return statements


def _store_table_ddl(path: Path) -> str:
    """The table DDL, under either store's name for it."""
    constants = _ddl_string_constants(path, ("_SCHEMA", "_TABLE_DDL"))
    return next(iter(constants.values()))


def _store_lookup_index_columns(path: Path) -> list[str]:
    schema = _store_table_ddl(path)
    match = re.search(
        r"CREATE INDEX IF NOT EXISTS idx_capability_invocation_effect\s+"
        r"ON capability_invocations\s*\(([^)]*)\)",
        schema,
    )
    assert match, f"{path.name} _SCHEMA declares no idx_capability_invocation_effect"
    return [column.strip() for column in match.group(1).split(",")]


def test_effect_claim_revision_follows_the_chain_tip() -> None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    directory = ScriptDirectory.from_config(config)

    # The claim chain this branch folded the #1194 corrections into, and every
    # develop collision the chronicle above records, must stay on the one
    # linear path to the head. Develop's #1756 learning-applicability
    # migration (M4-B3, #119) claimed the `053` tip on develop as
    # `054_learning_applicability_epistemics`, renumbering #1892's
    # `054_task_admission_generations` — itself re-parented onto this
    # chain's `053` tip at the previous develop sync — to `055`; the
    # develop #55 effect-path sync added `043_invocation_quota_door`
    # (#1196/#718) on that tip; the #1047 user-model tables — re-parented
    # past develop's `054` and `055` as `056` in their own two collisions —
    # revise the quota door; #863's planner-stability revision — numbered
    # `052` when written, re-parented onto each tip in the earlier
    # collisions — follows develop's `056_user_model_facts` tip as `057`;
    # the Gauntlet provenance ledger (#118, M4-B2) follows that as
    # `058_learning_validation_provenance`; and the backlog work-source
    # migration (#98) and the authority-cutover ledger (#102) re-parent
    # past it as `059`/`060`. Develop's M1-B2 work (#1326) then deleted the
    # superseded standalone `043`/`045` revisions — the effect-index reshape
    # and logical-effect discriminator lost to the 035 fold and the
    # `effect_scope` design at the 55be1459 sync — so the chain runs 044 ->
    # 046 directly. #1109's pause-kind projection (M1-B8) — `059` when
    # written on that same `058` tip — renumbers past the backlog pair (a
    # landed trunk migration never moves; 046 records the convention),
    # re-parenting onto develop's `060` as `061_hitl_pause_kind_index`, and
    # develop's #358 audit cursor indexes follow that landed revision as
    # `062`. The Goal migration appends as `063`; installed-base upgrade
    # tests cover the preserved 056/057/061 identities and forward upgrade.
    # #1095's legacy-principal ownership migration appends after develop's
    # landed tip: `064_canonical_personas`, `065_event_replay_cursors`,
    # `066_durable_delivery_receipts` and `067_delegation_grants` keep the
    # merged identities develop already shipped — a landed trunk migration
    # never moves, and redrawing them would leave databases stamped at
    # develop's `066` never executing the new revision — so it takes `068`,
    # #1064's Evolve domain publications renumber past that landed run as `070`,
    # keeping one linear head. The Schedule deletion-marker table (#2467) —
    # `064` when written on this branch's previous tip — renumbers past that
    # landed run as `069` under the same convention; #69's Sentinel
    # decision-integrity revision appends past the Evolve pair as `071`, the
    # per-Workspace working log (#301, M4-H; #105) appends past that as
    # `072`, #37's tombstone/Project-FK fences renumber past that landed
    # revision as `073`, the canonical-Envelope -> durable-log projection
    # (#2506) appends past that as `074`, the durable per-stream high-water
    # mark its projector reads appends past that as `075`, the referral
    # attribution ledger (#2717, M7-B5) appends past that as `076`, and the
    # task-scoped elevation grant revision (#1239) appends past that as `077`,
    # and the discriminated invocation scope migration (#56) appends past that
    # as `078`, Workspace-scoped Workshop Agent delegation grants (#2882,
    # M1-C3) append past that as `079`, and the decision preference heads and
    # feedback events (ADR-121626-ebe5) append past that as `080`, and the
    # durable Canvas export history (#94) appends past that as `081`,
    # canonical users and session owners (#3379) as `082`, persistent Agent
    # identity (#3282) as `083`, and Agent session tables (#3379) as `084`.
    assert directory.get_heads() == ["084"]
    assert directory.get_revision("084").down_revision == "083"
    assert Path(directory.get_revision("084").path).name == "084_agent_sessions.py"
    assert directory.get_revision("083").down_revision == "082"
    assert Path(directory.get_revision("083").path).name == "083_persistent_agents.py"
    assert directory.get_revision("082").down_revision == "081"
    assert Path(directory.get_revision("082").path).name == "082_users_and_session_owners.py"
    assert directory.get_revision("081").down_revision == "080"
    assert Path(directory.get_revision("081").path).name == "081_canvas_exports.py"
    assert directory.get_revision("080").down_revision == "079"
    assert Path(directory.get_revision("080").path).name == "080_decision_preference_learning.py"
    assert directory.get_revision("079").down_revision == "078"
    assert (
        Path(directory.get_revision("079").path).name == "079_workshop_agent_delegation_grants.py"
    )
    assert directory.get_revision("078").down_revision == "077"
    assert Path(directory.get_revision("078").path).name == "078_invocation_scope.py"
    assert directory.get_revision("077").down_revision == "076"
    assert Path(directory.get_revision("077").path).name == "077_elevation_grant_task_id.py"
    assert directory.get_revision("078").down_revision == "077"
    assert Path(directory.get_revision("078").path).name == "078_invocation_scope.py"
    assert directory.get_revision("064").down_revision == "063"
    assert directory.get_revision("065").down_revision == "064"
    assert directory.get_revision("066").down_revision == "065"
    assert directory.get_revision("067").down_revision == "066"
    assert directory.get_revision("068").down_revision == "067"
    assert directory.get_revision("069").down_revision == "068"
    assert directory.get_revision("070").down_revision == "069"
    assert directory.get_revision("071").down_revision == "070"
    assert directory.get_revision("072").down_revision == "071"
    assert directory.get_revision("077").down_revision == "076"
    walked = {item.revision for item in directory.walk_revisions("base", "062")}
    assert {
        "034_canonical_run_effect_claim",
        "034",
        "035",
        "039_quota_usage_event_identity",
        "044",
        "046",
        "047",
        "048",
        "049",
        "050",
        "051",
        "052",
        "053",
        "054",
        "055",
        "043_invocation_quota_door",
        "056",
        "057",
        "058",
        "059",
        "060",
        "061",
        "062",
    } <= walked
    assert directory.get_revision("055").down_revision == "054"
    assert directory.get_revision("043_invocation_quota_door").down_revision == "055"
    assert directory.get_revision("056").down_revision == "043_invocation_quota_door"
    assert directory.get_revision("057").down_revision == "056"
    assert directory.get_revision("058").down_revision == "057"
    assert directory.get_revision("059").down_revision == "058"
    assert directory.get_revision("060").down_revision == "059"
    assert directory.get_revision("061").down_revision == "060"
    assert directory.get_revision("062").down_revision == "061"
    assert Path(directory.get_revision("056").path).name == "056_user_model_facts.py"
    assert Path(directory.get_revision("057").path).name == "057_run_store_planner_stability.py"
    assert Path(directory.get_revision("058").path).name == "058_learning_validation_provenance.py"
    assert Path(directory.get_revision("059").path).name == "059_backlog_work_source.py"
    assert Path(directory.get_revision("060").path).name == "060_backlog_authority_cutover.py"
    assert Path(directory.get_revision("061").path).name == "061_hitl_pause_kind_index.py"
    assert Path(directory.get_revision("062").path).name == "062_audit_cursor_indexes.py"
    assert directory.get_revision("063").down_revision == "062"
    assert Path(directory.get_revision("063").path).name == "063_canonical_goals.py"
    assert Path(directory.get_revision("064").path).name == "064_canonical_personas.py"
    assert Path(directory.get_revision("065").path).name == "065_event_replay_cursors.py"
    assert Path(directory.get_revision("066").path).name == "066_durable_delivery_receipts.py"
    assert Path(directory.get_revision("067").path).name == "067_delegation_grants.py"
    assert Path(directory.get_revision("068").path).name == "068_legacy_principal_ownership.py"
    assert directory.get_revision("069").down_revision == "068"
    assert Path(directory.get_revision("069").path).name == "069_schedule_deletions.py"
    assert directory.get_revision("070").down_revision == "069"
    assert Path(directory.get_revision("070").path).name == "070_evolve_domain_publications.py"
    assert directory.get_revision("071").down_revision == "070"
    assert Path(directory.get_revision("071").path).name == "071_sentinel_decision_integrity.py"
    assert directory.get_revision("072").down_revision == "071"
    assert Path(directory.get_revision("072").path).name == "072_workspace_working_log.py"
    assert directory.get_revision("073").down_revision == "072"
    assert (
        Path(directory.get_revision("073").path).name
        == "073_workspace_tombstones_and_project_fk.py"
    )
    # The superseded standalone revisions must stay gone: resurrecting either
    # re-forks the chain (a second head) or re-applies DDL no store declares —
    # the exact collision the 55be1459 resolution removed them for. Develop's
    # copies of both files stay deleted here; only this branch's test side of
    # the sync carries their absence, so the guard keeps asserting it even as
    # the quota door's revision id echoes the retired `043`.
    assert "043" not in walked
    assert "045" not in walked


def test_migration_and_the_durable_stores_describe_one_claim_schema(
    migration: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    operations = _Operations()
    monkeypatch.setattr(migration, "op", operations)

    migration.upgrade()

    # The table carries the persisted scope discriminator, defaulted empty so
    # the very next statement can backfill it from the physical visit.
    assert operations.table_name == "capability_invocations"
    columns = {column.name: column for column in operations.columns}
    assert set(columns) >= {"invocation_id", "run_id", "node_run_id", "effect_key", "effect_scope"}
    assert getattr(columns["effect_scope"].server_default, "arg", None) == ""

    # The lookup index keeps the physical-visit shape (043's reshape was
    # superseded), and the claim index is replaced by the scope-keyed one.
    assert ("idx_capability_invocation_effect", "capability_invocations", LOOKUP_COLUMNS) in (
        operations.created_indexes
    )
    claim_create = _normalized(
        f"CREATE UNIQUE INDEX uq_capability_invocation_active_effect "
        f"ON capability_invocations ({', '.join(CLAIM_COLUMNS)}) {CLAIM_PREDICATE}"
    )
    assert [_normalized(s) for s in operations.executed] == [
        "UPDATE capability_invocations SET effect_scope = node_run_id WHERE effect_scope = ''",
        "DROP INDEX IF EXISTS uq_capability_invocation_active_effect",
        claim_create,
    ]

    # The deployment DDL and both durable stores must state one claim schema:
    # the trio above, byte-for-byte after whitespace normalization, is what
    # ``ensure_schema`` runs on SQLite and PostgreSQL alike.
    for store in STORES:
        assert _store_claim_statements(store) == [_normalized(s) for s in operations.executed], (
            f"{store.name} _CLAIM_DDL drifted from migration 035"
        )
        assert _store_lookup_index_columns(store) == LOOKUP_COLUMNS, (
            f"{store.name} _SCHEMA lookup index drifted from migration 035"
        )
        schema = _store_table_ddl(store)
        assert "effect_scope TEXT NOT NULL DEFAULT ''" in _normalized(schema), (
            f"{store.name} _SCHEMA lost the effect_scope column"
        )

    migration.downgrade()

    # The downgrade un-lands exactly what the upgrade landed: the claim index
    # first, then both lookup indexes, then the table itself.
    assert operations.dropped_indexes == [
        ("uq_capability_invocation_active_effect", "capability_invocations"),
        ("idx_capability_invocation_attempt", "capability_invocations"),
        ("idx_capability_invocation_effect", "capability_invocations"),
    ]
    assert operations.dropped_tables == ["capability_invocations"]
