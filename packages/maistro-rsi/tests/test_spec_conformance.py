"""Documentation conformance for the quarantine PR gate (#347).

`test_selfbranch.py` proves selfbranch-5's *behavior* (absent check -> no PR,
uncleared verdict -> no PR, cleared verdict -> PR). This module pins the
*specification* to that behavior so the two cannot drift apart again: the
quarantine check is a required gate that must execute against the diff that
ships and clear -- absence is a refusal, not a bypass.

The assertions check security *meaning* -- what the gate conjoins and what it
denies -- rather than keyword presence: reverting the spec's connective to
"absent or cleared" fails the first class even though the word "quarantine"
survives untouched, and reverting the code's conjunction fails the second.
"""

from __future__ import annotations

import re
from pathlib import Path

_PKG = Path(__file__).resolve().parents[1]
_SPEC = _PKG / "SPEC.md"
_SELFBRANCH = _PKG / "src" / "maistro_rsi" / "selfbranch.py"

#: The fail-open connective this issue exists to remove: any clause that lets a
#: PR through when the check is absent/missing *or* cleared. Bold markers and
#: backticks are normalized away before matching, and the match is bounded to
#: the sentence so a distant "or" cannot satisfy it.
_ABSENT_OR_CLEARED = re.compile(
    r"quarantine[_ ]check is (?:absent|missing|omitted|not supplied|not wired)"
    r"[^.]*\bor\b",
    re.IGNORECASE,
)


def _normalized(text: str) -> str:
    return text.replace("**", "").replace("`", "").lower()


def _flat(text: str) -> str:
    """Whitespace-normalized source, so the code conjunctions below are matched
    by MEANING (operand order and connective) rather than by the formatter's
    current line wrapping."""
    return " ".join(text.split())


def _selfbranch_5_row() -> str:
    text = _SPEC.read_text(encoding="utf-8")
    match = re.search(r"^\| selfbranch-5 \|(.*?)\|\s*$", text, re.MULTILINE)
    assert match is not None, "SPEC.md must keep its selfbranch-5 acceptance row"
    return _normalized(match.group(1))


class TestTheSpecStatesTheGateIsRequired:
    def test_no_sentence_offers_an_absent_check_escape_hatch(self) -> None:
        """selfbranch-5 (docs): no sentence in SPEC.md may pair an absent or
        missing quarantine check with an 'or' that would let a PR through."""
        text = _normalized(_SPEC.read_text(encoding="utf-8"))
        assert not _ABSENT_OR_CLEARED.search(text)

    def test_selfbranch_5_requires_present_executed_current_cleared(self) -> None:
        """selfbranch-5 (docs): the PR gate conjoins presence, execution against
        the diff that ships, and a cleared verdict -- and states that absence
        refuses rather than bypasses."""
        row = _selfbranch_5_row()
        assert "quarantine_check is present" in row
        assert "executed against the diff that ships" in row
        assert "returning a cleared verdict" in row
        assert "fails closed" in row
        # Absence itself must be enumerated among the refusals, not just an
        # uncleared verdict.
        assert "absent" in row
        assert "must never produce a pr" in row

    def test_selfbranch_5_supersedes_the_fail_open_wording(self) -> None:
        """selfbranch-5 (docs): the historical fail-open text is superseded
        with rationale in the spec, not silently overwritten."""
        row = _selfbranch_5_row()
        assert "supersedes" in row
        assert "fail-open" in row


class TestTheCodeKeepsTheFailClosedConjunction:
    def test_shipping_requires_presence_and_cleared(self) -> None:
        """selfbranch-5 (docs <-> code): the shipping decision conjoins an
        executed (non-None) verdict with cleared=True. Reverting either operand
        to a bypass (e.g. `is None or ...`) changes the gate's meaning and
        fails here, keeping spec and code in lockstep."""
        source = _flat(_SELFBRANCH.read_text(encoding="utf-8"))
        assert "quarantine_verdict is not None and quarantine_verdict.cleared" in source, (
            "the ship gate must conjoin an executed (non-None) verdict with cleared=True"
        )

    def test_shipping_requires_the_verdict_to_attest_the_shipped_diff(self) -> None:
        """selfbranch-5 (docs <-> code, #552 activation slice): the shipping
        decision also conjoins the verdict's digest binding -- a cleared verdict
        only ships when it judged the exact diff that ships. Dropping that
        operand resurrects stale/mismatched evidence as pass, which fails here."""
        source = _flat(_SELFBRANCH.read_text(encoding="utf-8"))
        assert "quarantine_verdict.diff_sha256 == shipped_diff_digest" in source, (
            "the ship gate must require the verdict to attest the diff that ships"
        )

    def test_no_fail_open_disjunction_survives_in_code(self) -> None:
        """selfbranch-5 (docs <-> code): the old fail-open shape -- `is None or`
        treating a missing verdict as permission -- must not return."""
        source = _flat(_SELFBRANCH.read_text(encoding="utf-8"))
        assert "quarantine_verdict is None or" not in source


