"""Lulu preflight validation — validates interior and cover PDFs against product format."""

from __future__ import annotations

import logging
import os
import tempfile
from dataclasses import replace
from pathlib import Path

from commerce.types import (
    PreflightIssue,
    PreflightResult,
    PreflightSeverity,
    ProductFormat,
)
from pypdf import PdfReader

from .constants import (
    BLEED_MARGIN_IN,
    PICTURE_BOOK_FORMATS,
)

logger = logging.getLogger("commerce.providers.lulu.preflight")

#: Where a caller may point preflight at. Shared with the path containment guard.
#: ``realpath`` rather than ``normpath``: the default is the platform temp
#: directory, which is itself a symlink on some platforms.
PREFLIGHT_ROOT = os.path.realpath(os.environ.get("LULU_PREFLIGHT_ROOT") or tempfile.gettempdir())


def contained_pdf_path(raw: str | Path, *, root: str | None = None) -> str:
    """Canonical PDF path under ``root`` (default ``PREFLIGHT_ROOT``), or ``ValueError``.

    Uses ``os.path.realpath`` + ``startswith(root + sep)`` — the containment
    guard CodeQL's ``py/path-injection`` models — so the string returned here
    is what every subsequent open/stat/exists must use. The root itself is
    canonicalized too, so a caller may pass a relative base.
    """
    base = PREFLIGHT_ROOT if root is None else os.path.realpath(root)
    candidate = os.path.realpath(str(raw))
    return _require_under_root(candidate, base)


def _require_under_root(candidate: str, base: str) -> str:
    """Re-assert ``realpath`` containment; sinks must sit in the true branch."""
    if candidate == base or candidate.startswith(base + os.sep):
        return candidate
    raise ValueError("pdf_path must be inside the preflight directory")


def _pt_to_in(pt: float) -> float:
    return pt / 72.0


def _in_to_pt(inches: float) -> float:
    return inches * 72.0


def _check_page_count(
    result: PreflightResult,
    fmt: ProductFormat,
    expected_page_count: int | None,
    allow_extra_blank: bool,
) -> PreflightResult:
    """Return updated result with page-count related issues."""
    issues = list(result.issues)

    if result.page_count < fmt.min_pages:
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.ERROR,
                code="PAGE_COUNT_TOO_LOW",
                message=f"{result.page_count} pages, minimum {fmt.min_pages}",
                details={"page_count": result.page_count, "min_pages": fmt.min_pages},
            )
        )

    if result.page_count > fmt.max_pages:
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.ERROR,
                code="PAGE_COUNT_TOO_HIGH",
                message=f"{result.page_count} pages, maximum {fmt.max_pages}",
                details={"page_count": result.page_count, "max_pages": fmt.max_pages},
            )
        )

    if result.page_count % 2 != 0:
        if allow_extra_blank:
            issues.append(
                PreflightIssue(
                    severity=PreflightSeverity.WARNING,
                    code="ODD_PAGE_COUNT",
                    message=f"{result.page_count} pages (odd) — Lulu requires even. "
                    "A blank page will be appended.",
                    details={"page_count": result.page_count},
                )
            )
        else:
            issues.append(
                PreflightIssue(
                    severity=PreflightSeverity.ERROR,
                    code="ODD_PAGE_COUNT",
                    message=f"{result.page_count} pages — must be even for {fmt.binding} binding",
                    details={"page_count": result.page_count},
                )
            )

    if expected_page_count and result.page_count != expected_page_count:
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.WARNING,
                code="PAGE_COUNT_MISMATCH",
                message=f"Expected {expected_page_count} pages, got {result.page_count}",
                details={"expected": expected_page_count, "actual": result.page_count},
            )
        )

    return replace(result, issues=issues)


def _check_page_size(
    result: PreflightResult, fmt: ProductFormat, first_page: object
) -> PreflightResult:
    """Return updated result with page size check."""
    mediabox = first_page.mediabox  # type: ignore[attr-defined]
    page_width_pt = float(mediabox.width)
    page_height_pt = float(mediabox.height)

    trim_w_in, trim_h_in = fmt.trim_size_in
    bleed_w_in, bleed_h_in = fmt.bleed_size_in
    expected_w_pt = _in_to_pt(bleed_w_in)
    expected_h_pt = _in_to_pt(bleed_h_in)

    width_diff_pt = abs(page_width_pt - expected_w_pt)
    height_diff_pt = abs(page_height_pt - expected_h_pt)

    issues = list(result.issues)
    if width_diff_pt > 3 or height_diff_pt > 3:
        actual_w_in = _pt_to_in(page_width_pt)
        actual_h_in = _pt_to_in(page_height_pt)
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.ERROR,
                code="PAGE_SIZE_MISMATCH",
                message=f"Page size {actual_w_in:.3f}x{actual_h_in:.3f}in "
                f"does not match expected {bleed_w_in:.3f}x{bleed_h_in:.3f}in "
                f"(with {BLEED_MARGIN_IN}in bleed)",
                details={
                    "actual_size_in": (round(actual_w_in, 3), round(actual_h_in, 3)),
                    "expected_size_in": (bleed_w_in, bleed_h_in),
                    "trim_size_in": (trim_w_in, trim_h_in),
                    "bleed_margin_in": BLEED_MARGIN_IN,
                },
            )
        )

    return replace(
        result,
        issues=issues,
        page_width_pt=page_width_pt,
        page_height_pt=page_height_pt,
    )


