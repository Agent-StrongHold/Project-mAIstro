"""Builders coding-loop surface (DEPRECATED / FROZEN, #2824).

This package is the legacy interactive coding agent loop. It is **not** the
install wizard (see ``maistro_bootstrap.cli`` / SPEC-180). The two surfaces are
kept in separate modules and must not import each other (enforced by
``scripts/check-bootstrap-boundary.py``).

Status: frozen. No new consumers. Retirement target: 2026-06-30 (or when
consumer migrations land). Existing consumers (maistro-core builders TUI,
maistro-rsi local loop, maistro-evolve example) must migrate to pack-driven
lanes / governed one-shot completions; this package will be deleted once they
do. Do not add imports of this package from new code.
"""

from __future__ import annotations

__all__: list[str] = []
