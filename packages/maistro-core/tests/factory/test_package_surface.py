"""Boundary tests for the maistro-factory public surface (#2625).

The canonical product term is ``maistro-factory`` (owner naming decision,
2026-12-02). These tests pin the two structural contracts that outlive any
single predicate: the published surface resolves, and the featureset owns no
execution lifecycle — canonical execution remains
``Goal -> Graph -> Run -> NodeRun -> Attempt``.
"""

from __future__ import annotations

import enum
import inspect
from typing import Any

import pytest

import maistro.factory

pytestmark = [
    pytest.mark.contract("boundary"),
    pytest.mark.scope("unit"),
]


def test_canonical_term_is_recorded_in_the_package_docstring() -> None:
    """The owner naming decision lives with the module it names."""
    assert "maistro-factory" in (maistro.factory.__doc__ or "")


def test_every_exported_name_resolves() -> None:
    """__all__ is a contract, not decoration: each name must resolve."""
    exported: list[str] = list(maistro.factory.__all__)

    assert exported, "an empty __all__ publishes nothing"
    for name in exported:
        assert hasattr(maistro.factory, name), f"__all__ names missing {name!r}"


def test_exported_callers_are_annotated() -> None:
    """Public predicates carry return annotations (strict-typed surface)."""
    for name in maistro.factory.__all__:
        obj: Any = getattr(maistro.factory, name)
        if callable(obj):
            assert inspect.signature(obj).return_annotation is not inspect.Signature.empty


def test_the_featureset_declares_no_execution_lifecycle() -> None:
    """No factory export is an Enum: the factory owns no execution vocabulary.

    Canonical execution is the Goal -> Graph -> Run -> NodeRun -> Attempt
    spine. A featureset that ships its own state enum would be a competing
    execution owner in waiting; this fails the day one appears.
    """
    for name in maistro.factory.__all__:
        obj = getattr(maistro.factory, name)
        assert not (isinstance(obj, type) and issubclass(obj, enum.Enum)), (
            f"{name!r} is an Enum: the factory must not declare a lifecycle"
        )


def test_the_featureset_declares_no_scheduler_entry_points() -> None:
    """No export schedules work: predicates answer questions, they never run it."""
    forbidden = ("schedule", "enqueue", "dispatch", "spawn", "execute", "run_")

    for name in maistro.factory.__all__:
        lowered = name.lower()
        assert not any(lowered.startswith(word) for word in forbidden), (
            f"{name!r} reads as an execution entry point; the factory has none"
        )
