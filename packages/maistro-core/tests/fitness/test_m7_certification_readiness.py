"""Certification readiness gate for issue #2726 (M7-B8).

This is an architecture fitness function that verifies whether the merged
production tree contains the surfaces required by issue #2726's acceptance
criteria. It does **not** test behavior -- that is
``test_m7_b8_funnel_certification.py`` and the per-slice suites (#2725,
#2718). This gate checks that the tree is *complete enough* for B8
certification to finish, and names exactly what is still missing.

Issue #2726 acceptance criteria
-------------------------------
1. Production E2E proves no reward before full paid month.
2. No duplicates under concurrent or replayed events.
3. Self-referral, refunds, chargebacks and early cancellation tested.
4. Tenant opt-out respected.
5. Record exact evidence and economics; no graph-runtime commercial
   dependency (structural clause tested in
   ``test_graph_runtime_commercial_purity.py``).

State at develop ``1b989adf31`` (round 15, D4 #2745 merged)
-----------------------------------------------------------
Landed and now certified by behavior: the trial-offer flow (B3, #2725),
the full-month qualification evaluator (B6, #2718), the Proposed D2
economics record (ADR-120826-5aba, #2709), the durable referral attribution
authority (B5, #2717) and the external-principal conversion flow (B1,
#2714, PR #2741). The D3 decision record (ADR-120826-d3e5, #2710) is
merged as Proposed pending owner ratification; like D2, its presence is
detected by its ``Issue:`` link line. The D4 record (ADR-120826-2711,
#2745) has now landed, also as Proposed: its link line carries a trailing
epic back-reference (``- Issue: #2711 (D4), epic #2704``), so the claim
reader accepts text after the annotation instead of silently dropping a
landed decision (the round-11 lesson, applied to D4). Still absent from
the tree: the tenant promotion-policy authority (B4, #2716), the settlement
ledger and its migration (B7, #2723), the trial/entitlement migration
(B2, #2715), and decision record D1 (#2708). D2/D3/D4 are present but
Proposed, so their ratification also blocks readiness. B1's landing did not
move any gap: the exactly-once settlement claim AC2 needs is B7's, not B1's. Per
ADR-120826-2711, commercial settlement itself is Stronghold-owned, so the
engine-side gate can only ever detect the record and the seam, not certify
the money movement.

How "ratified" is read
----------------------
A decision record is present when it declares ``Issue: #<decision issue>``
-- the way ADR-120826-5aba claims #2709. Ratification additionally requires
valid YAML front matter with top-level ``status: Accepted``. Proposed
records, acceptance mentioned in history or body text, and malformed headers
cannot release certification. Round 7 scanned for subject phrases instead,
and after D2 merged that reported D1
and D4 as ratified because D2's *Out of scope* section mentions them. A
mention of an open decision is not the decision. Likewise a migration counts
only if it names the ledger's noun (``referral``); ``attribution`` is an
overloaded word in this tree (extension attribution, historical principal
attribution) and matched an unrelated comment.

Scope
-----
- ``packages/*/src`` Python production code (the engine-side surface).
- ``packages/hive-conductor/backend`` (the deployment-side surface).
- ``alembic/versions`` (database migrations).
- ``docs/adr`` (ratified decision records).
- Does not check TypeScript/frontend, sibling repos, or deployed services.

Production-term checks are name-based (not path-based) because the exact
module layout of unmerged PRs may change.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[4]
_PACKAGES_SRC = list(_REPO_ROOT.glob("packages/*/src"))
_HIVE_BACKEND = _REPO_ROOT / "packages" / "hive-conductor" / "backend"
_ALEMBIC_VERSIONS = _REPO_ROOT / "alembic" / "versions"
_ADR_DIR = _REPO_ROOT / "docs" / "adr"


def _iter_python_files(roots: list[Path] | Path) -> list[Path]:
    """All ``.py`` files under one or more directory roots."""
    if isinstance(roots, Path):
        roots = [roots]
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for py in root.rglob("*.py"):
            if "__pycache__" not in py.parts and "node_modules" not in py.parts:
                found.append(py)
    return sorted(found)


def _files_containing(files: list[Path], terms: list[str]) -> dict[str, int]:
    """Count of files containing each term (case-insensitive whole-word match)."""
    result: dict[str, int] = {}
    for term in terms:
        count = 0
        lower = term.lower()
        for py in files:
            try:
                text = py.read_text(encoding="utf-8", errors="replace").lower()
            except OSError:
                continue
            if lower in text:
                count += 1
        result[term] = count
    return result


def _adrs_linking_issue(issue: int, *, accepted_only: bool = False) -> list[str]:
    """ADR filenames whose ``## Links`` section declares ``Issue: #<issue>``.

    The claim may carry a parenthetical annotation (ADR-120826-d3e5 writes
    ``- Issue: #2710 (D3)``) and text after it (ADR-120826-2711 writes
    ``- Issue: #2711 (D4), epic #2704``); an annotated claim is still a
    claim. A longer issue number (``#27100``) is not a claim for ``#2710``.
    With ``accepted_only``, a link is insufficient: the current top-level
    front-matter status must be Accepted. Missing or invalid headers fail closed.
    """
    pattern = re.compile(rf"^- Issue: #{issue}(?:\s+\([^)]*\))?(?:[,\s].*)?$", re.MULTILINE)
    hits: list[str] = []
    if not _ADR_DIR.is_dir():
        return hits
    for md in sorted(_ADR_DIR.glob("*.md")):
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not pattern.search(text):
            continue
        if accepted_only:
            header = re.match(r"\A---\n(.*?)\n---(?:\n|\Z)", text, re.DOTALL)
            if header is None:
                continue
            try:
                metadata = yaml.safe_load(header.group(1))
            except yaml.YAMLError:
                continue
            if not isinstance(metadata, dict) or metadata.get("status") != "Accepted":
                continue
        hits.append(md.name)
    return hits


def _all_production_files() -> list[Path]:
    """Every ``.py`` under ``packages/*/src`` plus ``hive-conductor/backend``."""
    found = _iter_python_files(_PACKAGES_SRC)
    if _HIVE_BACKEND.is_dir():
        found.extend(_iter_python_files(_HIVE_BACKEND))
    return found


def _migration_files_containing(terms: list[str]) -> dict[str, int]:
    """Count of migration files containing each term."""
    if not _ALEMBIC_VERSIONS.is_dir():
        return dict.fromkeys(terms, 0)
    migrations = _iter_python_files(_ALEMBIC_VERSIONS)
    return _files_containing(migrations, terms)


# --- Diagnostic data for each acceptance criterion ---

#: Terms that indicate the referral attribution surface (B5 #2717) has landed.
_REFERRAL_TERMS = ["referral_attribution", "referral attribution", "settle_referral"]

#: Terms that indicate the full-month qualification surface (B6 #2718) has landed.
_QUALIFICATION_TERMS = ["full_month", "qualifying_payment", "paid_month", "full paid month"]

#: Terms that indicate the exactly-once settlement surface (B7 #2723) has landed.
_SETTLEMENT_TERMS = [
    "referral_ledger",
    "settle_referral",
    "referral settlement",
    "credit_settlement",
]

#: Terms that indicate the tenant opt-out / promotion policy authority (B4 #2716)
#: has landed. Deliberately excludes bare ``promotion_policy`` which matches the
#: candidate promotion surface in ``optimizer.py`` (graph-node promotion, not
#: tenant trial) and the ``PromotionMode`` the B3 flow merely *enforces*.
_TENANT_POLICY_TERMS = [
    "tenant_promotion",
    "trial_promotion_policy",
    "tenant_opt_out",
    "branding_policy",
]

#: Terms that indicate the trial entitlement surface (B2 #2715, B3 #2725) has landed.
_TRIAL_TERMS = ["trial_entitlement", "trial_duration", "trial_policy", "free_trial"]

#: Decision records D1-D4 keyed by the issue that owns the decision. An ADR
#: ratifies a decision only when it claims that issue and has Accepted status.
_DECISION_ISSUES = {
    "D1 trial duration (#2708)": 2708,
    "D2 referral reward amount and unit economics (#2709)": 2709,
    "D3 lifetime capability progression (#2710)": 2710,
    "D4 commercial ownership (#2711)": 2711,
}


def _missing_surfaces() -> list[str]:
    """Every production surface B8 still needs and cannot find in this tree."""
    prod_files = _all_production_files()

    referral_hits = _files_containing(prod_files, _REFERRAL_TERMS)
    qualification_hits = _files_containing(prod_files, _QUALIFICATION_TERMS)
    settlement_hits = _files_containing(prod_files, _SETTLEMENT_TERMS)
    tenant_hits = _files_containing(prod_files, _TENANT_POLICY_TERMS)
    trial_hits = _files_containing(prod_files, _TRIAL_TERMS)

    migration_referral = _migration_files_containing(["referral"])
    migration_trial = _migration_files_containing(["trial", "entitlement"])

    missing: list[str] = []

    # AC1/AC3: referral attribution + qualification + settlement
    if all(v == 0 for v in referral_hits.values()):
        missing.append(
            f"AC1/AC3: no referral attribution surface in production code "
            f"(searched: {_REFERRAL_TERMS}); B5 #2717 not merged"
        )
    if all(v == 0 for v in qualification_hits.values()):
        missing.append(
            f"AC1: no full-month qualification surface in production code "
            f"(searched: {_QUALIFICATION_TERMS}); B6 #2718 not merged"
        )
    if all(v == 0 for v in settlement_hits.values()):
        missing.append(
            f"AC2: no settlement surface in production code "
            f"(searched: {_SETTLEMENT_TERMS}); B7 #2723 not merged"
        )

    # AC4: tenant opt-out / promotion policy authority
    if all(v == 0 for v in tenant_hits.values()):
        missing.append(
            f"AC4: no tenant promotion/opt-out policy authority in production code "
            f"(searched: {_TENANT_POLICY_TERMS}); B4 #2716 not merged"
        )

    # AC1/AC2/AC3: trial entitlement (B2/B3)
    if all(v == 0 for v in trial_hits.values()):
        missing.append(
            f"AC1/AC3: no trial entitlement surface in production code "
            f"(searched: {_TRIAL_TERMS}); B2 #2715 / B3 #2725 not merged"
        )

    # Migrations
    if all(v == 0 for v in migration_referral.values()):
        missing.append("no referral ledger migration in alembic/versions/; B7 #2723 not merged")
    if all(v == 0 for v in migration_trial.values()):
        missing.append("no trial/entitlement migration in alembic/versions/; B2 #2715 not merged")

    # Decision records (D1-D4)
    for label, issue in _DECISION_ISSUES.items():
        if not _adrs_linking_issue(issue, accepted_only=True):
            missing.append(f"no Accepted ADR links 'Issue: #{issue}' for {label}; not ratified")

    return missing


@pytest.mark.contract("boundary")
@pytest.mark.scope("integration")
@pytest.mark.xfail(
    reason=(
        "Issue #2726 B8 certification is INCOMPLETE at develop deb46ae383 -- "
        "B3 (#2725), B6 (#2718), D2 (#2709), B5 (#2717, PR #2732), the D3 "
        "record (#2710, ADR-120826-d3e5, Proposed), B1 (#2714, PR #2741), "
        "the D4 record (#2711, ADR-120826-2711, Proposed, PR #2745), A2 "
        "(#2742, Google OIDC external principals -- auth-only, no commercial "
        "surface), the durable D1-D4 decision-record map (#2749 -- "
        "docs/planning/epic-2704-decision-gates.md plus the "
        "MAISTRO_REFERRAL_EXPIRY_DAYS config boundary for the D2-class "
        "expiry term), A5 (#2747, governed communication adapters), A8 "
        "(#2744, durable canonical graph continuation for external "
        "interactions -- HITL settlement semantics, not commercial referral "
        "settlement), A1 (#2739, canonical asynchronous interaction "
        "contract -- one durable pause classification authority, no "
        "commercial surface), B2's mechanism half (#2715, PR #2743 -- "
        "durable idempotent trial/promotional entitlement policies over the "
        "authoritative quota contracts, registered via the durable-table "
        "retention ledger, with the commercial values left to D1 #2708) and "
        "A7 (#2746, schema-driven external interaction surfaces -- a "
        "read-only HITL rendering contract, no commercial or referral "
        "surface) have "
        "landed, but B4 (#2716), B7 (#2723), the B2 "
        "migration (#2715) and D1 (#2708) have not. #2749 authored the map "
        "only: all four records remain Proposed, not ratified. "
        "Remove this xfail marker once the production gaps close and all "
        "four decisions are Accepted."
    ),
    strict=True,
)
def test_m7_certification_surface_exists() -> None:
    """The merged tree contains every production surface B8 certification needs.

    This test is ``xfail(strict=True)``: it fails while production surfaces
    or Accepted decisions are missing (documenting the exact gaps), and raises
    ``XPASS`` once they land (signaling that this marker should be removed).
    """
    missing = _missing_surfaces()

    assert not missing, (
        "Issue #2726 B8 certification is INCOMPLETE -- the following production "
        "surfaces are missing from the merged tree:\n\n"
        + "\n".join(f"  - {m}" for m in missing)
        + "\n\nUnblock contract: merge B4 (#2716), B7 (#2723) and the B2 "
        "migration (#2715), and ratify D1-D4 (#2708-#2711) into develop, "
        "then re-run this gate."
    )


@pytest.mark.contract("boundary")
@pytest.mark.scope("integration")
def test_certification_readiness_detector_is_not_vacuous() -> None:
    """The readiness detector actually scans the tree (not a hardcoded pass).

    This self-proof verifies that the scanning functions find terms when they
    exist, so the main gate cannot pass vacuously due to a broken scanner.
    """
    prod_files = _all_production_files()
    assert len(prod_files) > 100, (
        f"expected >100 production .py files, got {len(prod_files)} -- "
        "the tree scan is not finding packages"
    )

    # The coin-ledger billing identity is known-merged (landed long before M7).
    # If our scanner cannot find "coin" in the production tree, the scanner
    # itself is broken.
    coin_hits = _files_containing(prod_files, ["coin_ledger", "coins"])
    assert any(v > 0 for v in coin_hits.values()), (
        "scanner found 0 files mentioning 'coin_ledger' or 'coins' -- "
        "the scanner is broken, not the tree"
    )

    # The registration policy is known-merged (#313) under hive-conductor.
    reg_hits = _files_containing(prod_files, ["registration_policy"])
    assert any(v > 0 for v in reg_hits.values()), (
        "scanner found 0 files mentioning 'registration_policy' -- scanner broken"
    )

    # Verify the scanner returns a dict for all terms.
    referral_hits = _files_containing(prod_files, ["referral_attribution"])
    assert isinstance(referral_hits, dict)

    # The presence reader finds all three landed Proposed records by
    # their link lines: D2 (#2709), D3 (#2710) and D4 (#2711), whose line ends
    # with the trailing back-reference ``epic #2704``.
    assert _adrs_linking_issue(2709) == [
        "ADR-120826-5aba-referral-reward-amount-and-unit-economics.md"
    ]
    assert _adrs_linking_issue(2711) == [
        "ADR-120826-2711-commercial-ownership-between-maistro-and-stronghold.md"
    ]
    assert _adrs_linking_issue(999_999) == []

    # The merged D3 record (develop eba7d05afd) annotates its link line as
    # ``- Issue: #2710 (D3)``. An annotated claim is still a claim: the reader
    # must find it, or the gate reports a merged decision as missing.
    assert _adrs_linking_issue(2710) == [
        "ADR-120826-d3e5-referral-credits-never-advance-lifetime-tiers.md"
    ]
    # Prefix collisions must not count: #2710 is not #27100.
    assert _adrs_linking_issue(271) == []
    # A mention is still not a claim: D4's record lists #2716 only on its
    # ``- Implementation:`` line, and B4 (#2716) has no decision record yet.
    assert _adrs_linking_issue(2716) == []


@pytest.mark.contract("boundary")
@pytest.mark.scope("integration")
@pytest.mark.parametrize(
    ("front_matter", "accepted"),
    [
        ("---\nstatus: Accepted\n---\n", True),
        ("---\nstatus: Proposed\nhistory:\n  - status: Accepted\n---\n", False),
        ("---\nstatus: Superseded\n---\n", False),
        ("---\ntitle: Draft without status\n---\n", False),
        ("", False),
        ("---\nstatus: [\n---\n", False),
        ("---\n- Accepted\n---\n", False),
    ],
)
def test_readiness_requires_accepted_decision_not_just_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, front_matter: str, accepted: bool
) -> None:
    """A present draft, historical acceptance or invalid header cannot ratify D2."""
    (tmp_path / "decision.md").write_text(
        front_matter + "\n# Decision\n\nstatus: Accepted\n\n## Links\n- Issue: #2709\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(f"{__name__}._ADR_DIR", tmp_path)

    # The record is present in every case; ratification is a separate fact.
    assert _adrs_linking_issue(2709) == ["decision.md"]
    gaps = _missing_surfaces()
    assert any("D2 referral reward" in gap for gap in gaps) is not accepted
