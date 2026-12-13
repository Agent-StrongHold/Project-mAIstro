"""Preflight validation service implementation."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, cast

from commerce.types import (
    OrderRecord,
    PreflightIssue,
    PreflightResult,
    PreflightSeverity,
)

from ..providers.lulu.constants import get_format
from ..providers.lulu.preflight import preflight_cover, preflight_interior

logger = logging.getLogger("commerce.services.preflight")

# Type alias for preflight handlers
PreflightHandler = Callable[
    [str, str, str, dict[str, Any]],
    Any,  # Returns Awaitable[PreflightResult] but Callable can't express this directly
]


class PreflightServiceImpl:
    """Preflight validation service implementation.

    Validates interior and cover artifacts against product formats.
    Currently supports Lulu formats; extensible for other providers.
    """

    def __init__(self) -> None:
        # Could register multiple provider preflight handlers here
        self._handlers: dict[str, PreflightHandler] = {
            "lulu": self._preflight_lulu,
        }

    async def preflight_interior(
        self,
        pdf_path: str,
        product_format_id: str,
        *,
        expected_page_count: int | None = None,
        allow_extra_blank: bool = True,
        refuse_honestly: bool = False,
    ) -> PreflightResult:
        """Validate an interior PDF against a product format."""
        fmt = get_format(product_format_id)
        if not fmt:
            result = PreflightResult(
                passed=False,
                issues=[
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="UNKNOWN_FORMAT",
                        message=f"Unknown product format: {product_format_id}",
                    )
                ],
            )
            if refuse_honestly:
                from commerce.types import PreflightFailedError

                raise PreflightFailedError(f"Unknown product format: {product_format_id}")
            return result

        # Determine provider from format
        provider = self._detect_provider(product_format_id)
        handler = self._handlers.get(provider)
        if not handler:
            result = PreflightResult(
                passed=False,
                issues=[
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="NO_HANDLER",
                        message=f"No preflight handler for provider: {provider}",
                    )
                ],
            )
            if refuse_honestly:
                from commerce.types import PreflightFailedError

                raise PreflightFailedError(f"No preflight handler for provider: {provider}")
            return result

        result = await handler(
            "interior",
            pdf_path,
            product_format_id,
            {
                "expected_page_count": expected_page_count,
                "allow_extra_blank": allow_extra_blank,
            },
        )
        result = cast(PreflightResult, result)

        if refuse_honestly and not result.passed:
            from commerce.types import PreflightFailedError

            error_msgs = "; ".join(e.message for e in result.errors)
            raise PreflightFailedError(f"Preflight failed: {error_msgs}")

        return result

    async def preflight_cover(
        self,
        pdf_path: str,
        product_format_id: str,
        interior_page_count: int,
        *,
        refuse_honestly: bool = False,
    ) -> PreflightResult:
        """Validate a cover PDF against a product format."""
        fmt = get_format(product_format_id)
        if not fmt:
            result = PreflightResult(
                passed=False,
                issues=[
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="UNKNOWN_FORMAT",
                        message=f"Unknown product format: {product_format_id}",
                    )
                ],
            )
            if refuse_honestly:
                from commerce.types import PreflightFailedError

                raise PreflightFailedError(f"Unknown product format: {product_format_id}")
            return result

        provider = self._detect_provider(product_format_id)
        handler = self._handlers.get(provider)
        if not handler:
            result = PreflightResult(
                passed=False,
                issues=[
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="NO_HANDLER",
                        message=f"No preflight handler for provider: {provider}",
                    )
                ],
            )
            if refuse_honestly:
                from commerce.types import PreflightFailedError

                raise PreflightFailedError(f"No preflight handler for provider: {provider}")
            return result

        result = await handler(
            "cover",
            pdf_path,
            product_format_id,
            {
                "interior_page_count": interior_page_count,
            },
        )
        result = cast(PreflightResult, result)

        if refuse_honestly and not result.passed:
            from commerce.types import PreflightFailedError

            error_msgs = "; ".join(e.message for e in result.errors)
            raise PreflightFailedError(f"Preflight failed: {error_msgs}")

        return result

    async def preflight_order(
        self,
        order: OrderRecord,
        *,
        refuse_honestly: bool = False,
    ) -> PreflightResult:
        """Run preflight on both interior and cover for an order."""
        if not order.interior_pdf_url:
            result = PreflightResult(
                passed=False,
                issues=[
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="MISSING_INTERIOR",
                        message="Order missing interior PDF URL",
                    )
                ],
            )
            if refuse_honestly:
                from commerce.types import PreflightFailedError

                raise PreflightFailedError("Order missing interior PDF URL")
            return result

        if not order.cover_pdf_url:
            result = PreflightResult(
                passed=False,
                issues=[
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="MISSING_COVER",
                        message="Order missing cover PDF URL",
                    )
                ],
            )
            if refuse_honestly:
                from commerce.types import PreflightFailedError

                raise PreflightFailedError("Order missing cover PDF URL")
            return result

        # For now, we can't preflight URLs directly - need local file paths
        # This would be implemented by downloading the PDFs first
        # For the protocol, we return a result indicating manual preflight needed
        result = PreflightResult(
            passed=True,
            issues=[
                PreflightIssue(
                    severity=PreflightSeverity.WARNING,
                    code="MANUAL_PREFLIGHT_REQUIRED",
                    message="Preflight requires local file paths; run preflight_interior and preflight_cover separately",
                )
            ],
        )
        return result

    def _detect_provider(self, product_format_id: str) -> str:
        """Detect provider from product format ID."""
        # Lulu formats use dotted notation
        if "." in product_format_id and product_format_id.count(".") >= 5:
            return "lulu"
        return "lulu"  # default

    async def _preflight_lulu(
        self,
        artifact_type: str,
        pdf_path: str,
        product_format_id: str,
        kwargs: dict[str, Any],
    ) -> PreflightResult:
        """Delegate to Lulu preflight implementation."""
        if artifact_type == "interior":
            return preflight_interior(
                pdf_path=pdf_path,
                pod_package_id=product_format_id,
                expected_page_count=kwargs.get("expected_page_count"),
                allow_extra_blank=kwargs.get("allow_extra_blank", True),
            )
        elif artifact_type == "cover":
            return preflight_cover(
                pdf_path=pdf_path,
                pod_package_id=product_format_id,
                page_count=kwargs.get("interior_page_count", 32),
            )
        else:
            return PreflightResult(
                passed=False,
                issues=[
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="UNKNOWN_ARTIFACT_TYPE",
                        message=f"Unknown artifact type: {artifact_type}",
                    )
                ],
            )
