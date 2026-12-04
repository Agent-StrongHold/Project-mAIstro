"""The bee-theme gate catches every textual form of the retired branding (#2671).

`scripts/check-frontend-no-bee-theme.py` enforces AC-1 of the orchestra-theme
cutover: no user-facing bee/hive string and no bee emoji — literal or
`\\uD83D\\uDC1D` escape — in `packages/hive-conductor/frontend`. The issue's
method note is the reason this suite exists: a plain emoji grep reported 2
matches and passed a tree that still carried the emoji on 6 more lines, all
stored as the JS surrogate escape. These tests pin, one form at a time, that
the gate cannot be passed by re-introducing any of them.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check-frontend-no-bee-theme.py"


@pytest.fixture(scope="module")
def gate():
    spec = importlib.util.spec_from_file_location("check_frontend_no_bee_theme", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _tree(tmp_path: Path, rel: str, text: str) -> Path:
    """A one-file frontend tree; returns the file's path."""
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- the committed state ------------------------------------------------------


def test_the_committed_frontend_passes(gate) -> None:
    """The cutover tree is clean; if this fails, the branch ships branding."""
    assert gate.main([]) == 0


# --- the defect this gate was written for -------------------------------------


def test_the_surrogate_escape_the_plain_grep_missed(gate, tmp_path: Path) -> None:
    """The #2671 method note: 6 of 8 emoji sites stored `\\uD83D\\uDC1D`.

    A literal-emoji grep passed this exact shape for months. If this ever
    stops failing, the gate has stopped doing the one thing it exists for.
    """
    _tree(tmp_path, "src/pages/Setup.tsx", 'const cta = "launch the hive \\uD83D\\uDC1D";\n')
    findings = gate.find_violations(tmp_path)
    assert any("src/pages/Setup.tsx:1" in f and "emoji" in f for f in findings)


def test_the_literal_emoji_is_caught(gate, tmp_path: Path) -> None:
    _tree(tmp_path, "src/components/Onboarding.tsx", 'const icon = "🐝";\n')
    assert any("emoji" in f for f in gate.find_violations(tmp_path))


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ('"\\u{1F41D}"', "codepoint escape"),
        ('"\\U0001F41D"', "python-style escape"),
        ("&#128137;", "decimal HTML entity"),
        ("&#x1F41D;", "hex HTML entity"),
        ('"\\uDC1D\\uD83D"', "reversed surrogate pair"),
    ],
)
def test_every_other_escape_form_is_caught(gate, tmp_path: Path, text: str, label: str) -> None:
    _tree(tmp_path, "src/lib/deckTemplates.ts", f"const glyph = {text};\n")
    findings = gate.find_violations(tmp_path)
    assert any("emoji" in f for f in findings), f"{label} form escaped the gate"


def test_the_brand_string_is_caught(gate, tmp_path: Path) -> None:
    _tree(tmp_path, "index.html", "<title>Hive Conductor</title>\n")
    findings = gate.find_violations(tmp_path)
    assert any("index.html:1" in f for f in findings)


@pytest.mark.parametrize(
    "word",
    ["hive", "Hive", "hives", "bee", "Bees", "swarm", "honeycomb"],
)
def test_retired_vocabulary_words_are_caught(gate, tmp_path: Path, word: str) -> None:
    _tree(tmp_path, "src/pages/Docs.tsx", f"const copy = 'welcome to the {word}';\n")
    assert gate.find_violations(tmp_path), f"{word!r} escaped the gate"


# --- the allowlist: identifiers recorded out of scope (AC-4) --------------------


@pytest.mark.parametrize(
    "line",
    [
        'localStorage.setItem("hive_onboarded", "1");',
        'import { LAST_SURFACE_KEY } from "./uiState"; // hive_last_surface',
        "const mode = process.env.HIVE_POC_MODE;",
        "export const RUM_SCHEMA = 'hive.rum.v1';",
        "const base = 'http://hive:8101';",
        "npm --prefix packages/hive-conductor/frontend run gen:api",
        "playwright specs in hive-conductor-e2e-ui time out at exactly 60s.",
    ],
)
def test_out_of_scope_identifier_forms_do_not_fail_the_gate(
    gate, tmp_path: Path, line: str
) -> None:
    """Each allowlisted identifier is AC-4-recorded in SPEC-287; adding a new
    form to that list is a decision made there, not here."""
    _tree(tmp_path, "src/lib/uiState.ts", line + "\n")
    assert gate.find_violations(tmp_path) == []


def test_the_identifier_allowlist_does_not_shield_brand_copy(gate, tmp_path: Path) -> None:
    """A line may carry an allowlisted identifier AND retired copy."""
    _tree(tmp_path, "src/lib/setup.ts", 'const q = "name your hive"; // serves hive_onboarded\n')
    findings = gate.find_violations(tmp_path)
    assert findings, "identifier stripping let brand copy through"


# --- scoping --------------------------------------------------------------------


def test_the_generated_client_is_excluded(gate, tmp_path: Path) -> None:
    """types.gen.ts mirrors backend docstrings; CI diffs it against the
    OpenAPI document, so the backend tree owns its wording."""
    _tree(
        tmp_path,
        "src/api/types.gen.ts",
        "* @default Hive Conductor\n* @description Link the existing Hive identity.\n",
    )
    assert gate.find_violations(tmp_path) == []


def test_the_generated_openapi_document_is_excluded(gate, tmp_path: Path) -> None:
    """Same rationale: dumped from the backend app, regenerated in CI."""
    _tree(tmp_path, "openapi.json", '{"info": {"title": "Hive Conductor"}}\n')
    assert gate.find_violations(tmp_path) == []


def test_non_source_files_are_not_scanned(gate, tmp_path: Path) -> None:
    """Only source/text trees are scanned; a binary blob must not crash the gate."""
    (tmp_path / "assets").mkdir(parents=True)
    (tmp_path / "assets" / "logo.png").write_bytes(b"\x00\x01\x02\xff\xfe")
    assert gate.find_violations(tmp_path) == []


def test_findings_carry_file_and_line(gate, tmp_path: Path) -> None:
    _tree(tmp_path, "src/pages/Login.tsx", "ok line\nenter the hive\n")
    findings = gate.find_violations(tmp_path)
    assert findings == ["src/pages/Login.tsx:2: retired branding word 'hive'"]
