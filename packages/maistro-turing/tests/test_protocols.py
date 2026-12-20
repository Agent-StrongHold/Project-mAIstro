"""Tests for protocols.py: protocol definitions compile and are runtime-checkable."""

from __future__ import annotations

import inspect

from maistro_turing.protocols import (
    ImmutableViolation,
    MemoryRepo,
    ProvenanceViolation,
    RepoError,
    WisdomDeferred,
    WisdomInvariantViolation,
    WorkingMemoryStore,
)


def test_error_hierarchy() -> None:
    assert issubclass(ImmutableViolation, RepoError)
    assert issubclass(ProvenanceViolation, RepoError)
    assert issubclass(WisdomDeferred, RepoError)
    assert issubclass(WisdomInvariantViolation, RepoError)
    assert issubclass(RepoError, RuntimeError)


def test_memory_repo_is_runtime_checkable() -> None:
    assert isinstance(object(), MemoryRepo) is False
    assert (
        inspect.signature(MemoryRepo.find).parameters["self_id"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )


def test_working_memory_store_is_runtime_checkable() -> None:
    assert isinstance(object(), WorkingMemoryStore) is False
    assert (
        inspect.signature(WorkingMemoryStore.add).parameters["priority"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(WorkingMemoryStore.update_priority).parameters["priority"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
