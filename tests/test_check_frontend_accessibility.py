from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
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


def _write_valid_frontend(root: Path) -> Path:
    """A minimal frontend tree that passes every source floor."""
    frontend = root / "pkg/frontend"
    src = frontend / "src"
    (src / "lib").mkdir(parents=True)
    (src / "index.css").write_text(
        ":root { --a11y-min-text: 0.75rem; --a11y-target: 44px; }\n"
        ":focus-visible { outline: 2px solid; }\n"
    )
    (frontend / "accessibility-baseline.json").write_text(
        json.dumps({"owner": "frontend-platform", "expires": "2027-03-31"})
    )
    return frontend


def test_check_frontend_reports_each_violation_class(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every floor is enforced: markers, baseline identity, font, HTML sinks."""
    frontend = _write_valid_frontend(tmp_path)
    (frontend / "src/index.css").write_text(":root { color: red; }\n")
    baseline = json.loads((frontend / "accessibility-baseline.json").read_text())
    baseline["owner"] = "someone-else"
    baseline["expires"] = "2000-01-01"
    (frontend / "accessibility-baseline.json").write_text(json.dumps(baseline))
    page = frontend / "src/pages/Page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text('<div style={{ fontSize: "0.5rem" }} />\n')
    (frontend / "src/components/Widget.jsx").parent.mkdir(parents=True, exist_ok=True)
    (frontend / "src/components/Widget.jsx").write_text("el.innerHTML = html;\n")
    monkeypatch.setattr(_gate, "ROOT", tmp_path)
    failures = _gate.check_frontend(frontend)
    text = "\n".join(failures)
    assert "missing --a11y-min-text: 0.75rem" in text
    assert "missing --a11y-target: 44px" in text
    assert "missing :focus-visible" in text
    assert "owner must be frontend-platform" in text
    assert "expiry must be 2027-03-31" in text
    assert "text below 12px" in text
    assert "raw HTML sink outside reviewed wrapper" in text


def test_reviewed_html_sink_is_the_only_allowed_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The #768 sanitizer boundary is exempt; any second sink fails, named."""
    frontend = _write_valid_frontend(tmp_path)
    # #2862: the reviewed boundary lives under the canvas package contribution.
    (frontend / "src/packages/canvas/lib").mkdir(parents=True)
    (frontend / "src/packages/canvas/lib/visualArtifactRenderer.tsx").write_text(
        "<div dangerouslySetInnerHTML={{ __html: sanitized }} />\n"
    )
    monkeypatch.setattr(_gate, "ROOT", tmp_path)
    assert _gate.check_frontend(frontend) == []
    (frontend / "src/lib/other.tsx").write_text("node.innerHTML = markup;\n")
    failures = _gate.check_frontend(frontend)
    assert failures == ["pkg/frontend/src/lib/other.tsx:1: raw HTML sink outside reviewed wrapper"]


def test_main_exit_codes_are_driven_by_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """main() exits 0 only when every frontend passes, 1 with named failures."""
    frontend = _write_valid_frontend(tmp_path)
    monkeypatch.setattr(_gate, "ROOT", tmp_path)
    monkeypatch.setattr(_gate, "FRONTENDS", (frontend,))
    assert _gate.main() == 0
    assert "passed" in capsys.readouterr().out
    (frontend / "src/lib/late.tsx").write_text("el.innerHTML = data;\n")
    assert _gate.main() == 1
    assert "late.tsx:1: raw HTML sink outside reviewed wrapper" in capsys.readouterr().out


def run_lint_ratchet(
    tmp_path: Path,
    *,
    baseline_count: int,
    warning_count: int,
    severity: int = 1,
    update: bool = False,
    now: str = "2026-11-01T00:00:00Z",
) -> subprocess.CompletedProcess[str]:
    """Exercise the real CLI with controlled ESLint output and a fixed clock."""
    node = shutil.which("node")
    assert node is not None, "Frontend ratchet tests require Node.js"
    baseline = {
        "owner": "frontend-platform",
        "expires": "2027-03-31",
        "counts": {"src/fixture.tsx:jsx-a11y/alt-text": baseline_count} if baseline_count else {},
    }
    (tmp_path / "accessibility-baseline.json").write_text(json.dumps(baseline))
    report = [
        {
            "filePath": str(tmp_path / "src/fixture.tsx"),
            "messages": [
                {
                    "ruleId": "jsx-a11y/alt-text",
                    "severity": severity,
                    "line": 1,
                    "column": 1,
                    "message": "Image requires alternative text",
                }
            ]
            * warning_count,
        }
    ]
    eslint = tmp_path / "eslint"
    eslint.write_text(f"#!{sys.executable}\nprint({json.dumps(report)!r})\n")
    eslint.chmod(0o755)
    # Freeze only the subprocess clock so the checked-in expiry can be tested
    # deterministically, including after that expiry has passed in real time.
    clock = tmp_path / "clock.cjs"
    clock.write_text(
        "const RealDate = Date;\n"
        "global.Date = class extends RealDate {\n"
        f'  constructor(...args) {{ super(...(args.length ? args : ["{now}"])); }}\n'
        "};\n"
    )
    return subprocess.run(
        [
            node,
            "--require",
            str(clock),
            str(ROOT / "scripts/lint-frontend.mjs"),
            *(["--write-baseline"] if update else []),
        ],
        cwd=tmp_path,
        env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


@pytest.mark.parametrize("warning_count", [0, 1])
def test_warning_decreases_require_a_baseline_reduction(tmp_path: Path, warning_count: int) -> None:
    result = run_lint_ratchet(tmp_path, baseline_count=2, warning_count=warning_count)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "stale baseline:" in result.stderr
    assert "--write-baseline" in result.stderr
    baseline = json.loads((tmp_path / "accessibility-baseline.json").read_text())
    assert baseline["counts"]["src/fixture.tsx:jsx-a11y/alt-text"] == 2


@pytest.mark.parametrize("warning_count", [0, 1])
def test_explicit_update_records_the_reduced_debt(tmp_path: Path, warning_count: int) -> None:
    result = run_lint_ratchet(tmp_path, baseline_count=2, warning_count=warning_count, update=True)
    assert result.returncode == 0, result.stdout + result.stderr
    baseline = json.loads((tmp_path / "accessibility-baseline.json").read_text())
    expected = {"src/fixture.tsx:jsx-a11y/alt-text": warning_count} if warning_count else {}
    assert baseline["counts"] == expected
    assert baseline["owner"] == "frontend-platform"
    assert baseline["expires"] == "2027-03-31"


def test_unchanged_warning_debt_passes(tmp_path: Path) -> None:
    result = run_lint_ratchet(tmp_path, baseline_count=2, warning_count=2)
    assert result.returncode == 0, result.stdout + result.stderr


def test_baseline_fails_after_its_expiry(tmp_path: Path) -> None:
    result = run_lint_ratchet(
        tmp_path,
        baseline_count=2,
        warning_count=2,
        now="2027-04-01T00:00:00Z",
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "expired on 2027-03-31" in result.stderr


@pytest.mark.parametrize("baseline_count", [0, 1])
def test_new_warning_groups_and_growth_fail(tmp_path: Path, baseline_count: int) -> None:
    result = run_lint_ratchet(tmp_path, baseline_count=baseline_count, warning_count=2)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "new warning:" in result.stderr


def test_errors_cannot_use_warning_allowance(tmp_path: Path) -> None:
    result = run_lint_ratchet(tmp_path, baseline_count=2, warning_count=1, severity=2)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Image requires alternative text" in result.stderr
