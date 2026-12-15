"""#2648: the registration policy's storage verbs are real, and startup binds them.

The issue claims `registration_policy.py:107-113` leaves `durable`/`read`/`write`
as "docstring-only with zero implementations". That claim is false, and the
reason it is false is worth pinning in the file that pins it:

* Lines 107-116 are a ``typing.Protocol`` declaration. A docstring-only body
  *is* the declaration — it is how Python spells "any store with these three
  verbs satisfies me". The parent scan (#2628) states its own exclusion rule as
  "tests/protocols/abstracts excluded" and then reports a Protocol, so the
  finding contradicts the rule that produced it.
* Two concrete stores implement all three verbs below it, and `set_mode`,
  `close_after_setup` and the `/health` family label all route through them.

What the issue's first acceptance clause actually depends on, and what was
genuinely unproven, is the second half of that clause: `durable()` persists
policy decisions only if *production* installs the persisted store. Nothing in
the suite tested that. Every existing durability case calls
`configure()`/`reset(store=...)` by hand, which mirrors the startup binding
rather than exercising it — deleting `configure_registration_policy(...)` from
`Foundation._init_state` left the whole backend suite green (4802 passed,
measured while writing this file). An instance could then have served an
administrator's "open" into process memory, acknowledged the policy change, and
lost it on restart, with `/health` printing `ephemeral` and no test reading the
contradiction. That is the #333/#334 defect class this store's own docstring
says it exists to prevent.

So the cases below assert the binding from the reachable production path rather
than from a test-configured seam.
"""

from __future__ import annotations

import ast
import inspect
import json
import sqlite3
import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import stores
from fastapi.testclient import TestClient
from main import app
from services import persistence_health, registration_policy

pytestmark = [pytest.mark.contract("behavioral")]


# These tests drive the same process-global singletons the foundation binds.
# Snapshot and restore them as test_persistence_health.py does, so no later test
# inherits a SQLite backend or a tmp database.
_SNAPSHOT_STORES = (*stores._all_model_stores, *stores._all_json_stores)


@pytest.fixture()
def restore_state() -> Any:
    """Undo every global `_init_state` touches, not just the one under test.

    The method binds settings, profiles, registration policy, the dag-run store
    and the metrics projection to the State it opens. Leaving any of them bound
    to a State this fixture closes would hand the rest of the suite a record
    store pointed at a dead connection, so all five go back where they were.
    """
    from services import dag_run_store, node_metrics_store, profile_store, settings_store

    saved_data = {store: dict(store._data) for store in _SNAPSHOT_STORES}
    saved_attrs = {store: store._persisted for store in _SNAPSHOT_STORES}
    saved_persisted = stores._persisted
    saved_registration = registration_policy._store
    saved_settings = settings_store._store
    saved_profiles = profile_store._store
    saved_run_store = dag_run_store._global_store
    saved_metrics = node_metrics_store._store
    persistence_health.reset_for_tests()
    yield
    for store, data in saved_data.items():
        # Restore INTO the existing mapping, never rebind it: `audit_log`'s
        # `_data` is audit_query's indexed `_AuditRows` mapper, and rebinding it
        # to a plain dict would downgrade every later indexed audit read.
        store._data.clear()
        store._data.update(data)
    for store, attr in saved_attrs.items():
        store._persisted = attr
    stores._persisted = saved_persisted
    registration_policy.reset(store=saved_registration)
    settings_store.reset(store=saved_settings)
    profile_store.reset(store=saved_profiles)
    dag_run_store._global_store = saved_run_store
    node_metrics_store.set_store(saved_metrics)
    persistence_health.reset_for_tests()


def _settings_for(tmp_path: Path, db_path: str) -> Any:
    return SimpleNamespace(
        conductor_data_dir=str(tmp_path),
        conductor_vault_path="",
        conductor_identity_path="",
        conductor_state_db=db_path,
        conductor_admin_public_key="",
        conductor_user_public_key="",
        session_cookie_secure=True,
        allow_insecure_transport=False,
    )


