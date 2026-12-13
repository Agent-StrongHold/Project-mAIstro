"""Commerce orchestration service implementation."""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from commerce.protocols import (
    ArtifactStore,
    CustomerStore,
    FulfillmentProviderRegistry,
    OrderStore,
    PreflightService,
    ProductFormatStore,
)
from commerce.types import (
    CostBreakdown,
    OrderRecord,
    OrderStatus,
    PreflightResult,
    ShippingAddress,
)

logger = logging.getLogger("commerce.services.commerce")


class CommerceServiceImpl:
    """High-level commerce orchestration service.

    Coordinates OrderStore, PreflightService, and FulfillmentProviderRegistry
    to provide a complete order lifecycle from creation to fulfillment.
    """

    def __init__(
        self,
        order_store: OrderStore,
        customer_store: CustomerStore,
        product_format_store: ProductFormatStore,
        artifact_store: ArtifactStore,
        preflight_service: PreflightService,
        fulfillment_registry: FulfillmentProviderRegistry,
    ):
        self._order_store = order_store
        self._customer_store = customer_store
        self._product_format_store = product_format_store
        self._artifact_store = artifact_store
        self._preflight_service = preflight_service
        self._fulfillment_registry = fulfillment_registry

    async def create_order(
        self,
        *,
        workspace_id: UUID,
        customer_id: UUID,
        product_format_id: str,
        variables: dict[str, Any] | None = None,
        source_artifact_id: UUID | None = None,
    ) -> OrderRecord:
        """Create a new order in PENDING status."""
        # Verify customer exists
        customer = await self._customer_store.get_customer(customer_id, workspace_id=workspace_id)
        if not customer:
            from commerce.types import CustomerNotFoundError
            raise CustomerNotFoundError(f"Customer {customer_id} not found")

        # Verify product format exists
        fmt = await self._product_format_store.get_format(product_format_id)
        if not fmt:
            from commerce.types import ProductFormatNotFoundError
            raise ProductFormatNotFoundError(f"Product format {product_format_id} not found")

        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id=product_format_id,
            variables=variables or {},
            source_artifact_id=source_artifact_id,
            status=OrderStatus.PENDING.value,
        )

        return await self._order_store.create_order(order, workspace_id=workspace_id)

    async def confirm_order(self, order_id: UUID, *, workspace_id: UUID) -> OrderRecord:
        """Confirm an order (transition PENDING -> CONFIRMED)."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            from commerce.types import OrderNotFoundError
            raise OrderNotFoundError(f"Order {order_id} not found")

        if not order.can_transition_to(OrderStatus.CONFIRMED):
            from commerce.types import OrderStatusTransitionError
            raise OrderStatusTransitionError(
                f"Cannot transition from {order.status} to CONFIRMED"
            )

        order.status = OrderStatus.CONFIRMED.value
        order.confirmed_at = __import__("datetime").datetime.now(__import__("datetime").UTC)
        return await self._order_store.update_order(order, workspace_id=workspace_id)

    async def run_preflight(self, order_id: UUID, *, workspace_id: UUID) -> PreflightResult:
        """Run preflight validation on an order's artifacts."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            from commerce.types import OrderNotFoundError
            raise OrderNotFoundError(f"Order {order_id} not found")

        if not order.can_transition_to(OrderStatus.PREFLIGHTING):
            from commerce.types import OrderStatusTransitionError
            raise OrderStatusTransitionError(
                f"Cannot transition from {order.status} to PREFLIGHTING"
            )

        order.status = OrderStatus.PREFLIGHTING.value
        await self._order_store.update_order(order, workspace_id=workspace_id)

        result = await self._preflight_service.preflight_order(order)

        if result.passed:
            order.status = OrderStatus.SUBMITTING.value
        else:
            order.status = OrderStatus.PREFLIGHT_FAILED.value
            order.error_message = "; ".join(e.message for e in result.errors)
            order.error_code = "PREFLIGHT_FAILED"

        await self._order_store.update_order(order, workspace_id=workspace_id)
        return result

    async def submit_to_fulfillment(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
        shipping_address: ShippingAddress,
        shipping_option: str,
        quantity: int = 1,
    ) -> OrderRecord:
        """Submit a confirmed, preflight-passed order to the fulfillment provider."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            from commerce.types import OrderNotFoundError
            raise OrderNotFoundError(f"Order {order_id} not found")

        if order.status != OrderStatus.SUBMITTING.value:
            from commerce.types import OrderStatusTransitionError
            raise OrderStatusTransitionError(
                f"Order must be in SUBMITTING status, got {order.status}"
            )

        # Get fulfillment provider
        provider = self._fulfillment_registry.get(order.provider_type)
        if not provider:
            provider = self._fulfillment_registry.get_default()
        if not provider:
            from commerce.types import FulfillmentProviderNotConfiguredError
            raise FulfillmentProviderNotConfiguredError("No fulfillment provider configured")

        if not provider.is_configured:
            from commerce.types import FulfillmentProviderNotConfiguredError
            raise FulfillmentProviderNotConfiguredError(
                f"Fulfillment provider {provider.provider_type} not configured"
            )

        try:
            result = await provider.submit_order(
                order=order,
                interior_pdf_url=order.interior_pdf_url,
                cover_pdf_url=order.cover_pdf_url,
                shipping_address=shipping_address,
                shipping_option=shipping_option,
                quantity=quantity,
            )

            order.status = OrderStatus.SUBMITTED.value
            order.provider_job_id = result.get("id", "")
            order.provider_external_id = result.get("external_id", "")
            order.submitted_at = __import__("datetime").datetime.now(__import__("datetime").UTC)

            return await self._order_store.update_order(order, workspace_id=workspace_id)

        except Exception as e:
            logger.error("Fulfillment submission failed for order %s: %s", order_id, e)
            order.status = OrderStatus.FAILED.value
            order.error_message = str(e)
            order.error_code = "FULFILLMENT_SUBMISSION_FAILED"
            return await self._order_store.update_order(order, workspace_id=workspace_id)

    async def estimate_order_cost(
        self,
        *,
        product_format_id: str,
        page_count: int,
        quantity: int = 1,
        shipping_address: ShippingAddress | None = None,
        shipping_option: str | None = None,
    ) -> CostBreakdown:
        """Estimate total cost for an order."""
        provider = self._fulfillment_registry.get_default()
        if not provider:
            from commerce.types import FulfillmentProviderNotConfiguredError
            raise FulfillmentProviderNotConfiguredError("No fulfillment provider configured")

        return await provider.estimate_cost(
            product_format_id=product_format_id,
            page_count=page_count,
            quantity=quantity,
            shipping_address=shipping_address,
            shipping_option=shipping_option,
        )

    async def update_order_status(
        self,
        order_id: UUID,
        new_status: OrderStatus,
        *,
        workspace_id: UUID,
        provider_job_id: str | None = None,
        tracking_info: dict[str, str] | None = None,
        error_message: str = "",
    ) -> OrderRecord:
        """Update order status with optional provider tracking info."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            from commerce.types import OrderNotFoundError
            raise OrderNotFoundError(f"Order {order_id} not found")

        if not order.can_transition_to(new_status):
            from commerce.types import OrderStatusTransitionError
            raise OrderStatusTransitionError(
                f"Cannot transition from {order.status} to {new_status.value}"
            )

        order.status = new_status.value

        if provider_job_id:
            order.provider_job_id = provider_job_id
        if tracking_info:
            order.tracking_number = tracking_info.get("tracking_number", order.tracking_number)
            order.tracking_url = tracking_info.get("tracking_url", order.tracking_url)
            order.tracking_carrier = tracking_info.get("tracking_carrier", order.tracking_carrier)
            if new_status == OrderStatus.SHIPPED:
                order.shipped_at = __import__("datetime").datetime.now(__import__("datetime").UTC)
            elif new_status == OrderStatus.DELIVERED:
                order.delivered_at = __import__("datetime").datetime.now(__import__("datetime").UTC)

        if error_message:
            order.error_message = error_message

        return await self._order_store.update_order(order, workspace_id=workspace_id)

    async def cancel_order(self, order_id: UUID, *, workspace_id: UUID) -> OrderRecord:
        """Cancel an order."""
        order = await self._order_store.get_order(order_id, workspace_id=workspace_id)
        if not order:
            from commerce.types import OrderNotFoundError
            raise OrderNotFoundError(f"Order {order_id} not found")

        if not order.can_transition_to(OrderStatus.CANCELLED):
            from commerce.types import OrderStatusTransitionError
            raise OrderStatusTransitionError(
                f"Cannot cancel order in status {order.status}"
            )

        # If submitted to provider, try to cancel there too
        if order.provider_job_id and order.status in {
            OrderStatus.SUBMITTED.value,
            OrderStatus.PRODUCING.value,
        }:
            provider = self._fulfillment_registry.get(order.provider_type)
            if provider and provider.is_configured:
                try:
                    await provider.cancel_order(order.provider_job_id)
                except Exception as e:
                    logger.warning("Provider cancellation failed for order %s: %s", order_id, e)

        order.status = OrderStatus.CANCELLED.value
        return await self._order_store.update_order(order, workspace_id=workspace_id)
