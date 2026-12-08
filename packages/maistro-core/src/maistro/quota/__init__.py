"""Quota subsystem: legacy usage tracking and canonical Invocation accounting."""

__all__ = [
    "InvocationQuotaDenied",
    "QuotaBalance",
    "QuotaBudget",
    "QuotaEstimate",
    "QuotaEvidenceConflict",
    "QuotaObservation",
    "SqliteInvocationQuota",
]

# The #2715 entitlement surface (`maistro.quota.entitlements`,
# `maistro.quota.sqlite_entitlements`) is deliberately NOT re-exported here.
# This initializer sits on the promotion-path import closure (`maistro_rsi.autorun
# -> maistro.quota`), and `scripts/check-promotion-surface.py` reads the AST of
# this file: a re-export branch here puts every re-exported module inside the
# containment closure, where it must either already be protected or carry an
# authorization landed on the target branch before the change that uses it. A
# candidate-tree baseline edit cannot approve its own expansion, so advertising
# these three names here would have been a promotion-surface raise smuggled into
# a commercial slice. Consumers import the modules by name instead:
# ``from maistro.quota.entitlements import EntitlementPolicy``. Widening this
# initializer is a containment decision (see #783), not an ergonomics one.


def __getattr__(name: str) -> object:
    """Load Invocation accounting lazily to keep config imports acyclic."""
    if name == "SqliteInvocationQuota":
        from maistro.quota.sqlite_invocation_quota import SqliteInvocationQuota

        return SqliteInvocationQuota
    from maistro.quota.invocation_quota import (
        InvocationQuotaDenied,
        QuotaBalance,
        QuotaBudget,
        QuotaEstimate,
        QuotaEvidenceConflict,
        QuotaObservation,
    )

    values = {
        "InvocationQuotaDenied": InvocationQuotaDenied,
        "QuotaBalance": QuotaBalance,
        "QuotaBudget": QuotaBudget,
        "QuotaEstimate": QuotaEstimate,
        "QuotaEvidenceConflict": QuotaEvidenceConflict,
        "QuotaObservation": QuotaObservation,
    }
    try:
        return values[name]
    except KeyError as exc:
        raise AttributeError(name) from exc
