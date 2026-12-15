"""Commerce package — Order, FulfillmentProvider, Preflight protocols and widgets.

This package provides reusable commerce protocols for the mAIstro's Workshop platform.
"""

from __future__ import annotations

from .protocols import (
    ArtifactStore,
    CommerceService,
    CommerceWidgetRegistry,
    CustomerStore,
    FulfillmentProvider,
    FulfillmentProviderRegistry,
    FulfillmentStatusWidget,
    OrderStore,
    OrderTableWidget,
    PreflightService,
    ProductFormatStore,
)
from .providers.lulu import (
    BLEED_MARGIN_IN,
    DEFAULT_PACKAGE,
    PICTURE_BOOK_FORMATS,
    SHIPPING_LEVELS,
    SPINE_WIDTH_FORMULA_PAPERBACK,
    LuluApiError,
    LuluAuthError,
    LuluClient,
    LuluError,
    LuluFulfillmentProvider,
    get_format,
    list_formats,
    resolve_format_id,
)
from .services import (
    CommerceServiceImpl,
    FulfillmentProviderRegistryImpl,
    PreflightServiceImpl,
)
from .types import (
    ArtifactNotFoundError,
    ArtifactRef,
    ArtifactType,
    CostBreakdown,
    CostEstimationError,
    CustomerRecord,
    FulfillmentProviderError,
    FulfillmentProviderType,
    InvalidArtifactError,
    Money,
    OrderRecord,
    OrderStatus,
    PreflightIssue,
    PreflightResult,
    PreflightSeverity,
    ProductFormat,
    ShippingAddress,
    ShippingOption,
)
from .widgets import (
    CommerceWidgetRegistryImpl,
    FulfillmentStatusWidgetImpl,
    OrderTableWidgetImpl,
)

__version__ = "0.1.0"

__all__ = [
    "BLEED_MARGIN_IN",
    "DEFAULT_PACKAGE",
    "PICTURE_BOOK_FORMATS",
    "SHIPPING_LEVELS",
    "SPINE_WIDTH_FORMULA_PAPERBACK",
    # Types
    "ArtifactNotFoundError",
    "ArtifactRef",
    # Protocols
    "ArtifactStore",
    "ArtifactType",
    "CommerceService",
    # Services
    "CommerceServiceImpl",
    "CommerceWidgetRegistry",
    "CommerceWidgetRegistryImpl",
    "CostBreakdown",
    "CostEstimationError",
    "CustomerRecord",
    "CustomerStore",
    "FulfillmentProvider",
    "FulfillmentProviderError",
    "FulfillmentProviderRegistry",
    "FulfillmentProviderRegistryImpl",
    "FulfillmentProviderType",
    "FulfillmentStatusWidget",
    "FulfillmentStatusWidgetImpl",
    "InvalidArtifactError",
    "LuluApiError",
    "LuluAuthError",
    # Lulu Provider
    "LuluClient",
    "LuluError",
    "LuluFulfillmentProvider",
    "Money",
    "OrderRecord",
    "OrderStatus",
    "OrderStore",
    "OrderTableWidget",
    # Widgets
    "OrderTableWidgetImpl",
    "PreflightIssue",
    "PreflightResult",
    "PreflightService",
    "PreflightServiceImpl",
    "PreflightSeverity",
    "ProductFormat",
    "ProductFormatStore",
    "ShippingAddress",
    "ShippingOption",
    "get_format",
    "list_formats",
    "resolve_format_id",
]
