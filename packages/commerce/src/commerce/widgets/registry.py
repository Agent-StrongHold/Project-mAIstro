"""Commerce widget registry implementation."""

from __future__ import annotations

from typing import Any

from commerce.protocols import (
    FulfillmentProvider,
    FulfillmentStatusWidget,
    OrderStore,
    OrderTableWidget,
)
from commerce.widgets.fulfillment_status import FulfillmentStatusWidgetImpl
from commerce.widgets.order_table import OrderTableWidgetImpl


class CommerceWidgetRegistryImpl:
    """Registry of commerce widgets contributed by this package."""

    def __init__(
        self,
        order_store: OrderStore,
        fulfillment_provider: FulfillmentProvider | None = None,
    ):
        self._order_store = order_store
        self._fulfillment_provider = fulfillment_provider
        self._order_table_widget: OrderTableWidgetImpl | None = None
        self._fulfillment_status_widget: FulfillmentStatusWidgetImpl | None = None

    def get_order_table_widget(self) -> OrderTableWidget | None:
        """Get the order table widget."""
        if self._order_table_widget is None:
            self._order_table_widget = OrderTableWidgetImpl(self._order_store)
        return self._order_table_widget

    def get_fulfillment_status_widget(self) -> FulfillmentStatusWidget | None:
        """Get the fulfillment status widget."""
        if self._fulfillment_status_widget is None:
            self._fulfillment_status_widget = FulfillmentStatusWidgetImpl(
                self._order_store,
                self._fulfillment_provider,
            )
        return self._fulfillment_status_widget

    def list_widgets(self) -> list[dict[str, Any]]:
        """List all widgets contributed by this package."""
        return [
            {
                "id": "commerce.order_table",
                "name": "Order Table",
                "description": "Table view for managing orders with filtering, sorting, and actions",
                "type": "table",
                "capabilities": ["filter", "sort", "pagination", "actions", "detail_view"],
                "required_permissions": ["commerce.orders.read"],
            },
            {
                "id": "commerce.fulfillment_status",
                "name": "Fulfillment Status",
                "description": "Real-time fulfillment tracking with timeline and carrier integration",
                "type": "status",
                "capabilities": ["timeline", "tracking", "carrier_details", "provider_status"],
                "required_permissions": ["commerce.orders.read"],
            },
        ]
