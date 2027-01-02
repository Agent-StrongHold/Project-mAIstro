"""`maistro install` subcommand — delegates to maistro_bootstrap.

Thin wrapper: if maistro-bootstrap is installed, delegate the entire
argv to its Typer app. If not, print a helpful error.

Bootstrap is a single-command app whose ``typer.run`` reads ``sys.argv``.
The wrapper therefore strips the ``install`` token and forwards the
remaining flags, including ``--answers-file`` and ``--json``.
"""

from __future__ import annotations

import sys

from typer import Context

INSTALL_CONTEXT = {"allow_extra_args": True, "ignore_unknown_options": True}


def install_main(ctx: Context) -> None:
    """Run the interactive installer / component manager."""
    try:
        from maistro_bootstrap.cli import run
    except ImportError:
        from rich.console import Console

        Console().print(
            "[red]maistro-bootstrap is not installed.[/red]\n"
            "Install it with: [bold]uv sync --extra bootstrap[/bold]"
        )
        sys.exit(1)

    extra = list(ctx.args)
    original = sys.argv
    try:
        sys.argv = [original[0], *extra]
        run()
    finally:
        sys.argv = original
