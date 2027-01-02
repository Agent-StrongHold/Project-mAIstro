"""Lulu fulfillment provider implementation."""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from commerce.protocols import ProductFormatStore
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

from maistro.protocols.secrets import SecretBackend

from .client import LuluClient, LuluError
from .constants import (
    DEFAULT_PACKAGE,
    SHIPPING_LEVELS,
    get_format,
)
from .preflight import contained_pdf_path

logger = logging.getLogger("commerce.providers.lulu.provider")


def _cost_money(data: dict[str, Any], key: str) -> Money:
    """Parse a Lulu cost object (`{"amount": "5.55", "currency": "USD"}`)."""
    entry = data.get(key)
    if not isinstance(entry, dict) or "amount" not in entry:
        raise FulfillmentProviderError(f"Cost response missing {key}")
    try:
        cents = int((Decimal(str(entry["amount"])) * 100).quantize(Decimal("1")))
    except InvalidOperation as exc:
        raise FulfillmentProviderError(f"Cost response {key} amount unparsable") from exc
    return Money(cents, str(entry.get("currency", "USD")))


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
        secret_backend: SecretBackend | None = None,
        secret_refs: Mapping[str, str] | None = None,
        upload_root: str | None = None,
        format_store: ProductFormatStore | None = None,
    ):
        # Resolve credentials: explicit args > secret backend > env vars. The
        # backend resolves lazily on first use (its API is async); refs come
        # from the host's DI layer, never from config literals.
        self._client_key = client_key or os.environ.get("LULU_CLIENT_KEY", "")
        self._client_secret = client_secret or os.environ.get("LULU_CLIENT_SECRET", "")
        self._contact_email = contact_email or os.environ.get("LULU_CONTACT_EMAIL", "")
        self._secret_backend = secret_backend
        self._secret_refs: dict[str, str] = dict(secret_refs or {})
        # Hosts may extend the catalog the provider prices against: a format
        # outside the Lulu SKU table but present in the host's store is still
        # estimable (print cost is format-driven, not provider-specific).
        self._format_store = format_store

        # Sandbox default: true unless explicitly set to false
        if sandbox is None:
            sandbox_env = os.environ.get("LULU_SANDBOX", "true").lower()
            self._sandbox = sandbox_env != "false"
        else:
            self._sandbox = sandbox

        # Where `upload_artifact` may read operator files from. The working
        # directory is the natural shell default; hosts narrow it explicitly.
        self._upload_root = os.path.realpath(
            upload_root or os.environ.get("LULU_UPLOAD_ROOT") or os.getcwd()
        )

        self._client: LuluClient | None = None
        if self._client_key and self._client_secret:
            self._client = LuluClient(
                self._client_key,
                self._client_secret,
                contact_email=self._contact_email,
                sandbox=self._sandbox,
            )

    async def _resolve_secrets(self) -> bool:
        """Resolve credentials through the injected SecretBackend; True when the
        client could be built from what the backend returned."""
        if self._client or not self._secret_backend:
            return False
        resolved: dict[str, str] = {}
        for field_name, ref in self._secret_refs.items():
            result = await self._secret_backend.get_secret(ref)
            resolved[field_name] = result.value
        self._client_key = resolved.get("client_key", self._client_key)
        self._client_secret = resolved.get("client_secret", self._client_secret)
        self._contact_email = resolved.get("contact_email", self._contact_email)
        if self._client_key and self._client_secret:
            self._client = LuluClient(
                self._client_key,
                self._client_secret,
                contact_email=self._contact_email,
                sandbox=self._sandbox,
            )
            return True
        return False

    async def _ensure_client(self) -> LuluClient:
        """Client for an async path — resolves the secret backend once if needed."""
        if not self._client and self._secret_backend:
            await self._resolve_secrets()
        return self._require_client()

    @property
    def provider_type(self) -> str:
        return "lulu"

    @property
    def is_sandbox(self) -> bool:
        return self._sandbox

    @property
    def is_configured(self) -> bool:
        # A SecretBackend-backed provider is configured when its credential
        # references are wired, even before the invocation lazily resolves them.
        # CommerceService checks this property before calling submit_order.
        return self._client is not None or (
            self._secret_backend is not None
            and bool(self._secret_refs.get("client_key"))
            and bool(self._secret_refs.get("client_secret"))
        )

    def _require_client(self) -> LuluClient:
        if not self._client:
            raise RuntimeError("Lulu API not configured (set LULU_CLIENT_KEY + LULU_CLIENT_SECRET)")
        return self._client

    async def close(self) -> None:
        if self._client:
            await self._client.close()
            self._client = None

    # ── Cost Estimation ──

    async def _lookup_format(self, product_format_id: str) -> ProductFormat | None:
        """The format to price against: provider catalog first, then host store."""
        fmt = get_format(product_format_id)
        if fmt is None and self._format_store is not None:
            fmt = await self._format_store.get_format(product_format_id)
        return fmt

    async def estimate_cost(
        self,
        product_format_id: str,
        page_count: int,
        quantity: int = 1,
        shipping_address: ShippingAddress | None = None,
        shipping_option: str | None = None,
        remote: bool = False,
    ) -> CostBreakdown:
        fmt = await self._lookup_format(product_format_id)
        if not fmt:
            raise ValueError(f"Unknown product format: {product_format_id}")

        if remote:
            return await self._remote_cost(
                fmt=fmt,
                page_count=page_count,
                quantity=quantity,
                shipping_address=shipping_address,
                shipping_option=shipping_option,
            )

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

    async def _remote_cost(
        self,
        fmt: ProductFormat,
        page_count: int,
        quantity: int,
        shipping_address: ShippingAddress | None,
        shipping_option: str | None,
    ) -> CostBreakdown:
        """Lulu cost-calculations quote for the line item (requires a configured client)."""
        client = await self._ensure_client()
        data = await client.calculate_cost(
            line_items=[
                {
                    "pod_package_id": fmt.id,
                    "page_count": page_count,
                    "quantity": quantity,
                }
            ],
            shipping_address=shipping_address.to_dict() if shipping_address else {},
            shipping_option=shipping_option or "GROUND_HD",
        )
        excluding = _cost_money(data, "total_cost_excluding_shipping")
        including = _cost_money(data, "total_cost_including_shipping")
        shipping = Money(including.amount_cents - excluding.amount_cents, including.currency)
        return CostBreakdown.calculate(print_cost=excluding, shipping_cost=shipping)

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

    def _prepare_submission(
        self,
        order: OrderRecord,
        interior_pdf_url: str,
        cover_pdf_url: str,
    ) -> tuple[str, str, str]:
        """Validate submission inputs; return (interior_url, cover_url, pod_package_id)."""
        interior = interior_pdf_url or order.interior_pdf_url
        cover = cover_pdf_url or order.cover_pdf_url
        if not interior:
            raise ValueError("Interior PDF URL required")
        if not cover:
            raise ValueError("Cover PDF URL required")

        pod_package_id = order.product_format_id or DEFAULT_PACKAGE
        if not get_format(pod_package_id):
            raise ValueError(f"Unknown product format: {pod_package_id}")
        return interior, cover, pod_package_id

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

        client = await self._ensure_client()
        interior_url, cover_url, pod_package_id = self._prepare_submission(
            order, interior_pdf_url, cover_pdf_url
        )

        # Generate external ID for idempotency
        external_id = f"order-{order.id}"

        try:
            result = await client.create_print_job(
                interior_url=interior_url,
                cover_url=cover_url,
                title=order.variables.get("title", f"Order {order.id}"),
                shipping_address=shipping_address.to_dict(),
                quantity=quantity,
                pod_package_id=pod_package_id,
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
        client = await self._ensure_client()
        return await client.get_job_status(provider_job_id)

    async def cancel_order(self, provider_job_id: str) -> dict[str, Any]:
        client = await self._ensure_client()
        return await client.cancel_print_job(provider_job_id)

    # ── Operator capabilities (shell tooling, #2864 DoD) ──

    async def upload_artifact(self, pdf_path: str | Path) -> str:
        """Upload a local artifact and return its provider-side URL.

        The path must sit under the provider's upload root — the same
        containment posture preflight applies to reads. The uploaded bytes are
        exactly the file preflight validated, so the order's artifact URLs can
        move from local paths to provider URLs without re-validation drift.
        """
        try:
            candidate = contained_pdf_path(pdf_path, root=self._upload_root)
        except ValueError as exc:
            raise ValueError(
                f"pdf_path must be inside the upload root ({self._upload_root})"
            ) from exc
        client = await self._ensure_client()
        data = await client.upload_file(Path(candidate).read_bytes(), os.path.basename(candidate))
        url = data.get("url") or (data.get("file") or {}).get("url")
        if not url:
            raise LuluError("Upload response missing url")
        return str(url)

    async def list_print_jobs(self) -> list[dict[str, Any]]:
        """All print jobs the provider knows about (operator listing)."""
        client = await self._ensure_client()
        return await client.get_print_jobs()

    async def wait_for_job(
        self,
        job_id: str,
        *,
        poll_interval: int = 60,
        max_wait: int = 3600,
    ) -> dict[str, Any]:
        """Poll a print job until it reaches a terminal state."""
        client = await self._ensure_client()
        return await client.poll_until_complete(
            job_id,
            poll_interval=poll_interval,
            max_wait=max_wait,
        )

    # ── Health Check ──

    async def health_check(self) -> bool:
        try:
            client = await self._ensure_client()
        except (RuntimeError, LuluError):
            return False
        return await client.health_check()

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
