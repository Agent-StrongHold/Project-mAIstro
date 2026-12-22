"""Tests for commerce services."""

from __future__ import annotations

from uuid import uuid4

import pytest
from commerce.services.commerce import CommerceServiceImpl
from commerce.services.preflight import PreflightServiceImpl
from commerce.services.provider_registry import FulfillmentProviderRegistryImpl
from commerce.types import (
    CostBreakdown,
    CustomerRecord,
    Money,
    OrderRecord,
    OrderStatus,
    PreflightResult,
    ProductFormat,
    ShippingAddress,
)


class MockOrderStore:
    def __init__(self):
        self.orders = {}

    async def create_order(self, order, *, workspace_id):
        self.orders[order.id] = order
        return order

    async def get_order(self, order_id, *, workspace_id):
        # Scoped predicate, per the store-port contract: a row in another
        # workspace reads as absent.
        order = self.orders.get(order_id)
        if order is not None and order.workspace_id != workspace_id:
            return None
        return order

    async def update_order(self, order, *, workspace_id):
        self.orders[order.id] = order
        return order

    async def delete_order(self, order_id, *, workspace_id):
        if order_id in self.orders:
            del self.orders[order_id]
            return True
        return False

    async def list_orders(self, *, workspace_id, status=None, customer_id=None, limit=50, offset=0):
        return list(self.orders.values())[:limit]

    async def count_orders(self, *, workspace_id, status=None):
        return len(self.orders)

    async def get_orders_by_customer(self, customer_id, *, workspace_id, limit=50, offset=0):
        return [o for o in self.orders.values() if o.customer_id == customer_id][:limit]


class MockCustomerStore:
    def __init__(self):
        self.customers = {}

    async def create_customer(self, customer, *, workspace_id):
        self.customers[customer.id] = customer
        return customer

    async def get_customer(self, customer_id, *, workspace_id):
        return self.customers.get(customer_id)

    async def get_customer_by_email(self, email, *, workspace_id):
        for c in self.customers.values():
            if c.email == email:
                return c
        return None

    async def update_customer(self, customer, *, workspace_id):
        self.customers[customer.id] = customer
        return customer

    async def list_customers(self, *, workspace_id, limit=50, offset=0):
        return list(self.customers.values())[:limit]


class MockProductFormatStore:
    def __init__(self):
        self.formats = {}
        # Add a default format
        fmt = ProductFormat(
            id="test.format",
            name="Test Format",
            trim_size_in=(8.5, 11.0),
            bleed_size_in=(8.75, 11.25),
            min_pages=32,
            max_pages=800,
            binding="perfect",
            paper="60# White",
            cover_finish="Matte",
            interior_color="Full Color",
            print_quality="Standard",
            base_price_cents=200,
            per_page_price_cents=10,
        )
        self.formats[fmt.id] = fmt

    async def create_format(self, format):
        self.formats[format.id] = format
        return format

    async def get_format(self, format_id):
        return self.formats.get(format_id)

    async def update_format(self, format):
        self.formats[format.id] = format
        return format

    async def delete_format(self, format_id):
        if format_id in self.formats:
            del self.formats[format_id]
            return True
        return False

    async def list_formats(self, *, active_only=True):
        return list(self.formats.values())

    async def get_formats_by_binding(self, binding):
        return [f for f in self.formats.values() if f.binding == binding]


class MockArtifactStore:
    def __init__(self):
        self.artifacts = {}

    async def create_artifact(self, artifact, *, workspace_id):
        self.artifacts[artifact.id] = artifact
        return artifact

    async def get_artifact(self, artifact_id, *, workspace_id):
        return self.artifacts.get(artifact_id)

    async def update_artifact(self, artifact, *, workspace_id):
        self.artifacts[artifact.id] = artifact
        return artifact

    async def delete_artifact(self, artifact_id, *, workspace_id):
        if artifact_id in self.artifacts:
            del self.artifacts[artifact_id]
            return True
        return False

    async def list_artifacts_for_order(self, order_id, *, workspace_id):
        return [a for a in self.artifacts.values() if a.order_id == order_id]


class MockPreflightService:
    def __init__(self):
        self.results = {}

    async def preflight_interior(self, pdf_path, product_format_id, **kwargs):
        return PreflightResult(passed=True, page_count=32)

    async def preflight_cover(self, pdf_path, product_format_id, interior_page_count, **kwargs):
        return PreflightResult(passed=True, page_count=1)

    async def preflight_order(self, order, **kwargs):
        return PreflightResult(passed=True, page_count=32)