def _docstring_only(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    docs = [
        stmt
        for stmt in node.body
        if isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and isinstance(stmt.value.value, str)
    ]
    return len(node.body) > 0 and len(node.body) == len(docs)


def _is_protocol(node: ast.ClassDef) -> bool:
    return any(
        (base.id if isinstance(base, ast.Name) else getattr(base, "attr", "")) == "Protocol"
        for base in node.bases
    )


def _methods_of(cls: type) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(cls)))
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _shutdown(fnd: Any) -> None:
    """Unbind everything `_init_state` bound, so the suite's globals survive."""
    state = fnd.state
    registration_policy.reset()
    stores.configure_persistence(None)
    if state is not None:
        state.close()
    fnd.state = None
    fnd.state_available = False


class TestTheVerbsAreNotStubs:
    """The issue's claim, checked against the source it was made about."""

    def test_the_empty_bodies_are_a_protocol_declaration_not_a_stub(self) -> None:
        """The discriminator the scan was missing.

        The same AST shape means "unimplemented" on a concrete class and
        "interface" on a Protocol; only the second one is correct syntax.
        """
        tree = ast.parse(inspect.getsource(registration_policy))
        classes = {node.name: node for node in tree.body if isinstance(node, ast.ClassDef)}
        assert _is_protocol(classes["RegistrationRecordStore"])

        verbs = _methods_of(registration_policy.RegistrationRecordStore)
        assert {"durable", "read", "write"} <= set(verbs)
        for name, node in verbs.items():
            assert _docstring_only(node), f"Protocol verb {name} must stay a declaration"

    def test_both_concrete_stores_implement_all_three_verbs(self) -> None:
        for cls in (
            registration_policy.EphemeralRegistrationRecordStore,
            registration_policy.PersistedRegistrationRecordStore,
        ):
            verbs = _methods_of(cls)
            missing = {"durable", "read", "write"} - set(verbs)
            assert not missing, f"{cls.__name__} lacks {sorted(missing)}"
            for name, node in verbs.items():
                assert not _docstring_only(node), f"{cls.__name__}.{name} is a stub"

    def test_no_storage_verb_outside_the_protocol_is_unimplemented(self) -> None:
        """Guards against the shape #2648 describes coming back for real.

        A docstring-only function in this module is legitimate only inside the
        Protocol. Anywhere else it is a dead end by the issue's own definition,
        and it should fail here rather than in a triage report months later.
        """
        tree = ast.parse(inspect.getsource(registration_policy))

        def walk(node: ast.AST, in_protocol: bool) -> list[tuple[str, bool, ast.AST]]:
            found: list[tuple[str, bool, ast.AST]] = []
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ClassDef):
                    found.extend(walk(child, in_protocol or _is_protocol(child)))
                elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    found.append((child.name, in_protocol, child))
                    found.extend(walk(child, False))
            return found

        offenders = [
            name
            for name, in_protocol, node in walk(tree, False)
            if not in_protocol and _docstring_only(node)
        ]
        assert not offenders, f"docstring-only functions outside a Protocol: {offenders}"


class TestTheStoresPersist:
    def test_the_ephemeral_store_round_trips_and_admits_it_is_not_durable(self) -> None:
        store = registration_policy.EphemeralRegistrationRecordStore()
        assert store.durable is False
        assert store.read() is None
        store.write('{"mode": "open"}')
        assert store.read() == '{"mode": "open"}'

    def test_the_persisted_store_writes_the_canonical_name_and_key(self) -> None:
        seen: dict[tuple[str, str, str], str] = {}

        class _Recorder:
            def put_raw(self, store_name: str, key: str, document: str) -> None:
                seen[(store_name, key, document)] = document

            def get_raw(self, store_name: str, key: str) -> str | None:
                for (name, k, doc), _ in seen.items():
                    if name == store_name and k == key:
                        return doc
                return None

        store = registration_policy.PersistedRegistrationRecordStore(_Recorder())
        assert store.durable is True
        assert store.read() is None
        store.write('{"mode": "closed"}')
        # One namespace, one key: a write that landed anywhere else is a policy
        # nothing will ever read back.
        assert list(seen) == [
            (registration_policy.STORE_NAME, registration_policy.RECORD_KEY, '{"mode": "closed"}')
        ]
        assert store.read() == '{"mode": "closed"}'


