"""Decision stream registry service.

Wraps maistro-core's DecisionStreamRegistry so the attention service
can project shared decisions into the Workspace attention (#2828, #1049).
"""

from maistro.fleet_comms.decision_stream import DecisionStreamRegistry, get_decision_registry  # type: ignore[attr-defined]

__all__ = ["DecisionStreamRegistry", "get_decision_registry"]
