"""Commerce types: enums, dataclasses, and domain errors.

All runtime data flows through these types. The persistence layer
serialises/deserialises to/from storage; the API layer serialises
to/from JSON. Neither layer is imported here.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID, uuid4

# maistro-core ships no py.typed marker yet, so its modules are untyped here.
from maistro.types.errors import AgentError

# ─────────────────────────────────────────────────────────────────────
# Enums
# ─────────────────────────────────────────────────────────────────────


class OrderStatus(StrEnum):
    """Order lifecycle status.

    Values mirror the BookMaker POC but are generic enough for
    any commerce pattern.
    """

    PENDING = "PENDING"  # Order created, awaiting payment/confirmation
    CONFIRMED = "CONFIRMED"  # Payment confirmed, ready for processing
    PREFLIGHTING = "PREFLIGHTING"  # Validating artifacts against product format
    PREFLIGHT_FAILED = "PREFLIGHT_FAILED"  # Artifacts failed preflight
    SUBMITTING = "SUBMITTING"  # Submitting to fulfillment provider
    SUBMITTED = "SUBMITTED"  # Accepted by fulfillment provider
    PRODUCING = "PRODUCING"  # In production (printing, manufacturing)
    SHIPPED = "SHIPPED"  # Shipped to customer
    DELIVERED = "DELIVERED"  # Delivered to customer
    FULFILLED = "FULFILLED"  # Complete (delivered + any post-sale)
    CANCELLED = "CANCELLED"  # Cancelled by user or system
    FAILED = "FAILED"  # Terminal failure (provider error, etc.)


class FulfillmentProviderType(StrEnum):
    """Known fulfillment provider types."""

    LULU = "lulu"  # Print-on-demand books
    CUSTOM = "custom"  # Extensible for other providers


class PreflightSeverity(StrEnum):
    """Preflight issue severity."""

    ERROR = "error"
    WARNING = "warning"


class ArtifactType(StrEnum):
    """Types of artifacts an order may reference."""

    INTERIOR_PDF = "interior_pdf"
    COVER_PDF = "cover_pdf"
    SOURCE_FILE = "source_file"
    PROOF_PDF = "proof_pdf"
    FINAL_PDF = "final_pdf"
    OTHER = "other"


# ─────────────────────────────────────────────────────────────────────
# Value objects
# ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Money:
    """Monetary amount in minor units (cents) to avoid float issues."""

    amount_cents: int
    currency: str = "USD"

    @property
    def amount_dollars(self) -> float:
        return self.amount_cents / 100.0

    @classmethod
    def from_dollars(cls, dollars: float, currency: str = "USD") -> Money:
        return cls(amount_cents=round(dollars * 100), currency=currency)

    def __str__(self) -> str:
        return f"{self.currency} {self.amount_dollars:.2f}"

    def __add__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        if self.currency != other.currency:
            raise ValueError(f"Currency mismatch: {self.currency} vs {other.currency}")
        return Money(self.amount_cents + other.amount_cents, self.currency)

    def __sub__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        if self.currency != other.currency:
            raise ValueError(f"Currency mismatch: {self.currency} vs {other.currency}")
        return Money(self.amount_cents - other.amount_cents, self.currency)

    def __mul__(self, multiplier: int | float) -> Money:
        if not isinstance(multiplier, (int, float)):
            return NotImplemented
        return Money(round(self.amount_cents * multiplier), self.currency)

    def __rmul__(self, multiplier: int | float) -> Money:
        return self.__mul__(multiplier)

    def __truediv__(self, divisor: int | float) -> Money:
        if not isinstance(divisor, (int, float)):
            return NotImplemented
        if divisor == 0:
            raise ZeroDivisionError("Cannot divide by zero")
        return Money(round(self.amount_cents / divisor), self.currency)


@dataclass(frozen=True)
class ProductFormat:
    """Product format specification (trim, bleed, binding, paper, etc.).

    Mirrors the Lulu dotted SKU format but generic for any POD provider.
    """

    id: str  # Provider-specific SKU (e.g., Lulu dotted format)
    name: str  # Human-readable name
    trim_size_in: tuple[float, float]  # (width, height) in inches
    bleed_size_in: tuple[float, float]  # (width, height) in inches with bleed
    min_pages: int
    max_pages: int
    binding: str  # e.g., "perfect", "case_wrap", "saddle_stitch"
    paper: str  # e.g., "60# uncoated white", "80# coated white"
    cover_finish: str  # e.g., "matte", "gloss"
    interior_color: str  # e.g., "full_color", "bw"
    print_quality: str  # e.g., "standard", "premium"
    base_price_cents: int  # Base cost in cents
    per_page_price_cents: int  # Per-page cost in cents

    @property
    def base_price(self) -> Money:
        return Money(self.base_price_cents)

    @property
    def per_page_price(self) -> Money:
        return Money(self.per_page_price_cents)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "trim_size_in": list(self.trim_size_in),
            "bleed_size_in": list(self.bleed_size_in),
            "min_pages": self.min_pages,
            "max_pages": self.max_pages,
            "binding": self.binding,
            "paper": self.paper,
            "cover_finish": self.cover_finish,
            "interior_color": self.interior_color,
            "print_quality": self.print_quality,
            "base_price_cents": self.base_price_cents,
            "per_page_price_cents": self.per_page_price_cents,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProductFormat:
        """Rebuild a product format from its serialized form."""
        return cls(
            id=data["id"],
            name=data["name"],
            trim_size_in=(float(data["trim_size_in"][0]), float(data["trim_size_in"][1])),
            bleed_size_in=(float(data["bleed_size_in"][0]), float(data["bleed_size_in"][1])),
            min_pages=int(data["min_pages"]),
            max_pages=int(data["max_pages"]),
            binding=data["binding"],
            paper=data["paper"],
            cover_finish=data["cover_finish"],
            interior_color=data["interior_color"],
            print_quality=data["print_quality"],
            base_price_cents=int(data["base_price_cents"]),
            per_page_price_cents=int(data["per_page_price_cents"]),
        )

    def estimate_print_cost(self, page_count: int, quantity: int = 1) -> Money:
        """Estimate print cost for given page count and quantity."""
        unit_cents = self.base_price_cents + (page_count * self.per_page_price_cents)
        return Money(unit_cents * quantity)

    def validate_page_count(self, page_count: int) -> tuple[bool, list[str]]:
        """Validate page count against format constraints. Returns (valid, errors)."""
        errors = []
        if page_count < self.min_pages:
            errors.append(f"Page count {page_count} below minimum {self.min_pages}")
        if page_count > self.max_pages:
            errors.append(f"Page count {page_count} exceeds maximum {self.max_pages}")
        if page_count % 2 != 0:
            errors.append(f"Page count {page_count} must be even for {self.binding} binding")
        return (len(errors) == 0, errors)


@dataclass(frozen=True)
class ShippingAddress:
    """Shipping address for fulfillment."""

    name: str
    street1: str
    street2: str = ""
    city: str = ""
    state_code: str = ""
    postcode: str = ""
    country_code: str = "US"
    phone_number: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "street1": self.street1,
            "street2": self.street2,
            "city": self.city,
            "state_code": self.state_code,
            "postcode": self.postcode,
            "country_code": self.country_code,
            "phone_number": self.phone_number,
        }

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> ShippingAddress:
        return cls(
            name=data.get("name", ""),
            street1=data.get("street1", ""),
            street2=data.get("street2", ""),
            city=data.get("city", ""),
            state_code=data.get("state_code", ""),
            postcode=data.get("postcode", ""),
            country_code=data.get("country_code", "US"),
            phone_number=data.get("phone_number", ""),
        )


@dataclass(frozen=True)
class ShippingOption:
    """Shipping option from a fulfillment provider."""

    id: str
    name: str
    description: str
    estimated_days: int | None = None


@dataclass(frozen=True)
class ArtifactRef:
    """Reference to an artifact (PDF, image, etc.) associated with an order."""

    id: str = field(default_factory=lambda: str(uuid4()))
    order_id: UUID | None = None
    artifact_type: ArtifactType = ArtifactType.OTHER
    url: str = ""
    filename: str = ""
    size_bytes: int = 0
    mime_type: str = "application/pdf"
    page_count: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "order_id": str(self.order_id) if self.order_id else None,
            "artifact_type": self.artifact_type.value,
            "url": self.url,
            "filename": self.filename,
            "size_bytes": self.size_bytes,
            "mime_type": self.mime_type,
            "page_count": self.page_count,
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ArtifactRef:
        """Rebuild an artifact reference from its serialized form."""
        return cls(
            id=data.get("id") or str(uuid4()),
            order_id=_maybe_uuid(data.get("order_id")),
            artifact_type=ArtifactType(data.get("artifact_type", ArtifactType.OTHER.value)),
            url=data.get("url", ""),
            filename=data.get("filename", ""),
            size_bytes=int(data.get("size_bytes", 0)),
            mime_type=data.get("mime_type", "application/pdf"),
            page_count=data.get("page_count"),
            metadata=dict(data.get("metadata") or {}),
            created_at=_maybe_datetime(data.get("created_at")) or datetime.now(UTC),
        )


@dataclass(frozen=True)
class CostBreakdown:
    """Detailed cost breakdown for an order."""

    print_cost: Money
    shipping_cost: Money
    tax_cost: Money = field(default_factory=lambda: Money(0))
    discount: Money = field(default_factory=lambda: Money(0))
    total: Money = field(default_factory=lambda: Money(0))

    @classmethod
    def calculate(
        cls,
        print_cost: Money,
        shipping_cost: Money,
        tax_cost: Money | None = None,
        discount: Money | None = None,
    ) -> CostBreakdown:
        tax = tax_cost or Money(0)
        disc = discount or Money(0)
        total_cents = (
            print_cost.amount_cents
            + shipping_cost.amount_cents
            + tax.amount_cents
            - disc.amount_cents
        )
        return cls(
            print_cost=print_cost,
            shipping_cost=shipping_cost,
            tax_cost=tax,
            discount=disc,
            total=Money(total_cents, print_cost.currency),
        )


@dataclass(frozen=True)
class PreflightIssue:
    """A single preflight validation issue."""

    severity: PreflightSeverity
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PreflightResult:
    """Result of a preflight validation."""

    passed: bool
    issues: list[PreflightIssue] = field(default_factory=list)
    page_count: int = 0
    page_width_pt: float = 0.0
    page_height_pt: float = 0.0

    @property
    def errors(self) -> list[PreflightIssue]:
        return [i for i in self.issues if i.severity == PreflightSeverity.ERROR]

    @property
    def warnings(self) -> list[PreflightIssue]:
        return [i for i in self.issues if i.severity == PreflightSeverity.WARNING]


# ─────────────────────────────────────────────────────────────────────
# Mutable records (for persistence/API layers)
# ─────────────────────────────────────────────────────────────────────


@dataclass
class CustomerRecord:
    """Customer record for order association."""

    id: UUID = field(default_factory=uuid4)
    email: str = ""
    name: str = ""
    phone: str = ""
    source: str = ""
    source_id: str = ""
    email_consent: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "email": self.email,
            "name": self.name,
            "phone": self.phone,
            "source": self.source,
            "source_id": self.source_id,
            "email_consent": self.email_consent,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CustomerRecord:
        """Rebuild a customer from its serialized form (persistence round-trip)."""
        return cls(
            id=_maybe_uuid(data.get("id")) or uuid4(),
            email=data.get("email", ""),
            name=data.get("name", ""),
            phone=data.get("phone", ""),
            source=data.get("source", ""),
            source_id=data.get("source_id", ""),
            email_consent=bool(data.get("email_consent", False)),
            created_at=_maybe_datetime(data.get("created_at")) or datetime.now(UTC),
            updated_at=_maybe_datetime(data.get("updated_at")) or datetime.now(UTC),
        )


@dataclass
class OrderRecord:
    """Order record — the central commerce entity.

    Status lifecycle:
    PENDING -> CONFIRMED -> PREFLIGHTING -> (PREFLIGHT_FAILED | SUBMITTING)
    SUBMITTING -> SUBMITTED -> PRODUCING -> SHIPPED -> DELIVERED -> FULFILLED
    Any state -> CANCELLED / FAILED
    """

    id: UUID = field(default_factory=uuid4)
    customer_id: UUID | None = None
    workspace_id: UUID | None = None  # Links to Workspace for pattern ownership
    product_format_id: str = ""  # References ProductFormat.id
    status: str = OrderStatus.PENDING.value
    variables: dict[str, Any] = field(
        default_factory=dict
    )  # Template variables, customization data

    # Artifact references
    interior_pdf_url: str = ""
    cover_pdf_url: str = ""
    source_artifact_id: UUID | None = None  # Links to originating canvas/asset

    # Fulfillment tracking
    provider_type: str = FulfillmentProviderType.LULU.value
    provider_job_id: str = ""
    provider_external_id: str = ""
    tracking_number: str = ""
    tracking_url: str = ""
    tracking_carrier: str = ""

    # Pricing
    price_paid_cents: int = 0
    print_cost_cents: int = 0
    shipping_cost_cents: int = 0
    tax_cost_cents: int = 0

    # Error handling
    error_message: str = ""
    error_code: str = ""

    # Timestamps
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    confirmed_at: datetime | None = None
    submitted_at: datetime | None = None
    shipped_at: datetime | None = None
    delivered_at: datetime | None = None

    @property
    def price_paid(self) -> Money:
        return Money(self.price_paid_cents)

    @property
    def print_cost(self) -> Money:
        return Money(self.print_cost_cents)

    @property
    def shipping_cost(self) -> Money:
        return Money(self.shipping_cost_cents)

    @property
    def tax_cost(self) -> Money:
        return Money(self.tax_cost_cents)

    @property
    def total_cost(self) -> Money:
        return Money(
            self.print_cost_cents + self.shipping_cost_cents + self.tax_cost_cents,
            self.price_paid.currency if self.price_paid_cents else "USD",
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "customer_id": str(self.customer_id) if self.customer_id else None,
            "workspace_id": str(self.workspace_id) if self.workspace_id else None,
            "product_format_id": self.product_format_id,
            "status": self.status,
            "variables": self.variables,
            "interior_pdf_url": self.interior_pdf_url,
            "cover_pdf_url": self.cover_pdf_url,
            "source_artifact_id": str(self.source_artifact_id) if self.source_artifact_id else None,
            "provider_type": self.provider_type,
            "provider_job_id": self.provider_job_id,
            "provider_external_id": self.provider_external_id,
            "tracking_number": self.tracking_number,
            "tracking_url": self.tracking_url,
            "tracking_carrier": self.tracking_carrier,
            "price_paid_cents": self.price_paid_cents,
            "print_cost_cents": self.print_cost_cents,
            "shipping_cost_cents": self.shipping_cost_cents,
            "tax_cost_cents": self.tax_cost_cents,
            "price_paid": str(self.price_paid),
            "print_cost": str(self.print_cost),
            "shipping_cost": str(self.shipping_cost),
            "tax_cost": str(self.tax_cost),
            "total_cost": str(self.total_cost),
            "error_message": self.error_message,
            "error_code": self.error_code,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "confirmed_at": self.confirmed_at.isoformat() if self.confirmed_at else None,
            "submitted_at": self.submitted_at.isoformat() if self.submitted_at else None,
            "shipped_at": self.shipped_at.isoformat() if self.shipped_at else None,
            "delivered_at": self.delivered_at.isoformat() if self.delivered_at else None,
        }

    def can_transition_to(self, new_status: OrderStatus) -> bool:
        """Check if status transition is valid."""
        valid_transitions = {
            OrderStatus.PENDING: {OrderStatus.CONFIRMED, OrderStatus.CANCELLED},
            OrderStatus.CONFIRMED: {OrderStatus.PREFLIGHTING, OrderStatus.CANCELLED},
            OrderStatus.PREFLIGHTING: {
                OrderStatus.PREFLIGHT_FAILED,
                OrderStatus.SUBMITTING,
                OrderStatus.CANCELLED,
            },
            OrderStatus.PREFLIGHT_FAILED: {OrderStatus.PREFLIGHTING, OrderStatus.CANCELLED},
            OrderStatus.SUBMITTING: {
                OrderStatus.SUBMITTED,
                OrderStatus.FAILED,
                OrderStatus.CANCELLED,
            },
            OrderStatus.SUBMITTED: {
                OrderStatus.PRODUCING,
                OrderStatus.FAILED,
                OrderStatus.CANCELLED,
            },
            OrderStatus.PRODUCING: {OrderStatus.SHIPPED, OrderStatus.FAILED, OrderStatus.CANCELLED},
            OrderStatus.SHIPPED: {OrderStatus.DELIVERED, OrderStatus.FAILED},
            OrderStatus.DELIVERED: {OrderStatus.FULFILLED},
            OrderStatus.FULFILLED: set(),
            OrderStatus.CANCELLED: set(),
            OrderStatus.FAILED: {OrderStatus.CANCELLED},
        }
        current = OrderStatus(self.status)
        return new_status in valid_transitions.get(current, set())

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OrderRecord:
        """Rebuild an order from its serialized form (persistence round-trip)."""
        return cls(
            id=_maybe_uuid(data.get("id")) or uuid4(),
            customer_id=_maybe_uuid(data.get("customer_id")),
            workspace_id=_maybe_uuid(data.get("workspace_id")),
            product_format_id=data.get("product_format_id", ""),
            status=data.get("status", OrderStatus.PENDING.value),
            variables=dict(data.get("variables") or {}),
            interior_pdf_url=data.get("interior_pdf_url", ""),
            cover_pdf_url=data.get("cover_pdf_url", ""),
            source_artifact_id=_maybe_uuid(data.get("source_artifact_id")),
            provider_type=data.get("provider_type", FulfillmentProviderType.LULU.value),
            provider_job_id=data.get("provider_job_id", ""),
            provider_external_id=data.get("provider_external_id", ""),
            tracking_number=data.get("tracking_number", ""),
            tracking_url=data.get("tracking_url", ""),
            tracking_carrier=data.get("tracking_carrier", ""),
            price_paid_cents=int(data.get("price_paid_cents", 0)),
            print_cost_cents=int(data.get("print_cost_cents", 0)),
            shipping_cost_cents=int(data.get("shipping_cost_cents", 0)),
            tax_cost_cents=int(data.get("tax_cost_cents", 0)),
            error_message=data.get("error_message", ""),
            error_code=data.get("error_code", ""),
            created_at=_maybe_datetime(data.get("created_at")) or datetime.now(UTC),
            updated_at=_maybe_datetime(data.get("updated_at")) or datetime.now(UTC),
            confirmed_at=_maybe_datetime(data.get("confirmed_at")),
            submitted_at=_maybe_datetime(data.get("submitted_at")),
            shipped_at=_maybe_datetime(data.get("shipped_at")),
            delivered_at=_maybe_datetime(data.get("delivered_at")),
        )


# ─────────────────────────────────────────────────────────────────────
# Domain errors
# ─────────────────────────────────────────────────────────────────────


class CommerceError(AgentError):
    """Base error for all commerce domain errors."""

    code = "COMMERCE_ERROR"


class OrderNotFoundError(CommerceError):
    code = "ORDER_NOT_FOUND"


class OrderStatusTransitionError(CommerceError):
    code = "ORDER_STATUS_TRANSITION_INVALID"


class CustomerNotFoundError(CommerceError):
    code = "CUSTOMER_NOT_FOUND"


class ProductFormatNotFoundError(CommerceError):
    code = "PRODUCT_FORMAT_NOT_FOUND"


class PreflightFailedError(CommerceError):
    """Raised when preflight validation fails and refuse_honestly is True."""

    code = "PREFLIGHT_FAILED"


class FulfillmentProviderError(CommerceError):
    """Fulfillment provider returned an error."""

    code = "FULFILLMENT_PROVIDER_ERROR"


class FulfillmentProviderNotConfiguredError(CommerceError):
    """Fulfillment provider credentials not configured."""

    code = "FULFILLMENT_PROVIDER_NOT_CONFIGURED"


class ArtifactNotFoundError(CommerceError):
    code = "ARTIFACT_NOT_FOUND"


class InvalidArtifactError(CommerceError):
    code = "INVALID_ARTIFACT"


class CostEstimationError(CommerceError):
    code = "COST_ESTIMATION_ERROR"


# ─────────────────────────────────────────────────────────────────────
# Deserialization helpers
# ─────────────────────────────────────────────────────────────────────


def _maybe_uuid(value: Any) -> UUID | None:
    """Parse an optional serialized UUID (``""``/``None`` read as absent)."""
    return UUID(value) if value else None


def _maybe_datetime(value: Any) -> datetime | None:
    """Parse an optional ISO-8601 timestamp (``""``/``None`` read as absent)."""
    return datetime.fromisoformat(value) if value else None


# ─────────────────────────────────────────────────────────────────────
# Validation helpers
# ─────────────────────────────────────────────────────────────────────


def validate_shipping_address(address: ShippingAddress) -> list[str]:
    """Validate a shipping address. Returns list of errors (empty if valid)."""
    errors = []
    if not address.name.strip():
        errors.append("name is required")
    if not address.street1.strip():
        errors.append("street1 is required")
    if not address.city.strip():
        errors.append("city is required")
    if not address.postcode.strip():
        errors.append("postcode is required")
    if not address.country_code.strip():
        errors.append("country_code is required")
    return errors
