"""Tests for the commerce shell path (#2864 DoD).

A finalized artifact reaches a sandbox fulfillment order from the shell: the
commands run through the real composition root (session stores, preflight
service, provider registry, widgets) with real PDFs; only the Lulu HTTP
client is stubbed at its boundary. The non-book pattern takes orders without
canvas; unvalidated artifacts are refused, never waved through.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from commerce import cli
from commerce.cli import _Context, build_parser, main
from commerce.services import PreflightServiceImpl
from commerce.types import (
    ArtifactType,
    OrderRecord,
    OrderStatus,
    PreflightSeverity,
    ShippingAddress,
)
from pypdf import PdfWriter

FORMAT_SKU = "0750X0750.FC.STD.PB.060UW444.MXX"
POSTER_SKU = "POSTER.SQUARE"

SPINE_FORMULA_PAGE_COUNT = 32


def _write_interior(
    path: Path, pages: int, width_pt: float = 558.0, height_pt: float = 558.0
) -> Path:
    """A real interior PDF at the picture-book bleed size."""
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=width_pt, height=height_pt)
    with path.open("wb") as fh:
        writer.write(fh)
    return path


def _write_cover(path: Path, interior_pages: int) -> Path:
    """A real wraparound cover PDF for the given interior page count."""
    spine = interior_pages / 444 + 0.06
    cover_w_pt = (7.5 * 3 + 0.25 + spine) * 72
    writer = PdfWriter()
    writer.add_blank_page(width=round(cover_w_pt, 2), height=558.0)
    with path.open("wb") as fh:
        writer.write(fh)
    return path


class StubLuluClient:
    """The HTTP boundary: records uploads and print jobs, returns sandbox URLs."""

    def __init__(self) -> None:
        self.uploaded: list[str] = []
        self.print_jobs: list[dict[str, Any]] = []

    async def upload_file(
        self, file_bytes: bytes, filename: str, content_type: str = "application/pdf"
    ) -> dict[str, Any]:
        self.uploaded.append(filename)
        return {"url": f"https://api.sandbox.lulu.com/files/{filename}"}

    async def create_print_job(self, **kwargs: Any) -> dict[str, Any]:
        self.print_jobs.append(kwargs)
        return {"id": "job-sandbox-1", "external_id": str(kwargs.get("external_id", ""))}


def _base_args(tmp_path: Path, *argv: str) -> list[str]:
    return [
        "--state",
        str(tmp_path / "state.json"),
        "--artifact-root",
        str(tmp_path),
        *argv,
    ]


def _make_ctx(
    tmp_path: Path, *, stub_client: bool = True
) -> tuple[_Context, StubLuluClient | None]:
    args = build_parser().parse_args(_base_args(tmp_path, "widgets"))
    ctx = _Context(args)
    stub = None
    if stub_client:
        stub = StubLuluClient()
        ctx.provider._client = stub
    return ctx, stub


async def _call(ctx: _Context, tmp_path: Path, *argv: str) -> int:
    args = build_parser().parse_args(_base_args(tmp_path, *argv))
    return await cli._dispatch(args, ctx)


def _run(tmp_path: Path, *argv: str) -> int:
    """One full CLI invocation (argparse + dispatch + error wrapping)."""
    return main(_base_args(tmp_path, *argv))


def _state_orders(tmp_path: Path) -> list[dict[str, Any]]:
    doc = json.loads((tmp_path / "state.json").read_text())
    return doc["orders"]


def _last_stdout(capsys: pytest.CaptureFixture[str]) -> str:
    return capsys.readouterr().out


@pytest.fixture
def book_files(tmp_path: Path) -> tuple[Path, Path]:
    interior = _write_interior(tmp_path / "interior.pdf", SPINE_FORMULA_PAGE_COUNT)
    cover = _write_cover(tmp_path / "cover.pdf", SPINE_FORMULA_PAGE_COUNT)
    return interior, cover


@pytest.fixture
def poster_files(tmp_path: Path) -> tuple[Path, Path]:
    interior = _write_interior(tmp_path / "poster.pdf", pages=2, width_pt=864, height_pt=864)
    cover = _write_interior(tmp_path / "poster-cover.pdf", pages=1, width_pt=864, height_pt=864)
    return interior, cover


class TestBookShellPath:
    """The DoD path: finalized artifact -> preflight -> sandbox order."""

    def test_full_path_reaches_sandbox_order(
        self, tmp_path: Path, book_files: tuple[Path, Path]
    ) -> None:
        interior, cover = book_files
        ctx, stub = _make_ctx(tmp_path)
        assert (
            asyncio.run(
                _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
            )
            == 0
        )
        assert (
            asyncio.run(
                _call(
                    ctx,
                    tmp_path,
                    "order-create",
                    "--customer",
                    "r@example.com",
                    "--format",
                    FORMAT_SKU,
                    "--title",
                    "My Book",
                )
            )
            == 0
        )
        order = _state_orders(tmp_path)[0]

        assert (
            asyncio.run(
                _call(
                    ctx,
                    tmp_path,
                    "order-attach",
                    order["id"],
                    "--interior",
                    str(interior),
                    "--cover",
                    str(cover),
                )
            )
            == 0
        )
        assert asyncio.run(_call(ctx, tmp_path, "order-confirm", order["id"])) == 0
        assert asyncio.run(_call(ctx, tmp_path, "order-preflight", order["id"])) == 0

        stored = _state_orders(tmp_path)[0]
        assert stored["status"] == OrderStatus.SUBMITTING.value

        assert (
            asyncio.run(
                _call(
                    ctx,
                    tmp_path,
                    "order-submit",
                    order["id"],
                    "--street1",
                    "1 Main St",
                    "--city",
                    "San Francisco",
                    "--state-code",
                    "CA",
                    "--postcode",
                    "94102",
                    "--name",
                    "R",
                )
            )
            == 0
        )

        stored = _state_orders(tmp_path)[0]
        assert stored["status"] == OrderStatus.SUBMITTED.value
        assert stored["provider_job_id"] == "job-sandbox-1"
        assert stored["interior_pdf_url"].startswith("https://api.sandbox.lulu.com/")
        assert stored["cover_pdf_url"].startswith("https://api.sandbox.lulu.com/")
        assert stub is not None
        assert stub.uploaded == ["interior.pdf", "cover.pdf"]
        assert len(stub.print_jobs) == 1
        assert stub.print_jobs[0]["pod_package_id"] == FORMAT_SKU

    def test_preflight_real_pdfs_pass(self, tmp_path: Path, book_files: tuple[Path, Path]) -> None:
        interior, cover = book_files
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "r@example.com", "--format", FORMAT_SKU
            )
        )
        order = _state_orders(tmp_path)[0]
        asyncio.run(
            _call(
                ctx,
                tmp_path,
                "order-attach",
                order["id"],
                "--interior",
                str(interior),
                "--cover",
                str(cover),
            )
        )
        asyncio.run(_call(ctx, tmp_path, "order-confirm", order["id"]))

        assert asyncio.run(_call(ctx, tmp_path, "order-preflight", order["id"])) == 0
        assert _state_orders(tmp_path)[0]["status"] == OrderStatus.SUBMITTING.value

    def test_preflight_refuses_remote_urls(self, tmp_path: Path) -> None:
        """The hollow pass is gone: unvalidated artifacts fail the gate."""
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "r@example.com", "--format", FORMAT_SKU
            )
        )
        order = _state_orders(tmp_path)[0]
        asyncio.run(
            _call(
                ctx,
                tmp_path,
                "artifact-add",
                "--order",
                order["id"],
                "--url",
                "https://cdn.example.com/interior.pdf",
                "--type",
                "interior_pdf",
            )
        )
        asyncio.run(
            _call(
                ctx,
                tmp_path,
                "artifact-add",
                "--order",
                order["id"],
                "--url",
                "https://cdn.example.com/cover.pdf",
                "--type",
                "cover_pdf",
            )
        )
        asyncio.run(_call(ctx, tmp_path, "order-confirm", order["id"]))

        assert asyncio.run(_call(ctx, tmp_path, "order-preflight", order["id"])) == 1
        stored = _state_orders(tmp_path)[0]
        assert stored["status"] == OrderStatus.PREFLIGHT_FAILED.value
        assert stored["error_code"] == "PREFLIGHT_FAILED"

        # The service refuses with the honest code, not a warning-level pass.
        service = PreflightServiceImpl(preflight_root=str(tmp_path))
        record = OrderRecord.from_dict(stored)
        result = asyncio.run(service.preflight_order(record))
        assert result.passed is False
        assert any(
            i.code == "ARTIFACT_NOT_LOCAL" and i.severity is PreflightSeverity.ERROR
            for i in result.issues
        )

    def test_submit_without_configured_provider_refuses(
        self, tmp_path: Path, book_files: tuple[Path, Path]
    ) -> None:
        interior, cover = book_files
        ctx, _ = _make_ctx(tmp_path, stub_client=False)
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "r@example.com", "--format", FORMAT_SKU
            )
        )
        order = _state_orders(tmp_path)[0]
        asyncio.run(
            _call(
                ctx,
                tmp_path,
                "order-attach",
                order["id"],
                "--interior",
                str(interior),
                "--cover",
                str(cover),
            )
        )
        asyncio.run(_call(ctx, tmp_path, "order-confirm", order["id"]))
        asyncio.run(_call(ctx, tmp_path, "order-preflight", order["id"]))

        rc = _run(
            tmp_path,
            "order-submit",
            order["id"],
            "--street1",
            "1 Main St",
            "--city",
            "San Francisco",
            "--postcode",
            "94102",
            "--name",
            "R",
        )
        assert rc == 1
        # Refused before any provider call: still SUBMITTING, never SUBMITTED.
        assert _state_orders(tmp_path)[0]["status"] == OrderStatus.SUBMITTING.value


class TestNonBookPattern:
    """A non-book pattern takes orders without canvas."""

    def test_custom_format_order_lifecycle(
        self, tmp_path: Path, poster_files: tuple[Path, Path]
    ) -> None:
        interior, cover = poster_files
        ctx, _ = _make_ctx(tmp_path)
        assert (
            asyncio.run(
                _call(
                    ctx,
                    tmp_path,
                    "format-add",
                    POSTER_SKU,
                    "--name",
                    "Square poster",
                    "--trim-w",
                    "12",
                    "--trim-h",
                    "12",
                    "--min-pages",
                    "1",
                    "--max-pages",
                    "4",
                    "--binding",
                    "saddle_stitch",
                    "--paper",
                    "100# gloss",
                    "--cover-finish",
                    "gloss",
                    "--interior-color",
                    "full_color",
                    "--print-quality",
                    "standard",
                    "--base-cents",
                    "500",
                    "--per-page-cents",
                    "0",
                )
            )
            == 0
        )
        assert (
            asyncio.run(
                _call(ctx, tmp_path, "customer-create", "--email", "p@example.com", "--name", "P")
            )
            == 0
        )
        assert (
            asyncio.run(
                _call(
                    ctx,
                    tmp_path,
                    "order-create",
                    "--customer",
                    "p@example.com",
                    "--format",
                    POSTER_SKU,
                )
            )
            == 0
        )
        order = _state_orders(tmp_path)[0]
        assert (
            asyncio.run(
                _call(
                    ctx,
                    tmp_path,
                    "order-attach",
                    order["id"],
                    "--interior",
                    str(interior),
                    "--cover",
                    str(cover),
                )
            )
            == 0
        )
        assert asyncio.run(_call(ctx, tmp_path, "order-confirm", order["id"])) == 0
        assert asyncio.run(_call(ctx, tmp_path, "order-preflight", order["id"])) == 0
        assert _state_orders(tmp_path)[0]["status"] == OrderStatus.SUBMITTING.value

    def test_generic_preflight_refuses_odd_page_count(
        self, tmp_path: Path, poster_files: tuple[Path, Path]
    ) -> None:
        interior, cover = poster_files
        odd_interior = _write_interior(tmp_path / "odd.pdf", pages=3, width_pt=864, height_pt=864)
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(
                ctx,
                tmp_path,
                "format-add",
                POSTER_SKU,
                "--name",
                "P",
                "--trim-w",
                "12",
                "--trim-h",
                "12",
                "--min-pages",
                "1",
                "--max-pages",
                "4",
                "--binding",
                "saddle_stitch",
                "--paper",
                "x",
                "--cover-finish",
                "gloss",
                "--interior-color",
                "bw",
                "--print-quality",
                "standard",
                "--base-cents",
                "500",
                "--per-page-cents",
                "0",
            )
        )
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "p@example.com", "--name", "P")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "p@example.com", "--format", POSTER_SKU
            )
        )
        order = _state_orders(tmp_path)[0]
        asyncio.run(
            _call(
                ctx,
                tmp_path,
                "order-attach",
                order["id"],
                "--interior",
                str(odd_interior),
                "--cover",
                str(cover),
            )
        )
        asyncio.run(_call(ctx, tmp_path, "order-confirm", order["id"]))
        assert asyncio.run(_call(ctx, tmp_path, "order-preflight", order["id"])) == 1
        assert _state_orders(tmp_path)[0]["status"] == OrderStatus.PREFLIGHT_FAILED.value
        del interior  # the odd variant is what this test exercises

    def test_estimate_prices_custom_format(self, tmp_path: Path) -> None:
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(
                ctx,
                tmp_path,
                "format-add",
                POSTER_SKU,
                "--name",
                "P",
                "--trim-w",
                "12",
                "--trim-h",
                "12",
                "--min-pages",
                "1",
                "--max-pages",
                "4",
                "--binding",
                "saddle_stitch",
                "--paper",
                "x",
                "--cover-finish",
                "gloss",
                "--interior-color",
                "bw",
                "--print-quality",
                "standard",
                "--base-cents",
                "500",
                "--per-page-cents",
                "10",
            )
        )
        rc = _run(tmp_path, "estimate", "--format", POSTER_SKU, "--pages", "2")
        assert rc == 0  # static tables through the host-provided format store


class TestWorkspaceScoping:
    """Session stores scope every read to the session workspace."""

    def test_order_invisible_across_sessions(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        ctx_a, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx_a, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx_a,
                tmp_path,
                "order-create",
                "--customer",
                "r@example.com",
                "--format",
                FORMAT_SKU,
            )
        )
        order = _state_orders(tmp_path)[0]

        # A second session (its own state file) cannot see or mutate it: the
        # detail render reads as absent (error payload), rc stays 0 by the
        # widget contract, and the store-level predicates deny below.
        capsys.readouterr()  # drain composition output before the isolated run
        other_state = tmp_path / "other.json"
        assert _run(tmp_path, "--state", str(other_state), "order-show", order["id"]) == 0
        assert json.loads(_last_stdout(capsys)) == {"error": "Order not found"}
        args = build_parser().parse_args(
            ["--state", str(other_state), "--artifact-root", str(tmp_path), "widgets"]
        )
        ctx_b = _Context(args)

        order_id = UUID(order["id"])
        assert (
            asyncio.run(ctx_b.stores.get_order(order_id, workspace_id=ctx_b.workspace_id)) is None
        )
        assert (
            asyncio.run(
                ctx_b.stores.get_customer_by_email("r@example.com", workspace_id=ctx_b.workspace_id)
            )
            is None
        )
        foreign = OrderRecord.from_dict(order)
        with pytest.raises(cli.OrderNotFoundError):
            asyncio.run(ctx_b.stores.update_order(foreign, workspace_id=ctx_b.workspace_id))

    def test_cross_workspace_submit_denied(self, tmp_path: Path) -> None:
        """Governed half: a foreign workspace cannot push an order through."""
        ctx_a, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx_a, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx_a,
                tmp_path,
                "order-create",
                "--customer",
                "r@example.com",
                "--format",
                FORMAT_SKU,
            )
        )
        order = _state_orders(tmp_path)[0]

        other_state = tmp_path / "other.json"
        args = build_parser().parse_args(
            ["--state", str(other_state), "--artifact-root", str(tmp_path), "widgets"]
        )
        ctx_b = _Context(args)

        with pytest.raises(cli.OrderNotFoundError):
            asyncio.run(
                ctx_b.service.submit_to_fulfillment(
                    UUID(order["id"]),
                    workspace_id=ctx_b.workspace_id,
                    shipping_address=ShippingAddress(
                        name="X", street1="1 St", city="SF", postcode="94102"
                    ),
                    shipping_option="GROUND_HD",
                )
            )


class TestSessionPersistence:
    """The session document round-trips through the JSON stores."""

    def test_record_round_trips(self) -> None:
        from commerce.types import ArtifactRef, CustomerRecord, ProductFormat

        fmt = ProductFormat(
            id="X.1",
            name="x",
            trim_size_in=(1.0, 2.0),
            bleed_size_in=(1.25, 2.25),
            min_pages=1,
            max_pages=4,
            binding="saddle_stitch",
            paper="p",
            cover_finish="gloss",
            interior_color="bw",
            print_quality="standard",
            base_price_cents=100,
            per_page_price_cents=1,
        )
        assert ProductFormat.from_dict(fmt.to_dict()) == fmt

        order = OrderRecord(variables={"title": "t"}, price_paid_cents=1999)
        rebuilt = OrderRecord.from_dict(order.to_dict())
        assert rebuilt.id == order.id
        assert rebuilt.price_paid_cents == 1999
        assert rebuilt.variables == {"title": "t"}

        customer = CustomerRecord(email="a@b.c", name="A")
        assert CustomerRecord.from_dict(customer.to_dict()).id == customer.id

        artifact = ArtifactRef(order_id=order.id, artifact_type=ArtifactType.SOURCE_FILE)
        rebuilt_artifact = ArtifactRef.from_dict(artifact.to_dict())
        assert rebuilt_artifact.id == artifact.id
        assert rebuilt_artifact.artifact_type is ArtifactType.SOURCE_FILE

    def test_artifact_crud_commands(self, tmp_path: Path) -> None:
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "r@example.com", "--format", FORMAT_SKU
            )
        )
        order = _state_orders(tmp_path)[0]
        local = _write_interior(tmp_path / "interior.pdf", 1)

        assert (
            asyncio.run(
                _call(
                    ctx,
                    tmp_path,
                    "artifact-add",
                    "--order",
                    order["id"],
                    "--path",
                    str(local),
                    "--type",
                    "source_file",
                )
            )
            == 0
        )
        artifacts = json.loads((tmp_path / "state.json").read_text())["artifacts"]
        artifact_id = artifacts[0]["id"]
        assert artifacts[0]["artifact_type"] == "source_file"
        assert artifacts[0]["mime_type"] == "application/pdf"

        assert asyncio.run(_call(ctx, tmp_path, "artifact-get", artifact_id)) == 0
        assert (
            asyncio.run(
                _call(ctx, tmp_path, "artifact-update", artifact_id, "--filename", "renamed.pdf")
            )
            == 0
        )
        updated = json.loads((tmp_path / "state.json").read_text())["artifacts"][0]
        assert updated["filename"] == "renamed.pdf"
        assert asyncio.run(_call(ctx, tmp_path, "artifact-list", "--order", order["id"])) == 0
        assert asyncio.run(_call(ctx, tmp_path, "artifact-delete", artifact_id)) == 0

    def test_artifact_add_requires_source(self, tmp_path: Path) -> None:
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "r@example.com", "--format", FORMAT_SKU
            )
        )
        order = _state_orders(tmp_path)[0]
        assert (
            asyncio.run(
                _call(ctx, tmp_path, "artifact-add", "--order", order["id"], "--type", "other")
            )
            == 1
        )


class TestCatalogAndProviderCommands:
    """Format catalog, provider registry, widgets, and the order table."""

    def test_format_show_check_pages(self, tmp_path: Path) -> None:
        assert _run(tmp_path, "format-show", FORMAT_SKU, "--check-pages", "32") == 0
        assert _run(tmp_path, "format-show", FORMAT_SKU, "--check-pages", "3") == 1
        assert _run(tmp_path, "format-show", "NOPE.NOPE") == 1

    def test_format_update_and_delete(self, tmp_path: Path) -> None:
        assert _run(tmp_path, "format-update", FORMAT_SKU, "--min-pages", "40") == 0
        doc = json.loads((tmp_path / "state.json").read_text())
        assert doc["formats"][FORMAT_SKU]["min_pages"] == 40
        assert _run(tmp_path, "format-delete", "NOPE.NOPE") == 1

    def test_providers_listing_and_registry_ops(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(tmp_path, "providers") == 0
        out = capsys.readouterr().out
        assert "lulu" in out and "sandbox=True" in out
        assert _run(tmp_path, "providers", "--default", "lulu") == 0
        capsys.readouterr()
        assert _run(tmp_path, "providers", "--default", "nope") == 1
        assert "Unknown provider type: nope" in capsys.readouterr().err
        assert _run(tmp_path, "providers", "--unregister", "lulu") == 0
        capsys.readouterr()
        assert _run(tmp_path, "providers", "--unregister", "nope") == 1

    def test_widgets_command(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert _run(tmp_path, "widgets") == 0
        out = capsys.readouterr().out
        assert "commerce.order_table" in out
        assert "commerce.fulfillment_status" in out
        assert "available" in out

    def test_orders_table_and_status(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "r@example.com", "--format", FORMAT_SKU
            )
        )
        order = _state_orders(tmp_path)[0]
        capsys.readouterr()  # drain the composition output before parsing tables

        assert _run(tmp_path, "orders") == 0
        table = json.loads(capsys.readouterr().out)
        assert table["pagination"]["total"] == 1

        assert _run(tmp_path, "orders", "--status", "PENDING") == 0
        assert json.loads(capsys.readouterr().out)["pagination"]["total"] == 1
        assert _run(tmp_path, "orders", "--status", "SHIPPED") == 0
        assert json.loads(capsys.readouterr().out)["pagination"]["total"] == 0

        assert _run(tmp_path, "orders", "--customer", "r@example.com") == 0
        assert json.loads(capsys.readouterr().out)["pagination"]["total"] == 1

        assert _run(tmp_path, "order-status", order["id"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["order_status"] == OrderStatus.PENDING.value

        assert _run(tmp_path, "order-status", order["id"], "--timeline") == 0
        assert isinstance(json.loads(capsys.readouterr().out), list)

    def test_customer_commands(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert (
            _run(
                tmp_path,
                "customer-create",
                "--email",
                "r@example.com",
                "--name",
                "R",
                "--phone",
                "+15550001",
            )
            == 0
        )
        capsys.readouterr()
        assert _run(tmp_path, "customer-get", "r@example.com") == 0
        record = json.loads(capsys.readouterr().out)
        assert record["phone"] == "+15550001"
        assert _run(tmp_path, "customer-update", "r@example.com", "--name", "R2") == 0
        capsys.readouterr()
        assert _run(tmp_path, "customer-list") == 0
        capsys.readouterr()
        assert _run(tmp_path, "customer-get", "missing@example.com") == 1

    def test_order_advance_and_cancel(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        ctx, _ = _make_ctx(tmp_path)
        asyncio.run(
            _call(ctx, tmp_path, "customer-create", "--email", "r@example.com", "--name", "R")
        )
        asyncio.run(
            _call(
                ctx, tmp_path, "order-create", "--customer", "r@example.com", "--format", FORMAT_SKU
            )
        )
        order = _state_orders(tmp_path)[0]

        assert _run(tmp_path, "order-advance", order["id"], "--status", "CANCELLED") == 0
        assert _state_orders(tmp_path)[0]["status"] == OrderStatus.CANCELLED.value
        # Invalid transitions refuse honestly.
        assert _run(tmp_path, "order-advance", order["id"], "--status", "SHIPPED") == 1

    def test_estimate_static_and_remote(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert _run(tmp_path, "estimate", "--format", FORMAT_SKU, "--pages", "100") == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["print_cost"] == "USD 7.07"  # 207 + 100*5 cents
        assert payload["shipping_cost"] == "USD 4.99"
        assert payload["total"] == "USD 12.06"
        assert _run(tmp_path, "estimate", "--format", FORMAT_SKU, "--pages", "10", "--remote") == 1

    def test_shipping_options_listing(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert (
            _run(
                tmp_path,
                "shipping",
                "--format",
                FORMAT_SKU,
                "--street1",
                "1 Main",
                "--city",
                "SF",
                "--postcode",
                "94102",
                "--name",
                "R",
            )
            == 0
        )
        out = capsys.readouterr().out
        assert "GROUND_HD" in out

    def test_standalone_preflight_files(
        self, tmp_path: Path, book_files: tuple[Path, Path]
    ) -> None:
        interior, cover = book_files
        assert _run(tmp_path, "preflight", str(interior), str(cover), "--format", FORMAT_SKU) == 0
        bad = _write_interior(tmp_path / "short.pdf", pages=10)
        assert _run(tmp_path, "preflight", str(bad), str(cover), "--format", FORMAT_SKU) == 1

    def test_spine_width(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert _run(tmp_path, "spine", "128") == 0
        assert "0.3483in" in capsys.readouterr().out
