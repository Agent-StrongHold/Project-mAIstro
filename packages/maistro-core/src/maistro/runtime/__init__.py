"""Shared execution mechanics boundary."""

# The canonical extension contract (#950, ADR-104) is the runtime-facing SDK:
# hosts drive extension lifecycle from inside their Attempt execution, so the
# package that owns execution mechanics is the contract's static anchor. This
# import is deliberate wiring, not re-export: the extension SDK is imported as
# `maistro.extensions`, and the reachability ratchet must see it as wired from
# here until the M9 graph integration lands its direct consumer.
from maistro import extensions as extensions
from maistro.runtime.execution import (
    EventSink,
    ExecutionCallable,
    ExecutionPaused,
    ExecutionRuntime,
    PythonExecutionRuntime,
    RuntimeDeadlineExceeded,
    RuntimeEventEnvelope,
    RuntimeHealth,
    RuntimeMetrics,
)

# The canonical extension contract (#950, ADR-104) is the runtime-facing SDK:
# hosts drive extension lifecycle from inside their Attempt execution, so the
# package that owns execution mechanics is the contract's static anchor. This
# import is deliberate wiring, not re-export: the extension SDK is imported as
# `maistro.extensions`, and the reachability ratchet must see it as wired from
# here until the M9 graph integration lands its direct consumer.
#
# Ordered AFTER the execution exports above: `maistro.extensions` imports the
# graph package, whose `nodes/__init__` eagerly registers node modules, one of
# which (`agent_delegate_remote`) imports `maistro.runs`, whose `execution.py`
# imports these very names back from `maistro.runtime`. Binding the execution
# exports first makes that back-edge resolve against this partially-initialized
# module instead of failing with ImportError whenever `maistro.runtime` is the
# first of the group a fresh interpreter imports (#2647 repair evidence).
from maistro import extensions as extensions

__all__ = [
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
]
