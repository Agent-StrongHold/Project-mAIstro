"""Preflight validation service implementation.

The order-level gate is the honest gate: an order may only reach SUBMITTING
when its interior and cover artifacts were actually validated against the
product format. Artifacts the service cannot read (remote URLs) are refused
with an error — never waved through (#2864 "refuses honestly").
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from pypdf import PdfReader

from commerce.types import (
    OrderRecord,
    PreflightIssue,
    PreflightResult,
    PreflightSeverity,
)

from ..providers.lulu.constants import get_format
from ..providers.lulu.preflight import (
    contained_pdf_path,
    preflight_cover,
    preflight_interior,
)

logger = logging.getLogger("commerce.services.preflight")

# Type alias for preflight handlers
PreflightHandler = Callable[
    [str, str, str, dict[str, Any]],
    Any,  # Returns Awaitable[PreflightResult] but Callable can't express this directly
]

#: Generic (non-provider-catalog) artifact size cap in MB.
MAX_ARTIFACT_MB = 300


def _failed(code: str, message: str) -> PreflightResult:
    """A failed result carrying a single error issue."""
    return PreflightResult(
        passed=False,
        issues=[PreflightIssue(severity=PreflightSeverity.ERROR, code=code, message=message)],
    )


def _local_artifact_path(url: str) -> str | None:
    """The local filesystem path an artifact URL names, or None for remote URLs.

    ``file://`` URLs count as local (they name a path on this machine); any
    other scheme (``https://``, ``s3://`` …) is remote and cannot be validated
    here — the caller must attach a local copy instead.
    """
    if url.startswith("file://"):
        return url.removeprefix("file://")
    if "://" in url:
        return None
    return url


def _read_artifact(pdf_path: str, root: str | None) -> tuple[PdfReader, str] | PreflightResult:
    """Contained, readable PDF for an artifact — or the honest failed result.

    The ``exists``/``PdfReader`` sinks run only after the containment guard on
    the canonical path, mirroring the provider preflight module's dominance
    shape.
    """
    try:
        candidate = contained_pdf_path(pdf_path, root=root)
    except ValueError as exc:
        return _failed("PATH_OUTSIDE_ROOT", str(exc))
    if not os.path.exists(candidate):
        return _failed("FILE_NOT_FOUND", f"PDF not found: {candidate}")
    try:
        return PdfReader(candidate), candidate
    except Exception as e:
        return _failed("INVALID_PDF", f"Cannot read PDF: {e}")


def _size_issues(candidate: str) -> list[PreflightIssue]:
    """File-size sanity issues for an attached artifact."""
    size_mb = os.path.getsize(candidate) / (1024 * 1024)
    if size_mb > MAX_ARTIFACT_MB:
        return [
            PreflightIssue(
                severity=PreflightSeverity.ERROR,
                code="FILE_TOO_LARGE",
                message=f"PDF is {size_mb:.1f}MB, maximum {MAX_ARTIFACT_MB}MB",
                details={"file_size_mb": round(size_mb, 1), "max_mb": MAX_ARTIFACT_MB},
            )
        ]
    return []


class PreflightServiceImpl:
    """Preflight validation service implementation.

    Validates interior and cover artifacts against product formats. The Lulu
    catalog path runs the provider's full PDF validation; any other product
    format is validated generically against the configured format store (page
    constraints, cover single-page, size sanity).
    """

    def __init__(
        self,
        format_store: Any = None,
        preflight_root: str | None = None,
    ) -> None:
        """``format_store`` backs the generic (non-Lulu-catalog) validation path;
        ``preflight_root`` bounds which local paths preflight may read (default:
        the provider module's containment root)."""
        self._format_store = format_store
        self._preflight_root = preflight_root
        self._handlers: dict[str, PreflightHandler] = {
            "lulu": self._preflight_lulu,
            "generic": self._preflight_generic,
        }

    async def preflight_interior(
        self,
        pdf_path: str,
        product_format_id: str,
        *,
        expected_page_count: int | None = None,
        allow_extra_blank: bool = True,
        refuse_honestly: bool = False,
        root: str | None = None,
    ) -> PreflightResult:
        """Validate an interior PDF against a product format.

        ``root`` overrides the service's containment root for this call.
        """
        result = await self._run_handler(
            "interior",
            pdf_path,
            product_format_id,
            {
                "expected_page_count": expected_page_count,
                "allow_extra_blank": allow_extra_blank,
                "root": root if root is not None else self._preflight_root,
            },
        )
        if refuse_honestly and not result.passed:
            raise self._preflight_failure(result)
        return result

    async def preflight_cover(
        self,
        pdf_path: str,
        product_format_id: str,
        interior_page_count: int,
        *,
        refuse_honestly: bool = False,
        root: str | None = None,
    ) -> PreflightResult:
        """Validate a cover PDF against a product format.

        ``root`` overrides the service's containment root for this call.
        """
        result = await self._run_handler(
            "cover",
            pdf_path,
            product_format_id,
            {
                "interior_page_count": interior_page_count,
                "root": root if root is not None else self._preflight_root,
            },
        )
        if refuse_honestly and not result.passed:
            raise self._preflight_failure(result)
        return result

    async def preflight_order(
        self,
        order: OrderRecord,
        *,
        refuse_honestly: bool = False,
    ) -> PreflightResult:
        """Run preflight on both artifacts for an order.

        Only locally readable artifacts can be validated: remote URLs are
        refused with ``ARTIFACT_NOT_LOCAL`` rather than waved through, so the
        SUBMITTING transition is always backed by a real validation.
        """
        result = self._missing_artifact_result(order)
        if result is None:
            interior_path = _local_artifact_path(order.interior_pdf_url)
            cover_path = _local_artifact_path(order.cover_pdf_url)
            if interior_path is None or cover_path is None:
                result = _failed(
                    "ARTIFACT_NOT_LOCAL",
                    "Preflight validates local files; attach local copies of the "
                    "interior and cover artifacts (remote URLs cannot be validated here)",
                )
            else:
                interior = await self._run_handler(
                    "interior",
                    interior_path,
                    order.product_format_id,
                    {"root": self._preflight_root},
                )
                cover = await self._run_handler(
                    "cover",
                    cover_path,
                    order.product_format_id,
                    {
                        "interior_page_count": interior.page_count,
                        "root": self._preflight_root,
                    },
                )
                result = self._merge_results(interior, cover)

        if refuse_honestly and not result.passed:
            raise self._preflight_failure(result)
        return result

    async def _run_handler(
        self,
        artifact_type: str,
        pdf_path: str,
        product_format_id: str,
        kwargs: dict[str, Any],
    ) -> PreflightResult:
        """Dispatch to the format's provider handler with honest failures."""
        if not get_format(product_format_id):
            return await self._preflight_generic(artifact_type, pdf_path, product_format_id, kwargs)
        handler = self._handlers.get("lulu")
        if handler is None:  # pragma: no cover - the handler map is static
            return _failed("NO_HANDLER", "No preflight handler for provider: lulu")
        result: PreflightResult = await handler(artifact_type, pdf_path, product_format_id, kwargs)
        return result

    def _missing_artifact_result(self, order: OrderRecord) -> PreflightResult | None:
        """Honest refusal when either artifact is missing entirely."""
        if not order.interior_pdf_url:
            return _failed("MISSING_INTERIOR", "Order missing interior PDF URL")
        if not order.cover_pdf_url:
            return _failed("MISSING_COVER", "Order missing cover PDF URL")
        return None

    def _merge_results(self, interior: PreflightResult, cover: PreflightResult) -> PreflightResult:
        """Combine interior and cover results into one order-level verdict."""
        return PreflightResult(
            passed=interior.passed and cover.passed,
            issues=[*interior.issues, *cover.issues],
            page_count=interior.page_count,
            page_width_pt=interior.page_width_pt,
            page_height_pt=interior.page_height_pt,
        )

    def _preflight_failure(self, result: PreflightResult) -> Exception:
        """The exception `refuse_honestly` raises for a failed result."""
        from commerce.types import PreflightFailedError

        error_msgs = "; ".join(e.message for e in result.errors)
        return PreflightFailedError(f"Preflight failed: {error_msgs}")

    async def _preflight_lulu(
        self,
        artifact_type: str,
        pdf_path: str,
        product_format_id: str,
        kwargs: dict[str, Any],
    ) -> PreflightResult:
        """Delegate to Lulu preflight implementation."""
        root_kwarg: Any = kwargs.get("root")
        root = root_kwarg if isinstance(root_kwarg, str) else None
        if artifact_type == "interior":
            return preflight_interior(
                pdf_path=pdf_path,
                pod_package_id=product_format_id,
                expected_page_count=kwargs.get("expected_page_count"),
                allow_extra_blank=kwargs.get("allow_extra_blank", True),
                root=root,
            )
        elif artifact_type == "cover":
            return preflight_cover(
                pdf_path=pdf_path,
                pod_package_id=product_format_id,
                page_count=kwargs.get("interior_page_count", 32),
                root=root,
            )
        return _failed("UNKNOWN_ARTIFACT_TYPE", f"Unknown artifact type: {artifact_type}")

    async def _preflight_generic(
        self,
        artifact_type: str,
        pdf_path: str,
        product_format_id: str,
        kwargs: dict[str, Any],
    ) -> PreflightResult:
        """Generic validation for formats outside a provider catalog.

        Checks the artifact against the format store's declared constraints:
        page count (min/max/even per binding) for interiors, single page for
        covers, plus readability and size sanity. Honest about what it cannot
        check: a format the store does not know is an error, not a pass.
        """
        del kwargs  # the generic path carries no extra knobs
        if not self._format_store:
            return _failed(
                "UNKNOWN_FORMAT",
                f"Unknown product format: {product_format_id} (not in a provider "
                "catalog and no format store is configured for generic preflight)",
            )
        fmt = await self._format_store.get_format(product_format_id)
        if not fmt:
            return _failed("UNKNOWN_FORMAT", f"Unknown product format: {product_format_id}")

        loaded = _read_artifact(pdf_path, self._preflight_root)
        if isinstance(loaded, PreflightResult):
            return loaded
        reader, candidate = loaded

        issues: list[PreflightIssue] = []
        if artifact_type == "interior":
            valid, errors = fmt.validate_page_count(len(reader.pages))
            for message in errors:
                issues.append(
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="PAGE_COUNT_INVALID",
                        message=message,
                        details={"page_count": len(reader.pages)},
                    )
                )
            if not valid:
                logger.warning(
                    "Generic preflight rejected interior for %s: %s",
                    product_format_id,
                    "; ".join(errors),
                )
        elif artifact_type == "cover":
            if len(reader.pages) != 1:
                issues.append(
                    PreflightIssue(
                        severity=PreflightSeverity.ERROR,
                        code="COVER_PAGE_COUNT",
                        message=f"Cover must be exactly 1 page, got {len(reader.pages)}",
                        details={"page_count": len(reader.pages)},
                    )
                )
        else:
            issues.append(
                PreflightIssue(
                    severity=PreflightSeverity.ERROR,
                    code="UNKNOWN_ARTIFACT_TYPE",
                    message=f"Unknown artifact type: {artifact_type}",
                )
            )

        issues.extend(_size_issues(candidate))
        return PreflightResult(passed=not issues, issues=issues, page_count=len(reader.pages))


__all__ = ["PreflightServiceImpl"]