class MockFulfillmentProvider:
    def __init__(self, provider_type="test", configured=True):
        self.provider_type = provider_type
        self._configured = configured
        self.submitted_orders = []

    @property
    def is_configured(self):
        return self._configured

    @property
    def is_sandbox(self):
        return True

    async def estimate_cost(
        self, product_format_id, page_count, quantity=1, shipping_address=None, shipping_option=None
    ):
        return CostBreakdown.calculate(
            print_cost=Money.from_dollars(10.00),
            shipping_cost=Money.from_dollars(5.00),
        )

    async def get_shipping_options(self, product_format_id, shipping_address):
        from commerce.types import ShippingOption

        return [ShippingOption(id="STANDARD", name="Standard", description="Standard shipping")]

    async def submit_order(
        self, order, interior_pdf_url, cover_pdf_url, shipping_address, shipping_option, quantity=1
    ):
        self.submitted_orders.append(order.id)
        return {"id": f"job-{order.id}", "external_id": f"ext-{order.id}", "status": "SUBMITTED"}

    async def get_order_status(self, provider_job_id):
        return {"status": "PRODUCING", "job_id": provider_job_id}

    async def cancel_order(self, provider_job_id):
        return {"status": "CANCELED"}

    async def health_check(self):
        return self._configured


class TestFulfillmentProviderRegistry:
    def test_register_and_get(self):
        registry = FulfillmentProviderRegistryImpl()
        provider = MockFulfillmentProvider("test1")
        registry.register(provider)

        assert registry.get("test1") == provider
        assert registry.get("nonexistent") is None

    def test_list_providers(self):
        registry = FulfillmentProviderRegistryImpl()
        p1 = MockFulfillmentProvider("test1")
        p2 = MockFulfillmentProvider("test2")
        registry.register(p1)
        registry.register(p2)

        providers = registry.list_providers()
        assert len(providers) == 2

    def test_get_default(self):
        registry = FulfillmentProviderRegistryImpl()
        p1 = MockFulfillmentProvider("test1")
        p2 = MockFulfillmentProvider("test2")
        registry.register(p1)
        registry.register(p2)

        default = registry.get_default()
        assert default == p1  # First registered is default

    def test_set_default(self):
        registry = FulfillmentProviderRegistryImpl()
        p1 = MockFulfillmentProvider("test1")
        p2 = MockFulfillmentProvider("test2")
        registry.register(p1)
        registry.register(p2)

        registry.set_default("test2")
        assert registry.get_default() == p2

    def test_unregister(self):
        registry = FulfillmentProviderRegistryImpl()
        p1 = MockFulfillmentProvider("test1")
        registry.register(p1)

        assert registry.unregister("test1") is True
        assert registry.get("test1") is None
        assert registry.get_default() is None


class TestPreflightServiceImpl:
    @pytest.mark.asyncio
    async def test_preflight_interior_unknown_format(self):
        service = PreflightServiceImpl()
        result = await service.preflight_interior("/tmp/test.pdf", "UNKNOWN.FORMAT")
        assert result.passed is False
        assert any(i.code == "UNKNOWN_FORMAT" for i in result.issues)

    @pytest.mark.asyncio
    async def test_preflight_cover_unknown_format(self):
        service = PreflightServiceImpl()
        result = await service.preflight_cover("/tmp/test.pdf", "UNKNOWN.FORMAT", 32)
        assert result.passed is False
        assert any(i.code == "UNKNOWN_FORMAT" for i in result.issues)

    @pytest.mark.asyncio
    async def test_preflight_order_missing_interior(self):
        service = PreflightServiceImpl()
        order = OrderRecord(
            customer_id=uuid4(),
            workspace_id=uuid4(),
            product_format_id="test.format",
            status=OrderStatus.CONFIRMED.value,
            interior_pdf_url="",
            cover_pdf_url="http://example.com/cover.pdf",
        )
        result = await service.preflight_order(order)
        assert result.passed is False
        assert any(i.code == "MISSING_INTERIOR" for i in result.issues)

    @pytest.mark.asyncio
    async def test_preflight_order_missing_cover(self):
        service = PreflightServiceImpl()
        order = OrderRecord(
            customer_id=uuid4(),
            workspace_id=uuid4(),
            product_format_id="test.format",
            status=OrderStatus.CONFIRMED.value,
            interior_pdf_url="http://example.com/interior.pdf",
            cover_pdf_url="",
        )
        result = await service.preflight_order(order)
        assert result.passed is False
        assert any(i.code == "MISSING_COVER" for i in result.issues)


