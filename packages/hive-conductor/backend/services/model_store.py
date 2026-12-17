"""ModelStore — dict-like store with optional SQLite persistence.

Wraps an in-memory dict that can be backed by PersistedStore. Routes
access stores exactly as before (``stores.missions[mid] = m``) but data
is persisted to SQLite when a PersistedStore is configured.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, ItemsView, Iterator, KeysView, MutableMapping, ValuesView
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

from services.persistence_health import FAMILY_MODEL_JSON_STORES, writing

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Domain services can register lifecycle invariants without making this generic
# storage module import those domains (which would create circular imports).
# Hooks run before the parent record is removed so a failing cascade leaves the
# parent addressable/retryable rather than creating half-deleted state.
_POP_HOOKS: dict[str, list[Callable[[str], None]]] = {}


def register_pop_hook(store_name: str, hook: Callable[[str], None]) -> None:
    """Register an idempotent callback that runs before a store item is removed."""
    hooks = _POP_HOOKS.setdefault(store_name, [])
    if hook not in hooks:
        hooks.append(hook)


class ModelStore(Generic[T]):
    def __init__(
        self,
        store_name: str,
        model_class: type[T],
        persisted: Any | None = None,
        unique_fields: tuple[str, ...] = (),
    ) -> None:
        self._store_name = store_name
        self._model_class = model_class
        self._data: dict[str, T] = {}
        self._persisted = persisted
        self._unique_fields = unique_fields
        self._unique_lock = threading.Lock()

    @property
    def _bypass_cache(self) -> bool:
        return bool(
            self._persisted is not None and getattr(self._persisted, "bypass_local_cache", False)
        )

    def _live_map(self) -> dict[str, T]:
        assert self._persisted is not None
        return {m.id: m for m in self._persisted.list_all(self._store_name, self._model_class)}

    def initialize(self) -> None:
        if self._persisted is None:
            return
        if self._bypass_cache:
            self._data.clear()
            logger.info(
                "ModelStore(%s) bound to direct multi-pod persistence (no local cache)",
                self._store_name,
            )
            return
        self._data = {
            m.id: m for m in self._persisted.list_all(self._store_name, self._model_class)
        }
        logger.info(
            "ModelStore(%s) loaded %d items from SQLite",
            self._store_name,
            len(self._data),
        )

    def values(self) -> ValuesView[T]:
        if self._bypass_cache:
            return self._live_map().values()
        return self._data.values()

    def items(self) -> ItemsView[str, T]:
        if self._bypass_cache:
            return self._live_map().items()
        return self._data.items()

    def keys(self) -> KeysView[str]:
        if self._bypass_cache:
            return self._live_map().keys()
        return self._data.keys()

    def __getitem__(self, key: str) -> T:
        if self._bypass_cache:
            assert self._persisted is not None
            value = self._persisted.get(self._store_name, key, self._model_class)
            if value is None:
                raise KeyError(key)
            return value
        return self._data[key]

    def __setitem__(self, key: str, value: T) -> None:
        if self._unique_fields:
            with self._unique_lock:
                if self._persisted is not None:
                    put_unique = getattr(self._persisted, "put_model_unique", None)
                    if not callable(put_unique):
                        raise RuntimeError("configured persistence cannot enforce unique fields")
                    with writing(FAMILY_MODEL_JSON_STORES):
                        took = bool(put_unique(self._store_name, key, value, self._unique_fields))
                    if not took:
                        raise ValueError(f"duplicate unique field in {self._store_name}")
                else:
                    self._reject_duplicate_unique_fields(key, value)
                if not self._bypass_cache:
                    self._data[key] = value
            return
        if self._persisted is not None:
            # Acknowledged persistence BEFORE the in-memory mutation (#1238):
            # PersistedStore.put blocks until the writer commits and raises on
            # failure. A caller that receives the error must not find memory
            # already showing a mutation the durable store refused — that
            # mismatch is what made acknowledged writes vanish (or deleted
            # records resurrect) after a restart. The witness records the
            # failure for /health without altering it (#333).
            with writing(FAMILY_MODEL_JSON_STORES):
                self._persisted.put(self._store_name, key, value)
        if not self._bypass_cache:
            self._data[key] = value

    def _reject_duplicate_unique_fields(self, key: str, value: T) -> None:
        for other_key, other in self._data.items():
            if other_key == key:
                continue
            if any(
                str(getattr(other, field)).casefold() == str(getattr(value, field)).casefold()
                for field in self._unique_fields
            ):
                raise ValueError(f"duplicate unique field in {self._store_name}")

    def put_if_unique(self, key: str, value: T, field_name: str) -> bool:
        """Insert a record only if its field value is unique.

        The configured persistence backend makes the claim and UUID-keyed row
        one transaction; the lock covers the in-memory fallback.
        """
        with self._unique_lock:
            if self._persisted is not None:
                put_once = getattr(self._persisted, "put_model_if_unique", None)
                if not callable(put_once):
                    raise RuntimeError("configured persistence cannot enforce unique fields")
                with writing(FAMILY_MODEL_JSON_STORES):
                    took = bool(put_once(self._store_name, key, value, field_name))
                if not took:
                    return False
            elif any(
                str(getattr(other, field_name)).casefold()
                == str(getattr(value, field_name)).casefold()
                for other_key, other in self._data.items()
                if other_key != key
            ):
                return False
            if not self._bypass_cache:
                self._data[key] = value
            return True

    def put_if_absent(self, key: str, value: T) -> bool:
        """Insert once; on a conflict, adopt the record that holds the key.

        Across processes the durable backend's primary key decides (the same
        ``ON CONFLICT DO NOTHING`` insert ``JsonStore.put_if_absent`` uses),
        so a writer whose cache missed another process's record loads that
        record instead of overwriting it. Returns whether this call inserted.
        """
        if self._unique_fields:
            raise TypeError(f"{self._store_name} enforces unique fields; use put_if_unique")
        with self._unique_lock:
            if not self._bypass_cache and key in self._data:
                return False
            if self._persisted is not None:
                put_once = getattr(self._persisted, "put_raw_if_absent", None)
                if not callable(put_once):
                    raise RuntimeError(
                        "configured persistence cannot perform conflict-safe inserts"
                    )
                with writing(FAMILY_MODEL_JSON_STORES):
                    took = bool(put_once(self._store_name, key, value.model_dump_json()))
                if not took:
                    if not self._bypass_cache:
                        winner = self._persisted.get(self._store_name, key, self._model_class)
                        if winner is None:
                            raise RuntimeError("conflicting durable record could not be read")
                        self._data[key] = winner
                    return False
            if not self._bypass_cache:
                self._data[key] = value
            return True

    def discard(self, key: str) -> None:
        """Remove ``key`` durably even when this process never cached it.

        ``pop`` only reaches the backend for a key this process holds; a
        record another process wrote after this one loaded would survive it.
        """
        if self._bypass_cache:
            assert self._persisted is not None
            if self._persisted.contains(self._store_name, key):
                for hook in _POP_HOOKS.get(self._store_name, ()):
                    hook(key)
            self._persisted.delete(self._store_name, key)
            return
        if key in self._data:
            self.pop(key)
        elif self._persisted is not None:
            with writing(FAMILY_MODEL_JSON_STORES):
                self._persisted.delete(self._store_name, key)

    def __contains__(self, key: str) -> bool:
        if self._bypass_cache:
            assert self._persisted is not None
            return bool(self._persisted.contains(self._store_name, key))
        return key in self._data

    def __len__(self) -> int:
        if self._bypass_cache:
            return len(self._live_map())
        return len(self._data)

    def __iter__(self) -> Iterator[str]:
        if self._bypass_cache:
            return iter(self._live_map())
        return iter(self._data)

    def get(self, key: str, default: Any = None) -> T | Any:
        if self._bypass_cache:
            assert self._persisted is not None
            value = self._persisted.get(self._store_name, key, self._model_class)
            return default if value is None else value
        return self._data.get(key, default)

    def pop(self, key: str, *default: Any) -> T | Any:
        if self._bypass_cache:
            assert self._persisted is not None
            existing = self._persisted.get(self._store_name, key, self._model_class)
            if existing is not None:
                for hook in _POP_HOOKS.get(self._store_name, ()):
                    hook(key)
                self._persisted.delete(self._store_name, key)
                return existing
            if default:
                return default[0]
            raise KeyError(key)
        if key in self._data:
            for hook in _POP_HOOKS.get(self._store_name, ()):
                hook(key)
            if self._persisted is not None:
                with writing(FAMILY_MODEL_JSON_STORES):
                    self._persisted.delete(self._store_name, key)
            return self._data.pop(key)
        if default:
            return default[0]
        raise KeyError(key)

    def retire_record(self, key: str, *default: Any) -> T | Any:
        """Remove an obsolete storage representation without lifecycle hooks.

        This is deliberately narrower than ``pop``. It is for representation
        migrations where the logical entity remains live under another
        canonical authority, so running deletion hooks would destroy children
        of an entity that was not actually deleted. Ordinary entity deletion
        must continue to use ``pop``.
        """
        if self._bypass_cache:
            assert self._persisted is not None
            existing = self._persisted.get(self._store_name, key, self._model_class)
            if existing is not None:
                self._persisted.delete(self._store_name, key)
                return existing
            if default:
                return default[0]
            raise KeyError(key)
        if key in self._data:
            if self._persisted is not None:
                with writing(FAMILY_MODEL_JSON_STORES):
                    self._persisted.delete(self._store_name, key)
            return self._data.pop(key)
        if default:
            return default[0]
        raise KeyError(key)

    def persist(self, key: str) -> None:
        if not self._bypass_cache and self._persisted is not None and key in self._data:
            with writing(FAMILY_MODEL_JSON_STORES):
                self._persisted.put(self._store_name, key, self._data[key])


class JsonStore:
    def __init__(self, store_name: str, persisted: Any | None = None) -> None:
        self._store_name = store_name
        self._data: MutableMapping[str, Any] = {}
        self._persisted = persisted
        # Serializes `put_if_absent`'s check-then-insert (#1126). The durable
        # half is already single-winner — SQLite's primary key decides. When no
        # persisted backend is bound, this lock is the only guard preventing
        # concurrent callers from observing the key as absent and spending it
        # twice; it does not depend on CPython dict/GIL timing.
        self._if_absent_lock = threading.Lock()

    @property
    def _bypass_cache(self) -> bool:
        return bool(
            self._persisted is not None and getattr(self._persisted, "bypass_local_cache", False)
        )

    def _live_map(self) -> dict[str, Any]:
        assert self._persisted is not None
        return {key: json.loads(raw) for key, raw in self._persisted.list_all_raw(self._store_name)}

    def initialize(self) -> None:
        if self._persisted is None:
            return
        if self._bypass_cache:
            self._data.clear()
            logger.info(
                "JsonStore(%s) bound to direct multi-pod persistence (no local cache)",
                self._store_name,
            )
            return
        for key, raw in self._persisted.list_all_raw(self._store_name):
            self._data[key] = json.loads(raw)
        logger.info(
            "JsonStore(%s) loaded %d items from SQLite",
            self._store_name,
            len(self._data),
        )

    def values(self) -> ValuesView[Any]:
        if self._bypass_cache:
            return self._live_map().values()
        return self._data.values()

    def items(self) -> ItemsView[str, Any]:
        if self._bypass_cache:
            return self._live_map().items()
        return self._data.items()

    def keys(self) -> KeysView[str]:
        if self._bypass_cache:
            return self._live_map().keys()
        return self._data.keys()

    def __getitem__(self, key: str) -> Any:
        if self._bypass_cache:
            assert self._persisted is not None
            raw = self._persisted.get_raw(self._store_name, key)
            if raw is None:
                raise KeyError(key)
            # SECURITY-REVIEW: Durable JSON is untrusted at the
            # deserialization boundary and is validated by the caller.
            return json.loads(raw)
        return self._data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        if self._persisted is not None:
            # Persist before mutating memory (#1238) — see ModelStore.__setitem__.
            with writing(FAMILY_MODEL_JSON_STORES):
                self._persisted.put_raw(self._store_name, key, json.dumps(value, default=str))
        if not self._bypass_cache:
            self._data[key] = value

    def put_if_absent(self, key: str, value: Any) -> bool:
        """Insert once, using the durable backend's conflict decision when present.

        One critical section (#1126): the in-memory check-then-insert runs
        under the store lock, so racing callers cannot all observe the key
        absent — the same single-winner contract the durable half gets from
        SQLite's ``ON CONFLICT DO NOTHING`` primary-key insert.
        """
        with self._if_absent_lock:
            if not self._bypass_cache and key in self._data:
                return False
            document = json.dumps(value, default=str)
            if self._persisted is not None:
                put_once = getattr(self._persisted, "put_raw_if_absent", None)
                if not callable(put_once):
                    raise RuntimeError(
                        "configured persistence cannot perform conflict-safe inserts"
                    )
                with writing(FAMILY_MODEL_JSON_STORES):
                    took = bool(put_once(self._store_name, key, document))
                if not took:
                    if not self._bypass_cache:
                        existing = self._persisted.get_raw(self._store_name, key)
                        if existing is None:
                            raise RuntimeError("conflicting durable record could not be read")
                        # SECURITY-REVIEW: Durable JSON is untrusted at the
                        # deserialization boundary and is validated by the caller.
                        self._data[key] = json.loads(existing)
                    return False
            if not self._bypass_cache:
                self._data[key] = value
            return True

    def __contains__(self, key: str) -> bool:
        if self._bypass_cache:
            assert self._persisted is not None
            return bool(self._persisted.contains(self._store_name, key))
        return key in self._data

    def __len__(self) -> int:
        if self._bypass_cache:
            return len(self._live_map())
        return len(self._data)

    def refresh(self, key: str) -> bool:
        """Adopt ``key``'s durable record, if any; return whether it is held.

        The cache is loaded once per bind, so a record another process wrote
        since is invisible until this re-reads it from the backend.
        """
        if self._bypass_cache:
            assert self._persisted is not None
            return bool(self._persisted.contains(self._store_name, key))
        if self._persisted is not None:
            raw = self._persisted.get_raw(self._store_name, key)
            if raw is not None:
                # SECURITY-REVIEW: Durable JSON is untrusted at the
                # deserialization boundary and is validated by the caller.
                self._data[key] = json.loads(raw)
        return key in self._data

    def get(self, key: str, default: Any = None) -> Any:
        if self._bypass_cache:
            assert self._persisted is not None
            raw = self._persisted.get_raw(self._store_name, key)
            if raw is None:
                return default
            # SECURITY-REVIEW: Durable JSON is untrusted at the
            # deserialization boundary and is validated by the caller.
            return json.loads(raw)
        return self._data.get(key, default)

    def pop(self, key: str, *default: Any) -> Any:
        if self._bypass_cache:
            assert self._persisted is not None
            raw = self._persisted.get_raw(self._store_name, key)
            if raw is not None:
                self._persisted.delete(self._store_name, key)
                # SECURITY-REVIEW: Durable JSON is untrusted at the
                # deserialization boundary and is validated by the caller.
                return json.loads(raw)
            if default:
                return default[0]
            raise KeyError(key)
        if key in self._data:
            if self._persisted is not None:
                with writing(FAMILY_MODEL_JSON_STORES):
                    self._persisted.delete(self._store_name, key)
            return self._data.pop(key)
        if default:
            return default[0]
        raise KeyError(key)

    def clear(self) -> int:
        """Remove every entry and return how many were removed.

        Routes each removal through ``pop`` so the backing PersistedStore sees
        the same per-key delete it sees for any other eviction — no second
        persistence path, and no bulk SQL that PgPersistedStore would not
        implement.
        """
        removed = 0
        for key in list(self.keys()):
            self.pop(key, None)
            removed += 1
        return removed
