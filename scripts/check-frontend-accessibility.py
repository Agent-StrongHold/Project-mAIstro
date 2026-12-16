#!/usr/bin/env python3
"""Cheap, deterministic guards for the shared frontend accessibility floors."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTENDS = (
    ROOT / "packages/hive-conductor/frontend",
    ROOT / "packages/maistro-canvas/frontend",
)
SOURCE_SUFFIXES = {".css", ".js", ".jsx", ".ts", ".tsx"}
FONT_DECLARATION = re.compile(
    r"(?:font-size|fontSize)\s*:\s*(?:[\"']\s*)?"
    r"(?P<value>[0-9]+(?:\.[0-9]+)?|0\.[0-9]+)\s*(?P<unit>px|rem)"
)
RAW_HTML = re.compile(r"dangerouslySetInnerHTML\s*=|\binnerHTML\s*=")


def px(value: float, unit: str) -> float:
    return value if unit == "px" else value * 16


def font_floor_failures(text: str, path: Path) -> list[str]:
    failures = []
    for match in FONT_DECLARATION.finditer(text):
        if px(float(match.group("value")), match.group("unit")) < 12:
            line = text.count("\n", 0, match.start()) + 1
            failures.append(f"{path}:{line}: text below 12px ({match.group(0).strip()})")
    return failures


def check_frontend(frontend: Path) -> list[str]:
    failures: list[str] = []
    css = frontend / "src/index.css"
    css_text = css.read_text(encoding="utf-8")
    for marker in ("--a11y-min-text: 0.75rem", "--a11y-target: 44px", ":focus-visible"):
        if marker not in css_text:
            failures.append(f"{css.relative_to(ROOT)}: missing {marker}")

    baseline = frontend / "accessibility-baseline.json"
    data = json.loads(baseline.read_text(encoding="utf-8"))
    if data.get("owner") != "frontend-platform":
        failures.append(f"{baseline.relative_to(ROOT)}: owner must be frontend-platform")
    if data.get("expires") != "2026-12-31":
        failures.append(f"{baseline.relative_to(ROOT)}: expiry must be 2026-12-31")

    # The one reviewed HTML sink: the #768 trust boundary. Every sink form in
    # this module sanitizes through sanitizeVisualArtifactMarkup and documents
    # trust; visual-artifact-boundary.spec.ts fails any second boundary, and
    # this gate fails any sink outside the boundary. (#2862: the boundary
    # module moved into the canvas package contribution.)
    allowed_raw_html = frontend / "src/packages/canvas/lib/visualArtifactRenderer.tsx"
    for path in (frontend / "src").rglob("*"):
        if path.suffix not in SOURCE_SUFFIXES:
            continue
        text = path.read_text(encoding="utf-8")
        relative_path = path.relative_to(ROOT)
        failures.extend(font_floor_failures(text, relative_path))
        if path == allowed_raw_html:
            continue
        for match in RAW_HTML.finditer(text):
            line = text[: match.start()].count("\n") + 1
            failures.append(f"{relative_path}:{line}: raw HTML sink outside reviewed wrapper")
    return failures


def main() -> int:
    failures: list[str] = []
    for frontend in FRONTENDS:
        failures.extend(check_frontend(frontend))

    if failures:
        print("\n".join(failures))
        return 1
    print("Frontend accessibility floors and reviewed HTML sink checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
