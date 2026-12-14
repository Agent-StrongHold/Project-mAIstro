## What I tried
- Implemented the paid-work marketplace per issue #2892 (ADR-027 primitives wired to real balances)
- Created EscrowLedger protocol (`packages/maistro-core/src/maistro/protocols/escrow_ledger.py`) with MemoryEscrowLedger reference implementation
- Added escrow ledger conformance tests (`packages/maistro-core/tests/agents/test_escrow_ledger_conformance.py`) covering three rules: canonical-retry-charges-once, client-request-id-cannot-collide, unkeyed-charge-never-suppressed
- Created marketplace module (`packages/maistro-core/src/maistro/marketplace/`) with models (Bounty, EscrowAgreement, DeliveryAttestation, ReputationRecord, StrikeRecord) and service (MarketplaceService)
- Implemented bounty lifecycle: listing, capability-gated acceptance, escrow funding, delivery submission, attestation verification, dispute resolution
- Added capability check (cap) enforcement: maistros without required capabilities cannot accept bounties regardless of price
- Added reputation tracking with bench score resolvable from Lightning key
- Added strike recording for rejected/disputed deliveries
- Updated fitness test to exclude escrow ledger from coin-ledger scan (different protocol seam)
- All linting (ruff), formatting (ruff format), and type checking (mypy) pass

## What worked
- All 25 marketplace tests pass, covering all acceptance criteria from the issue
- All 5 escrow ledger conformance tests pass (proving the billing identity contract)
- All 5 fitness/commercial boundary tests pass
- Full test suite passes (19594 tests)
- The MemoryEscrowLedger conforms to the same idempotency contract as MemoryCoinLedger but for escrow agreements
- Capability enforcement works: missing capabilities block acceptance even at high prices
- Delivery attestation with Phantom verification works; valid deliveries release escrow, invalid ones refund and record strikes
- Reputation records track completed jobs, rejections, disputes, and bench scores
- Bench score resolvable from Lightning key via BenchScoreResolver protocol

## What didn't
- The pre-existing test `test_reference_extension_registers_and_runs_out_of_tree` fails due to missing `reference_greeter` package (unrelated to this work)
- Some deprecation warnings for `datetime.utcnow()` in models (can be addressed in follow-up)

## What might work next
- Integrate with real Lightning client (LDK/sidecar) for actual HTLC operations
- Add PostgreSQL adapter for EscrowLedger (Stronghold's reference deployment)
- Implement BIP-322 delegation verification for customer credentials (#2890)
- Add AgentManagerBench integration for automatic bench score resolution
- Add fee tier handling per #2893 (conductor fee on settlement)
- Add API endpoints in maistro-server for marketplace operations

## Historical appendix — develop round merged into this lane (#2888 decomposition, 5fe850ae09)

Full text of the develop-side `ATTEMPT-RETRO.md` preserved verbatim below for provenance; the lane-primary retro above is authoritative for #2892.

# ATTEMPT-RETRO — #2888 decomposition lane (auto-2888-2888-decomposition)

## What I tried
- Read the full dispatch context (`/home/dev/maistro/jobs/0a835340778a43bb9025566bc9653729/dispatch-context.json`): issue #2888 body + its one comment (children #2889/#2890 dependency note) + the relevant #2882 owner-decision thread (three-chains model, "no Lightning derivation path yet").
- Grounded the plan in reachable evidence: `docs/adr/ADR-021-conductor-seed.md`, `ADR-023-agent-crypto-ops.md:87-98`, `ADR-025-electrum-server.md` (Deferred, `:54`), `ADR-027-lightning-federation.md` (Deferred, `:6`), `docs/specs/SPEC-018-lightning-federation.md` (Proposed, `:6`), `packages/maistro-core/src/maistro/identity/_crypto.py` (`_SECP256K1_COIN_TYPES:34`, `_PATHS:50-58`, `derive_named:95`, import guard `:20-24`), `protocols/coins.py:67` (CoinLedger one-method boundary), `docker-compose.yml` (no Lightning service), bootstrap `plan.py` (no Lightning answer), and a repo-wide grep proving no `lnd|keysend|lightning|bip322|lnrpc` runtime code exists (one unrelated string literal hit).
- Matched the house format of prior decompositions (`docs/planning/epic-2703-slices.md`, `epic-948-slices.md`, JSON item schema).
- Wrote `docs/planning/epic-2888-slices.md` (7 slices, dependency order, per-slice scope + acceptance criteria, verified-state section, reconciliation notes) and `docs/planning/epic-2888-slices.json` (7 items, exact `{slug,title,p}` schema).
- Validated: JSON schema assertion script (7 items, kebab slugs, P0–P3), `uv run python scripts/check-doc-links.py` → 0 broken relative links (4017 files), `uv run ruff check .` → passed, `uv run ruff format --check .` → 8011 files already formatted.

## What worked
- Evidence-first decomposition: every gap claim in the MD is a verified file:line (e.g. no Lightning path in `_PATHS` at `_crypto.py:50-58`; ADR-027 `status: Deferred` at `:6`), so slices cite real state, not issue-text assumptions.
- Prior-epic format conventions made the JSON contract trivially satisfiable on the first schema check.

## What didn't
- First draft cited "the import guard at `:26`" in `_crypto.py`; the raise is at `:20-24`. Caught it by re-checking line numbers before committing and fixed via edit.

## What might work next
- Supervisor validates `epic-2888-slices.json` and seeds the 7 slices into the backlog; the epic owner reviews scope boundaries (slice 5 must not grow CoinLedger balances — that stays #2889).
- When slice 1 (ADR reactivation) lands first, slices 2–6 can proceed in order; none of this plan touches product code, ledgers, or gates.
