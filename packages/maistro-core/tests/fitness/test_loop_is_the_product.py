"""M7 positioning contract: the loop is the process OS (#1616).

Contract under test: #1616 extends the #790 ADR/spec pair and #990's
no-second-product fitness suite. #1616 is a *positioning* issue: the loop is
the product — a process OS for any imagined work that can name a Goal and a
Rubric — and the docs that claim this must keep saying so. These tests pin
the positioning copy so a later docs edit cannot quietly

1. close the pack cohort back at product/game/book (the cohort is open under
   the M7-A15 extension rule, #1614),
2. drop the "no rubric, no loop" gate from the governing spec, or
3. equate the loop with Canvas or a personal-assistant chat channel in
   README/product copy, or present tools before Goal + Rubric.

Like ``test_no_second_design_product.py``, the scans are static and
deliberately syntactically shallow: tripwires against the positioning
regressing, not style lints. All phrase matching runs on whitespace-normalized
text, so markdown re-wrapping cannot silently break (or satisfy) a check.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[4]
_GOVERNING_SPEC = (
    _REPO_ROOT / "docs" / "specs" / "SPEC-093026-7a90-closed-loop-design-process-contract.md"
)
_README = _REPO_ROOT / "README.md"

#: The closed-cohort phrasing #1616 removed from the governing spec's control
#: flow. Its presence re-closes the cohort the extension rule opened.
_CLOSED_COHORT_CONTROL_FLOW = "pack selects shape: product | game | book"

#: The non-goals #1616 records verbatim. Each must stay named — the failure
#: mode is a doc rewrite that re-opens one of these doors by omission.
_NON_GOALS = (
    "not a messaging claw",
    "not a coding harness",
    "not Stronghold",
    "not an Atelier app",
)

#: Tool/backend names a loop example may only show *after* Goal and Rubric.
_TOOL_NAMES = ("Canvas", "Builders", "Deck")


def _normalized(text: str) -> str:
    """Markdown text with line-wrapping (whitespace runs) normalized away."""
    return re.sub(r"\s+", " ", text)


def _read(path: Path) -> str:
    return _normalized(path.read_text(encoding="utf-8"))


# 1. The governing spec states the open pack rule
# -------------------------------------------------


@pytest.mark.contract("boundary")
def test_governing_spec_does_not_close_the_cohort_at_product_game_book() -> None:
    """The spec's control flow must not re-close the cohort (#1616, #1614)."""
    spec = _read(_GOVERNING_SPEC)
    assert _CLOSED_COHORT_CONTROL_FLOW not in spec, (
        f"the governing spec closed the pack cohort again (#1616): `{_CLOSED_COHORT_CONTROL_FLOW}`"
    )
    assert "open extension rule" in spec, (
        "the governing spec no longer states that the pack cohort is open "
        "under the extension rule (#1616/#1614)"
    )


@pytest.mark.contract("boundary")
def test_governing_spec_states_the_no_rubric_no_loop_gate() -> None:
    """A domain that cannot name a rubric is a prompt; the loop refuses it."""
    spec = _read(_GOVERNING_SPEC)
    assert "no rubric, no loop" in spec, (
        'the governing spec dropped the "no rubric, no loop" gate (#1616 acceptance)'
    )
    assert "cannot name a rubric" in spec, (
        "the governing spec no longer says a domain that cannot name a rubric is refused (#1616)"
    )
    assert "refuses" in spec, (
        "the governing spec lost the refusal language for rubric-less domains (#1616)"
    )


@pytest.mark.contract("boundary")
def test_governing_spec_positions_the_loop_as_the_process_os() -> None:
    """Goal + Rubric naming is the iff-condition for the loop (vs Pi/OpenClaw)."""
    spec = _read(_GOVERNING_SPEC)
    assert "process OS" in spec, (
        "the governing spec lost the process-OS positioning (#1616 purpose)"
    )
    assert "if and only if" in spec, (
        "the governing spec lost the iff-condition: the loop runs work if "
        "and only if it can name a Goal and a Rubric (#1616)"
    )


# 2. The recorded non-goals stay recorded
# ---------------------------------------