def _check_file_size(
    result: PreflightResult, path: str, *, root: str | None = None
) -> PreflightResult:
    """Return updated result with file-size related issues."""
    # Re-dominate the ``getsize`` sink for CodeQL (sanitizer across calls).
    base = PREFLIGHT_ROOT if root is None else os.path.realpath(root)
    path = _require_under_root(path, base)
    if path != base and not path.startswith(base + os.sep):
        issues = list(result.issues)
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.ERROR,
                code="PATH_OUTSIDE_ROOT",
                message="pdf_path rejected",
            )
        )
        return replace(result, issues=issues)

    file_size_mb = os.path.getsize(path) / (1024 * 1024)
    max_file_size_mb = 300
    issues = list(result.issues)

    if file_size_mb > max_file_size_mb:
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.ERROR,
                code="FILE_TOO_LARGE",
                message=f"PDF is {file_size_mb:.1f}MB, maximum {max_file_size_mb}MB",
                details={"file_size_mb": round(file_size_mb, 1), "max_mb": max_file_size_mb},
            )
        )

    min_size_mb = 0.01
    if file_size_mb < min_size_mb:
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.WARNING,
                code="FILE_VERY_SMALL",
                message=f"PDF is only {file_size_mb:.4f}MB — may be missing content",
                details={"file_size_mb": round(file_size_mb, 4)},
            )
        )

    return replace(result, issues=issues)


def preflight_interior(
    pdf_path: str | Path,
    pod_package_id: str,
    expected_page_count: int | None = None,
    allow_extra_blank: bool = True,
    root: str | None = None,
) -> PreflightResult:
    """Validate an interior PDF against a Lulu product format.

    ``root`` bounds the paths preflight may read (default ``PREFLIGHT_ROOT``);
    a caller that stages artifacts elsewhere passes its own containment root
    rather than widening the service-wide default.
    """
    try:
        candidate = contained_pdf_path(pdf_path, root=root)
    except ValueError as exc:
        return PreflightResult(
            passed=False,
            issues=[
                PreflightIssue(
                    severity=PreflightSeverity.ERROR,
                    code="PATH_OUTSIDE_ROOT",
                    message=str(exc),
                )
            ],
        )

    # Sinks (exists / PdfReader) inside the startswith-dominated branch.
    base = PREFLIGHT_ROOT if root is None else os.path.realpath(root)
    if candidate == base or candidate.startswith(base + os.sep):
        loaded = _read_contained_pdf(candidate, label="PDF")
        if isinstance(loaded, PreflightResult):
            return loaded
        reader = loaded
    else:
        return PreflightResult(
            passed=False,
            issues=[
                PreflightIssue(
                    severity=PreflightSeverity.ERROR,
                    code="PATH_OUTSIDE_ROOT",
                    message="pdf_path rejected",
                )
            ],
        )

    result = PreflightResult(passed=False, page_count=len(reader.pages))

    fmt = PICTURE_BOOK_FORMATS.get(pod_package_id)
    if not fmt:
        return PreflightResult(
            passed=False,
            page_count=result.page_count,
            issues=[
                PreflightIssue(
                    severity=PreflightSeverity.ERROR,
                    code="UNKNOWN_PACKAGE",
                    message=f"Unknown package: {pod_package_id}",
                )
            ],
        )

    result = _check_page_count(result, fmt, expected_page_count, allow_extra_blank)
    result = _check_page_size(result, fmt, reader.pages[0])
    result = _check_file_size(result, candidate, root=root)

    result = replace(
        result,
        passed=len(result.errors) == 0,
    )

    if result.passed:
        logger.info(
            "Preflight PASSED: %d pages, %.1fx%.1fpt",
            result.page_count,
            result.page_width_pt,
            result.page_height_pt,
        )
    else:
        logger.warning("Preflight FAILED: %d errors", len(result.errors))

    return result


def _path_error(code: str, message: str) -> PreflightResult:
    """A failed result carrying a single error issue."""
    return PreflightResult(
        passed=False,
        issues=[PreflightIssue(severity=PreflightSeverity.ERROR, code=code, message=message)],
    )


