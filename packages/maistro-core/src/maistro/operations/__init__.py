"""Typed operation contracts shared by in-process, REST, and WebSocket callers."""

from maistro.operations.contract import (
    OperationCall,
    OperationResult,
    execute_operation,
    reset_idempotency,
)

__all__ = [
    "OperationCall",
    "OperationResult",
    "execute_operation",
    "reset_idempotency",
]
