"""Fulfillment status widget implementation."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from commerce.protocols import FulfillmentProvider, OrderStore
from commerce.types import OrderRecord, OrderStatus


class FulfillmentStatusWidgetImpl:
    """Widget for displaying fulfillment status and tracking."""

    def __init__(
        self,
        order_store: OrderStore,
        fulfillment_provider: FulfillmentProvider | None = None,
    ):
        self._order_store = order_store
        self._fulfillment_provider = fulfillment_provider

    async def render_fulfillment_status(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
    ) -> dict[str, Any]:
        """Render fulfillment status for an order."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            return {"error": "Order not found"}

        # Get provider status if available
        provider_status = None
        if (
            order.provider_job_id
            and self._fulfillment_provider
            and self._fulfillment_provider.is_configured
        ):
            try:
                provider_status = await self._fulfillment_provider.get_order_status(
                    order.provider_job_id
                )
            except Exception as e:
                provider_status = {"error": str(e)}

        return {
            "order_id": str(order.id),
            "order_status": order.status,
            "provider_type": order.provider_type,
            "provider_job_id": order.provider_job_id,
            "provider_status": provider_status,
            "tracking": {
                "number": order.tracking_number,
                "url": order.tracking_url,
                "carrier": order.tracking_carrier,
            }
            if order.tracking_number
            else None,
            "status_badge": self._status_badge(order.status),
            "can_track": bool(order.tracking_url),
        }

    async def render_tracking_details(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
    ) -> dict[str, Any]:
        """Render detailed tracking information."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            return {"error": "Order not found"}

        if not order.tracking_url:
            return {"error": "No tracking information available"}

        # Try to get detailed status from provider
        provider_details = None
        if (
            order.provider_job_id
            and self._fulfillment_provider
            and self._fulfillment_provider.is_configured
        ):
            try:
                provider_details = await self._fulfillment_provider.get_order_status(
                    order.provider_job_id
                )
            except Exception as e:
                provider_details = {"error": str(e)}

        return {
            "order_id": str(order.id),
            "tracking_number": order.tracking_number,
            "tracking_url": order.tracking_url,
            "carrier": order.tracking_carrier,
            "provider_details": provider_details,
            "estimated_delivery": provider_details.get("estimated_delivery")
            if provider_details
            else None,
        }

    async def get_status_timeline(
        self, order_id: UUID, *, workspace_id: UUID
    ) -> list[dict[str, Any]]:
        """Get the fulfillment status timeline for an order."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            return []

        timeline = self._build_base_timeline(order)
        await self._add_provider_status(timeline, order)
        self._add_final_statuses(timeline, order)
        self._mark_current_status(timeline, order)

        return timeline

    def _build_base_timeline(self, order: OrderRecord) -> list[dict[str, Any]]:
        """Build the base timeline from order timestamps."""
        timeline = []

        # Order created
        timeline.append(
            {
                "status": OrderStatus.PENDING.value,
                "label": "Order Created",
                "timestamp": order.created_at.isoformat(),
                "completed": True,
                "description": "Order placed and awaiting confirmation",
            }
        )

        if order.confirmed_at:
            timeline.append(
                {
                    "status": OrderStatus.CONFIRMED.value,
                    "label": "Order Confirmed",
                    "timestamp": order.confirmed_at.isoformat(),
                    "completed": True,
                    "description": "Payment confirmed, order ready for processing",
                }
            )

        if order.submitted_at:
            timeline.append(
                {
                    "status": OrderStatus.SUBMITTED.value,
                    "label": "Submitted to Provider",
                    "timestamp": order.submitted_at.isoformat(),
                    "completed": True,
                    "description": f"Sent to {order.provider_type} for fulfillment",
                    "provider_job_id": order.provider_job_id,
                }
            )

        return timeline

    async def _add_provider_status(
        self, timeline: list[dict[str, Any]], order: OrderRecord
    ) -> None:
        """Add provider status to timeline if available."""
        if not (
            order.provider_job_id
            and self._fulfillment_provider
            and self._fulfillment_provider.is_configured
        ):
            return

        try:
            provider_status = await self._fulfillment_provider.get_order_status(
                order.provider_job_id
            )
            provider_state = provider_status.get("status", "").upper()

            if provider_state in ("PRINTING", "PRODUCING", "IN_PRODUCTION"):
                timeline.append(
                    {
                        "status": OrderStatus.PRODUCING.value,
                        "label": "In Production",
                        "timestamp": provider_status.get(
                            "updated_at", order.updated_at.isoformat()
                        ),
                        "completed": False,
                        "current": True,
                        "description": "Printing/manufacturing in progress",
                    }
                )
            elif provider_state in ("SHIPPED", "IN_TRANSIT"):
                timeline.append(
                    {
                        "status": OrderStatus.SHIPPED.value,
                        "label": "Shipped",
                        "timestamp": provider_status.get(
                            "updated_at", order.updated_at.isoformat()
                        ),
                        "completed": True,
                        "description": "Order shipped and in transit",
                        "tracking": provider_status.get("tracking_url"),
                    }
                )
        except Exception:
            pass  # Ignore provider errors for timeline

    def _add_final_statuses(self, timeline: list[dict[str, Any]], order: OrderRecord) -> None:
        """Add final statuses from order timestamps."""
        if order.shipped_at:
            timeline.append(
                {
                    "status": OrderStatus.SHIPPED.value,
                    "label": "Shipped",
                    "timestamp": order.shipped_at.isoformat(),
                    "completed": True,
                    "description": "Order shipped",
                    "tracking_number": order.tracking_number,
                    "tracking_url": order.tracking_url,
                    "carrier": order.tracking_carrier,
                }
            )

        if order.delivered_at:
            timeline.append(
                {
                    "status": OrderStatus.DELIVERED.value,
                    "label": "Delivered",
                    "timestamp": order.delivered_at.isoformat(),
                    "completed": True,
                    "description": "Order delivered to customer",
                }
            )

        if order.status == OrderStatus.FULFILLED.value:
            timeline.append(
                {
                    "status": OrderStatus.FULFILLED.value,
                    "label": "Fulfilled",
                    "timestamp": order.updated_at.isoformat(),
                    "completed": True,
                    "description": "Order complete",
                }
            )

    def _mark_current_status(self, timeline: list[dict[str, Any]], order: OrderRecord) -> None:
        """Mark the current status in the timeline."""
        for event in timeline:
            if event["status"] == order.status:
                event["current"] = True
                break

    def _status_badge(self, status: str) -> dict[str, str]:
        """Get badge style for a status."""
        badge_map = {
            OrderStatus.PENDING.value: {"variant": "outline", "color": "gray", "label": "Pending"},
            OrderStatus.CONFIRMED.value: {
                "variant": "solid",
                "color": "blue",
                "label": "Confirmed",
            },
            OrderStatus.PREFLIGHTING.value: {
                "variant": "solid",
                "color": "yellow",
                "label": "Preflighting",
            },
            OrderStatus.PREFLIGHT_FAILED.value: {
                "variant": "solid",
                "color": "red",
                "label": "Preflight Failed",
            },
            OrderStatus.SUBMITTING.value: {
                "variant": "solid",
                "color": "orange",
                "label": "Submitting",
            },
            OrderStatus.SUBMITTED.value: {
                "variant": "solid",
                "color": "purple",
                "label": "Submitted",
            },
            OrderStatus.PRODUCING.value: {
                "variant": "solid",
                "color": "indigo",
                "label": "Producing",
            },
            OrderStatus.SHIPPED.value: {"variant": "solid", "color": "teal", "label": "Shipped"},
            OrderStatus.DELIVERED.value: {
                "variant": "solid",
                "color": "green",
                "label": "Delivered",
            },
            OrderStatus.FULFILLED.value: {
                "variant": "solid",
                "color": "emerald",
                "label": "Fulfilled",
            },
            OrderStatus.CANCELLED.value: {
                "variant": "outline",
                "color": "gray",
                "label": "Cancelled",
            },
            OrderStatus.FAILED.value: {"variant": "solid", "color": "red", "label": "Failed"},
        }
        return badge_map.get(status, {"variant": "outline", "color": "gray", "label": status})
