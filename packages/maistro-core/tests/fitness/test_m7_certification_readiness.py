"""Certification readiness gate for issue #2726 (M7-B8).

This is an architecture fitness function that verifies whether the merged
production tree contains the surfaces required by issue #2726's acceptance
criteria. It does **not** test behavior -- the dependency issues (#2714-#2718,
#2723, #2725) own their own E2E and unit tests. This gate checks that the
tree is ready for B8 *certification* to execute, not that certification
passes.

Issue #2726 acceptance criteria
-------------------------------
1. Production E2E proves no reward before full paid month.
2. No duplicates under concurrent or replayed events.
3. Self-referral, refunds, chargebacks and early cancellation tested.
4. Tenant opt-out respected.
5. Record exact evidence and economics; no graph-runtime commercial
   dependency (structural clause tested separately in
   ``test_graph_runtime_commercial_purity.py``).

Each criterion requires production code from the B1-B7 implementation ladder
and ratified decision records D1-D4. Until those merge, this gate fails with
a diagnostic listing exactly what is missing. Once they merge, this gate
passes and the full certification test plan becomes executable.

This test is deliberately separate from the graph-runtime purity test (which
asserts an *absence*) because readiness asserts a *presence* -- the two
directions need different maintenance and different failure modes.

Scope
-----
- ``packages/*/src`` Python production code (the engine-side surface).
- ``packages/hive-conductor/backend`` (the deployment-side surface).
- ``alembic/versions`` (database migrations).
- ``docs/adr`` (ratified decision records).
- Does not check TypeScript/frontend, sibling repos, or deployed services.

The checks are name-based (not path-based) because the exact module layout
of unmerged PRs may change. A term like ``referral`` in any production
``.py`` file under ``packages/*/src`` or ``packages/hive-conductor/backend``
indicates that the referral surface exists; zero hits means it has not been
merged.
"""

from __future__ import annotations

from pathlib import Path

import pytest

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


def _adr_files_containing(terms: list[str]) -> dict[str, list[str]]:
    """ADR filenames containing each term."""
    result: dict[str, list[str]] = {}
    for term in terms:
        hits: list[str] = []
        if not _ADR_DIR.is_dir():
            result[term] = hits
            continue
        lower = term.lower()
        for md in sorted(_ADR_DIR.glob("*.md")):
            try:
                text = md.read_text(encoding="utf-8", errors="replace").lower()
            except OSError:
                continue
            if lower in text:
                hits.append(md.name)
        result[term] = hits
    return result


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

#: Terms that indicate the tenant opt-out / promotion policy (B4 #2716) has landed.
#: Deliberately excludes bare ``promotion_policy`` which matches the candidate
#: promotion surface in ``optimizer.py`` (graph-node promotion, not tenant trial).
_TENANT_POLICY_TERMS = [
    "tenant_promotion",
    "trial_promotion_policy",
    "tenant_opt_out",
    "branding_policy",
]

#: Terms that indicate the trial entitlement surface (B2 #2715, B3 #2725) has landed.
_TRIAL_TERMS = ["trial_entitlement", "trial_duration", "trial_policy", "free_trial"]

#: Decision-record terms for the ADR scan (D1-D4: #2708-#2711).
_DECISION_TERMS = ["trial duration", "referral reward", "lifetime tier", "commercial ownership"]


@pytest.mark.contract("boundary")
@pytest.mark.scope("integration")
@pytest.mark.xfail(
    reason=(
        "Issue #2726 B8 certification BLOCKED -- dependency PRs for B1-B7 "
        "(#2714-#2718, #2723, #2725) and decision records D1-D4 (#2708-#2711) "
        "are open/WIP, not merged. Remove this xfail marker once they land."
    ),
    strict=True,
)
def test_m7_certification_surface_exists() -> None:
    """The merged tree contains the production surfaces required for B8 certification.

    This test is ``xfail(strict=True)``: it fails while the B1-B7 implementation
    ladder and D1-D4 decision records are unmerged (documenting the exact gaps),
    and raises ``XPASS`` once they land (signaling that this marker should be
    removed and the full certification test plan executed).
    """
    prod_files = _all_production_files()

    referral_hits = _files_containing(prod_files, _REFERRAL_TERMS)
    qualification_hits = _files_containing(prod_files, _QUALIFICATION_TERMS)
    settlement_hits = _files_containing(prod_files, _SETTLEMENT_TERMS)
    tenant_hits = _files_containing(prod_files, _TENANT_POLICY_TERMS)
    trial_hits = _files_containing(prod_files, _TRIAL_TERMS)

    migration_referral = _migration_files_containing(["referral", "attribution"])
    migration_trial = _migration_files_containing(["trial", "entitlement"])

    adr_hits = _adr_files_containing(_DECISION_TERMS)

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

    # AC4: tenant opt-out / promotion policy
    if all(v == 0 for v in tenant_hits.values()):
        missing.append(
            f"AC4: no tenant promotion/opt-out policy in production code "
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
        missing.append("no referral/attribution migration in alembic/versions/")
    if all(v == 0 for v in migration_trial.values()):
        missing.append("no trial/entitlement migration in alembic/versions/")

    # Decision records (D1-D4)
    for term, adrs in adr_hits.items():
        if not adrs:
            missing.append(f"no ADR containing '{term}' in docs/adr/ (D1-D4 not ratified)")

    assert not missing, (
        "Issue #2726 B8 certification is BLOCKED -- the following production "
        "surfaces are missing from the merged tree:\n\n"
        + "\n".join(f"  - {m}" for m in missing)
        + "\n\nUnblock contract: merge the B1-B7 implementation ladder "
        "(#2714-#2718, #2723, #2725) and ratify D1-D4 (#2708-#2711) into "
        "develop, then re-run this gate."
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
