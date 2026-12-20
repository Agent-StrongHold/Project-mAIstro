"""Tests for Lulu fulfillment provider."""

from __future__ import annotations

import pytest
from commerce.providers.lulu.constants import (
    DEFAULT_PACKAGE,
    PICTURE_BOOK_FORMATS,
    get_format,
    list_formats,
    resolve_format_id,
)
from commerce.providers.lulu.preflight import (
    PreflightResult,
    preflight_cover,
    preflight_interior,
)
from commerce.types import ProductFormat


class TestLuluConstants:
    def test_default_package_exists(self):
        assert DEFAULT_PACKAGE in PICTURE_BOOK_FORMATS

    def test_list_formats(self):
        formats = list_formats()
        assert len(formats) > 0
        assert all(isinstance(f, ProductFormat) for f in formats)

    def test_get_format_valid(self):
        fmt = get_format(DEFAULT_PACKAGE)
        assert fmt is not None
        assert fmt.id == DEFAULT_PACKAGE

    def test_get_format_invalid(self):
        fmt = get_format("INVALID.FORMAT")
        assert fmt is None

    def test_resolve_legacy_format(self):
        legacy = "0850X0850FCSTDPB060UW444GXX"
        resolved = resolve_format_id(legacy)
        assert resolved == "0850X0850.FC.STD.PB.060UW444.MXX"
        fmt = get_format(legacy)
        assert fmt is not None
        assert fmt.id == "0850X0850.FC.STD.PB.060UW444.MXX"

    def test_resolve_unknown_format(self):
        resolved = resolve_format_id("UNKNOWN.FORMAT")
        assert resolved == "UNKNOWN.FORMAT"

    def test_format_properties(self):
        fmt = get_format(DEFAULT_PACKAGE)
        assert fmt.base_price.amount_cents == 207
        assert fmt.per_page_price.amount_cents == 5


class TestLuluPreflight:
    """Tests for preflight validation (using mocked PDFs)."""

    def test_preflight_interior_unknown_package(self):
        # Use a path that exists so we get past the file check
        import tempfile

        from pypdf import PdfWriter

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)
            writer.write(f)
            pdf_path = f.name
        try:
            result = preflight_interior(pdf_path, "UNKNOWN.PACKAGE")
            assert result.passed is False
            assert any(i.code == "UNKNOWN_PACKAGE" for i in result.errors)
        finally:
            import os

            os.unlink(pdf_path)

    def test_preflight_cover_unknown_package(self):
        # Use a path that exists so we get past the file check
        import tempfile

        from pypdf import PdfWriter

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)
            writer.write(f)
            pdf_path = f.name
        try:
            result = preflight_cover(pdf_path, "UNKNOWN.PACKAGE", 32)
            assert result.passed is False
            assert any(i.code == "UNKNOWN_PACKAGE" for i in result.errors)
        finally:
            import os

            os.unlink(pdf_path)

    def test_preflight_cover_wrong_page_count(self):
        # Create a mock PDF with 2 pages
        import tempfile

        from pypdf import PdfWriter

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)  # Page 1
            writer.add_blank_page(width=612, height=792)  # Page 2
            writer.write(f)
            pdf_path = f.name

        try:
            result = preflight_cover(pdf_path, DEFAULT_PACKAGE, 32)
            assert result.passed is False
            assert any(i.code == "COVER_PAGE_COUNT" for i in result.errors)
        finally:
            import os

            os.unlink(pdf_path)

    def test_preflight_path_containment(self):
        # Test that paths outside PREFLIGHT_ROOT are rejected
        result = preflight_interior("/etc/passwd", DEFAULT_PACKAGE)
        assert result.passed is False
        assert any(i.code == "PATH_OUTSIDE_ROOT" for i in result.errors)


