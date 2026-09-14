from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_frontend_accessibility", ROOT / "scripts/check-frontend-accessibility.py"
)
assert _spec and _spec.loader
_gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gate)


def test_font_floor_rejects_css_and_jsx_values_below_12px() -> None:
    failures = _gate.font_floor_failures(
        '.card { font-size: 11px }\n<span style={{ fontSize: "0.7rem" }} />',
        Path("fixture.tsx"),
    )
    assert len(failures) == 2


def test_checked_in_frontends_pass_the_gate() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/check-frontend-accessibility.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
