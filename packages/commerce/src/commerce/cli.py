"""Commerce command-line interface — the shell path from a finalized artifact
to a sandbox fulfillment order (#2864 DoD).

``commerce`` (console script) and ``python -m commerce`` drive the package's
production composition root: session stores implementing the store protocols,
the preflight service, the fulfillment provider registry (Lulu sandbox by
default), and the widget implementations. No canvas, no database, no HTTP
unless a real provider is configured — a non-book pattern can take orders
without canvas.

Typical shell path for a finalized book artifact::

    commerce customer create --email reader@example.com --name "Reader"
    commerce order create --customer reader@example.com \\
        --format 0750X0750.FC.STD.PB.060UW444.MXX --title "My Book"
    commerce order attach ORDER_ID --interior interior.pdf --cover cover.pdf
    commerce order preflight ORDER_ID          # real PDF validation
    commerce order submit ORDER_ID --street1 "1 Main St" --city "SF" \\
        --postcode "94102" --name "Reader"     # uploads + sandbox print job
    commerce order status ORDER_ID

Session state (customers, orders, artifacts, formats) persists in a JSON
document (``--state``, default ``./commerce-state.json``); every read is
scoped to the session workspace. Local artifact paths must sit under
``--artifact-root`` (default: the working directory) — the same containment
posture the preflight service applies.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from commerce.protocols import (
    ArtifactStore,
    CustomerStore,
    OrderStore,
    ProductFormatStore,
)
from commerce.providers.lulu import (
    BLEED_MARGIN_IN,
    LuluClient,
    LuluError,
    LuluFulfillmentProvider,
    list_formats,
)
from commerce.services import (
    CommerceServiceImpl,
    FulfillmentProviderRegistryImpl,
    PreflightServiceImpl,
)
from commerce.types import (
    ArtifactNotFoundError,
    ArtifactRef,
    ArtifactType,
    CommerceError,
    CustomerNotFoundError,
    CustomerRecord,
    FulfillmentProviderError,
    FulfillmentProviderNotConfiguredError,
    FulfillmentProviderType,
    Money,
    OrderNotFoundError,
    OrderRecord,
    OrderStatus,
    ProductFormat,
    ProductFormatNotFoundError,
    ShippingAddress,
)
from commerce.widgets import CommerceWidgetRegistryImpl

STATE_VERSION = 1
DEFAULT_STATE_FILENAME = "commerce-state.json"

Handler = Callable[[argparse.Namespace, "_Context"], Awaitable[int]]

#: Friendly descriptions for the provider types the package knows about.
PROVIDER_TYPE_DESCRIPTIONS: dict[str, str] = {
    FulfillmentProviderType.LULU.value: "Print-on-demand books (Lulu)",
    FulfillmentProviderType.CUSTOM.value: "Bring your own adapter",
}

#: CLI artifact-type names to domain enum members.
ARTIFACT_TYPES: dict[str, ArtifactType] = {
    "interior_pdf": ArtifactType.INTERIOR_PDF,
    "cover_pdf": ArtifactType.COVER_PDF,
    "source_file": ArtifactType.SOURCE_FILE,
    "proof_pdf": ArtifactType.PROOF_PDF,
    "final_pdf": ArtifactType.FINAL_PDF,
    "other": ArtifactType.OTHER,
}


def _emit(payload: Any) -> None:
    """Print a machine-readable payload (JSON) to stdout."""
    print(json.dumps(payload, indent=2, default=str, sort_keys=True))


def _is_remote(url: str) -> bool:
    """Whether an artifact URL points off this machine (not a local path)."""
    return "://" in url and not url.startswith("file://")


def _address_from_args(args: argparse.Namespace) -> ShippingAddress:
    """Build the shipping address an order submit/estimate carries."""
    return ShippingAddress(
        name=args.name,
        street1=args.street1,
        street2=args.street2,
        city=args.city,
        state_code=args.state_code,
        postcode=args.postcode,
        country_code=args.country_code,
        phone_number=args.phone_number,
    )


def _optional_address_from_args(args: argparse.Namespace) -> ShippingAddress | None:
    """The address an estimate quotes shipping for, when the operator gave one."""
    if not args.street1 or not args.name:
        return None
    return _address_from_args(args)


# ─────────────────────────────────────────────────────────────────────
# Session state + protocol stores
# ─────────────────────────────────────────────────────────────────────


class _SessionState:
    """JSON-persisted session document backing the CLI's protocol stores."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.doc: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        doc = json.loads(self.path.read_text()) if self.path.exists() else {}
        doc.setdefault("version", STATE_VERSION)
        doc.setdefault("workspace_id", str(uuid4()))
        doc.setdefault("customers", [])
        doc.setdefault("orders", [])
        doc.setdefault("artifacts", [])
        doc.setdefault("formats", {})
        return doc

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.doc, indent=2, sort_keys=True) + "\n")