@pytest.mark.contract("boundary")
def test_governing_spec_records_the_non_goals() -> None:
    """Not a messaging claw, not a coding harness, not Stronghold, not Atelier."""
    spec = _read(_GOVERNING_SPEC)
    missing = [n for n in _NON_GOALS if n not in spec]
    assert not missing, f"governing spec dropped #1616 non-goals: {missing}"


@pytest.mark.contract("boundary")
def test_readme_records_the_non_goals() -> None:
    """README product copy keeps the #1616 non-goals visible."""
    readme = _read(_README)
    missing = [n for n in _NON_GOALS if n not in readme]
    assert not missing, f"README dropped #1616 non-goals: {missing}"


# 3. README/product copy: loop ≠ Canvas, ≠ personal-assistant channels
# --------------------------------------------------------------------


def _loop_section(raw_readme: str) -> str:
    """The README's `## The loop is the product` section, header included.

    Locates the section in the raw text (headers are line-anchored) and
    returns it raw; callers normalize whitespace before phrase matching.
    """
    match = re.search(r"^## The loop is the product$(.*?)(?=^## )", raw_readme, re.M | re.S)
    assert match, "README lost `## The loop is the product` (#1616 positioning)"
    return match.group(0)


@pytest.mark.contract("boundary")
def test_readme_loop_section_shows_goal_and_rubric_before_tools() -> None:
    """Goal + Rubric before tools: the section's first tool mention is later.

    #1616: "every public proof and README example shows Goal + Rubric before
    tools." The README's own loop example must satisfy the rule it states:
    within the section, "Goal" and "Rubric" appear before any backend name.
    """
    section = _normalized(_loop_section(_README.read_text(encoding="utf-8")))
    for noun in ("Goal", "Rubric"):
        assert re.search(rf"\b{noun}\b", section), f"loop section never names {noun} (#1616)"
    first_goal = section.index("Goal")
    first_rubric = section.index("Rubric")
    for tool in _TOOL_NAMES:
        matches = [m.start() for m in re.finditer(rf"\b{tool}\b", section)]
        assert matches, f"loop section never names its {tool} backend (no honest scoping)"
        assert first_goal < matches[0] and first_rubric < matches[0], (
            f"loop section names {tool} before Goal/Rubric — tools must come after (#1616)"
        )


@pytest.mark.contract("boundary")
def test_readme_loop_section_does_not_equate_the_loop_with_canvas_or_chat() -> None:
    """The loop is not Canvas and not a personal-assistant chat channel."""
    section = _normalized(_loop_section(_README.read_text(encoding="utf-8")))
    assert "process OS" in section, "loop section lost the process-OS claim (#1616)"
    assert "not Canvas" in section, (
        "loop section no longer denies that the loop is Canvas (#1616 "
        "acceptance: copy must not equate the loop with Canvas)"
    )
    assert "not a personal-assistant" in section, (
        "loop section no longer denies that the loop is a personal-assistant "
        "channel (#1616 acceptance)"
    )


# 4. Allowing new packs stays true in the tree
# --------------------------------------------


@pytest.mark.contract("boundary")
def test_open_cohort_manifests_exist_in_the_one_registry_tree() -> None:
    """The extension-rule cohort ships as manifests, not new package identities.

    #990 forbids ``packages/maistro-book``-style pack-as-product packages;
    #1614/#1616 allow new packs only as manifests in the one
    ``maistro_design.packs`` registry. The five extension-rule manifests must
    exist there and no ``packages/maistro-<pack>`` product may.
    """
    manifests = (
        _REPO_ROOT
        / "packages"
        / "maistro-design"
        / "src"
        / "maistro_design"
        / "packs"
        / "manifests"
    )
    expected = (
        "product.yaml",
        "game.yaml",
        "book.yaml",
        "website.yaml",
        "novel.yaml",
        "training_program.yaml",
        "interactive.yaml",
        "small_business.yaml",
    )
    missing = [name for name in expected if not (manifests / name).is_file()]
    assert not missing, f"open-cohort pack manifests missing from the one registry: {missing}"
    for pack in ("website", "novel", "training_program", "interactive", "small_business"):
        product_package = _REPO_ROOT / "packages" / f"maistro-{pack}"
        assert not product_package.exists(), (
            f"packages/maistro-{pack} is a pack-as-product package identity "
            f"(#990 shape 5); packs are manifests, not packages"
        )