class TestLuluClient:
    """Tests for LuluClient (unit tests with mocked HTTP)."""

    @pytest.mark.asyncio
    async def test_estimate_print_cost_static(self):
        from commerce.providers.lulu.client import LuluClient

        result = LuluClient.estimate_print_cost(
            pod_package_id=DEFAULT_PACKAGE,
            page_count=100,
            quantity=2,
        )
        assert result["pod_package_id"] == DEFAULT_PACKAGE
        assert result["page_count"] == 100
        assert result["quantity"] == 2
        assert "unit_cost" in result
        assert "total_print_cost" in result

    @pytest.mark.asyncio
    async def test_estimate_print_cost_invalid_package(self):
        from commerce.providers.lulu.client import LuluClient, LuluError

        with pytest.raises(LuluError, match="Unknown package ID"):
            LuluClient.estimate_print_cost("INVALID", 100)

    @pytest.mark.asyncio
    async def test_estimate_print_cost_page_count_out_of_range(self):
        from commerce.providers.lulu.client import LuluClient, LuluError

        fmt = PICTURE_BOOK_FORMATS[DEFAULT_PACKAGE]
        with pytest.raises(LuluError, match="out of range"):
            LuluClient.estimate_print_cost(DEFAULT_PACKAGE, fmt.min_pages - 1)

    @pytest.mark.asyncio
    async def test_spine_width_calculation(self):
        from commerce.providers.lulu.client import LuluClient

        # 32 pages -> (32/444) + 0.06 = 0.132 inches
        width = LuluClient.spine_width_inches(32)
        assert abs(width - 0.13) < 0.01

        # 100 pages -> (100/444) + 0.06 = 0.285 inches
        width = LuluClient.spine_width_inches(100)
        assert abs(width - 0.29) < 0.01


