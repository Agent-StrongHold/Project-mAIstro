"""`maistro.runtime` must import cleanly regardless of which sibling is first.

The regression (#2647 repair): `runtime/__init__` imported `maistro.extensions`
*before* binding its own execution exports. `maistro.extensions` imports the
graph package, whose `nodes/__init__` eagerly registers node modules, one of
which (`agent_delegate_remote`) imports `maistro.runs`, whose `execution.py`
imports `ExecutionCallable` and friends back from `maistro.runtime` — still
partially initialized, so a fresh interpreter whose first `maistro` import was
`maistro.runtime` (or any direct name from it) crashed with
`ImportError: cannot import name 'ExecutionCallable' from partially initialized
module 'maistro.runtime'`. Importing `maistro.runs` or `maistro.extensions`
first masked the cycle, which is why the full suites stayed green while
standalone collection of canvas modules importing `maistro.runtime` failed.

These tests each spawn a fresh interpreter — a subprocess, because within one
process pytest's earlier imports would mask the very orderings under test.
"""

from __future__ import annotations

import subprocess
import sys

import pytest


def _import_in_fresh_interpreter(statement: str) -> None:
    result = subprocess.run(
        [sys.executable, "-c", statement],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, (
        f"{statement!r} failed in a fresh interpreter (rc={result.returncode}):\n{result.stderr}"
    )


@pytest.mark.parametrize(
    ("statement"),
    [
        "import maistro.runtime",
        "from maistro.runtime import RuntimeDeadlineExceeded",
        "import maistro.extensions",
        "from maistro.runs.store import RunStore",
    ],
    ids=["runtime-first", "runtime-name-first", "extensions-first", "runs-first"],
)
def test_the_cycle_group_imports_in_any_order(statement: str) -> None:
    """Every entry order into the runtime/extensions/graph/runs import cycle
    resolves. Before the fix only the extensions-first and runs-first orders
    worked; runtime-first — what standalone `pytest packages/maistro-canvas/
    tests/test_executor.py` collection does — crashed the interpreter."""
    _import_in_fresh_interpreter(statement)


def test_runtime_public_surface_survives_the_reordered_wiring() -> None:
    """The reorder must not change what the package exports: the deliberate
    `extensions` wiring import (the reachability ratchet's anchor, #950) and
    the execution exports both stay present on the module."""
    import maistro.runtime as runtime_module

    assert runtime_module.extensions is sys.modules["maistro.extensions"]
    for name in (
        "EventSink",
        "ExecutionCallable",
        "ExecutionPaused",
        "ExecutionRuntime",
        "PythonExecutionRuntime",
        "RuntimeDeadlineExceeded",
        "RuntimeEventEnvelope",
        "RuntimeHealth",
        "RuntimeMetrics",
        "extensions",
    ):
        assert hasattr(runtime_module, name), name
