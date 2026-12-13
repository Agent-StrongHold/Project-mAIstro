"""Lulu fulfillment provider implementation."""

from __future__ import annotations

import logging
import os
from typing import Any

from commerce.types import (
    CostBreakdown,
    FulfillmentProviderError,
    Money,
    OrderRecord,
    PreflightResult,
    ProductFormat,
    ShippingAddress,
    ShippingOption,
    validate_shipping_address,
)

from .client import LuluClient
from .constants import (
    DEFAULT_PACKAGE,
    SHIPPING_LEVELS,
    get_format,
)

logger = logging.getLogger("commerce.providers.lulu.provider")


class LuluFulfillmentProvider:
    """Lulu print-on-demand fulfillment provider.

    Sandbox by default. Reads credentials from environment variables
    or via the SecretBackend protocol.
    """

    def __init__(
        self,
        client_key: str | None = None,
        client_secret: str | None = None,
        contact_email: str | None = None,
        sandbox: bool | None = None,
    ):
        # Resolve credentials: explicit args > env vars > secret backend (future)
        self._client_key = client_key or os.environ.get("LULU_CLIENT_KEY", "")
        self._client_secret = client_secret or os.environ.get("LULU_CLIENT_SECRET", "")
        self._contact_email = contact_email or os.environ.get("LULU_CONTACT_EMAIL", "")

        # Sandbox default: true unless explicitly set to false
        if sandbox is None:
            sandbox_env = os.environ.get("LULU_SANDBOX", "true").lower()
            self._sandbox = sandbox_env != "false"
        else:
            self._sandbox = sandbox

        self._client: LuluClient | None = None
        if self._client_key and self._client_secret:
            self._client = LuluClient(
                self._client_key,
                self._client_secret,
                contact_email=self._contact_email,
                sandbox=self._sandbox,
            )

    @property
    def provider_type(self) -> str:
        return "lulu"

    @property
    def is_sandbox(self) -> bool:
        return self._sandbox

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    def _require_client(self) -> LuluClient:
        if not self._client:
            raise RuntimeError("Lulu API not configured (set LULU_CLIENT_KEY + LULU_CLIENT_SECRET)")
        return self._client

    async def close(self) -> None:
        if self._client:
            await self._client.close()
            self._client = None

    # ── Cost Estimation ──

    async def estimate_cost(
        self,
        product_format_id: str,
        page_count: int,
        quantity: int = 1,
        shipping_address: ShippingAddress | None = None,
        shipping_option: str | None = None,
    ) -> CostBreakdown:
        fmt = get_format(product_format_id)
        if not fmt:
            raise ValueError(f"Unknown product format: {product_format_id}")

        # Estimate print cost
        print_cost = fmt.estimate_print_cost(page_count, quantity)

        # Estimate shipping if address provided
        shipping_cost = ShippingCostCalculator.estimate_shipping(
            fmt=fmt,
            quantity=quantity,
            shipping_address=shipping_address,
            shipping_option=shipping_option,
            sandbox=self._sandbox,
        )

        return CostBreakdown.calculate(
            print_cost=print_cost,
            shipping_cost=shipping_cost,
        )

    async def get_shipping_options(
        self,
        product_format_id: str,
        shipping_address: ShippingAddress,
    ) -> list[ShippingOption]:
        fmt = get_format(product_format_id)
        if not fmt:
            raise ValueError(f"Unknown product format: {product_format_id}")

        if not self.is_configured:
            # Return static options when not configured
            return [ShippingOption(id=k, name=v, description=v) for k, v in SHIPPING_LEVELS.items()]

        try:
            client = self._require_client()
            result = await client.get_shipping_cost(
                pod_package_id=fmt.id,
                quantity=1,
                country_code=shipping_address.country_code,
                state_code=shipping_address.state_code,
                postcode=shipping_address.postcode,
            )
            # Parse Lulu response into ShippingOption list
            options = []
            for option in result.get("results", []):
                options.append(
                    ShippingOption(
                        id=option.get("id", ""),
                        name=option.get("name", ""),
                        description=option.get("description", ""),
                        estimated_days=option.get("estimated_transit_days"),
                    )
                )
            return options or [
                ShippingOption(id=k, name=v, description=v) for k, v in SHIPPING_LEVELS.items()
            ]
        except Exception as e:
            logger.warning("Failed to fetch shipping options from Lulu: %s", e)
            return [ShippingOption(id=k, name=v, description=v) for k, v in SHIPPING_LEVELS.items()]

    # ── Order Submission ──

    async def submit_order(
        self,
        order: OrderRecord,
        interior_pdf_url: str,
        cover_pdf_url: str,
        shipping_address: ShippingAddress,
        shipping_option: str,
        quantity: int = 1,
    ) -> dict[str, Any]:
        # Refuse honestly before any provider call: an address Lulu would
        # reject must fail here, with the reasons, not after a print job was
        # created (#2864 preflight contract).
        address_errors = validate_shipping_address(shipping_address)
        if address_errors:
            raise FulfillmentProviderError("Invalid shipping address: " + "; ".join(address_errors))

        client = self._require_client()

        # Validate preflight before submission
        if not order.interior_pdf_url and not interior_pdf_url:
            raise ValueError("Interior PDF URL required")
        if not order.cover_pdf_url and not cover_pdf_url:
            raise ValueError("Cover PDF URL required")

        # Use order's product format or default
        product_format_id = order.product_format_id or DEFAULT_PACKAGE
        fmt = get_format(product_format_id)
        if not fmt:
            raise ValueError(f"Unknown product format: {product_format_id}")

        # Generate external ID for idempotency
        external_id = f"order-{order.id}"

        try:
            result = await client.create_print_job(
                interior_url=interior_pdf_url or order.interior_pdf_url,
                cover_url=cover_pdf_url or order.cover_pdf_url,
                title=order.variables.get("title", f"Order {order.id}"),
                shipping_address=shipping_address.to_dict(),
                quantity=quantity,
                pod_package_id=product_format_id,
                shipping_level=shipping_option,
                external_id=external_id,
            )
            logger.info("Submitted order %s to Lulu: job %s", order.id, result.get("id"))
            return result
        except Exception as e:
            logger.error("Failed to submit order %s to Lulu: %s", order.id, e)
            raise

    # ── Status & Tracking ──

    async def get_order_status(self, provider_job_id: str) -> dict[str, Any]:
        client = self._require_client()
        return await client.get_job_status(provider_job_id)

    async def cancel_order(self, provider_job_id: str) -> dict[str, Any]:
        client = self._require_client()
        return await client.cancel_print_job(provider_job_id)

    # ── Health Check ──

    async def health_check(self) -> bool:
        if not self._client:
            return False
        return await self._client.health_check()

    # ── Preflight (delegates to preflight module) ──

    def preflight_interior(
        self,
        pdf_path: str,
        product_format_id: str,
        expected_page_count: int | None = None,
        allow_extra_blank: bool = True,
    ) -> PreflightResult:
        from .preflight import preflight_interior as _preflight_interior

        return _preflight_interior(
            pdf_path=pdf_path,
            pod_package_id=product_format_id,
            expected_page_count=expected_page_count,
            allow_extra_blank=allow_extra_blank,
        )

    def preflight_cover(
        self,
        pdf_path: str,
        product_format_id: str,
        interior_page_count: int,
    ) -> PreflightResult:
        from .preflight import preflight_cover as _preflight_cover

        return _preflight_cover(
            pdf_path=pdf_path,
            pod_package_id=product_format_id,
            page_count=interior_page_count,
        )


class ShippingCostCalculator:
    """Shipping cost estimation utilities."""

    @staticmethod
    def estimate_shipping(
        fmt: ProductFormat,
        quantity: int,
        shipping_address: ShippingAddress | None,
        shipping_option: str | None,
        sandbox: bool,
    ) -> Money:
        """Estimate shipping cost. Returns a Money object."""
        # Simple estimation based on weight and destination
        # In production, this would call the provider's shipping API
        base_shipping_cents = 499  # $4.99 base
        per_item_cents = 199  # $1.99 per additional item
        international_multiplier = (
            2.5 if (shipping_address and shipping_address.country_code != "US") else 1.0
        )

        shipping_cents = int(
            (base_shipping_cents + (quantity - 1) * per_item_cents) * international_multiplier
        )
        return Money(amount_cents=shipping_cents, currency="USD")
