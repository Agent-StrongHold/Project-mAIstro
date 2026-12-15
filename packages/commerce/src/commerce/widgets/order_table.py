"""Order table widget implementation."""

from __future__ import annotations

import contextlib
from typing import Any
from uuid import UUID

from commerce.protocols import OrderStore
from commerce.types import OrderRecord, OrderStatus


class OrderTableWidgetImpl:
    """Widget for displaying and managing orders in a table view."""

    def __init__(self, order_store: OrderStore):
        self._order_store = order_store

    async def render_order_table(
        self,
        *,
        workspace_id: UUID,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Render order table data for the UI."""
        status_filter = None
        if filters and "status" in filters:
            with contextlib.suppress(ValueError):
                status_filter = OrderStatus(filters["status"])

        customer_id = None
        if filters and "customer_id" in filters:
            with contextlib.suppress(ValueError):
                customer_id = UUID(filters["customer_id"])

        orders = await self._order_store.list_orders(
            workspace_id=workspace_id,
            status=status_filter,
            customer_id=customer_id,
            limit=limit,
            offset=offset,
        )

        total = await self._order_store.count_orders(
            workspace_id=workspace_id,
            status=status_filter,
        )

        return {
            "columns": [
                {"key": "id", "label": "Order ID", "type": "uuid"},
                {"key": "customer_id", "label": "Customer", "type": "uuid"},
                {"key": "product_format_id", "label": "Product", "type": "string"},
                {
                    "key": "status",
                    "label": "Status",
                    "type": "badge",
                    "badge_map": self._status_badge_map(),
                },
                {"key": "price_paid", "label": "Price Paid", "type": "currency"},
                {"key": "print_cost", "label": "Print Cost", "type": "currency"},
                {"key": "created_at", "label": "Created", "type": "datetime"},
                {"key": "actions", "label": "Actions", "type": "actions"},
            ],
            "rows": [self._order_to_row(order) for order in orders],
            "pagination": {
                "limit": limit,
                "offset": offset,
                "total": total,
            },
            "filters": self._available_filters(),
        }

    async def render_order_detail(self, order_id: UUID, *, workspace_id: UUID) -> dict[str, Any]:
        """Render detailed view for a single order."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            return {"error": "Order not found"}

        actions = await self.get_order_actions(order_id, workspace_id=workspace_id)

        return {
            "order": order.to_dict(),
            "actions": actions,
            "status_timeline": self._build_status_timeline(order),
            "cost_breakdown": {
                "price_paid": order.price_paid.amount_dollars,
                "print_cost": order.print_cost.amount_dollars,
                "shipping_cost": order.shipping_cost.amount_dollars,
                "tax_cost": order.tax_cost.amount_dollars,
                "total_cost": order.total_cost.amount_dollars,
            },
        }

    async def get_order_actions(
        self, order_id: UUID, *, workspace_id: UUID
    ) -> list[dict[str, Any]]:
        """Get available actions for an order based on its status."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            return []

        current_status = OrderStatus(order.status)
        actions = []

        # Define valid actions per status
        if current_status == OrderStatus.PENDING:
            actions.extend(
                [
                    {
                        "id": "confirm",
                        "label": "Confirm Order",
                        "type": "primary",
                        "requires_confirmation": True,
                    },
                    {
                        "id": "cancel",
                        "label": "Cancel",
                        "type": "danger",
                        "requires_confirmation": True,
                    },
                ]
            )
        elif current_status == OrderStatus.CONFIRMED:
            actions.extend(
                [
                    {"id": "run_preflight", "label": "Run Preflight", "type": "primary"},
                    {
                        "id": "cancel",
                        "label": "Cancel",
                        "type": "danger",
                        "requires_confirmation": True,
                    },
                ]
            )
        elif current_status == OrderStatus.PREFLIGHTING:
            actions.append(
                {"id": "cancel", "label": "Cancel", "type": "danger", "requires_confirmation": True}
            )
        elif current_status == OrderStatus.PREFLIGHT_FAILED:
            actions.extend(
                [
                    {"id": "retry_preflight", "label": "Retry Preflight", "type": "primary"},
                    {
                        "id": "cancel",
                        "label": "Cancel",
                        "type": "danger",
                        "requires_confirmation": True,
                    },
                ]
            )
        elif current_status == OrderStatus.SUBMITTING:
            actions.append(
                {"id": "cancel", "label": "Cancel", "type": "danger", "requires_confirmation": True}
            )
        elif current_status in {OrderStatus.SUBMITTED, OrderStatus.PRODUCING}:
            actions.extend(
                [
                    {"id": "view_tracking", "label": "View Tracking", "type": "secondary"},
                    {
                        "id": "cancel",
                        "label": "Cancel",
                        "type": "danger",
                        "requires_confirmation": True,
                    },
                ]
            )
        elif current_status == OrderStatus.SHIPPED:
            actions.append({"id": "view_tracking", "label": "View Tracking", "type": "secondary"})
        elif current_status == OrderStatus.DELIVERED:
            actions.append({"id": "mark_fulfilled", "label": "Mark Fulfilled", "type": "primary"})

        return actions

    def _order_to_row(self, order: OrderRecord) -> dict[str, Any]:
        """Convert an OrderRecord to a table row."""
        return {
            "id": str(order.id),
            "customer_id": str(order.customer_id) if order.customer_id else "",
            "product_format_id": order.product_format_id,
            "status": order.status,
            "price_paid": order.price_paid.amount_dollars,
            "print_cost": order.print_cost.amount_dollars,
            "created_at": order.created_at.isoformat(),
            "actions": [],  # Filled in by get_order_actions
        }

    def _status_badge_map(self) -> dict[str, dict[str, str]]:
        """Map status values to badge styles."""
        return {
            OrderStatus.PENDING.value: {"variant": "outline", "color": "gray"},
            OrderStatus.CONFIRMED.value: {"variant": "solid", "color": "blue"},
            OrderStatus.PREFLIGHTING.value: {"variant": "solid", "color": "yellow"},
            OrderStatus.PREFLIGHT_FAILED.value: {"variant": "solid", "color": "red"},
            OrderStatus.SUBMITTING.value: {"variant": "solid", "color": "orange"},
            OrderStatus.SUBMITTED.value: {"variant": "solid", "color": "purple"},
            OrderStatus.PRODUCING.value: {"variant": "solid", "color": "indigo"},
            OrderStatus.SHIPPED.value: {"variant": "solid", "color": "teal"},
            OrderStatus.DELIVERED.value: {"variant": "solid", "color": "green"},
            OrderStatus.FULFILLED.value: {"variant": "solid", "color": "emerald"},
            OrderStatus.CANCELLED.value: {"variant": "outline", "color": "gray"},
            OrderStatus.FAILED.value: {"variant": "solid", "color": "red"},
        }

    def _available_filters(self) -> list[dict[str, Any]]:
        """Return available filter options for the table."""
        return [
            {
                "key": "status",
                "label": "Status",
                "type": "select",
                "options": [
                    {"value": s.value, "label": s.value.replace("_", " ").title()}
                    for s in OrderStatus
                ],
            },
            {
                "key": "customer_id",
                "label": "Customer",
                "type": "search",
                "placeholder": "Search by customer ID...",
            },
        ]

    def _build_status_timeline(self, order: OrderRecord) -> list[dict[str, Any]]:
        """Build a status timeline for the order detail view."""
        timeline = [
            {
                "status": OrderStatus.PENDING.value,
                "timestamp": order.created_at.isoformat(),
                "completed": True,
            },
        ]

        if order.confirmed_at:
            timeline.append(
                {
                    "status": OrderStatus.CONFIRMED.value,
                    "timestamp": order.confirmed_at.isoformat(),
                    "completed": True,
                }
            )
        if order.submitted_at:
            timeline.append(
                {
                    "status": OrderStatus.SUBMITTED.value,
                    "timestamp": order.submitted_at.isoformat(),
                    "completed": True,
                }
            )
        if order.shipped_at:
            timeline.append(
                {
                    "status": OrderStatus.SHIPPED.value,
                    "timestamp": order.shipped_at.isoformat(),
                    "completed": True,
                }
            )
        if order.delivered_at:
            timeline.append(
                {
                    "status": OrderStatus.DELIVERED.value,
                    "timestamp": order.delivered_at.isoformat(),
                    "completed": True,
                }
            )

        # Add current status if not in timeline
        current_in_timeline = any(t["status"] == order.status for t in timeline)
        if not current_in_timeline:
            timeline.append(
                {
                    "status": order.status,
                    "timestamp": order.updated_at.isoformat(),
                    "completed": False,
                    "current": True,
                }
            )

        return timeline
