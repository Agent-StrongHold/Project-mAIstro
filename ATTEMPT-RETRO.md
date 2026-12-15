## What I tried
- Frozen item: #2892 only, assigned worktree/branch, starting HEAD `16c846c9541305a8df487abbae246cc9d0558b23`; supplied develop base `2d35c37280b87e0def8cc9729770f84c404cebfb` resolves. No GitHub mutation, fetch, merge, or ledger edit.
- First ran `git log --oneline -20`, `git diff --stat`, and `git status --short`: existing implementation committed, tree clean; no uncommitted salvage needed.
- Read repository instructions, supplied dispatch issue/body/latest comments, ADR-019 (Accepted), ADR-027 (Deferred), commercial ownership ADR-120826-2711 (Proposed), marketplace service and adjacent tests.
- Prior attempts repeatedly validated contracts without production adapters or trusted-base debt authorization. Changed strategy: bounded prerequisite/acceptance check, not another full battery or cosmetic repair.
- Driver `check-*.log` files were absent. Fresh logs are in `/home/dev/maistro/jobs/c4173042f81144e8b19410ed9bfa4bcd/`.
- Ran `uv run ruff check .`, `uv run ruff format --check .`, and `uv run pytest packages/maistro-core/tests/marketplace packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py -x -q` (1200-second timeout).
- Ran CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` and `check-suite-inventory.py`, `check-reachability.py`, `check-reachability-dispositions.py`, `check-ratchet-provenance.py`; exported RATCHET_BASE_REV to the resolved supplied base. Vulture reports its baseline as `330ca84812cf`; no claim that it selected the supplied ref.
- Searched production Python callers with `rg -n 'maistro.marketplace|create_marketplace_service' packages --glob '*.py'`.

## What worked
- Ruff lint/format exit 0 (8034 files formatted); targeted pytest: 41 passed (36 marketplace, 5 boundary).
- Inventory: 21 suites match; reachability: 75/1628 unreachable; dispositions: all 75 covered; ratchet provenance: 60 explicit consumers, no candidate-approved expansion. All four commands exit 0.
- Library tests exercise escrow/refund state and balance readback, cap refusal, strikes and key-based bench lookup; these remain fake-adapter evidence only.
- Existing source preserved unchanged. No tests added; existing +36 inventory delta remains correct, so inventory notes need no edit.

## What didn't
- Vulture exit 1: "New Vulture debt is not authorized by the trusted base. Running --update in this branch cannot authorize it; land a reviewed grant first." Observed 1195 reviewed -> 1241 findings (+46). This lane cannot amend ledgers/grants.
- Production AC1-AC4 remain UNVERIFIED: caller search finds only marketplace package/self-exports and tests, not process composition. `service.py:666` requires money/Phantom/fee adapters, `:260` returns no default capabilities, and `:268` returns no default bench score.
- `test_marketplace.py:56/:142/:154` supplies fake money, delegation and bench behavior. Passing unit tests do not prove real sats, authenticated customer actions, BIP-322 delegation, independently checkable attestation or deployed bench lookup.
- Proposed/deferred ADRs cannot authorize narrowing issue acceptance to library seams. No production adapter evidence was supplied; inventing another ledger or authorization path would violate scope.

## What might work next
- Obtain reviewed trusted-base authorization for the 46 observed identities through the owner lane; do not update quality ledgers here or delete public contracts merely to pass Vulture.
- Supply the #2888/#2890/#2891 production adapter composition and ownership decision; exercise authenticated listing, cap-checked acceptance, funded escrow, customer-checkable delivery, release with both balances, rejection/refund/strike, and bench lookup by Lightning key.
- Preserve Goal -> Graph -> Run -> NodeRun -> Attempt and the existing commercial boundary; add integration tests plus an inventory delta only when real adapters are reachable.
- Do not retry a full validation-only loop without changed prerequisites. Checked: 1 item; done: 0 production acceptance; skipped: 0; blocked: 1. Required retrospective committed as the durable handoff.
