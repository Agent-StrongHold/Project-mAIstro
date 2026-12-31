"""`maistro` unified command-line interface.

Subcommands:
    maistro install          Add/remove/configure components
    maistro upgrade          Pull latest updates, preserve config
    maistro launch server    Start the API server
    maistro launch tui       Start the dashboard TUI
    maistro builders         Interactive coding sessions in isolated containers
    maistro approvals        Manage the HITL approval inbox
    maistro fixtures         Seed the M7-A13 book/game pack fixtures
    maistro security         Rotate the credential master key, revoke sessions
    maistro archive          Read durable graph runs from before the convergence
    maistro extensions       Inspect install records; preflight contract compat
    maistro extension        Scaffold and author extension packages
    maistro conformance      Run the shared extension conformance suite
    maistro connectors       Verify a connector against the shared conformance suite
    maistro sandbox          Report the isolation this host can provide
    maistro backlog          Backlog authority cutover and agent work surface
    maistro portability      Import foreign agent/skill formats; export to MCP + SKILL.md

Config via env: MAISTRO_API_URL (default: HTTP on IPv4 loopback port 8101),
MAISTRO_API_TOKEN (bearer session token).
"""

from __future__ import annotations

from typer import Context, Typer

app = Typer(
    name="maistro",
    help="mAIstro — AI agent platform CLI",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

from maistro.cli._approvals import app as _approvals_app  # noqa: E402
from maistro.cli._archive import app as _archive_app  # noqa: E402
from maistro.cli._backlog import app as _backlog_app  # noqa: E402
from maistro.cli._builders import app as _builders_app  # noqa: E402
from maistro.cli._conformance import app as _conformance_app  # noqa: E402
from maistro.cli._connectors import app as _connectors_app  # noqa: E402
from maistro.cli._eval_workspace import app as _eval_workspace_app  # noqa: E402
from maistro.cli._extension_authoring import app as _extension_authoring_app  # noqa: E402
from maistro.cli._extensions import app as _extensions_app  # noqa: E402
from maistro.cli._fixtures import app as _fixtures_app  # noqa: E402
from maistro.cli._install import INSTALL_CONTEXT, install_main  # noqa: E402
from maistro.cli._launch import app as _launch_app  # noqa: E402
from maistro.cli._portability import app as _portability_app  # noqa: E402
from maistro.cli._repair import app as _repair_app  # noqa: E402
from maistro.cli._sandbox import app as _sandbox_app  # noqa: E402
from maistro.cli._security import app as _security_app  # noqa: E402
from maistro.cli._upgrade import app as _upgrade_app  # noqa: E402


@app.command("install", context_settings=INSTALL_CONTEXT)
def _install_command(ctx: Context) -> None:
    """Add, remove, and configure maistro components."""
    install_main(ctx)


app.add_typer(_upgrade_app, name="upgrade")
app.add_typer(_launch_app, name="launch")
app.add_typer(_builders_app, name="builders")
app.add_typer(_approvals_app, name="approvals")
app.add_typer(_fixtures_app, name="fixtures")
app.add_typer(_security_app, name="security")
app.add_typer(_archive_app, name="archive")
app.add_typer(_extensions_app, name="extensions")
app.add_typer(_extension_authoring_app, name="extension")
app.add_typer(_conformance_app, name="conformance")
app.add_typer(_connectors_app, name="connectors")
app.add_typer(_sandbox_app, name="sandbox")
app.add_typer(_eval_workspace_app, name="eval-workspace")
app.add_typer(_portability_app, name="portability")
app.add_typer(_repair_app, name="repair")
app.add_typer(_backlog_app, name="backlog")


def main() -> None:
    app()
