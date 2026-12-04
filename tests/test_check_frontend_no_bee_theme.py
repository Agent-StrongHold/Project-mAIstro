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


@pytest.mark.ac("SPEC-287/AC-1")
def test_the_committed_frontend_passes(gate) -> None:
    """The cutover tree is clean; if this fails, the branch ships branding."""
    assert gate.main([]) == 0


@pytest.mark.ac("SPEC-287/AC-1")
def test_main_fails_loudly_and_points_at_the_spec(
    gate, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CI's contract with the operator: exit 1, name every site, say where the
    ratified vocabulary is written down.

    A gate that only returned a non-zero exit would block a PR without telling
    anyone what to replace the copy with, which is how the bee theme survived
    unratified for as long as it did.
    """
    _tree(tmp_path, "src/pages/Setup.tsx", 'const cta = "launch the hive \\uD83D\\uDC1D";\n')
    _tree(tmp_path, "index.html", "<title>Hive Conductor</title>\n")

    assert gate.main(["--root", str(tmp_path)]) == 1

    out = capsys.readouterr().out
    assert "FAIL: 2 bee/hive branding site(s)" in out
    assert "src/pages/Setup.tsx:1" in out
    assert "index.html:1" in out
    assert "SPEC-287-orchestra-theming-cutover.md" in out


def test_a_non_utf8_file_is_reported_rather_than_crashing_the_gate(gate, tmp_path: Path) -> None:
    """A binary or latin-1 asset carrying a scanned suffix must not take the run down.

    `find_violations` walks everything with a scanned suffix, and the frontend
    tree holds SVGs and JSON that a tool may write in another encoding. An
    uncaught `UnicodeDecodeError` would fail the gate on a tree with no
    branding in it at all, which trains people to ignore it.
    """
    path = tmp_path / "src" / "assets" / "copy.ts"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"const copy = 'hive';\n\xff\xfe not utf-8\n")

    assert gate.find_violations(tmp_path) == ["src/assets/copy.ts: not decodable as UTF-8"]


# --- the defect this gate was written for -------------------------------------


@pytest.mark.ac("SPEC-287/AC-1")
def test_the_surrogate_escape_the_plain_grep_missed(gate, tmp_path: Path) -> None:
    """The #2671 method note: 6 of 8 emoji sites stored `\\uD83D\\uDC1D`.

    A literal-emoji grep passed this exact shape for months. If this ever
    stops failing, the gate has stopped doing the one thing it exists for.
    """
    _tree(tmp_path, "src/pages/Setup.tsx", 'const cta = "launch the hive \\uD83D\\uDC1D";\n')
    findings = gate.find_violations(tmp_path)
    assert any("src/pages/Setup.tsx:1" in f and "emoji" in f for f in findings)


@pytest.mark.ac("SPEC-287/AC-1")
def test_the_literal_emoji_is_caught(gate, tmp_path: Path) -> None:
    _tree(tmp_path, "src/components/Onboarding.tsx", 'const icon = "🐝";\n')
    assert any("emoji" in f for f in gate.find_violations(tmp_path))


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ('"\\u{1F41D}"', "codepoint escape"),
        ('"\\U0001F41D"', "python-style escape"),
        ("&#128029;", "decimal HTML entity"),
        ("&#x1F41D;", "hex HTML entity"),
        ('"\\uDC1D\\uD83D"', "reversed surrogate pair"),
    ],
)
@pytest.mark.ac("SPEC-287/AC-1")
def test_every_other_escape_form_is_caught(gate, tmp_path: Path, text: str, label: str) -> None:
    _tree(tmp_path, "src/lib/deckTemplates.ts", f"const glyph = {text};\n")
    findings = gate.find_violations(tmp_path)
    assert any("emoji" in f for f in findings), f"{label} form escaped the gate"


def test_the_decimal_entity_pattern_is_derived_from_the_codepoint(gate, tmp_path: Path) -> None:
    """The decimal form comes from U+1F41D, not from a typed number.

    The gate's pattern once read `&#128137;` — U+1F489, a lookalike decimal
    that matches nothing #2671 names — and the parametrized case above
    asserted the same wrong digits, so the suite was green while the real bee
    entity walked straight through. Deriving the entity from the codepoint is
    the assertion that cannot drift that way again.
    """
    entity = f"&#{0x1F41D};"
    assert entity == "&#128029;"

    dirty = tmp_path / "dirty"
    _tree(dirty, "src/lib/deckTemplates.ts", f'const glyph = "{entity}";\n')
    assert any("emoji" in f for f in gate.find_violations(dirty)), (
        "the derived decimal entity escaped the gate"
    )

    # And the pattern is pinned to the bee, not to any `&#...;`: the lookalike
    # the gate used to carry is not retired branding and must not be reported.
    clean = tmp_path / "clean"
    _tree(clean, "src/lib/deckTemplates.ts", 'const dose = "&#128137;";\n')
    assert gate.find_violations(clean) == []


@pytest.mark.ac("SPEC-287/AC-1")
def test_the_brand_string_is_caught(gate, tmp_path: Path) -> None:
    _tree(tmp_path, "index.html", "<title>Hive Conductor</title>\n")
    findings = gate.find_violations(tmp_path)
    assert any("index.html:1" in f for f in findings)


@pytest.mark.parametrize(
    "word",
    ["hive", "Hive", "hives", "bee", "Bees", "swarm", "honeycomb"],
)
@pytest.mark.ac("SPEC-287/AC-1")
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
@pytest.mark.ac("SPEC-287/AC-4")
def test_out_of_scope_identifier_forms_do_not_fail_the_gate(
    gate, tmp_path: Path, line: str
) -> None:
    """Each allowlisted identifier is AC-4-recorded in SPEC-287; adding a new
    form to that list is a decision made there, not here."""
    _tree(tmp_path, "src/lib/uiState.ts", line + "\n")
    assert gate.find_violations(tmp_path) == []


@pytest.mark.ac("SPEC-287/AC-4")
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