class TestTheDigestBindingSemantics:
    """The #552 activation slice binds quarantine evidence to the diff it
    judged. These pin the *meaning* in both directions: the spec must state
    the binding and enumerate what refuses, and the code must conjoin it."""

    def test_the_spec_states_the_digest_binding(self) -> None:
        row = _selfbranch_5_row()
        assert "bound to that exact diff" in row
        assert "diff_sha256" in row

    def test_the_spec_enumerates_stale_mismatched_and_malformed_as_refusals(self) -> None:
        row = _selfbranch_5_row()
        assert "stale" in row
        assert "candidate-mismatched" in row
        assert "malformed" in row
        assert "attests no diff" in row

    def test_the_spec_keeps_the_fail_closed_disjunction_out(self) -> None:
        row = _selfbranch_5_row()
        assert not _ABSENT_OR_CLEARED.search(row)

    def test_the_verdict_records_what_it_judged(self) -> None:
        """The binding is only as good as the stamp: `quarantine_scan` must
        record the judged diff's digest on every verdict it returns, so
        downstream gates can compare it against the diff that ships."""
        source = (_PKG / "src" / "maistro_rsi" / "quarantine.py").read_text(encoding="utf-8")
        assert "diff_sha256=judged" in source, (
            "every verdict quarantine_scan returns must carry the judged diff's digest"
        )


class TestAbsenceAsPassSubstitutionsFailTheConformance:
    """Each member substitutes a deliberate absent-as-pass regression into a
    copy of the shipping-gate source and asserts the semantic detector REJECTS
    it. This is the proof that the conformance tests fail when the behavior
    they name is substituted -- not because a fixture pins the file, but
    because the detector tracks the security meaning."""

    @staticmethod
    def _ship_gate_detector(source: str) -> bool:
        """True when the source conjoins presence, cleared AND digest binding
        with no fail-open disjunction anywhere. Mirrors the assertions in
        TestTheCodeKeepsTheFailClosedConjunction so the substitution battery
        exercises exactly those detectors; matches on whitespace-normalized
        source, so a reformat is not a regression and a regression is not
        hidden by a reformat."""
        flat = _flat(source)
        if "quarantine_verdict is None or" in flat:
            return False
        if "quarantine_verdict is not None and quarantine_verdict.cleared" not in flat:
            return False
        return "quarantine_verdict.diff_sha256 == shipped_diff_digest" in flat

    def test_the_current_source_passes_its_own_detector(self) -> None:
        source = _SELFBRANCH.read_text(encoding="utf-8")
        assert self._ship_gate_detector(source)

    def test_restoring_the_fail_open_disjunction_is_rejected(self) -> None:
        source = _SELFBRANCH.read_text(encoding="utf-8").replace(
            "quarantine_verdict is not None\n        and quarantine_verdict.cleared",
            "quarantine_verdict is None or quarantine_verdict.cleared",
        )
        assert not self._ship_gate_detector(source)

    def test_dropping_the_digest_binding_is_rejected(self) -> None:
        source = _SELFBRANCH.read_text(encoding="utf-8").replace(
            "and quarantine_verdict.diff_sha256 == shipped_diff_digest", ""
        )
        assert not self._ship_gate_detector(source)

    def test_accepting_any_digest_is_rejected(self) -> None:
        """Comparing against a tautology (always-true binding) is the same
        absent-as-pass hole with extra steps."""
        source = _SELFBRANCH.read_text(encoding="utf-8").replace(
            "quarantine_verdict.diff_sha256 == shipped_diff_digest",
            "quarantine_verdict.diff_sha256 is not None or True",
        )
        assert not self._ship_gate_detector(source)
