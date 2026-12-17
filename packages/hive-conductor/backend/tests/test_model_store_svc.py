"""Boy Scout coverage: services/model_store.py (was 67%).

Covers ModelStore + JsonStore: dict-like CRUD, optional persistence
forwarding, KeyError defaults, initialize loading, persist flag for
ModelStore, JSON round-trip for JsonStore.
"""

from __future__ import annotations

import pathlib
import sys
import threading
import time
from typing import Any

import pytest
from pydantic import BaseModel

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))


class _Model(BaseModel):
    id: str
    value: int


class _FakePersisted:
    def __init__(
        self, models: list[_Model] | None = None, raw: list[tuple[str, str]] | None = None
    ) -> None:
        self._models = models or []
        self._raw = raw or []
        self.put_calls: list[tuple[str, str, Any]] = []
        self.put_raw_calls: list[tuple[str, str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []

    def list_all(self, store_name: str, model_class: Any) -> list[Any]:
        return self._models

    def list_all_raw(self, store_name: str) -> list[tuple[str, str]]:
        return self._raw

    def put(self, store_name: str, key: str, value: Any) -> None:
        self.put_calls.append((store_name, key, value))

    def put_raw(self, store_name: str, key: str, raw: str) -> None:
        self.put_raw_calls.append((store_name, key, raw))

    def delete(self, store_name: str, key: str) -> None:
        self.delete_calls.append((store_name, key))


# --- ModelStore --------------------------------------------------------


def test_model_store_set_and_get_no_persist() -> None:
    from services.model_store import ModelStore

    s = ModelStore("ms", _Model)
    s["k"] = _Model(id="k", value=42)
    assert s["k"].value == 42
    assert "k" in s
    assert len(s) == 1
    assert list(iter(s)) == ["k"]
    assert s.get("missing", "default") == "default"
    assert list(s.keys()) == ["k"]
    assert any(v.id == "k" for v in s.values())
    assert any(k == "k" for k, _ in s.items())


def test_model_store_set_forwards_to_persisted() -> None:
    from services.model_store import ModelStore

    p = _FakePersisted()
    s = ModelStore("ms", _Model, persisted=p)
    s["k"] = _Model(id="k", value=1)
    assert p.put_calls and p.put_calls[0][0] == "ms"
    assert p.put_calls[0][1] == "k"


def test_model_store_pop_removes_and_forwards_delete() -> None:
    from services.model_store import ModelStore

    p = _FakePersisted()
    s = ModelStore("ms", _Model, persisted=p)
    s["k"] = _Model(id="k", value=1)
    out = s.pop("k")
    assert out.value == 1
    assert "k" not in s
    assert ("ms", "k") in p.delete_calls


def test_model_store_pop_returns_default_when_missing() -> None:
    from services.model_store import ModelStore

    s = ModelStore("ms", _Model)
    assert s.pop("nope", "default-value") == "default-value"


def test_model_store_pop_missing_no_default_raises_key_error() -> None:
    from services.model_store import ModelStore

    s = ModelStore("ms", _Model)
    with pytest.raises(KeyError):
        s.pop("nope")


def test_model_store_initialize_loads_from_persisted() -> None:
    from services.model_store import ModelStore

    p = _FakePersisted(models=[_Model(id="a", value=1), _Model(id="b", value=2)])
    s = ModelStore("ms", _Model, persisted=p)
    s.initialize()
    assert len(s) == 2
    assert s["a"].value == 1
    assert s["b"].value == 2


def test_model_store_initialize_noop_without_persisted() -> None:
    """Initialize with no persisted store should be a no-op."""
    from services.model_store import ModelStore

    s = ModelStore("ms", _Model)
    s["pre"] = _Model(id="pre", value=99)
    s.initialize()
    assert "pre" in s


def test_model_store_persist_method() -> None:
    from services.model_store import ModelStore

    p = _FakePersisted()
    s = ModelStore("ms", _Model, persisted=p)
    s._data["k"] = _Model(id="k", value=5)
    s.persist("k")
    assert p.put_calls and p.put_calls[0][1] == "k"


def test_model_store_persist_noop_when_key_missing() -> None:
    from services.model_store import ModelStore

    p = _FakePersisted()
    s = ModelStore("ms", _Model, persisted=p)
    s.persist("nope")
    assert p.put_calls == []


def test_model_store_get_with_implicit_none_default() -> None:
    from services.model_store import ModelStore

    s = ModelStore("ms", _Model)
    assert s.get("missing") is None


# --- JsonStore --------------------------------------------------------


def test_json_store_round_trip_in_memory() -> None:
    from services.model_store import JsonStore

    s = JsonStore("js")
    s["k"] = {"v": 1}
    assert s["k"] == {"v": 1}
    assert "k" in s
    assert len(s) == 1


def test_json_store_set_serializes_to_persisted() -> None:
    from services.model_store import JsonStore

    p = _FakePersisted()
    s = JsonStore("js", persisted=p)
    s["k"] = {"v": 7}
    # The persisted layer gets a JSON-encoded string
    assert p.put_raw_calls
    assert p.put_raw_calls[0][2] == '{"v": 7}'


def test_json_store_pop_removes_and_forwards_delete() -> None:
    from services.model_store import JsonStore

    p = _FakePersisted()
    s = JsonStore("js", persisted=p)
    s["k"] = {"x": 1}
    out = s.pop("k")
    assert out == {"x": 1}
    assert ("js", "k") in p.delete_calls


def test_json_store_pop_returns_default() -> None:
    from services.model_store import JsonStore

    s = JsonStore("js")
    assert s.pop("nope", {"default": True}) == {"default": True}


def test_json_store_pop_raises_key_error_without_default() -> None:
    from services.model_store import JsonStore

    s = JsonStore("js")
    with pytest.raises(KeyError):
        s.pop("nope")


def test_json_store_initialize_loads_and_parses_json() -> None:
    from services.model_store import JsonStore

    p = _FakePersisted(raw=[("a", '{"a": 1}'), ("b", '{"b": 2}')])
    s = JsonStore("js", persisted=p)
    s.initialize()
    assert s["a"] == {"a": 1}
    assert s["b"] == {"b": 2}


def test_json_store_initialize_noop_without_persisted() -> None:
    from services.model_store import JsonStore

    s = JsonStore("js")
    s["pre"] = {"keep": True}
    s.initialize()
    assert s["pre"] == {"keep": True}


def test_json_store_get_with_default() -> None:
    from services.model_store import JsonStore

    s = JsonStore("js")
    assert s.get("missing", "fallback") == "fallback"
    assert s.get("missing") is None


class _ConflictPersisted(_FakePersisted):
    def __init__(self) -> None:
        super().__init__()
        self.put_once_calls: list[tuple[str, str, str]] = []

    def put_raw_if_absent(self, store_name: str, key: str, raw: str) -> bool:
        self.put_once_calls.append((store_name, key, raw))
        return False

    def get_raw(self, store_name: str, key: str) -> str | None:
        return None


def test_json_store_put_if_absent_returns_false_when_key_present() -> None:
    from services.model_store import JsonStore

    s = JsonStore("js")
    s["k"] = {"owner": "first"}
    assert s.put_if_absent("k", {"owner": "second"}) is False
    assert s["k"] == {"owner": "first"}


def test_json_store_put_if_absent_requires_conflict_safe_backend() -> None:
    from services.model_store import JsonStore

    s = JsonStore("js", persisted=_FakePersisted())
    with pytest.raises(RuntimeError, match="conflict-safe inserts"):
        s.put_if_absent("k", {"v": 1})


def test_json_store_put_if_absent_loads_durable_winner_on_conflict() -> None:
    from services.model_store import JsonStore

    p = _ConflictPersisted()
    s = JsonStore("js", persisted=p)
    with pytest.raises(RuntimeError, match="conflicting durable record"):
        s.put_if_absent("k", {"owner": "first"})


class _SlowToSerialize:
    """str() parks inside the check-to-write window `put_if_absent` opens.

    `json.dumps(value, default=str)` calls `str()` on non-serializable
    payloads, and `time.sleep` releases the GIL — so a racing thread holding
    nothing (the pre-#1126 shape) sits between "key absent" and "key
    written" long enough for every other thread to pass the same check.
    """

    def __str__(self) -> str:
        time.sleep(0.05)
        return "slow"


def test_json_store_put_if_absent_is_atomic_under_in_memory_contention() -> None:
    """One critical section, not GIL luck: exactly one racing insert wins (#1126).

    Eight threads released together all claim the same key. The loser's
    `put_if_absent` must return False without overwriting the winner's value
    — the in-memory half of the contract the SQLite `ON CONFLICT DO NOTHING`
    insert has always provided, and what invitation redemption (#1126)
    depends on in the Foundation fallback where `persisted is None`.
    """
    from services.model_store import JsonStore

    s = JsonStore("js")
    outcomes: list[tuple[int, bool]] = []
    barrier = threading.Barrier(8)

    def claim(i: int) -> None:
        barrier.wait()
        outcomes.append(
            (i, s.put_if_absent("claim", {"owner": f"t{i}", "payload": _SlowToSerialize()}))
        )

    threads = [threading.Thread(target=claim, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    winners = [i for i, won in outcomes if won]
    assert len(winners) == 1, f"exactly one claim must win, got {len(winners)} of 8"
    # Not just one True: the first writer's record is what survives — the
    # losers must not have overwritten it on their way to returning False.
    assert s["claim"]["owner"] == f"t{winners[0]}"


# --- Refused writes stay coherent (#1238) -------------------------------


class _FailingPersisted:
    """Persisted double whose writes raise, as acknowledged PersistedStore
    writes now do when the writer thread cannot commit (#1238)."""

    def __init__(self) -> None:
        self.put_calls: list[tuple[str, str, Any]] = []
        self.put_raw_calls: list[tuple[str, str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []

    def list_all(self, store_name: str, model_class: Any) -> list[Any]:
        return []

    def list_all_raw(self, store_name: str) -> list[tuple[str, str]]:
        return []

    def put(self, store_name: str, key: str, value: Any) -> None:
        self.put_calls.append((store_name, key, value))
        raise RuntimeError("simulated commit failure")

    def put_raw(self, store_name: str, key: str, raw: str) -> None:
        self.put_raw_calls.append((store_name, key, raw))
        raise RuntimeError("simulated commit failure")

    def delete(self, store_name: str, key: str) -> None:
        self.delete_calls.append((store_name, key))
        raise RuntimeError("simulated commit failure")


def test_model_store_setitem_refused_write_leaves_memory_unchanged() -> None:
    """A put that raised must not leave memory showing state disk refused (#1238).

    Pre-fix the mutation happened in memory first and the (silently swallowed)
    persistence failure followed, so a 200-response route could serve a value
    that vanished — or a deleted record resurrected — after restart.
    """
    from services.model_store import ModelStore

    p = _FailingPersisted()
    s = ModelStore("ms", _Model, persisted=p)
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        s["k"] = _Model(id="k", value=1)
    assert "k" not in s
    assert len(s) == 0
    assert p.put_calls and p.put_calls[0][0] == "ms"


def test_json_store_setitem_refused_write_leaves_memory_unchanged() -> None:
    from services.model_store import JsonStore

    p = _FailingPersisted()
    s = JsonStore("js", persisted=p)
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        s["k"] = {"a": 1}
    assert "k" not in s
    assert len(s) == 0
    assert p.put_raw_calls


def test_model_store_pop_refused_delete_keeps_record_addressable() -> None:
    """A delete that raised leaves the parent in memory, addressable/retryable."""
    from services.model_store import ModelStore

    p = _FailingPersisted()
    s = ModelStore("ms", _Model, persisted=p)
    s._data["k"] = _Model(id="k", value=1)
    with pytest.raises(RuntimeError, match="simulated commit failure"):
        s.pop("k")
    assert "k" in s
    assert s["k"].value == 1
    assert p.delete_calls == [("ms", "k")]


# --- unique_fields / put_if_unique (#1248, #1259) ----------------------
#
# These cover the durable-claim path a ModelStore takes when constructed
# with unique_fields=(...): __setitem__'s unique-aware branch and the
# explicit put_if_unique() check-then-insert used by registration.


class _Named(BaseModel):
    id: str
    name: str


class _NoUniqueSupportPersisted:
    """A persisted backend that never learned put_model_unique/put_model_if_unique.

    Exercises the "configured persistence cannot enforce unique fields"
    RuntimeError — the store refuses to silently skip the uniqueness
    guarantee just because the backend doesn't support it.
    """

    def put(self, store_name: str, key: str, value: Any) -> None:
        raise AssertionError("should not be reached before the capability check")


class _UniqueAwarePersisted:
    """A persisted backend whose unique-claim calls return a scripted result."""

    def __init__(self, *, unique_result: bool = True, if_unique_result: bool = True) -> None:
        self.unique_result = unique_result
        self.if_unique_result = if_unique_result
        self.put_model_unique_calls: list[tuple[str, str, Any, tuple[str, ...]]] = []
        self.put_model_if_unique_calls: list[tuple[str, str, Any, str]] = []

    def put_model_unique(
        self, store_name: str, key: str, value: Any, unique_fields: tuple[str, ...]
    ) -> bool:
        self.put_model_unique_calls.append((store_name, key, value, unique_fields))
        return self.unique_result

    def put_model_if_unique(self, store_name: str, key: str, value: Any, field_name: str) -> bool:
        self.put_model_if_unique_calls.append((store_name, key, value, field_name))
        return self.if_unique_result


def test_model_store_setitem_unique_persisted_success_claims_and_writes() -> None:
    from services.model_store import ModelStore

    p = _UniqueAwarePersisted(unique_result=True)
    s = ModelStore("ms", _Named, persisted=p, unique_fields=("name",))
    s["k"] = _Named(id="k", name="alice")
    assert s["k"].name == "alice"
    assert p.put_model_unique_calls == [("ms", "k", s["k"], ("name",))]


def test_model_store_setitem_unique_persisted_rejects_duplicate() -> None:
    """The durable claim lost the race: __setitem__ must raise, not write."""
    from services.model_store import ModelStore

    p = _UniqueAwarePersisted(unique_result=False)
    s = ModelStore("ms", _Named, persisted=p, unique_fields=("name",))
    with pytest.raises(ValueError, match="duplicate unique field"):
        s["k"] = _Named(id="k", name="alice")
    assert "k" not in s


def test_model_store_setitem_unique_persisted_without_support_raises() -> None:
    """A backend that can't enforce uniqueness must fail closed, not skip the check."""
    from services.model_store import ModelStore

    p = _NoUniqueSupportPersisted()
    s = ModelStore("ms", _Named, persisted=p, unique_fields=("name",))
    with pytest.raises(RuntimeError, match="cannot enforce unique fields"):
        s["k"] = _Named(id="k", name="alice")
    assert "k" not in s


def test_model_store_setitem_unique_no_persisted_rejects_duplicate() -> None:
    """In-memory fallback: _reject_duplicate_unique_fields raises on a collision."""
    from services.model_store import ModelStore

    s = ModelStore("ms", _Named, unique_fields=("name",))
    s["a"] = _Named(id="a", name="alice")
    with pytest.raises(ValueError, match="duplicate unique field"):
        s["b"] = _Named(id="b", name="Alice")  # casefold-equal collision
    assert "b" not in s


def test_model_store_setitem_unique_no_persisted_allows_distinct_values() -> None:
    from services.model_store import ModelStore

    s = ModelStore("ms", _Named, unique_fields=("name",))
    s["a"] = _Named(id="a", name="alice")
    s["b"] = _Named(id="b", name="bob")
    assert s["a"].name == "alice"
    assert s["b"].name == "bob"


def test_put_if_unique_persisted_success_returns_true() -> None:
    from services.model_store import ModelStore

    p = _UniqueAwarePersisted(if_unique_result=True)
    s = ModelStore("ms", _Named, persisted=p)
    assert s.put_if_unique("k", _Named(id="k", name="alice"), "name") is True
    assert "k" in s
    assert p.put_model_if_unique_calls == [("ms", "k", s["k"], "name")]


def test_put_if_unique_persisted_duplicate_returns_false() -> None:
    """Lost the durable claim race: put_if_unique reports failure, doesn't write."""
    from services.model_store import ModelStore

    p = _UniqueAwarePersisted(if_unique_result=False)
    s = ModelStore("ms", _Named, persisted=p)
    assert s.put_if_unique("k", _Named(id="k", name="alice"), "name") is False
    assert "k" not in s


def test_put_if_unique_persisted_without_support_raises() -> None:
    from services.model_store import ModelStore

    p = _NoUniqueSupportPersisted()
    s = ModelStore("ms", _Named, persisted=p)
    with pytest.raises(RuntimeError, match="cannot enforce unique fields"):
        s.put_if_unique("k", _Named(id="k", name="alice"), "name")
    assert "k" not in s


def test_put_if_unique_no_persisted_duplicate_returns_false() -> None:
    """In-memory fallback: the elif duplicate-scan branch, not the persisted one."""
    from services.model_store import ModelStore

    s = ModelStore("ms", _Named)
    s["a"] = _Named(id="a", name="alice")
    assert s.put_if_unique("b", _Named(id="b", name="Alice"), "name") is False
    assert "b" not in s


def test_put_if_unique_no_persisted_success_returns_true() -> None:
    from services.model_store import ModelStore

    s = ModelStore("ms", _Named)
    assert s.put_if_unique("a", _Named(id="a", name="alice"), "name") is True
    assert s["a"].name == "alice"


# --- #1037: insert-once, durable discard, durable refresh -----------------


class _KeyedPersisted(_FakePersisted):
    """A durable backend holding raw rows by key, deciding insert-once conflicts."""

    def __init__(self, rows: dict[str, str] | None = None) -> None:
        super().__init__()
        self.rows = dict(rows or {})

    def put_raw_if_absent(self, store_name: str, key: str, raw: str) -> bool:
        if key in self.rows:
            return False
        self.rows[key] = raw
        return True

    def get(self, store_name: str, key: str, model_class: Any) -> Any:
        raw = self.rows.get(key)
        return None if raw is None else model_class.model_validate_json(raw)

    def get_raw(self, store_name: str, key: str) -> str | None:
        return self.rows.get(key)


def test_model_store_put_if_absent_inserts_once_in_memory() -> None:
    from services.model_store import ModelStore

    s = ModelStore("ms", _Model)
    assert s.put_if_absent("a", _Model(id="a", value=1)) is True
    assert s.put_if_absent("a", _Model(id="a", value=2)) is False
    assert s["a"].value == 1


def test_model_store_put_if_absent_adopts_another_processes_durable_row() -> None:
    from services.model_store import ModelStore

    p = _KeyedPersisted({"a": _Model(id="a", value=7).model_dump_json()})
    s = ModelStore("ms", _Model, persisted=p)

    assert s.put_if_absent("a", _Model(id="a", value=1)) is False
    assert s["a"].value == 7
    assert s.put_if_absent("b", _Model(id="b", value=2)) is True
    assert _Model.model_validate_json(p.rows["b"]).value == 2


def test_model_store_put_if_absent_refuses_what_it_cannot_decide() -> None:
    from services.model_store import ModelStore

    with pytest.raises(RuntimeError, match="conflict-safe inserts"):
        ModelStore("ms", _Model, persisted=_FakePersisted()).put_if_absent(
            "a", _Model(id="a", value=1)
        )
    vanished = _KeyedPersisted()
    vanished.put_raw_if_absent = lambda *_args: False  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="conflicting durable record"):
        ModelStore("ms", _Model, persisted=vanished).put_if_absent("a", _Model(id="a", value=1))
    with pytest.raises(TypeError, match="unique fields"):
        ModelStore("ms", _Named, unique_fields=("name",)).put_if_absent(
            "a", _Named(id="a", name="n")
        )


def test_model_store_discard_reaches_the_backend_for_an_uncached_key() -> None:
    from services.model_store import ModelStore

    p = _FakePersisted()
    s = ModelStore("ms", _Model, persisted=p)
    s["cached"] = _Model(id="cached", value=1)

    s.discard("cached")
    s.discard("uncached")
    ModelStore("ms", _Model).discard("nowhere")

    assert "cached" not in s
    assert p.delete_calls == [("ms", "cached"), ("ms", "uncached")]


def test_json_store_refresh_adopts_a_record_written_after_load() -> None:
    from services.model_store import JsonStore

    p = _KeyedPersisted()
    s = JsonStore("js", persisted=p)
    s.initialize()
    assert s.refresh("k") is False

    p.rows["k"] = '{"owner": "other"}'

    assert s.refresh("k") is True
    assert s["k"] == {"owner": "other"}
    assert JsonStore("js").refresh("k") is False


# --- Direct multi-pod persistence (no process-local cache) --------------
#
# A backend that reports ``bypass_local_cache`` is shared by several pods, so
# every read and removal has to go to it: a row another pod wrote must be
# visible at once, and a row another pod removed must be gone at once.


def _two_pods() -> tuple[Any, Any, dict[Any, dict[str, Any]]]:
    """Two sync facades over one PostgreSQL double: (pod_a, pod_b, kv rows)."""
    from services.conductor_persistence import PostgresConductorBackend

    _tests = pathlib.Path(__file__).resolve().parent
    if str(_tests) not in sys.path:
        sys.path.insert(0, str(_tests))
    from _scaling_pg_double import ScalingPgPool

    pool = ScalingPgPool()
    pod_a = PostgresConductorBackend(pool=pool).as_sync_store()
    pod_b = PostgresConductorBackend(pool=ScalingPgPool(pool.hub)).as_sync_store()
    return pod_a, pod_b, pool.hub.tables["conductor_kv_records"]


def test_model_store_on_shared_persistence_reads_another_pods_rows() -> None:
    from services.model_store import ModelStore

    pod_a, pod_b, rows = _two_pods()
    store_a = ModelStore("widgets", _Model, persisted=pod_a)
    store_b = ModelStore("widgets", _Model, persisted=pod_b)
    store_a._data["stale"] = _Model(id="stale", value=0)  # left over from before the bind
    store_a.initialize()
    store_b.initialize()
    assert "stale" not in store_a

    store_a["w-1"] = _Model(id="w-1", value=1)
    store_a["w-2"] = _Model(id="w-2", value=2)

    assert store_b["w-1"].value == 1
    assert store_b.get("w-2").value == 2
    assert store_b.get("w-missing", "fallback") == "fallback"
    assert "w-1" in store_b and "w-missing" not in store_b
    assert len(store_b) == 2
    assert sorted(store_b) == ["w-1", "w-2"]
    assert sorted(store_b.keys()) == ["w-1", "w-2"]
    assert sorted(model.value for model in store_b.values()) == [1, 2]
    assert sorted((key, model.value) for key, model in store_b.items()) == [("w-1", 1), ("w-2", 2)]
    with pytest.raises(KeyError):
        store_b["w-missing"]
    # Neither pod kept a private copy, and the rows are in the shared table.
    assert store_a._data == {} and store_b._data == {}
    assert sorted(key for _namespace, key in rows) == ["w-1", "w-2"]

    # persist() has nothing local to flush and must not write anything.
    store_b.persist("w-1")
    assert store_a["w-1"].value == 1


def test_model_store_on_shared_persistence_pops_a_row_another_pod_wrote(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services import model_store
    from services.model_store import ModelStore

    pod_a, pod_b, _rows = _two_pods()
    store_a = ModelStore("widgets", _Model, persisted=pod_a)
    store_b = ModelStore("widgets", _Model, persisted=pod_b)
    hooked: list[tuple[str, bool]] = []
    # The hook sees the parent still present: a failing cascade leaves it retryable.
    monkeypatch.setitem(
        model_store._POP_HOOKS, "widgets", [lambda key: hooked.append((key, key in store_a))]
    )
    store_a["w-1"] = _Model(id="w-1", value=1)

    popped = store_b.pop("w-1")

    assert popped.value == 1
    assert hooked == [("w-1", True)]
    assert "w-1" not in store_a
    assert store_b.pop("w-1", "already-gone") == "already-gone"
    with pytest.raises(KeyError):
        store_b.pop("w-1")
    assert hooked == [("w-1", True)]


def test_model_store_on_shared_persistence_discards_with_and_without_a_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services import model_store
    from services.model_store import ModelStore

    pod_a, pod_b, _rows = _two_pods()
    store_a = ModelStore("widgets", _Model, persisted=pod_a)
    store_b = ModelStore("widgets", _Model, persisted=pod_b)
    hooked: list[str] = []
    monkeypatch.setitem(model_store._POP_HOOKS, "widgets", [hooked.append])
    store_a["w-1"] = _Model(id="w-1", value=1)

    store_b.discard("w-1")
    store_b.discard("w-never-existed")

    assert "w-1" not in store_a
    assert hooked == ["w-1"]


def test_model_store_on_shared_persistence_retires_a_record_without_hooks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services import model_store
    from services.model_store import ModelStore

    pod_a, pod_b, _rows = _two_pods()
    store_a = ModelStore("widgets", _Model, persisted=pod_a)
    store_b = ModelStore("widgets", _Model, persisted=pod_b)
    hooked: list[str] = []
    monkeypatch.setitem(model_store._POP_HOOKS, "widgets", [hooked.append])
    store_a["w-1"] = _Model(id="w-1", value=1)

    retired = store_b.retire_record("w-1")

    assert retired.value == 1
    assert "w-1" not in store_a
    assert hooked == []
    assert store_b.retire_record("w-1", None) is None
    with pytest.raises(KeyError):
        store_b.retire_record("w-1")


def test_model_store_on_shared_persistence_inserts_once_across_pods() -> None:
    from services.model_store import ModelStore

    pod_a, pod_b, _rows = _two_pods()
    store_a = ModelStore("widgets", _Model, persisted=pod_a)
    store_b = ModelStore("widgets", _Model, persisted=pod_b)

    assert store_a.put_if_absent("w-1", _Model(id="w-1", value=1)) is True
    assert store_b.put_if_absent("w-1", _Model(id="w-1", value=99)) is False

    assert store_b["w-1"].value == 1
    assert store_a._data == {} and store_b._data == {}


def test_json_store_on_shared_persistence_reads_another_pods_documents() -> None:
    from services.model_store import JsonStore

    pod_a, pod_b, rows = _two_pods()
    store_a = JsonStore("layouts", persisted=pod_a)
    store_b = JsonStore("layouts", persisted=pod_b)
    store_a._data["stale"] = {"left": "over"}
    store_a.initialize()
    assert "stale" not in store_a

    store_a["home"] = {"columns": 3}
    store_a["inbox"] = {"columns": 1}

    assert store_b["home"] == {"columns": 3}
    assert store_b.get("inbox") == {"columns": 1}
    assert store_b.get("missing", "fallback") == "fallback"
    assert "home" in store_b and "missing" not in store_b
    assert len(store_b) == 2
    assert sorted(store_b.keys()) == ["home", "inbox"]
    assert sorted(doc["columns"] for doc in store_b.values()) == [1, 3]
    assert sorted((key, doc["columns"]) for key, doc in store_b.items()) == [
        ("home", 3),
        ("inbox", 1),
    ]
    with pytest.raises(KeyError):
        store_b["missing"]
    assert store_b.refresh("home") is True
    assert store_b.refresh("missing") is False
    assert store_a._data == {} and store_b._data == {}
    assert sorted(key for _namespace, key in rows) == ["home", "inbox"]


def test_json_store_on_shared_persistence_removes_for_every_pod() -> None:
    from services.model_store import JsonStore

    pod_a, pod_b, rows = _two_pods()
    store_a = JsonStore("layouts", persisted=pod_a)
    store_b = JsonStore("layouts", persisted=pod_b)
    store_a["home"] = {"columns": 3}
    store_a["inbox"] = {"columns": 1}
    store_a["sent"] = {"columns": 2}

    assert store_b.pop("home") == {"columns": 3}
    assert "home" not in store_a
    assert store_b.pop("home", "already-gone") == "already-gone"
    with pytest.raises(KeyError):
        store_b.pop("home")

    assert store_a.put_if_absent("inbox", {"columns": 9}) is False
    assert store_b["inbox"] == {"columns": 1}
    assert store_a.put_if_absent("drafts", {"columns": 4}) is True
    assert store_b["drafts"] == {"columns": 4}

    assert store_b.clear() == 3
    assert len(store_a) == 0
    assert rows == {}