class TestLuluFulfillmentProvider:
    """Tests for LuluFulfillmentProvider."""

    def test_provider_type(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider()
        assert provider.provider_type == "lulu"

    def test_is_sandbox_default(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider()
        assert provider.is_sandbox is True

    def test_is_sandbox_explicit_false(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider(sandbox=False)
        assert provider.is_sandbox is False

    def test_is_configured_without_credentials(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider()
        assert provider.is_configured is False

    @pytest.mark.asyncio
    async def test_estimate_cost_no_credentials(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider
        from commerce.types import Money

        provider = LuluFulfillmentProvider()
        get_format(DEFAULT_PACKAGE)

        cost = await provider.estimate_cost(
            product_format_id=DEFAULT_PACKAGE,
            page_count=100,
            quantity=1,
        )

        # Should return a cost breakdown with print + estimated shipping
        assert isinstance(cost.print_cost, Money)
        assert isinstance(cost.shipping_cost, Money)
        assert cost.total.amount_cents > 0

    @pytest.mark.asyncio
    async def test_get_shipping_options_no_credentials(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider
        from commerce.types import ShippingAddress

        provider = LuluFulfillmentProvider()
        addr = ShippingAddress(
            name="Test",
            street1="123 Main St",
            city="San Francisco",
            state_code="CA",
            postcode="94102",
            country_code="US",
        )

        options = await provider.get_shipping_options(DEFAULT_PACKAGE, addr)
        assert len(options) > 0
        assert all(hasattr(o, "id") and hasattr(o, "name") for o in options)

    @pytest.mark.asyncio
    async def test_health_check_no_credentials(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider()
        healthy = await provider.health_check()
        assert healthy is False


class TestSubmitOrderAddressValidation:
    """submit_order refuses invalid addresses honestly, before any provider call."""

    def _order(self):
        from commerce.types import OrderRecord

        return OrderRecord(
            customer_id="c0000000-0000-0000-0000-000000000001",
            workspace_id="w0000000-0000-0000-0000-000000000002",
            product_format_id=DEFAULT_PACKAGE,
            status="CONFIRMED",
        )

    @pytest.mark.asyncio
    async def test_invalid_address_refuses_before_credentials(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider
        from commerce.types import FulfillmentProviderError, ShippingAddress

        provider = LuluFulfillmentProvider()  # unconfigured: refusal must not need credentials
        address = ShippingAddress(name="", street1="", city="", postcode="", country_code="US")
        with pytest.raises(FulfillmentProviderError) as exc_info:
            await provider.submit_order(
                order=self._order(),
                interior_pdf_url="https://example.com/interior.pdf",
                cover_pdf_url="https://example.com/cover.pdf",
                shipping_address=address,
                shipping_option="GROUND_HD",
            )
        message = str(exc_info.value)
        assert "name is required" in message
        assert "street1 is required" in message
        assert "city is required" in message
        assert "postcode is required" in message

    @pytest.mark.asyncio
    async def test_valid_address_on_unconfigured_provider_raises_configuration_error(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider
        from commerce.types import ShippingAddress

        provider = LuluFulfillmentProvider()
        address = ShippingAddress(
            name="Jane Doe",
            street1="1 Main St",
            city="San Francisco",
            postcode="94102",
            country_code="US",
        )
        # A valid address passes the honest-refusal gate; the (unconfigured)
        # provider then fails for the documented credential reason instead.
        with pytest.raises(RuntimeError, match="not configured"):
            await provider.submit_order(
                order=self._order(),
                interior_pdf_url="https://example.com/interior.pdf",
                cover_pdf_url="https://example.com/cover.pdf",
                shipping_address=address,
                shipping_option="GROUND_HD",
            )


class TestPreflightResult:
    def test_preflight_result_properties(self):
        result = PreflightResult(
            passed=True,
            issues=[],
            page_count=32,
            page_width_pt=540.0,
            page_height_pt=720.0,
        )
        assert result.passed is True
        assert result.errors == []
        assert result.warnings == []
        assert result.page_count == 32

    def test_preflight_result_with_errors(self):
        from commerce.types import PreflightIssue, PreflightSeverity

        result = PreflightResult(
            passed=False,
            issues=[
                PreflightIssue(severity=PreflightSeverity.ERROR, code="E1", message="Error"),
                PreflightIssue(severity=PreflightSeverity.WARNING, code="W1", message="Warning"),
            ],
        )
        assert result.passed is False
        assert len(result.errors) == 1
        assert len(result.warnings) == 1
        assert result.errors[0].code == "E1"
        assert result.warnings[0].code == "W1"


class StubSecretBackend:
    """A fake SecretBackend: resolves refs it knows, raises for the rest."""

    def __init__(self, secrets):
        self.secrets = secrets

    async def get_secret(self, ref):
        if ref not in self.secrets:
            raise LookupError(f"no secret for {ref}")
        from maistro.protocols.secrets import SecretResult

        return SecretResult(value=self.secrets[ref], version="1")


class StubUploadClient:
    """Records uploads at the HTTP boundary."""

    def __init__(self):
        self.uploads = []

    async def upload_file(self, file_bytes, filename, content_type="application/pdf"):
        self.uploads.append((filename, len(file_bytes)))
        return {"url": f"https://api.sandbox.lulu.com/files/{filename}"}


class StubCostClient:
    """Returns a documented-shaped cost-calculation response."""

    async def calculate_cost(self, line_items, shipping_address, shipping_option="GROUND_HD"):
        return {
            "total_cost_excluding_shipping": {"amount": "10.00", "currency": "USD"},
            "total_cost_including_shipping": {"amount": "15.50", "currency": "USD"},
        }


class TestSecretBackendCredentialResolution:
    """Credentials resolve through the injected SecretBackend, never literals."""

    @pytest.mark.asyncio
    async def test_backend_resolution_builds_client(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider(
            secret_backend=StubSecretBackend(
                {
                    "k8s/commerce/lulu/client_key": "key-123",
                    "k8s/commerce/lulu/client_secret": "secret-456",
                }
            ),
            secret_refs={
                "client_key": "k8s/commerce/lulu/client_key",
                "client_secret": "k8s/commerce/lulu/client_secret",
            },
        )
        # The service admission check must recognize wired refs before the
        # invocation resolves secret material.
        assert provider.is_configured is True

        client = await provider._ensure_client()
        assert provider.is_configured is True
        assert client.client_key == "key-123"
        assert client.client_secret == "secret-456"

    @pytest.mark.asyncio
    async def test_backend_missing_secret_refuses(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider(
            secret_backend=StubSecretBackend({}),
            secret_refs={"client_key": "k8s/commerce/lulu/client_key"},
        )
        with pytest.raises(LookupError):
            await provider._ensure_client()
        assert provider.is_configured is False

    @pytest.mark.asyncio
    async def test_explicit_args_win_over_backend(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider(
            client_key="explicit",
            client_secret="explicit-secret",
            secret_backend=StubSecretBackend({"ref": "from-backend"}),
            secret_refs={"client_key": "ref"},
        )
        # Already configured from explicit args: the backend is never consulted.
        client = await provider._ensure_client()
        assert client.client_key == "explicit"


class TestUploadArtifact:
    @pytest.mark.asyncio
    async def test_upload_returns_provider_url(self, tmp_path):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        artifact = tmp_path / "interior.pdf"
        artifact.write_bytes(b"%PDF-fake")
        provider = LuluFulfillmentProvider(upload_root=str(tmp_path))
        stub = StubUploadClient()
        provider._client = stub

        url = await provider.upload_artifact(artifact)
        assert url == "https://api.sandbox.lulu.com/files/interior.pdf"
        assert stub.uploads == [("interior.pdf", len(b"%PDF-fake"))]

    @pytest.mark.asyncio
    async def test_upload_refuses_paths_outside_root(self, tmp_path):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider(upload_root=str(tmp_path / "uploads"))
        outside = tmp_path / "outside.pdf"
        outside.write_bytes(b"%PDF-fake")
        with pytest.raises(ValueError, match="upload root"):
            await provider.upload_artifact(outside)


class TestHostFormatStoreEstimate:
    @pytest.mark.asyncio
    async def test_estimate_prices_host_stored_format(self):
        """A format outside the Lulu catalog is still estimable via the host store."""
        from commerce.providers.lulu.provider import LuluFulfillmentProvider
        from commerce.types import CostBreakdown, ProductFormat

        class OneFormatStore:
            def __init__(self, fmt):
                self.fmt = fmt

            async def get_format(self, format_id):
                return self.fmt if format_id == self.fmt.id else None

        fmt = ProductFormat(
            id="POSTER.SQUARE",
            name="poster",
            trim_size_in=(12.0, 12.0),
            bleed_size_in=(12.25, 12.25),
            min_pages=1,
            max_pages=4,
            binding="saddle_stitch",
            paper="gloss",
            cover_finish="gloss",
            interior_color="bw",
            print_quality="standard",
            base_price_cents=500,
            per_page_price_cents=10,
        )
        provider = LuluFulfillmentProvider(format_store=OneFormatStore(fmt))
        cost = await provider.estimate_cost("POSTER.SQUARE", 2, quantity=1)
        assert isinstance(cost, CostBreakdown)
        assert cost.print_cost.amount_cents == 520

    @pytest.mark.asyncio
    async def test_estimate_unknown_format_everywhere_refuses(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider(format_store=None)
        with pytest.raises(ValueError, match="Unknown product format"):
            await provider.estimate_cost("NOPE.NOPE", 1)


class TestRemoteCostQuote:
    @pytest.mark.asyncio
    async def test_remote_cost_parses_totals(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider()
        provider._client = StubCostClient()
        cost = await provider.estimate_cost(DEFAULT_PACKAGE, 32, remote=True)
        assert cost.print_cost.amount_cents == 1000
        assert cost.shipping_cost.amount_cents == 550
        assert cost.total.amount_cents == 1550

    @pytest.mark.asyncio
    async def test_remote_cost_requires_client(self):
        from commerce.providers.lulu.provider import LuluFulfillmentProvider

        provider = LuluFulfillmentProvider()
        with pytest.raises(RuntimeError, match="not configured"):
            await provider.estimate_cost(DEFAULT_PACKAGE, 32, remote=True)