class TestCommerceServiceImpl:
    @pytest.fixture
    def setup_service(self):
        order_store = MockOrderStore()
        customer_store = MockCustomerStore()
        product_format_store = MockProductFormatStore()
        preflight_service = MockPreflightService()
        fulfillment_registry = FulfillmentProviderRegistryImpl()

        provider = MockFulfillmentProvider("lulu")
        fulfillment_registry.register(provider)

        service = CommerceServiceImpl(
            order_store=order_store,
            customer_store=customer_store,
            product_format_store=product_format_store,
            preflight_service=preflight_service,
            fulfillment_registry=fulfillment_registry,
        )
        return service, order_store, customer_store, provider

    @pytest.mark.asyncio
    async def test_create_order(self, setup_service):
        service, _order_store, customer_store, _ = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        # Create customer first
        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        order = await service.create_order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            product_format_id="test.format",
            variables={"title": "Test Book"},
        )

        assert order.workspace_id == workspace_id
        assert order.customer_id == customer_id
        assert order.product_format_id == "test.format"
        assert order.status == OrderStatus.PENDING.value
        assert order.variables == {"title": "Test Book"}

    @pytest.mark.asyncio
    async def test_create_order_customer_not_found(self, setup_service):
        service, _, _, _ = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        with pytest.raises(Exception) as exc_info:
            await service.create_order(
                workspace_id=workspace_id,
                customer_id=customer_id,
                product_format_id="test.format",
            )
        assert "CustomerNotFoundError" in str(exc_info.type)

    @pytest.mark.asyncio
    async def test_create_order_format_not_found(self, setup_service):
        service, _, customer_store, _ = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        with pytest.raises(Exception) as exc_info:
            await service.create_order(
                workspace_id=workspace_id,
                customer_id=customer_id,
                product_format_id="nonexistent.format",
            )
        assert "ProductFormatNotFoundError" in str(exc_info.type)

    @pytest.mark.asyncio
    async def test_confirm_order(self, setup_service):
        service, _order_store, customer_store, _ = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        order = await service.create_order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            product_format_id="test.format",
        )

        confirmed = await service.confirm_order(order.id, workspace_id=workspace_id)
        assert confirmed.status == OrderStatus.CONFIRMED.value
        assert confirmed.confirmed_at is not None

    @pytest.mark.asyncio
    async def test_confirm_order_invalid_transition(self, setup_service):
        service, order_store, customer_store, _ = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        order = await service.create_order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            product_format_id="test.format",
        )

        # Manually set to a status that can't transition to CONFIRMED
        order.status = OrderStatus.SHIPPED.value
        await order_store.update_order(order, workspace_id=workspace_id)

        with pytest.raises(Exception) as exc_info:
            await service.confirm_order(order.id, workspace_id=workspace_id)
        assert "OrderStatusTransitionError" in str(exc_info.type)

    @pytest.mark.asyncio
    async def test_run_preflight(self, setup_service):
        service, order_store, customer_store, _ = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        order = await service.create_order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            product_format_id="test.format",
        )

        # Confirm first
        order = await service.confirm_order(order.id, workspace_id=workspace_id)

        # Run preflight
        result = await service.run_preflight(order.id, workspace_id=workspace_id)

        assert result.passed is True
        # Order should transition to SUBMITTING on success
        updated = await order_store.get_order(order.id, workspace_id=workspace_id)
        assert updated.status == OrderStatus.SUBMITTING.value

    @pytest.mark.asyncio
    async def test_submit_to_fulfillment(self, setup_service):
        service, order_store, customer_store, provider = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        order = await service.create_order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            product_format_id="test.format",
        )

        order = await service.confirm_order(order.id, workspace_id=workspace_id)
        order.interior_pdf_url = "http://example.com/interior.pdf"
        order.cover_pdf_url = "http://example.com/cover.pdf"
        await order_store.update_order(order, workspace_id=workspace_id)

        await service.run_preflight(order.id, workspace_id=workspace_id)
        order = await order_store.get_order(order.id, workspace_id=workspace_id)

        shipping_address = ShippingAddress(
            name="Test",
            street1="123 Main St",
            city="San Francisco",
            state_code="CA",
            postcode="94102",
            country_code="US",
        )

        submitted = await service.submit_to_fulfillment(
            order.id,
            workspace_id=workspace_id,
            shipping_address=shipping_address,
            shipping_option="STANDARD",
        )

        assert submitted.status == OrderStatus.SUBMITTED.value
        assert submitted.provider_job_id.startswith("job-")
        assert len(provider.submitted_orders) == 1

    @pytest.mark.asyncio
    async def test_estimate_order_cost(self, setup_service):
        service, _, _, _ = setup_service

        cost = await service.estimate_order_cost(
            product_format_id="test.format",
            page_count=100,
            quantity=1,
        )

        assert isinstance(cost, CostBreakdown)
        assert cost.total.amount_cents > 0

    @pytest.mark.asyncio
    async def test_cancel_order(self, setup_service):
        service, _order_store, customer_store, _provider = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        order = await service.create_order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            product_format_id="test.format",
        )

        order = await service.confirm_order(order.id, workspace_id=workspace_id)

        cancelled = await service.cancel_order(order.id, workspace_id=workspace_id)
        assert cancelled.status == OrderStatus.CANCELLED.value

    @pytest.mark.asyncio
    async def test_cancel_order_invalid_state(self, setup_service):
        service, order_store, customer_store, _ = setup_service
        workspace_id = uuid4()
        customer_id = uuid4()

        customer = CustomerRecord(id=customer_id, email="test@example.com", name="Test")
        await customer_store.create_customer(customer, workspace_id=workspace_id)

        order = await service.create_order(
            workspace_id=workspace_id,
            customer_id=customer_id,
            product_format_id="test.format",
        )

        # Set to FULFILLED (can't cancel)
        order.status = OrderStatus.FULFILLED.value
        await order_store.update_order(order, workspace_id=workspace_id)

        with pytest.raises(Exception) as exc_info:
            await service.cancel_order(order.id, workspace_id=workspace_id)
        assert "OrderStatusTransitionError" in str(exc_info.type)