class _SessionStores(OrderStore, CustomerStore, ProductFormatStore, ArtifactStore):
    """The shell session's stores over one JSON document.

    One workspace per session document: every ID-addressed read and mutation
    carries the session ``workspace_id`` into the predicate, so rows in
    another scope read as absent (the store-port contract).
    """

    def __init__(self, state: _SessionState, workspace_id: UUID) -> None:
        self._state = state
        self._workspace_id = str(workspace_id)

    def _save(self) -> None:
        self._state.save()

    async def seed_formats(self) -> None:
        """Load the Lulu catalog into a fresh session document."""
        if self._state.doc["formats"]:
            return
        for fmt in list_formats():
            self._state.doc["formats"][fmt.id] = fmt.to_dict()
        self._save()

    async def set_default_provider(self, provider_type: str) -> None:
        """Persist the session's default provider across invocations."""
        self._state.doc["default_provider"] = provider_type
        self._save()

    # ── orders ──

    async def create_order(self, order: OrderRecord, *, workspace_id: UUID) -> OrderRecord:
        order.workspace_id = workspace_id
        self._state.doc["orders"].append(order.to_dict())
        self._save()
        return order

    def _find_order(self, order_id: UUID, workspace_id: UUID) -> dict[str, Any] | None:
        rows: list[dict[str, Any]] = self._state.doc["orders"]
        for row in rows:
            if row["id"] == str(order_id) and row.get("workspace_id") == str(workspace_id):
                return row
        return None

    async def get_order(self, order_id: UUID, *, workspace_id: UUID) -> OrderRecord | None:
        row = self._find_order(order_id, workspace_id)
        return OrderRecord.from_dict(row) if row else None

    async def update_order(self, order: OrderRecord, *, workspace_id: UUID) -> OrderRecord:
        row = self._find_order(order.id, workspace_id)
        if not row:
            raise OrderNotFoundError(f"Order {order.id} not found")
        order.workspace_id = workspace_id
        self._state.doc["orders"][self._state.doc["orders"].index(row)] = order.to_dict()
        self._save()
        return order

    async def delete_order(self, order_id: UUID, *, workspace_id: UUID) -> bool:
        row = self._find_order(order_id, workspace_id)
        if not row:
            return False
        self._state.doc["orders"].remove(row)
        self._save()
        return True

    async def list_orders(
        self,
        *,
        workspace_id: UUID,
        status: OrderStatus | None = None,
        customer_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OrderRecord]:
        rows = [
            row
            for row in self._state.doc["orders"]
            if row.get("workspace_id") == str(workspace_id)
            and (status is None or row["status"] == status.value)
            and (customer_id is None or row.get("customer_id") == str(customer_id))
        ]
        return [OrderRecord.from_dict(row) for row in rows[offset : offset + limit]]

    async def count_orders(
        self,
        *,
        workspace_id: UUID,
        status: OrderStatus | None = None,
    ) -> int:
        rows = [
            row
            for row in self._state.doc["orders"]
            if row.get("workspace_id") == str(workspace_id)
            and (status is None or row["status"] == status.value)
        ]
        return len(rows)

    async def get_orders_by_customer(
        self,
        customer_id: UUID,
        *,
        workspace_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[OrderRecord]:
        rows = [
            row
            for row in self._state.doc["orders"]
            if row.get("workspace_id") == str(workspace_id)
            and row.get("customer_id") == str(customer_id)
        ][offset : offset + limit]
        return [OrderRecord.from_dict(row) for row in rows]

    # ── customers ──

    async def create_customer(
        self, customer: CustomerRecord, *, workspace_id: UUID
    ) -> CustomerRecord:
        row = customer.to_dict()
        row["workspace_id"] = str(workspace_id)
        self._state.doc["customers"].append(row)
        self._save()
        return customer

    def _find_customer(self, customer_id: UUID, workspace_id: UUID) -> dict[str, Any] | None:
        rows: list[dict[str, Any]] = self._state.doc["customers"]
        for row in rows:
            if row["id"] == str(customer_id) and row.get("workspace_id") == str(workspace_id):
                return row
        return None

    async def get_customer(self, customer_id: UUID, *, workspace_id: UUID) -> CustomerRecord | None:
        row = self._find_customer(customer_id, workspace_id)
        return CustomerRecord.from_dict(row) if row else None

    async def get_customer_by_email(
        self, email: str, *, workspace_id: UUID
    ) -> CustomerRecord | None:
        for row in self._state.doc["customers"]:
            if row["email"] == email and row.get("workspace_id") == str(workspace_id):
                return CustomerRecord.from_dict(row)
        return None

    async def update_customer(
        self, customer: CustomerRecord, *, workspace_id: UUID
    ) -> CustomerRecord:
        row = self._find_customer(customer.id, workspace_id)
        if not row:
            raise CustomerNotFoundError(f"Customer {customer.id} not found")
        self._state.doc["customers"][self._state.doc["customers"].index(row)] = customer.to_dict()
        self._save()
        return customer

    async def list_customers(
        self,
        *,
        workspace_id: UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> list[CustomerRecord]:
        rows = [
            row
            for row in self._state.doc["customers"]
            if row.get("workspace_id") == str(workspace_id)
        ][offset : offset + limit]
        return [CustomerRecord.from_dict(row) for row in rows]

    # ── product formats (global catalog, not workspace-scoped) ──

    async def create_format(self, format: ProductFormat) -> ProductFormat:
        self._state.doc["formats"][format.id] = format.to_dict()
        self._save()
        return format

    async def get_format(self, format_id: str) -> ProductFormat | None:
        data = self._state.doc["formats"].get(format_id)
        return ProductFormat.from_dict(data) if data else None

    async def update_format(self, format: ProductFormat) -> ProductFormat:
        if format.id not in self._state.doc["formats"]:
            raise ProductFormatNotFoundError(f"Product format {format.id} not found")
        self._state.doc["formats"][format.id] = format.to_dict()
        self._save()
        return format

    async def delete_format(self, format_id: str) -> bool:
        if format_id not in self._state.doc["formats"]:
            return False
        del self._state.doc["formats"][format_id]
        self._save()
        return True

    async def list_formats(self, *, active_only: bool = True) -> list[ProductFormat]:
        # The session catalog has no inactive formats; the flag is part of the
        # port, so it stays honest here rather than filtering on a field the
        # session store does not carry.
        del active_only
        return [ProductFormat.from_dict(data) for data in self._state.doc["formats"].values()]

    async def get_formats_by_binding(self, binding: str) -> list[ProductFormat]:
        return [
            ProductFormat.from_dict(data)
            for data in self._state.doc["formats"].values()
            if data["binding"] == binding
        ]

    # ── artifacts ──

    async def create_artifact(self, artifact: ArtifactRef, *, workspace_id: UUID) -> ArtifactRef:
        row = artifact.to_dict()
        row["workspace_id"] = str(workspace_id)
        self._state.doc["artifacts"].append(row)
        self._save()
        return artifact

    def _find_artifact(self, artifact_id: str, workspace_id: UUID) -> dict[str, Any] | None:
        rows: list[dict[str, Any]] = self._state.doc["artifacts"]
        for row in rows:
            if row["id"] == str(artifact_id) and row.get("workspace_id") == str(workspace_id):
                return row
        return None

    async def get_artifact(self, artifact_id: UUID, *, workspace_id: UUID) -> ArtifactRef | None:
        row = self._find_artifact(str(artifact_id), workspace_id)
        return ArtifactRef.from_dict(row) if row else None

    async def update_artifact(self, artifact: ArtifactRef, *, workspace_id: UUID) -> ArtifactRef:
        row = self._find_artifact(artifact.id, workspace_id)
        if not row:
            raise ArtifactNotFoundError(f"Artifact {artifact.id} not found")
        updated = artifact.to_dict()
        updated["workspace_id"] = str(workspace_id)
        self._state.doc["artifacts"][self._state.doc["artifacts"].index(row)] = updated
        self._save()
        return artifact

    async def delete_artifact(self, artifact_id: UUID, *, workspace_id: UUID) -> bool:
        row = self._find_artifact(str(artifact_id), workspace_id)
        if not row:
            return False
        self._state.doc["artifacts"].remove(row)
        self._save()
        return True

    async def list_artifacts_for_order(
        self,
        order_id: UUID,
        *,
        workspace_id: UUID,
    ) -> list[ArtifactRef]:
        rows = [
            row
            for row in self._state.doc["artifacts"]
            if row.get("order_id") == str(order_id) and row.get("workspace_id") == str(workspace_id)
        ]
        return [ArtifactRef.from_dict(row) for row in rows]


# ─────────────────────────────────────────────────────────────────────
# Composition root
# ─────────────────────────────────────────────────────────────────────


class _Context:
    """The CLI's composition root: stores, services, registry, widgets."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.state_path = Path(args.state).expanduser()
        state = _SessionState(self.state_path)
        self.workspace_id = UUID(state.doc["workspace_id"])
        self.stores = _SessionStores(state, self.workspace_id)
        self.artifact_root = os.path.realpath(getattr(args, "artifact_root", None) or os.getcwd())
        self.preflight = PreflightServiceImpl(
            format_store=self.stores,
            preflight_root=self.artifact_root,
        )
        self.provider = LuluFulfillmentProvider(
            upload_root=self.artifact_root,
            format_store=self.stores,
        )
        self.registry = FulfillmentProviderRegistryImpl()
        self.registry.register(self.provider)
        default_provider = state.doc.get("default_provider")
        if default_provider:
            self.registry.set_default(str(default_provider))
        self.service = CommerceServiceImpl(
            order_store=self.stores,
            customer_store=self.stores,
            product_format_store=self.stores,
            preflight_service=self.preflight,
            fulfillment_registry=self.registry,
        )
        self.widgets = CommerceWidgetRegistryImpl(
            order_store=self.stores,
            fulfillment_provider=self.provider,
        )

    async def seed(self) -> None:
        await self.stores.seed_formats()

    async def order_or_fail(self, order_id: str) -> OrderRecord:
        """Load an order in this session, or refuse the command."""
        order = await self.stores.get_order(UUID(order_id), workspace_id=self.workspace_id)
        if not order:
            raise OrderNotFoundError(f"Order {order_id} not found")
        return order

    async def customer_by_email_or_fail(self, email: str) -> CustomerRecord:
        """Load a customer by email in this session, or refuse the command."""
        customer = await self.stores.get_customer_by_email(email, workspace_id=self.workspace_id)
        if not customer:
            raise CustomerNotFoundError(f"Customer {email} not found")
        return customer


# ─────────────────────────────────────────────────────────────────────
# Catalog commands
# ─────────────────────────────────────────────────────────────────────


async def cmd_formats(args: argparse.Namespace, ctx: _Context) -> int:
    """List product formats (full catalog, or one binding)."""
    if args.binding:
        rows = await ctx.stores.get_formats_by_binding(args.binding)
    else:
        rows = await ctx.stores.list_formats(active_only=True)
    for fmt in rows:
        print(
            f"{fmt.id}  {fmt.name}  trim={fmt.trim_size_in[0]}x{fmt.trim_size_in[1]}in "
            f"pages={fmt.min_pages}-{fmt.max_pages}  print={fmt.base_price}+"
            f"{fmt.per_page_price}/page"
        )
    return 0


async def cmd_format_show(args: argparse.Namespace, ctx: _Context) -> int:
    """One format's full detail, optionally checking a page count against it."""
    fmt = await ctx.stores.get_format(args.sku)
    if not fmt:
        print(f"Unknown product format: {args.sku}", file=sys.stderr)
        return 1
    print(f"id: {fmt.id}")
    print(f"name: {fmt.name}")
    print(
        f"trim: {fmt.trim_size_in[0]}x{fmt.trim_size_in[1]}in (bleed {fmt.bleed_size_in[0]}x{fmt.bleed_size_in[1]}in)"
    )
    print(f"pages: {fmt.min_pages}-{fmt.max_pages}, binding: {fmt.binding}")
    print(f"paper: {fmt.paper}")
    print(f"cover finish: {fmt.cover_finish}")
    print(f"interior color: {fmt.interior_color}")
    print(f"print quality: {fmt.print_quality}")
    print(f"price: {fmt.base_price} + {fmt.per_page_price}/page")
    if args.check_pages is not None:
        valid, errors = fmt.validate_page_count(args.check_pages)
        if valid:
            print(f"pages {args.check_pages}: valid for {fmt.binding} binding")
            return 0
        for message in errors:
            print(f"pages {args.check_pages}: {message}", file=sys.stderr)
        return 1
    return 0


async def cmd_format_add(args: argparse.Namespace, ctx: _Context) -> int:
    """Register a product format — how a non-book pattern defines its product."""
    fmt = ProductFormat(
        id=args.sku,
        name=args.name,
        trim_size_in=(args.trim_w, args.trim_h),
        bleed_size_in=(args.trim_w + 2 * BLEED_MARGIN_IN, args.trim_h + 2 * BLEED_MARGIN_IN),
        min_pages=args.min_pages,
        max_pages=args.max_pages,
        binding=args.binding,
        paper=args.paper,
        cover_finish=args.cover_finish,
        interior_color=args.interior_color,
        print_quality=args.print_quality,
        base_price_cents=args.base_cents,
        per_page_price_cents=args.per_page_cents,
    )
    await ctx.stores.create_format(fmt)
    print(f"Created product format {fmt.id}")
    return 0


async def cmd_format_update(args: argparse.Namespace, ctx: _Context) -> int:
    """Adjust a registered format's constraints."""
    fmt = await ctx.stores.get_format(args.sku)
    if not fmt:
        print(f"Unknown product format: {args.sku}", file=sys.stderr)
        return 1
    updates: dict[str, Any] = {}
    if args.name is not None:
        updates["name"] = args.name
    if args.min_pages is not None:
        updates["min_pages"] = args.min_pages
    if args.max_pages is not None:
        updates["max_pages"] = args.max_pages
    updated = await ctx.stores.update_format(replace(fmt, **updates))
    print(f"Updated product format {updated.id}")
    return 0


async def cmd_format_delete(args: argparse.Namespace, ctx: _Context) -> int:
    """Remove a registered format."""
    deleted = await ctx.stores.delete_format(args.sku)
    if not deleted:
        print(f"Unknown product format: {args.sku}", file=sys.stderr)
        return 1
    print(f"Deleted product format {args.sku}")
    return 0


async def cmd_spine(args: argparse.Namespace, ctx: _Context) -> int:
    """Spine width in inches for a paperback page count (cover sizing)."""
    del ctx  # uniform dispatch signature; spine math is catalog-independent
    print(f"{LuluClient.spine_width_inches(args.pages)}in")
    return 0


# ─────────────────────────────────────────────────────────────────────
# Provider commands
# ─────────────────────────────────────────────────────────────────────


async def cmd_estimate(args: argparse.Namespace, ctx: _Context) -> int:
    """Estimate cost for a format/page count — static tables, or the provider."""
    if args.remote:
        cost = await ctx.provider.estimate_cost(
            args.format,
            args.pages,
            quantity=args.quantity,
            shipping_address=_optional_address_from_args(args),
            shipping_option=args.option,
            remote=True,
        )
    else:
        cost = await ctx.service.estimate_order_cost(
            product_format_id=args.format,
            page_count=args.pages,
            quantity=args.quantity,
            shipping_address=_optional_address_from_args(args),
            shipping_option=args.option,
        )
    _emit(
        {
            "format": args.format,
            "pages": args.pages,
            "quantity": args.quantity,
            "print_cost": str(cost.print_cost),
            "shipping_cost": str(cost.shipping_cost),
            "tax_cost": str(cost.tax_cost),
            "discount": str(cost.discount),
            "total": str(cost.total),
            "remote": args.remote,
        }
    )
    return 0


async def cmd_shipping(args: argparse.Namespace, ctx: _Context) -> int:
    """Shipping options for a format and address."""
    options = await ctx.provider.get_shipping_options(args.format, _address_from_args(args))
    for option in options:
        days = f" ~{option.estimated_days}d" if option.estimated_days is not None else ""
        print(f"{option.id}  {option.name}  {option.description}{days}")
    return 0


async def cmd_providers(args: argparse.Namespace, ctx: _Context) -> int:
    """List registered fulfillment providers, or re-point the default."""
    if args.default:
        if not ctx.registry.set_default(args.default):
            print(f"Unknown provider type: {args.default}", file=sys.stderr)
            return 1
        await ctx.stores.set_default_provider(args.default)
        print(f"Default provider: {args.default}")
        return 0
    if args.unregister:
        # Registry removal is per-invocation: the composition root re-registers
        # the package's provider on the next run.
        if not ctx.registry.unregister(args.unregister):
            print(f"Unknown provider type: {args.unregister}", file=sys.stderr)
            return 1
        print(f"Unregistered provider: {args.unregister}")
        return 0
    for provider in ctx.registry.list_providers():
        print(
            f"{provider.provider_type}  sandbox={provider.is_sandbox} "
            f"configured={provider.is_configured}"
        )
    for provider_type, description in PROVIDER_TYPE_DESCRIPTIONS.items():
        print(f"  ({provider_type}) {description}")
    return 0


async def cmd_jobs(args: argparse.Namespace, ctx: _Context) -> int:
    """List the provider's print jobs (requires a configured provider)."""
    jobs = await ctx.provider.list_print_jobs()
    _emit(jobs)
    return 0


async def cmd_wait(args: argparse.Namespace, ctx: _Context) -> int:
    """Wait for a print job to reach a terminal state."""
    result = await ctx.provider.wait_for_job(
        args.job,
        poll_interval=args.interval,
        max_wait=args.timeout,
    )
    _emit(result)
    return 0


async def cmd_health(args: argparse.Namespace, ctx: _Context) -> int:
    """Provider reachability check."""
    del args  # uniform dispatch signature
    healthy = await ctx.provider.health_check()
    print("healthy" if healthy else "unreachable")
    return 0 if healthy else 1


async def cmd_widgets(args: argparse.Namespace, ctx: _Context) -> int:
    """The widgets this package contributes."""
    del args  # uniform dispatch signature
    table = ctx.widgets.get_order_table_widget()
    status = ctx.widgets.get_fulfillment_status_widget()
    for entry in ctx.widgets.list_widgets():
        print(f"{entry['id']}  {entry['name']}  permissions={entry['required_permissions']}")
    print(f"order-table widget: {'available' if table else 'missing'}")
    print(f"fulfillment-status widget: {'available' if status else 'missing'}")
    return 0


# ─────────────────────────────────────────────────────────────────────
# Customer commands
# ─────────────────────────────────────────────────────────────────────


async def cmd_customer_create(args: argparse.Namespace, ctx: _Context) -> int:
    """Create a customer in the session workspace."""
    customer = CustomerRecord(email=args.email, name=args.name, phone=args.phone or "")
    created = await ctx.stores.create_customer(customer, workspace_id=ctx.workspace_id)
    print(f"{created.id}  {created.email}  {created.name}")
    return 0


async def cmd_customer_get(args: argparse.Namespace, ctx: _Context) -> int:
    """Look up a customer by email."""
    customer = await ctx.customer_by_email_or_fail(args.email)
    _emit(customer.to_dict())
    return 0


async def cmd_customer_list(args: argparse.Namespace, ctx: _Context) -> int:
    """List customers in the session workspace."""
    customers = await ctx.stores.list_customers(workspace_id=ctx.workspace_id, limit=args.limit)
    for customer in customers:
        print(f"{customer.id}  {customer.email}  {customer.name}")
    return 0


async def cmd_customer_update(args: argparse.Namespace, ctx: _Context) -> int:
    """Update a customer's contact details."""
    customer = await ctx.customer_by_email_or_fail(args.email)
    if args.name:
        customer.name = args.name
    if args.phone:
        customer.phone = args.phone
    updated = await ctx.stores.update_customer(customer, workspace_id=ctx.workspace_id)
    print(f"{updated.id}  {updated.email}  {updated.name}  {updated.phone}")
    return 0


async def cmd_customer_orders(args: argparse.Namespace, ctx: _Context) -> int:
    """A customer's orders in the session workspace."""
    customer = await ctx.customer_by_email_or_fail(args.email)
    orders = await ctx.stores.get_orders_by_customer(
        customer.id, workspace_id=ctx.workspace_id, limit=args.limit
    )
    for order in orders:
        print(f"{order.id}  {order.status}  {order.product_format_id}")
    return 0


# ─────────────────────────────────────────────────────────────────────
# Artifact commands
# ─────────────────────────────────────────────────────────────────────


def _artifact_source_url(args: argparse.Namespace) -> tuple[str, str, int] | None:
    """(url, filename, size_bytes) for a locally attached or referenced artifact."""
    if args.path:
        path = Path(args.path).resolve()
        return str(path), path.name, path.stat().st_size
    if not args.url:
        return None
    filename = args.filename or args.url.rsplit("/", 1)[-1] or "artifact"
    return args.url, filename, 0


async def cmd_artifact_add(args: argparse.Namespace, ctx: _Context) -> int:
    """Register an artifact against an order."""
    order = await ctx.order_or_fail(args.order)
    source = _artifact_source_url(args)
    if not source:
        print("error: give --path or --url", file=sys.stderr)
        return 1
    url, filename, size_bytes = source
    artifact_type = ARTIFACT_TYPES[args.type]
    artifact = ArtifactRef(
        order_id=order.id,
        artifact_type=artifact_type,
        url=url,
        filename=filename,
        size_bytes=size_bytes,
        mime_type=args.mime,
    )
    created = await ctx.stores.create_artifact(artifact, workspace_id=ctx.workspace_id)
    # Interior/cover artifact records are the order's submission inputs: the
    # record's URL becomes the URL preflight validates and the provider
    # receives, so the two cannot drift apart.
    if artifact_type is ArtifactType.INTERIOR_PDF:
        order.interior_pdf_url = url
        await ctx.stores.update_order(order, workspace_id=ctx.workspace_id)
    elif artifact_type is ArtifactType.COVER_PDF:
        order.cover_pdf_url = url
        await ctx.stores.update_order(order, workspace_id=ctx.workspace_id)
    print(f"{created.id}  {created.artifact_type.value}  {created.mime_type}  {created.url}")
    return 0


async def cmd_artifact_types(args: argparse.Namespace, ctx: _Context) -> int:
    """The artifact types an order's artifacts can carry."""
    del args, ctx  # uniform dispatch signature; the type map is static
    for name, artifact_type in ARTIFACT_TYPES.items():
        print(f"{name}  ({artifact_type.value})")
    return 0


async def cmd_artifact_get(args: argparse.Namespace, ctx: _Context) -> int:
    """One artifact's full record."""
    artifact = await ctx.stores.get_artifact(UUID(args.artifact_id), workspace_id=ctx.workspace_id)
    if not artifact:
        raise ArtifactNotFoundError(f"Artifact {args.artifact_id} not found")
    _emit(artifact.to_dict())
    return 0


async def cmd_artifact_list(args: argparse.Namespace, ctx: _Context) -> int:
    """An order's artifacts."""
    order = await ctx.order_or_fail(args.order)
    artifacts = await ctx.stores.list_artifacts_for_order(order.id, workspace_id=ctx.workspace_id)
    for artifact in artifacts:
        print(
            f"{artifact.id}  {artifact.artifact_type.value}  {artifact.mime_type}  "
            f"{artifact.filename}  {artifact.url}"
        )
    return 0


async def cmd_artifact_update(args: argparse.Namespace, ctx: _Context) -> int:
    """Fix an artifact's recorded metadata."""
    artifact = await ctx.stores.get_artifact(UUID(args.artifact_id), workspace_id=ctx.workspace_id)
    if not artifact:
        raise ArtifactNotFoundError(f"Artifact {args.artifact_id} not found")
    updates: dict[str, Any] = {}
    if args.filename is not None:
        updates["filename"] = args.filename
    if args.url is not None:
        updates["url"] = args.url
    updated = await ctx.stores.update_artifact(
        replace(artifact, **updates), workspace_id=ctx.workspace_id
    )
    print(f"{updated.id}  {updated.filename}  {updated.url}")
    return 0


async def cmd_artifact_delete(args: argparse.Namespace, ctx: _Context) -> int:
    """Remove an artifact record."""
    deleted = await ctx.stores.delete_artifact(
        UUID(args.artifact_id), workspace_id=ctx.workspace_id
    )
    print("deleted" if deleted else "not found")
    return 0 if deleted else 1


# ─────────────────────────────────────────────────────────────────────
# Order commands
# ─────────────────────────────────────────────────────────────────────


async def cmd_order_create(args: argparse.Namespace, ctx: _Context) -> int:
    """Create an order (PENDING) for a customer and product format."""
    customer = await ctx.customer_by_email_or_fail(args.customer)
    order = await ctx.service.create_order(
        workspace_id=ctx.workspace_id,
        customer_id=customer.id,
        product_format_id=args.format,
        variables={"title": args.title} if args.title else {},
        source_artifact_id=UUID(args.source_artifact) if args.source_artifact else None,
    )
    if args.price is not None:
        order.price_paid_cents = Money.from_dollars(args.price).amount_cents
        order = await ctx.stores.update_order(order, workspace_id=ctx.workspace_id)
    print(f"{order.id}  {order.status}  {order.product_format_id}  {order.price_paid}")
    return 0


async def cmd_order_attach(args: argparse.Namespace, ctx: _Context) -> int:
    """Attach the finalized local interior and cover PDFs to an order."""
    order = await ctx.order_or_fail(args.order)
    interior_path = Path(args.interior).resolve()
    cover_path = Path(args.cover).resolve()
    order.interior_pdf_url = str(interior_path)
    order.cover_pdf_url = str(cover_path)
    await ctx.stores.update_order(order, workspace_id=ctx.workspace_id)
    for path, artifact_type in (
        (interior_path, ARTIFACT_TYPES["interior_pdf"]),
        (cover_path, ARTIFACT_TYPES["cover_pdf"]),
    ):
        await ctx.stores.create_artifact(
            ArtifactRef(
                order_id=order.id,
                artifact_type=artifact_type,
                url=str(path),
                filename=path.name,
                size_bytes=path.stat().st_size,
            ),
            workspace_id=ctx.workspace_id,
        )
    print(f"Attached interior={interior_path} cover={cover_path} to {order.id}")
    return 0


async def cmd_order_confirm(args: argparse.Namespace, ctx: _Context) -> int:
    """Confirm an order (PENDING -> CONFIRMED)."""
    order = await ctx.service.confirm_order(UUID(args.order), workspace_id=ctx.workspace_id)
    print(f"{order.id}  {order.status}")
    return 0


async def cmd_order_preflight(args: argparse.Namespace, ctx: _Context) -> int:
    """Validate an order's attached artifacts against its product format."""
    result = await ctx.service.run_preflight(UUID(args.order), workspace_id=ctx.workspace_id)
    for issue in result.issues:
        print(f"{issue.severity.value}: {issue.code}: {issue.message}")
    if result.passed:
        print(f"preflight PASSED ({result.page_count} pages)")
        return 0
    print("preflight FAILED", file=sys.stderr)
    return 1


async def cmd_order_submit(args: argparse.Namespace, ctx: _Context) -> int:
    """Submit a preflighted order to the (sandbox) fulfillment provider.

    Local artifact paths are uploaded to the provider first — the uploaded
    bytes are exactly the files preflight validated. Remote URLs pass through
    unchanged.
    """
    order = await ctx.order_or_fail(args.order)
    if not _is_remote(order.interior_pdf_url):
        order.interior_pdf_url = await ctx.provider.upload_artifact(order.interior_pdf_url)
        print(f"Uploaded interior -> {order.interior_pdf_url}")
    if not _is_remote(order.cover_pdf_url):
        order.cover_pdf_url = await ctx.provider.upload_artifact(order.cover_pdf_url)
        print(f"Uploaded cover -> {order.cover_pdf_url}")
    await ctx.stores.update_order(order, workspace_id=ctx.workspace_id)
    submitted = await ctx.service.submit_to_fulfillment(
        order.id,
        workspace_id=ctx.workspace_id,
        shipping_address=_address_from_args(args),
        shipping_option=args.option,
        quantity=args.quantity,
    )
    print(
        f"{submitted.id}  {submitted.status}  job={submitted.provider_job_id} "
        f"sandbox={ctx.provider.is_sandbox}"
    )
    return 0


async def cmd_order_show(args: argparse.Namespace, ctx: _Context) -> int:
    """An order's detail view (the order-table widget's detail render)."""
    widget = ctx.widgets.get_order_table_widget()
    if widget is None:  # pragma: no cover - the registry always contributes it
        print("order-table widget missing", file=sys.stderr)
        return 1
    detail = await widget.render_order_detail(UUID(args.order), workspace_id=ctx.workspace_id)
    _emit(detail)
    return 0


async def cmd_order_status(args: argparse.Namespace, ctx: _Context) -> int:
    """Fulfillment status, tracking details, or the status timeline."""
    widget = ctx.widgets.get_fulfillment_status_widget()
    if widget is None:  # pragma: no cover - the registry always contributes it
        print("fulfillment-status widget missing", file=sys.stderr)
        return 1
    payload: Any
    if args.tracking:
        payload = await widget.render_tracking_details(
            UUID(args.order), workspace_id=ctx.workspace_id
        )
    elif args.timeline:
        payload = await widget.get_status_timeline(UUID(args.order), workspace_id=ctx.workspace_id)
    else:
        payload = await widget.render_fulfillment_status(
            UUID(args.order), workspace_id=ctx.workspace_id
        )
    _emit(payload)
    return 0


async def cmd_order_advance(args: argparse.Namespace, ctx: _Context) -> int:
    """Move an order to a new lifecycle status (operator/provider callback)."""
    tracking: dict[str, str] = {}
    if args.tracking_number:
        tracking["tracking_number"] = args.tracking_number
    if args.tracking_url:
        tracking["tracking_url"] = args.tracking_url
    if args.tracking_carrier:
        tracking["tracking_carrier"] = args.tracking_carrier
    order = await ctx.service.update_order_status(
        UUID(args.order),
        OrderStatus(args.status),
        workspace_id=ctx.workspace_id,
        tracking_info=tracking or None,
        error_message=args.error_message or "",
    )
    print(f"{order.id}  {order.status}  {order.tracking_number}")
    return 0


async def cmd_order_cancel(args: argparse.Namespace, ctx: _Context) -> int:
    """Cancel an order (and its provider job when submitted)."""
    order = await ctx.service.cancel_order(UUID(args.order), workspace_id=ctx.workspace_id)
    print(f"{order.id}  {order.status}")
    return 0


async def cmd_order_delete(args: argparse.Namespace, ctx: _Context) -> int:
    """Remove an order from the session."""
    deleted = await ctx.stores.delete_order(UUID(args.order), workspace_id=ctx.workspace_id)
    print("deleted" if deleted else "not found")
    return 0 if deleted else 1


async def cmd_orders(args: argparse.Namespace, ctx: _Context) -> int:
    """The order table (optionally filtered by status or customer)."""
    widget = ctx.widgets.get_order_table_widget()
    if widget is None:  # pragma: no cover - the registry always contributes it
        print("order-table widget missing", file=sys.stderr)
        return 1
    filters: dict[str, Any] = {}
    if args.status:
        filters["status"] = args.status
    if args.customer:
        customer = await ctx.customer_by_email_or_fail(args.customer)
        filters["customer_id"] = str(customer.id)
    table = await widget.render_order_table(
        workspace_id=ctx.workspace_id,
        filters=filters or None,
        limit=args.limit,
        offset=args.offset,
    )
    _emit(table)
    return 0


async def cmd_preflight_files(args: argparse.Namespace, ctx: _Context) -> int:
    """Standalone preflight: validate interior + cover files against a format."""
    interior = await ctx.preflight.preflight_interior(
        args.interior, args.format, root=ctx.artifact_root
    )
    cover = await ctx.preflight.preflight_cover(
        args.cover, args.format, interior.page_count, root=ctx.artifact_root
    )
    for issue in [*interior.issues, *cover.issues]:
        print(f"{issue.severity.value}: {issue.code}: {issue.message}")
    if interior.passed and cover.passed:
        print(f"preflight PASSED ({interior.page_count} pages)")
        return 0
    print("preflight FAILED", file=sys.stderr)
    return 1


# ─────────────────────────────────────────────────────────────────────
# Parser + entry point
# ─────────────────────────────────────────────────────────────────────

_HANDLERS: dict[str, Handler] = {
    "artifact-add": cmd_artifact_add,
    "artifact-delete": cmd_artifact_delete,
    "artifact-get": cmd_artifact_get,
    "artifact-list": cmd_artifact_list,
    "artifact-types": cmd_artifact_types,
    "artifact-update": cmd_artifact_update,
    "customer-create": cmd_customer_create,
    "customer-get": cmd_customer_get,
    "customer-list": cmd_customer_list,
    "customer-orders": cmd_customer_orders,
    "customer-update": cmd_customer_update,
    "estimate": cmd_estimate,
    "format-add": cmd_format_add,
    "format-delete": cmd_format_delete,
    "format-show": cmd_format_show,
    "format-update": cmd_format_update,
    "formats": cmd_formats,
    "health": cmd_health,
    "jobs": cmd_jobs,
    "order-advance": cmd_order_advance,
    "order-attach": cmd_order_attach,
    "order-cancel": cmd_order_cancel,
    "order-confirm": cmd_order_confirm,
    "order-create": cmd_order_create,
    "order-delete": cmd_order_delete,
    "order-preflight": cmd_order_preflight,
    "order-show": cmd_order_show,
    "order-status": cmd_order_status,
    "order-submit": cmd_order_submit,
    "orders": cmd_orders,
    "preflight": cmd_preflight_files,
    "providers": cmd_providers,
    "shipping": cmd_shipping,
    "spine": cmd_spine,
    "wait": cmd_wait,
    "widgets": cmd_widgets,
}


def _add_address_arguments(parser: argparse.ArgumentParser, *, required: bool = True) -> None:
    """The shipping-address arguments the provider-facing commands share."""
    parser.add_argument(
        "--name",
        required=required,
        default="" if not required else None,
        help="recipient name",
    )
    parser.add_argument(
        "--street1",
        required=required,
        default="" if not required else None,
        help="street address",
    )
    parser.add_argument("--street2", default="", help="apartment, suite, unit")
    parser.add_argument("--city", required=required, default="" if not required else None)
    parser.add_argument("--state-code", default="", dest="state_code")
    parser.add_argument(
        "--postcode",
        required=required,
        default="" if not required else None,
    )
    parser.add_argument("--country-code", default="US", dest="country_code")
    parser.add_argument("--phone-number", default="", dest="phone_number")


def _add_format_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--format", required=True, help="product format SKU")


def build_parser() -> argparse.ArgumentParser:
    """The commerce command tree."""
    parser = argparse.ArgumentParser(
        prog="commerce",
        description="Commerce shell path: finalized artifact -> preflight -> sandbox fulfillment order",
    )
    parser.add_argument(
        "--state",
        default=DEFAULT_STATE_FILENAME,
        help=f"session state file (default: ./{DEFAULT_STATE_FILENAME})",
    )
    parser.add_argument(
        "--artifact-root",
        default=None,
        dest="artifact_root",
        help="directory local artifacts and uploads are contained in (default: cwd)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    catalog = sub.add_parser("formats", help="list product formats")
    catalog.add_argument("--binding", help="filter by binding (e.g. perfect, case_wrap)")

    show = sub.add_parser("format-show", help="one format's detail")
    show.add_argument("sku", help="product format SKU")
    show.add_argument("--check-pages", type=int, default=None, dest="check_pages")

    add = sub.add_parser("format-add", help="register a product format (non-book patterns)")
    add.add_argument("sku", help="new product format SKU")
    add.add_argument("--name", required=True)
    add.add_argument("--trim-w", type=float, required=True, dest="trim_w")
    add.add_argument("--trim-h", type=float, required=True, dest="trim_h")
    add.add_argument("--min-pages", type=int, required=True, dest="min_pages")
    add.add_argument("--max-pages", type=int, required=True, dest="max_pages")
    add.add_argument("--binding", required=True)
    add.add_argument("--paper", required=True)
    add.add_argument("--cover-finish", required=True, dest="cover_finish")
    add.add_argument("--interior-color", required=True, dest="interior_color")
    add.add_argument("--print-quality", required=True, dest="print_quality")
    add.add_argument("--base-cents", type=int, required=True, dest="base_cents")
    add.add_argument("--per-page-cents", type=int, required=True, dest="per_page_cents")

    update = sub.add_parser("format-update", help="adjust a registered format")
    update.add_argument("sku", help="product format SKU")
    update.add_argument("--name", default=None)
    update.add_argument("--min-pages", type=int, default=None, dest="min_pages")
    update.add_argument("--max-pages", type=int, default=None, dest="max_pages")

    delete = sub.add_parser("format-delete", help="remove a registered format")
    delete.add_argument("sku", help="product format SKU")

    spine = sub.add_parser("spine", help="spine width for a page count")
    spine.add_argument("pages", type=int)

    estimate = sub.add_parser("estimate", help="cost estimate for a format/page count")
    _add_format_argument(estimate)
    estimate.add_argument("--pages", type=int, required=True)
    estimate.add_argument("--quantity", type=int, default=1)
    estimate.add_argument("--option", default="GROUND_HD", help="shipping level")
    estimate.add_argument("--remote", action="store_true", help="quote via the provider API")
    # An address is optional for estimates: it only steers the international
    # shipping multiplier, so every field defaults to empty.
    _add_address_arguments(estimate, required=False)

    shipping = sub.add_parser("shipping", help="shipping options for a format + address")
    _add_format_argument(shipping)
    _add_address_arguments(shipping)

    providers = sub.add_parser("providers", help="registered fulfillment providers")
    providers.add_argument("--default", help="make this provider type the default")
    providers.add_argument("--unregister", help="remove this provider type")

    sub.add_parser("jobs", help="list the provider's print jobs")
    wait = sub.add_parser("wait", help="wait for a print job to reach a terminal state")
    wait.add_argument("job", help="provider job id")
    wait.add_argument("--interval", type=int, default=60)
    wait.add_argument("--timeout", type=int, default=3600, dest="timeout")
    sub.add_parser("health", help="provider reachability check")
    sub.add_parser("widgets", help="widgets contributed by this package")

    cc = sub.add_parser("customer-create", help="create a customer")
    cc.add_argument("--email", required=True)
    cc.add_argument("--name", required=True)
    cc.add_argument("--phone", default="")
    cg = sub.add_parser("customer-get", help="look up a customer by email")
    cg.add_argument("email")
    cl = sub.add_parser("customer-list", help="list customers")
    cl.add_argument("--limit", type=int, default=50)
    cu = sub.add_parser("customer-update", help="update a customer's contact details")
    cu.add_argument("email")
    cu.add_argument("--name", default="")
    cu.add_argument("--phone", default="")
    co = sub.add_parser("customer-orders", help="a customer's orders")
    co.add_argument("email")
    co.add_argument("--limit", type=int, default=50)

    aa = sub.add_parser("artifact-add", help="register an artifact against an order")
    aa.add_argument("--order", required=True, help="order id")
    aa.add_argument("--path", help="local file path")
    aa.add_argument("--url", help="remote artifact URL")
    aa.add_argument("--type", required=True, choices=sorted(ARTIFACT_TYPES), dest="type")
    aa.add_argument("--mime", default="application/pdf", help="MIME type")
    aa.add_argument("--filename", default=None)
    ag = sub.add_parser("artifact-get", help="one artifact's record")
    ag.add_argument("artifact_id", help="artifact id")
    sub.add_parser("artifact-types", help="artifact types")
    al = sub.add_parser("artifact-list", help="an order's artifacts")
    al.add_argument("--order", required=True)
    au = sub.add_parser("artifact-update", help="fix an artifact's metadata")
    au.add_argument("artifact_id")
    au.add_argument("--filename", default=None)
    au.add_argument("--url", default=None)
    ad = sub.add_parser("artifact-delete", help="remove an artifact record")
    ad.add_argument("artifact_id")

    oc = sub.add_parser("order-create", help="create an order")
    oc.add_argument("--customer", required=True, help="customer email")
    _add_format_argument(oc)
    oc.add_argument("--title", default="")
    oc.add_argument("--price", type=float, default=None, help="quoted price in dollars")
    oc.add_argument("--source-artifact", default=None, dest="source_artifact")

    oa = sub.add_parser("order-attach", help="attach finalized local interior/cover PDFs")
    oa.add_argument("order", help="order id")
    oa.add_argument("--interior", required=True)
    oa.add_argument("--cover", required=True)

    ocf = sub.add_parser("order-confirm", help="confirm an order")
    ocf.add_argument("order")

    op = sub.add_parser("order-preflight", help="preflight an order's artifacts")
    op.add_argument("order")

    os_ = sub.add_parser("order-submit", help="submit to the fulfillment provider")
    os_.add_argument("order")
    os_.add_argument("--option", default="GROUND_HD", help="shipping level")
    os_.add_argument("--quantity", type=int, default=1)
    _add_address_arguments(os_)

    osh = sub.add_parser("order-show", help="order detail view")
    osh.add_argument("order")
    ost = sub.add_parser("order-status", help="fulfillment status / tracking / timeline")
    ost.add_argument("order")
    ost.add_argument("--tracking", action="store_true")
    ost.add_argument("--timeline", action="store_true")

    oadv = sub.add_parser("order-advance", help="move an order to a new status")
    oadv.add_argument("order")
    oadv.add_argument(
        "--status",
        required=True,
        choices=[status.value for status in OrderStatus],
    )
    oadv.add_argument("--tracking-number", default="", dest="tracking_number")
    oadv.add_argument("--tracking-url", default="", dest="tracking_url")
    oadv.add_argument("--tracking-carrier", default="", dest="tracking_carrier")
    oadv.add_argument("--error-message", default="", dest="error_message")

    ocan = sub.add_parser("order-cancel", help="cancel an order")
    ocan.add_argument("order")
    odel = sub.add_parser("order-delete", help="remove an order from the session")
    odel.add_argument("order")

    orders = sub.add_parser("orders", help="the order table")
    orders.add_argument("--status", default=None)
    orders.add_argument("--customer", default=None, help="customer email")
    orders.add_argument("--limit", type=int, default=50)
    orders.add_argument("--offset", type=int, default=0)

    pf = sub.add_parser("preflight", help="validate interior + cover files against a format")
    pf.add_argument("interior")
    pf.add_argument("cover")
    _add_format_argument(pf)

    return parser


async def _dispatch(args: argparse.Namespace, ctx: _Context) -> int:
    """Run one command in the session context."""
    await ctx.seed()
    handler = _HANDLERS[args.command]
    return await handler(args, ctx)


def main(argv: list[str] | None = None) -> int:
    """Console-script entry point."""
    args = build_parser().parse_args(argv)
    ctx = _Context(args)
    try:
        return asyncio.run(_dispatch(args, ctx))
    except (
        CommerceError,
        FulfillmentProviderError,
        FulfillmentProviderNotConfiguredError,
        LuluError,
        RuntimeError,
        ValueError,
        OSError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
