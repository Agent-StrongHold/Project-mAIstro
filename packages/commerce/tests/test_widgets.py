"""Tests for commerce widgets."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from commerce.protocols import OrderStore
from commerce.widgets.order_table import OrderTableWidgetImpl
from commerce.widgets.fulfillment_status import FulfillmentStatusWidgetImpl
from commerce.widgets.registry import CommerceWidgetRegistryImpl
from commerce.types import OrderRecord, OrderStatus, ShippingAddress


class MockOrderStore:
    def __init__(self):
        self.orders = {}

    async def create_order(self, order, *, workspace_id):
        self.orders[order.id] = order
        return order

    async def get_order(self, order_id, *, workspace_id):
        return self.orders.get(order_id)

    async def update_order(self, order, *, workspace_id):
        self.orders[order.id] = order
        return order

    async def list_orders(self, *, workspace_id, status=None, customer_id=None, limit=50, offset=0):
        orders = list(self.orders.values())
        if status:
            orders = [o for o in orders if o.status == status.value]
        if customer_id:
            orders = [o for o in orders if o.customer_id == customer_id]
        return orders[offset:offset+limit]

    async def count_orders(self, *, workspace_id, status=None):
        orders = list(self.orders.values())
        if status:
            orders = [o for o in orders if o.status == status.value]
        return len(orders)


class TestOrderTableWidget:
    @pytest.fixture
    def setup_widget(self):
        order_store = MockOrderStore()
        widget = OrderTableWidgetImpl(order_store)
        return widget, order_store

    @pytest.mark.asyncio
    async def test_render_order_table_empty(self, setup_widget):
        widget, _ = setup_widget
        workspace_id = uuid4()

        result = await widget.render_order_table(workspace_id=workspace_id)

        assert "columns" in result
        assert "rows" in result
        assert "pagination" in result
        assert "filters" in result
        assert result["rows"] == []
        assert result["pagination"]["total"] == 0

    @pytest.mark.asyncio
    async def test_render_order_table_with_orders(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        # Create some orders
        for i in range(3):
            order = OrderRecord(
                customer_id=customer_id,
                workspace_id=workspace_id,
                product_format_id="test.format",
                status=OrderStatus.PENDING.value,
            )
            await order_store.create_order(order, workspace_id=workspace_id)

        result = await widget.render_order_table(workspace_id=workspace_id)

        assert len(result["rows"]) == 3
        assert result["pagination"]["total"] == 3

    @pytest.mark.asyncio
    async def test_render_order_table_with_status_filter(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        order1 = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.PENDING.value,
        )
        order2 = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.CONFIRMED.value,
        )
        await order_store.create_order(order1, workspace_id=workspace_id)
        await order_store.create_order(order2, workspace_id=workspace_id)

        result = await widget.render_order_table(
            workspace_id=workspace_id,
            filters={"status": "PENDING"},
        )

        assert len(result["rows"]) == 1
        assert result["rows"][0]["status"] == "PENDING"

    @pytest.mark.asyncio
    async def test_render_order_detail(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.PENDING.value,
            variables={"title": "Test Book"},
        )
        await order_store.create_order(order, workspace_id=workspace_id)

        result = await widget.render_order_detail(order.id, workspace_id=workspace_id)

        assert "order" in result
        assert "actions" in result
        assert "status_timeline" in result
        assert "cost_breakdown" in result
        assert result["order"]["id"] == str(order.id)

    @pytest.mark.asyncio
    async def test_render_order_detail_not_found(self, setup_widget):
        widget, _ = setup_widget
        workspace_id = uuid4()

        result = await widget.render_order_detail(uuid4(), workspace_id=workspace_id)
        assert "error" in result

    @pytest.mark.asyncio
    async def test_get_order_actions_pending(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.PENDING.value,
        )
        await order_store.create_order(order, workspace_id=workspace_id)

        actions = await widget.get_order_actions(order.id, workspace_id=workspace_id)

        action_ids = [a["id"] for a in actions]
        assert "confirm" in action_ids
        assert "cancel" in action_ids

    @pytest.mark.asyncio
    async def test_get_order_actions_confirmed(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.CONFIRMED.value,
        )
        await order_store.create_order(order, workspace_id=workspace_id)

        actions = await widget.get_order_actions(order.id, workspace_id=workspace_id)

        action_ids = [a["id"] for a in actions]
        assert "run_preflight" in action_ids
        assert "cancel" in action_ids

    @pytest.mark.asyncio
    async def test_get_order_actions_preflight_failed(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.PREFLIGHT_FAILED.value,
        )
        await order_store.create_order(order, workspace_id=workspace_id)

        actions = await widget.get_order_actions(order.id, workspace_id=workspace_id)

        action_ids = [a["id"] for a in actions]
        assert "retry_preflight" in action_ids
        assert "cancel" in action_ids


class TestFulfillmentStatusWidget:
    @pytest.fixture
    def setup_widget(self):
        order_store = MockOrderStore()
        provider = MagicMock()
        provider.is_configured = False
        widget = FulfillmentStatusWidgetImpl(order_store, provider)
        return widget, order_store

    @pytest.mark.asyncio
    async def test_render_fulfillment_status(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.SUBMITTED.value,
            provider_type="lulu",
            provider_job_id="job-123",
        )
        await order_store.create_order(order, workspace_id=workspace_id)

        result = await widget.render_fulfillment_status(order.id, workspace_id=workspace_id)

        assert "order_id" in result
        assert "order_status" in result
        assert "provider_type" in result
        assert "provider_job_id" in result
        assert "status_badge" in result

    @pytest.mark.asyncio
    async def test_render_fulfillment_status_not_found(self, setup_widget):
        widget, _ = setup_widget
        workspace_id = uuid4()

        result = await widget.render_fulfillment_status(uuid4(), workspace_id=workspace_id)
        assert "error" in result

    @pytest.mark.asyncio
    async def test_render_tracking_details_no_tracking(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.SUBMITTED.value,
        )
        await order_store.create_order(order, workspace_id=workspace_id)

        result = await widget.render_tracking_details(order.id, workspace_id=workspace_id)
        assert "error" in result

    @pytest.mark.asyncio
    async def test_get_status_timeline(self, setup_widget):
        widget, order_store = setup_widget
        workspace_id = uuid4()
        customer_id = uuid4()

        from datetime import datetime, UTC
        order = OrderRecord(
            customer_id=customer_id,
            workspace_id=workspace_id,
            product_format_id="test.format",
            status=OrderStatus.CONFIRMED.value,
            confirmed_at=datetime.now(UTC),
        )
        await order_store.create_order(order, workspace_id=workspace_id)

        timeline = await widget.get_status_timeline(order.id, workspace_id=workspace_id)

        assert len(timeline) >= 1
        assert timeline[0]["status"] == OrderStatus.PENDING.value
        assert any(t["status"] == OrderStatus.CONFIRMED.value for t in timeline)


class TestCommerceWidgetRegistry:
    @pytest.fixture
    def setup_registry(self):
        order_store = MockOrderStore()
        registry = CommerceWidgetRegistryImpl(order_store)
        return registry, order_store

    def test_get_order_table_widget(self, setup_registry):
        registry, _ = setup_registry
        widget = registry.get_order_table_widget()
        assert widget is not None
        assert isinstance(widget, OrderTableWidgetImpl)

    def test_get_fulfillment_status_widget(self, setup_registry):
        registry, _ = setup_registry
        widget = registry.get_fulfillment_status_widget()
        assert widget is not None
        assert isinstance(widget, FulfillmentStatusWidgetImpl)

    def test_list_widgets(self, setup_registry):
        registry, _ = setup_registry
        widgets = registry.list_widgets()

        assert len(widgets) == 2
        widget_ids = [w["id"] for w in widgets]
        assert "commerce.order_table" in widget_ids
        assert "commerce.fulfillment_status" in widget_ids

        # Check structure
        for widget in widgets:
            assert "id" in widget
            assert "name" in widget
            assert "description" in widget
            assert "type" in widget
            assert "capabilities" in widget
            assert "required_permissions" in widget
