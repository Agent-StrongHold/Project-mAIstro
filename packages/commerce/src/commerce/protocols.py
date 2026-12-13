"""Commerce protocols — structural interfaces for DI.

All commerce-related business logic depends only on these protocols.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from typing import Any
    from uuid import UUID

    from commerce.types import (
        ArtifactRef,
        CostBreakdown,
        CustomerRecord,
        OrderRecord,
        OrderStatus,
        PreflightResult,
        ProductFormat,
        ShippingAddress,
        ShippingOption,
    )


@runtime_checkable
class OrderStore(Protocol):
    """Order persistence and query contract.

    Every ID-addressed read and mutation takes a required keyword-only
    ``org_id`` (or ``workspace_id``) and must carry it into the database
    predicate: a global fetch filtered in Python is not an authorized read.
    Rows in another scope read as absent — ``None`` / ``NotFound`` — so
    existence itself stays scoped information.
    """

    async def create_order(self, order: OrderRecord, *, workspace_id: UUID) -> OrderRecord: ...

    async def get_order(self, order_id: UUID, *, workspace_id: UUID) -> OrderRecord | None: ...

    async def update_order(self, order: OrderRecord, *, workspace_id: UUID) -> OrderRecord: ...

    async def delete_order(self, order_id: UUID, *, workspace_id: UUID) -> bool: ...

    async def list_orders(
        self,
        *,
        workspace_id: UUID,
        status: OrderStatus | None = None,
        customer_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OrderRecord]: ...

    async def count_orders(
        self,
        *,
        workspace_id: UUID,
        status: OrderStatus | None = None,
    ) -> int: ...

    async def get_orders_by_customer(
        self,
        customer_id: UUID,
        *,
        workspace_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OrderRecord]: ...


@runtime_checkable
class CustomerStore(Protocol):
    """Customer persistence and query contract."""

    async def create_customer(
        self, customer: CustomerRecord, *, workspace_id: UUID
    ) -> CustomerRecord: ...

    async def get_customer(
        self, customer_id: UUID, *, workspace_id: UUID
    ) -> CustomerRecord | None: ...

    async def get_customer_by_email(
        self, email: str, *, workspace_id: UUID
    ) -> CustomerRecord | None: ...

    async def update_customer(
        self, customer: CustomerRecord, *, workspace_id: UUID
    ) -> CustomerRecord: ...

    async def list_customers(
        self,
        *,
        workspace_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[CustomerRecord]: ...


@runtime_checkable
class ProductFormatStore(Protocol):
    """Product format (catalog) persistence and query contract."""

    async def create_format(self, format: ProductFormat) -> ProductFormat: ...

    async def get_format(self, format_id: str) -> ProductFormat | None: ...

    async def update_format(self, format: ProductFormat) -> ProductFormat: ...

    async def delete_format(self, format_id: str) -> bool: ...

    async def list_formats(self, *, active_only: bool = True) -> list[ProductFormat]: ...

    async def get_formats_by_binding(self, binding: str) -> list[ProductFormat]: ...


@runtime_checkable
class ArtifactStore(Protocol):
    """Artifact reference persistence and query contract."""

    async def create_artifact(
        self, artifact: ArtifactRef, *, workspace_id: UUID
    ) -> ArtifactRef: ...

    async def get_artifact(
        self, artifact_id: UUID, *, workspace_id: UUID
    ) -> ArtifactRef | None: ...

    async def update_artifact(
        self, artifact: ArtifactRef, *, workspace_id: UUID
    ) -> ArtifactRef: ...

    async def delete_artifact(self, artifact_id: UUID, *, workspace_id: UUID) -> bool: ...

    async def list_artifacts_for_order(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
    ) -> list[ArtifactRef]: ...


@runtime_checkable
class PreflightService(Protocol):
    """Preflight validation service — validates artifacts against product format.

    The service refuses honestly: if validation fails, it returns a detailed
    PreflightResult with errors rather than raising (unless refuse_honestly=True).
    """

    async def preflight_interior(
        self,
        pdf_path: str,
        product_format_id: str,
        *,
        expected_page_count: int | None = None,
        allow_extra_blank: bool = True,
        refuse_honestly: bool = False,
    ) -> PreflightResult: ...

    async def preflight_cover(
        self,
        pdf_path: str,
        product_format_id: str,
        interior_page_count: int,
        *,
        refuse_honestly: bool = False,
    ) -> PreflightResult: ...

    async def preflight_order(
        self,
        order: OrderRecord,
        *,
        refuse_honestly: bool = False,
    ) -> PreflightResult: ...


@runtime_checkable
class FulfillmentProvider(Protocol):
    """Fulfillment provider contract — submit orders, estimate costs, track fulfillment.

    Implementations should be sandbox-by-default and read secrets via the
    SecretBackend protocol, never from config literals.
    """

    @property
    def provider_type(self) -> str: ...

    @property
    def is_sandbox(self) -> bool: ...

    @property
    def is_configured(self) -> bool: ...

    async def estimate_cost(
        self,
        product_format_id: str,
        page_count: int,
        quantity: int = 1,
        shipping_address: ShippingAddress | None = None,
        shipping_option: str | None = None,
    ) -> CostBreakdown: ...

    async def get_shipping_options(
        self,
        product_format_id: str,
        shipping_address: ShippingAddress,
    ) -> list[ShippingOption]: ...

    async def submit_order(
        self,
        order: OrderRecord,
        interior_pdf_url: str,
        cover_pdf_url: str,
        shipping_address: ShippingAddress,
        shipping_option: str,
        quantity: int = 1,
    ) -> dict[str, Any]: ...

    async def get_order_status(self, provider_job_id: str) -> dict[str, Any]: ...

    async def cancel_order(self, provider_job_id: str) -> dict[str, Any]: ...

    async def health_check(self) -> bool: ...


@runtime_checkable
class FulfillmentProviderRegistry(Protocol):
    """Registry of available fulfillment providers."""

    def register(self, provider: FulfillmentProvider) -> None: ...

    def get(self, provider_type: str) -> FulfillmentProvider | None: ...

    def list_providers(self) -> list[FulfillmentProvider]: ...

    def get_default(self) -> FulfillmentProvider | None: ...


@runtime_checkable
class CommerceService(Protocol):
    """High-level commerce orchestration service.

    Coordinates OrderStore, PreflightService, and FulfillmentProviderRegistry
    to provide a complete order lifecycle from creation to fulfillment.
    """

    async def create_order(
        self,
        *,
        workspace_id: UUID,
        customer_id: UUID,
        product_format_id: str,
        variables: dict[str, Any] | None = None,
        source_artifact_id: UUID | None = None,
    ) -> OrderRecord: ...

    async def confirm_order(self, order_id: UUID, *, workspace_id: UUID) -> OrderRecord: ...

    async def run_preflight(self, order_id: UUID, *, workspace_id: UUID) -> PreflightResult: ...

    async def submit_to_fulfillment(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
        shipping_address: ShippingAddress,
        shipping_option: str,
        quantity: int = 1,
    ) -> OrderRecord: ...

    async def estimate_order_cost(
        self,
        *,
        product_format_id: str,
        page_count: int,
        quantity: int = 1,
        shipping_address: ShippingAddress | None = None,
        shipping_option: str | None = None,
    ) -> CostBreakdown: ...

    async def update_order_status(
        self,
        order_id: UUID,
        new_status: OrderStatus,
        *,
        workspace_id: UUID,
        provider_job_id: str | None = None,
        tracking_info: dict[str, str] | None = None,
        error_message: str = "",
    ) -> OrderRecord: ...

    async def cancel_order(self, order_id: UUID, *, workspace_id: UUID) -> OrderRecord: ...


# ─────────────────────────────────────────────────────────────────────
# Widget protocols (for UI contributions)
# ─────────────────────────────────────────────────────────────────────


@runtime_checkable
class OrderTableWidget(Protocol):
    """Widget for displaying and managing orders in a table view."""

    async def render_order_table(
        self,
        *,
        workspace_id: UUID,
        filters: dict[str, Any] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]: ...

    async def render_order_detail(
        self, order_id: UUID, *, workspace_id: UUID
    ) -> dict[str, Any]: ...

    async def get_order_actions(
        self, order_id: UUID, *, workspace_id: UUID
    ) -> list[dict[str, Any]]: ...


@runtime_checkable
class FulfillmentStatusWidget(Protocol):
    """Widget for displaying fulfillment status and tracking."""

    async def render_fulfillment_status(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
    ) -> dict[str, Any]: ...

    async def render_tracking_details(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
    ) -> dict[str, Any]: ...

    async def get_status_timeline(
        self, order_id: UUID, *, workspace_id: UUID
    ) -> list[dict[str, Any]]: ...


@runtime_checkable
class CommerceWidgetRegistry(Protocol):
    """Registry of commerce widgets contributed by this package."""

    def get_order_table_widget(self) -> OrderTableWidget | None: ...

    def get_fulfillment_status_widget(self) -> FulfillmentStatusWidget | None: ...

    def list_widgets(self) -> list[dict[str, Any]]: ...