def _read_contained_pdf(candidate: str, *, label: str) -> PdfReader | PreflightResult:
    """Reader for an existing, parseable PDF — or the honest failed result.

    Sinks (``exists`` / ``PdfReader``) run only on the path the caller already
    asserted is contained, preserving the CodeQL dominance shape the two
    preflight entry points rely on.
    """
    if not os.path.exists(candidate):
        return _path_error("FILE_NOT_FOUND", f"{label} not found: {candidate}")
    try:
        return PdfReader(candidate)
    except Exception as e:
        return _path_error("INVALID_PDF", f"Cannot read {label.lower()}: {e}")


def preflight_cover(
    pdf_path: str | Path,
    pod_package_id: str,
    page_count: int,
    root: str | None = None,
) -> PreflightResult:
    """Validate a cover PDF against a Lulu product format.

    ``root`` bounds the paths preflight may read (default ``PREFLIGHT_ROOT``),
    mirroring ``preflight_interior``.
    """
    try:
        candidate = contained_pdf_path(pdf_path, root=root)
    except ValueError as exc:
        return _path_error("PATH_OUTSIDE_ROOT", str(exc))

    # Sinks (exists / PdfReader / getsize) inside the startswith-dominated branch.
    if candidate != PREFLIGHT_ROOT and not candidate.startswith(PREFLIGHT_ROOT + os.sep):
        return _path_error("PATH_OUTSIDE_ROOT", "pdf_path rejected")

    loaded = _read_contained_pdf(candidate, label="Cover PDF")
    if isinstance(loaded, PreflightResult):
        return loaded
    reader = loaded

    cover_pages = len(reader.pages)
    if cover_pages != 1:
        return PreflightResult(
            passed=False,
            page_count=cover_pages,
            issues=[
                PreflightIssue(
                    severity=PreflightSeverity.ERROR,
                    code="COVER_PAGE_COUNT",
                    message=f"Cover must be exactly 1 page, got {cover_pages}",
                    details={"page_count": cover_pages},
                )
            ],
        )

    fmt = PICTURE_BOOK_FORMATS.get(pod_package_id)
    if not fmt:
        return PreflightResult(
            passed=False,
            page_count=cover_pages,
            issues=[
                PreflightIssue(
                    severity=PreflightSeverity.ERROR,
                    code="UNKNOWN_PACKAGE",
                    message=f"Unknown package: {pod_package_id}",
                )
            ],
        )

    issues = _check_cover_dimensions(fmt, page_count, reader.pages[0])

    file_size_mb = os.path.getsize(candidate) / (1024 * 1024)
    if file_size_mb > 100:
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.WARNING,
                code="COVER_FILE_LARGE",
                message=f"Cover PDF is {file_size_mb:.1f}MB",
                details={"file_size_mb": round(file_size_mb, 1)},
            )
        )

    first_page = reader.pages[0]
    mediabox = first_page.mediabox
    return PreflightResult(
        passed=len([i for i in issues if i.severity == "error"]) == 0,
        issues=issues,
        page_count=cover_pages,
        page_width_pt=float(mediabox.width),
        page_height_pt=float(mediabox.height),
    )


def _check_cover_dimensions(
    fmt: ProductFormat, interior_page_count: int, first_page: object
) -> list[PreflightIssue]:
    """Cover dimension check: wraparound size vs. the format's trim + spine."""
    trim_w_in, trim_h_in = fmt.trim_size_in
    spine_width_in = (interior_page_count / 444) + 0.06
    cover_w_in = (
        trim_w_in + BLEED_MARGIN_IN + trim_w_in + spine_width_in + trim_w_in + BLEED_MARGIN_IN
    )
    cover_h_in = trim_h_in + 2 * BLEED_MARGIN_IN

    mediabox = first_page.mediabox  # type: ignore[attr-defined]
    page_width_pt = float(mediabox.width)
    page_height_pt = float(mediabox.height)

    width_diff_pt = abs(page_width_pt - _in_to_pt(cover_w_in))
    height_diff_pt = abs(page_height_pt - _in_to_pt(cover_h_in))

    issues: list[PreflightIssue] = []
    if width_diff_pt > 5 or height_diff_pt > 5:
        actual_w_in = _pt_to_in(page_width_pt)
        actual_h_in = _pt_to_in(page_height_pt)
        issues.append(
            PreflightIssue(
                severity=PreflightSeverity.ERROR,
                code="COVER_SIZE_MISMATCH",
                message=f"Cover size {actual_w_in:.3f}x{actual_h_in:.3f}in "
                f"expected ~{cover_w_in:.3f}x{cover_h_in:.3f}in "
                f"(spine: {spine_width_in:.4f}in for {interior_page_count} pages)",
                details={
                    "actual_size_in": (round(actual_w_in, 3), round(actual_h_in, 3)),
                    "expected_size_in": (round(cover_w_in, 3), round(cover_h_in, 3)),
                    "spine_width_in": round(spine_width_in, 4),
                    "page_count": interior_page_count,
                },
            )
        )
    return issues