class TestStartupBindsTheDurableStore:
    """The unproven half of acceptance clause one.

    `Foundation._init_state` is what a real process runs at startup, and it is
    driven here with a real `State` over a real file. No test below calls
    `configure()` — the binding must come from production code or these fail.
    """

    def test_a_real_startup_binds_a_durable_record_store(
        self, tmp_path: Path, restore_state: None
    ) -> None:
        from services.foundation import Foundation

        assert registration_policy.durable() is False, "precondition: not yet bound"

        fnd = Foundation()
        fnd._init_state(_settings_for(tmp_path, str(tmp_path / "state.db")), tmp_path)
        try:
            assert registration_policy.durable() is True
        finally:
            _shutdown(fnd)

    def test_a_policy_written_after_startup_reaches_the_state_file(
        self, tmp_path: Path, restore_state: None
    ) -> None:
        """Durability read where durability lives: the database, not the store.

        Read back through a bare `sqlite3` connection rather than the policy's
        own reader, so no in-process memory can satisfy the assertion. No flush
        is issued first either — `put_raw` is the acknowledged-write half of
        #1179, so the row must already be committed when `set_mode` returns.
        """
        from services.foundation import Foundation

        fnd = Foundation()
        db_path = str(tmp_path / "state.db")
        fnd._init_state(_settings_for(tmp_path, db_path), tmp_path)
        try:
            registration_policy.set_mode("open", actor="admin:persistence-probe")
            assert registration_policy.current_mode() == "open"

            conn = sqlite3.connect(db_path)
            try:
                rows = conn.execute(
                    "select store_name, key, value from kv_store where store_name = ?",
                    (registration_policy.STORE_NAME,),
                ).fetchall()
            finally:
                conn.close()

            assert [(name, key) for name, key, _value in rows] == [
                (registration_policy.STORE_NAME, registration_policy.RECORD_KEY)
            ]
            record = json.loads(rows[0][2])
            assert record["mode"] == "open"
            assert record["updated_by"] == "admin:persistence-probe"
            assert record["schema_version"] == registration_policy.SCHEMA_VERSION
        finally:
            _shutdown(fnd)

    def test_health_names_the_durable_ack_family_after_startup(
        self, tmp_path: Path, restore_state: None
    ) -> None:
        """The operator-facing half of the same binding.

        `/health` prints `ephemeral` when the binding is missing. That word is
        the only signal a deployment gets that its registration policy will not
        survive a restart, so it is pinned against the real startup path.
        """
        from services.foundation import Foundation

        fnd = Foundation()
        fnd._init_state(_settings_for(tmp_path, str(tmp_path / "state.db")), tmp_path)
        try:
            persistence = TestClient(app).get("/health").json()["persistence"]
            assert persistence["families"]["registration_policy"] == "durable-ack"
            assert persistence["ack"] == "state-commit"
        finally:
            _shutdown(fnd)

    def test_an_unbound_policy_reports_itself_ephemeral(
        self, tmp_path: Path, restore_state: None
    ) -> None:
        """The negative control, so the test above cannot pass by accident.

        Without the startup binding the family must read `ephemeral`: it proves
        the assertion is tracking the binding rather than a constant.
        """
        registration_policy.reset()
        persistence = TestClient(app).get("/health").json()["persistence"]
        assert persistence["families"]["registration_policy"] == "ephemeral"
        assert registration_policy.durable() is False
