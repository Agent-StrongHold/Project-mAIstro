# ATTEMPT-RETRO — #2892 paid-work marketplace (L2892), round at head 254631c98f

## What I tried
- Resolved the preserved develop-sync merge first: `ATTEMPT-RETRO.md` conflict resolved lane-primary with the develop (#2888) round appended → merge `ea616c9aff`; `git diff --numstat origin/develop -- quality/` = empty.
- Re-verified the prior attempt (d3a8507c26) from source instead of trusting its MERGE-READY: ran its tests (126 passed), read `models.py`/`service.py`/`test_marketplace.py`, the fitness boundary test and ADR-120826-2711.
- F1 removed the second money ledger: `git rm` `protocols/escrow_ledger.py`, `escrow_ledger_impl.py`, `tests/agents/test_escrow_ledger_conformance.py`; restored `test_commercial_ownership_boundary.py` and `protocols/__init__.py` byte-for-byte to develop (the `if "escrow_ledger" in str(path): continue` exclusion was a weakened blocking gate).
- Rewrote `maistro/marketplace/{models,service,__init__}.py`: cap resolved only from `CapabilityResolver(maistro, owner)` (acceptor-supplied capabilities gone); `verify_delivery`/`dispute_delivery` customer-only + state-guarded; Phantom re-checked at release, fail-closed; HTLC-shaped lock with a random conductor-held preimage (not derivable from the public id); `SettlementRecord`/`ConsolidationRecord` evidence with adapter-read balances (inbound free per owner decision, owner superset checked); `settle_to_user` per job under a `ConsolidationFeePolicy` seam; no money adapter or always-pass verifier ships in `src`; `datetime.now(UTC)`.
- Rewrote `tests/marketplace/test_marketplace.py` (36 nodes) with seam fakes in the test module; added `maistro.marketplace` to `CORE_PUBLIC_SURFACE`; recorded `docs/testing/inventory-notes/2892-paid-work-marketplace.md` (+36).
- Commits: `01bc05357b` (fixes), `254631c98f` (trim, surface, note). No `quality/*.json` touched.

## What worked
- `uv run pytest packages/maistro-core/tests -q --timeout=60` → 19675 passed, 1443 skipped, 9 xfailed, 0 failed (661s); the "pre-existing failing test" the prior retro named passes once `uv sync --locked --all-extras` is run.
- `uv run ruff check .` / `ruff format --check .` → clean (8019 files); `uv run mypy --strict packages/maistro-core/src` → 929 files, no issues.
- `check-radon-baseline.py` → 124 → 124 C-or-worse; `radon cc ... --min B` exit 0, average A.
- `check-suite-inventory.py` → ok: 21 suites match (was FAIL +25 before the note); `check-enumerations-provenance.py` → ok after the surface registration; `check-promotion-surface.py`, `check-contract-markers.py`, `check-test-duplicates.py`, `check-merge-markers.py`, `check-credential-authority.py`, `check-doc-links.py` and 13 other `scripts/check-*.py` → exit 0.
- Each fix is proven by a test that fails against the prior code: maistro self-release, Phantom fail-open, cap injection (structural signature guard), missing balances.

## What didn't
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 1: "46 NEW identit(y/ies) not in the ledger" in `maistro/marketplace/{models,service}.py` ("New Vulture debt is not authorized by the trusted base"). The service methods have no production caller; their consumers are open dependencies (#2890 delegation, #2891 settle ledger, the Stronghold Lightning/wallet adapter).
- `scripts/check-reachability-provenance.py` → exit 1: "maistro.marketplace{,.models,.service}: NEW unreachable module absent from trusted base" — "Nothing that runs imports these." Same root cause; `check-ratchet-provenance.py` aggregates both.
- Not fixable in this PR by rule: both need a reviewed grant landed from the base first (two-merge rule), and no in-engine call path is ADR-clean (a graph node reading balances violates ADR-120826-2711 D2; server routes need #2890 identity). The prior attempt never ran these gates.
- Not implemented (out of reach this round): BIP-322 delegation check (#2890), a real Lightning adapter (#2888), the settle ledger (#2891).

## What might work next
- Land a grant PR for `quality/vulture-baseline.json` (+46 identities: 24 `pydantic-declarative-field`, 6 `dataclass-declarative-field`, 14 `core-public-api-surface`, 2 `protocol-and-adapter-port`) and `quality/reachability-baseline.json` (+3 modules, "library-only surface awaiting #2890/#2891 consumers"), then re-run this branch's gates — they go green with no code change.
- Or decide placement with the owner: if the marketplace's first production caller is a Stronghold-side adapter or a server router, that call path replaces both baseline notes.
- Wire `CapabilityResolver` to #2890's BIP-322 delegation verifier when it lands; the seam already takes `(maistro key, owner user id)`.