def _write_pdf(path, pages, width_pt=558.0, height_pt=558.0):
    """A real (blank) PDF via pypdf, sized in points."""
    from pypdf import PdfWriter

    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width_pt, height=height_pt)
    with open(path, "wb") as fh:
        writer.write(fh)
    return path


class TestOrderStoreWorkspaceScoping:
    """The governed-action half: another workspace's rows read as absent."""

    @pytest.mark.asyncio
    async def test_get_order_scoped_to_workspace(self):
        order_store = MockOrderStore()
        ws_a, ws_b = uuid4(), uuid4()
        order = OrderRecord(workspace_id=ws_a)
        await order_store.create_order(order, workspace_id=ws_a)

        assert await order_store.get_order(order.id, workspace_id=ws_a) is order
        assert await order_store.get_order(order.id, workspace_id=ws_b) is None

    @pytest.mark.asyncio
    async def test_submit_from_other_workspace_denied(self):
        order_store = MockOrderStore()
        customer_store = MockCustomerStore()
        service = CommerceServiceImpl(
            order_store=order_store,
            customer_store=customer_store,
            product_format_store=MockProductFormatStore(),
            preflight_service=MockPreflightService(),
            fulfillment_registry=FulfillmentProviderRegistryImpl(),
        )
        ws_a, ws_b = uuid4(), uuid4()
        customer = CustomerRecord(email="a@b.c", name="A")
        await customer_store.create_customer(customer, workspace_id=ws_a)
        order = await service.create_order(
            workspace_id=ws_a, customer_id=customer.id, product_format_id="test.format"
        )

        address = ShippingAddress(name="X", street1="1 St", city="SF", postcode="94102")
        with pytest.raises(Exception) as exc_info:
            await service.submit_to_fulfillment(
                order.id, workspace_id=ws_b, shipping_address=address, shipping_option="GROUND_HD"
            )
        assert "OrderNotFoundError" in str(exc_info.type)


class TestPreflightOrderHonesty:
    """The order-level gate validates real files and refuses what it cannot."""

    @pytest.fixture
    def service(self, tmp_path):
        return PreflightServiceImpl(
            format_store=MockProductFormatStore(), preflight_root=str(tmp_path)
        )

    @pytest.mark.asyncio
    async def test_local_artifacts_validated_against_format(self, service, tmp_path):
        interior = _write_pdf(str(tmp_path / "interior.pdf"), pages=32)
        cover = _write_pdf(str(tmp_path / "cover.pdf"), pages=1)
        order = OrderRecord(
            customer_id=uuid4(),
            workspace_id=uuid4(),
            product_format_id="test.format",
            interior_pdf_url=interior,
            cover_pdf_url=cover,
        )
        result = await service.preflight_order(order)
        assert result.passed is True
        assert result.page_count == 32

    @pytest.mark.asyncio
    async def test_local_artifacts_failing_page_count_refused(self, service, tmp_path):
        interior = _write_pdf(str(tmp_path / "interior.pdf"), pages=10)
        cover = _write_pdf(str(tmp_path / "cover.pdf"), pages=1)
        order = OrderRecord(
            customer_id=uuid4(),
            workspace_id=uuid4(),
            product_format_id="test.format",
            interior_pdf_url=interior,
            cover_pdf_url=cover,
        )
        result = await service.preflight_order(order)
        assert result.passed is False
        # Generic (non-catalog) formats report via the format-store constraint
        # check: the same honest refusal, with the generic code.
        assert any(i.code == "PAGE_COUNT_INVALID" for i in result.issues)

    @pytest.mark.asyncio
    async def test_remote_urls_refused_not_waved_through(self, service):
        """The hollow pass is gone: remote URLs are an ERROR, not a warning-pass."""
        order = OrderRecord(
            customer_id=uuid4(),
            workspace_id=uuid4(),
            product_format_id="test.format",
            interior_pdf_url="https://cdn.example.com/interior.pdf",
            cover_pdf_url="https://cdn.example.com/cover.pdf",
        )
        result = await service.preflight_order(order)
        assert result.passed is False
        codes = [i.code for i in result.errors]
        assert "ARTIFACT_NOT_LOCAL" in codes

        from commerce.types import PreflightFailedError

        with pytest.raises(PreflightFailedError):
            await service.preflight_order(order, refuse_honestly=True)

    @pytest.mark.asyncio
    async def test_paths_outside_root_refused(self, tmp_path):
        outside = _write_pdf(str(tmp_path / "outside.pdf"), pages=32)
        # A service rooted at a subdirectory refuses artifacts above it.
        service_rooted = PreflightServiceImpl(
            format_store=MockProductFormatStore(), preflight_root=str(tmp_path / "allowed")
        )
        order = OrderRecord(
            customer_id=uuid4(),
            workspace_id=uuid4(),
            product_format_id="test.format",
            interior_pdf_url=outside,
            cover_pdf_url=outside,
        )
        result = await service_rooted.preflight_order(order)
        assert result.passed is False
        assert any(i.code == "PATH_OUTSIDE_ROOT" for i in result.issues)

    @pytest.mark.asyncio
    async def test_unknown_format_refused(self, service, tmp_path):
        interior = _write_pdf(str(tmp_path / "interior.pdf"), pages=32)
        cover = _write_pdf(str(tmp_path / "cover.pdf"), pages=1)
        order = OrderRecord(
            customer_id=uuid4(),
            workspace_id=uuid4(),
            product_format_id="not.known.format",
            interior_pdf_url=interior,
            cover_pdf_url=cover,
        )
        result = await service.preflight_order(order)
        assert result.passed is False
        assert any(i.code == "UNKNOWN_FORMAT" for i in result.issues)

    @pytest.mark.asyncio
    async def test_preflight_interior_threaded_root(self, tmp_path):
        """The public interior/cover methods honor the root override."""
        from pypdf import PdfWriter

        writer = PdfWriter()
        for _ in range(32):
            writer.add_blank_page(width=558, height=558)
        interior = tmp_path / "interior.pdf"
        with open(interior, "wb") as fh:
            writer.write(fh)

        service = PreflightServiceImpl(format_store=MockProductFormatStore())
        result = await service.preflight_interior(str(interior), "test.format", root=str(tmp_path))
        assert result.passed is True
        assert result.page_count == 32
