# Epic #2889: Agent Wallet Economy — Slice Decomposition

**Epic**: [#2889](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2889) — Agent wallet economy: per-principal balance, allocation ⊆ parent, CoinLedger transfer
**Milestone**: M3-F
**Priority**: P2
**Depends on**: #2888 (Lightning node), #2882 (token-chain authority)
**ADRs**: ADR-100826-c0e1 (CoinLedger billing identity), ADR-027 (Lightning federation), ADR-023 (Agent crypto ops), ADR-021 (Conductor seed), ADR-120826-2711 (Commercial ownership boundary)

---

## Overview

This epic introduces a **wallet economy** where every principal (user, maistro, subagent) holds a balance in microchips (sats), allocations are strict subsets of their parent's allocation, and the `CoinLedger` protocol handles spend, transfer, and settlement. The three attenuating chains — authority, identity, money — derive from a single unified grant.

### Key Invariants

| Axis | Constraint |
|------|------------|
| **Authority** | `cap` ⊆ parent `cap` — a subagent can never exceed its parent's permissions |
| **Identity** | Subagent key derived from parent via BIP-322 delegation (ADR-024/ADR-027) |
| **Money** | `balance` ⊆ parent `balance` — allocation is a carved subset; earnings may increase balance but `cap` only decreases |

### Acceptance Criteria (from epic)

1. **AC-1**: Grant a subagent 50% of a maistro's balance and a strict subset of its cap; both hold.
2. **AC-2**: Subagent's model calls debit its own balance; zero balance → admission refused, no Run.
3. **AC-3**: Revoking the maistro revokes the chain below it on all three axes.
4. **AC-4**: A settle ledger reconciles against the Lightning node's actual payments.

---

## Slices (Dependency Order)

### Slice 1: `wallet-balance-model` — Per-Principal Balance & CoinLedger Integration
**Priority**: P0 | **Depends on**: #2882 (token-chain authority for principal identity)

**Scope**
- Define `PrincipalBalance` type (microchips, versioned, with allocation metadata)
- Extend `CoinLedger` protocol with `get_balance(principal_id)`, `transfer(from, to, amount, charge_key)`, `allocate(parent, child, amount, cap_subset)`
- Implement in-memory reference adapter (`MemoryCoinLedger` extended) passing conformance + new rules
- Add conformance rules: `balance-nonnegative`, `transfer-atomic`, `allocation-subset-of-parent`

**Acceptance**
- [ ] `PrincipalBalance` carries `principal_id`, `balance_microchips`, `allocation_parent_id`, `cap_ref`, `version`
- [ ] `CoinLedger.get_balance` returns current balance for a principal
- [ ] `CoinLedger.transfer` moves microchips atomically under a `charge_key` (Run-scoped idempotency)
- [ ] `CoinLedger.allocate` creates child principal with balance ⊆ parent, cap ⊆ parent
- [ ] Conformance suite rejects adapters violating subset invariant or atomicity
- [ ] Unit tests for balance arithmetic, concurrent transfer safety, allocation chain integrity

**Files to Create/Modify**
- `packages/maistro-core/src/maistro/protocols/coins.py` — extend `CoinLedger` protocol
- `packages/maistro-core/src/maistro/types/wallet.py` — new `PrincipalBalance`, `Allocation` types
- `packages/maistro-core/tests/agents/test_coin_ledger_conformance.py` — add new conformance rules
- `packages/maistro-core/tests/agents/test_wallet_balance.py` — new balance/transfer/allocation tests

---

### Slice 2: `subagent-wallet-spawn` — Subagent Creation with Wallet Allocation
**Priority**: P0 | **Depends on**: Slice 1, #2888 (Lightning node for key derivation)

**Scope**
- Extend `AgentSpec` / spawner to carry `wallet_allocation: WalletAllocation` (balance_microchips, cap_subset)
- Spawner derives subagent Lightning key from parent via BIP-322 delegation (ADR-024)
- On spawn: call `CoinLedger.allocate(parent_id, child_id, balance, cap_subset)` → returns child `PrincipalBalance`
- Subagent `AgentIdentity` includes `wallet_principal_id` and `lightning_key_fingerprint`
- Factory injects child's `CoinLedger` view (scoped to child principal) into spawned agent

**Acceptance**
- [ ] Spawning a subagent with `wallet_allocation` creates child principal in ledger
- [ ] Child's `balance_microchips` ≤ parent's current balance; `cap_subset` ⊆ parent's `cap`
- [ ] Child receives derived Lightning key; parent retains control (can revoke)
- [ ] Spawned agent's `coin_ledger` only sees/operates on child's principal
- [ ] Integration test: maistro spawns subagent with 50% balance + strict cap subset → both hold

**Files to Create/Modify**
- `packages/maistro-core/src/maistro/agents/spec/agent_spec.py` — add `wallet_allocation` field
- `packages/maistro-core/src/maistro/agents/spawner/spawner.py` — allocate wallet on spawn
- `packages/maistro-core/src/maistro/agents/factory.py` — scope `CoinLedger` to child principal
- `packages/maistro-core/tests/agents/spawner/test_wallet_spawn.py` — new spawn+wallet tests

---

### Slice 3: `admission-balance-gate` — Zero-Balance Admission Refusal
**Priority**: P0 | **Depends on**: Slice 1, Slice 2

**Scope**
- Place the zero-balance gate at the commercial boundary, **outside** the canonical admission spine, per ADR-120826-2711 Decisions 2–3 (no balance read or commercial branching inside `maistro.runs`/`maistro.graph` admission): the Stronghold `CoinLedger` adapter exposes a pre-admission check that callers invoke before requesting admission; the admission modules themselves stay commercial-free
- If `balance_microchips == 0` → the commercial gate refuses before admission is invoked; no Run created, no charge
- Charge path (`Agent._record_outcome` → `CoinLedger.charge_usage`) already debits balance via conformance
- Ensure `charge_key` = Run id preserves canonical-retry-charges-once for subagent Runs

**Acceptance**
- [ ] Subagent with zero balance: commercial gate refuses before admission, no Run record
- [ ] Subagent with balance: admission succeeds, Run created, charge debits subagent's balance
- [ ] Retry of same Run (same `charge_key`) charges once; balance decremented once
- [ ] Parent maistro's balance unaffected by subagent's spend
- [ ] Test: zero-balance subagent → admission refused; funded subagent → spends own balance

**Files to Create/Modify**
- `packages/maistro-core/src/maistro/commercial/` (or adapter package) — pre-admission balance gate outside the spine; `runs/chat_admission.py` and `runs/admission.py` (the real graph-run admission module; there is no `graph/admission.py`) unchanged and remain commercial-free per ADR-120826-2711 and the Pillar 7 fitness gate
- `packages/maistro-core/src/maistro/agents/base.py` — ensure charge uses subagent principal
- `packages/maistro-core/tests/commercial/test_pre_admission_balance_gate.py` — new gate tests

---

### Slice 4: `revocation-cascade` — Three-Axis Revocation Propagation
**Priority**: P0 | **Depends on**: Slice 1, Slice 2, #2882 (token-chain authority)

**Scope**
- Define `RevocationEvent` (principal_id, reason, axes: authority/identity/money, timestamp)
- On maistro revocation: walk child tree, for each child:
  - **Authority**: invalidate `cap` → child's future admissions denied
  - **Identity**: revoke derived Lightning key → child can no longer sign/transact
  - **Money**: freeze child's balance (transfer remaining to parent or escrow), mark `PrincipalBalance.revoked=true`
- `CoinLedger` extension: `revoke_principal(principal_id, reason)` → atomic cascade
- Integration with token-chain authority (#2882) for cap invalidation

**Acceptance**
- [ ] Revoking maistro → all descendant subagents' admissions fail (authority)
- [ ] Revoked subagent's Lightning key rejected by federation (identity)
- [ ] Revoked subagent's balance frozen, cannot spend/transfer (money)
- [ ] Cascade is atomic: partial failure rolls back or marks pending
- [ ] Test: revoke maistro → verify all three axes blocked for children

**Files to Create/Modify**
- `packages/maistro-core/src/maistro/protocols/coins.py` — add `revoke_principal`
- `packages/maistro-core/src/maistro/types/wallet.py` — add `RevocationEvent`, `revoked` flag
- `packages/maistro-core/src/maistro/agents/spawner/spawner.py` — track child lineage for cascade
- `packages/maistro-core/tests/agents/test_revocation_cascade.py` — new revocation tests

---

### Slice 5: `settlement-reconciliation` — Settle Ledger vs Lightning Node
**Priority**: P1 | **Depends on**: Slice 1, #2888 (Lightning node operational)

**Scope**
- Define `SettlementRecord` (principal_id, lightning_invoice, amount_sats, microchips, status, timestamp)
- `CoinLedger` extension: `record_settlement(principal_id, lightning_payment_hash, amount_sats, microchips)`
- Background reconciliation job: query Lightning node (LDK) for settled invoices → compare with `SettlementRecord`
- Discrepancy handling: log, alert, create `ReconciliationDiscrepancy` record for manual review
- Periodic balance proof: cryptographic proof of `balance_microchips` matching Lightning channel state

**Acceptance**
- [ ] Every Lightning payment (keysend/invoice) creates `SettlementRecord` linked to `charge_key`
- [ ] Reconciliation job runs hourly, detects mismatches (missing, duplicate, amount drift)
- [ ] Discrepancy records are queryable and auditable
- [ ] Balance proof can be generated on demand for any principal
- [ ] Test: simulate Lightning payments → verify settle ledger matches node

**Files to Create/Modify**
- `packages/maistro-core/src/maistro/protocols/coins.py` — add settlement methods
- `packages/maistro-core/src/maistro/types/wallet.py` — `SettlementRecord`, `ReconciliationDiscrepancy`
- `packages/maistro-core/src/maistro/quota/reconciliation.py` — extend for wallet reconciliation
- `packages/maistro-core/tests/quota/test_wallet_reconciliation.py` — new reconciliation tests

---

### Slice 6: `credit-exchange-loop` — Sats ↔ Provider Credits at Shadow Price
**Priority**: P1 | **Depends on**: Slice 1, Slice 3, ADR-085 (quota pacing), #2891 (child issue)

**Scope**
- Shadow-price board (`fleet_ops/quota_pacing.py`, new in this epic — no pacing module exists in-repo today) exposes `get_shadow_price(model, tier)` → sats per 1k tokens
- `CoinLedger` extension: `exchange_sats_for_credits(principal_id, model, sats)` → returns `provider_credits`
- Conductor acts as counterparty: holds sats, issues provider credits (OpenRouter, etc.)
- Self-expansion loop: agent earns sats → buys credits → more capacity → solves more → earns more
- Balance may grow; `cap` never increases (enforced by unified grant)

**Acceptance**
- [ ] Shadow price computed from quota burn ratio (underburned → price drops, overburned → rises)
- [ ] Exchange debits sats from principal, credits provider quota budget
- [ ] Agent with earned sats can buy credits for expensive model tier
- [ ] `cap` subset invariant holds: exchange increases balance, not authority
- [ ] Test: agent earns 10k sats → exchanges for GPT-4 credits → makes calls → balance reflects

**Files to Create/Modify**
- `packages/maistro-core/src/maistro/protocols/coins.py` — add `exchange_sats_for_credits`
- `packages/maistro-core/src/maistro/quota/entitlements.py` — credit settlement integration
- `packages/maistro-core/src/maistro/fleet_ops/quota_pacing.py` — shadow price exposure
- `packages/maistro-core/tests/fleet_ops/test_credit_exchange.py` — new exchange tests

---

### Slice 7: `platform-fee-conductor-wallet` — Transaction Fee → System Wallet
**Priority**: P2 | **Depends on**: Slice 1, Slice 5, #2893 (child issue)

**Scope**
- Define `PlatformFeePolicy` (basis points, min/max, collector_principal_id)
- On every `CoinLedger.transfer` / `charge_usage` / `exchange`: compute fee, transfer to system conductor wallet
- System wallet = dedicated principal (`system-conductor`) with elevated cap for platform ops
- Fee revenue funds node operations, conductor self-funding
- Audit trail: every fee recorded with `charge_key`, `principal_id`, `amount`

**Acceptance**
- [ ] Configurable fee policy (bps, min, max) applied to all wallet operations
- [ ] Fees accumulate in `system-conductor` principal balance
- [ ] Fee collection is atomic with the operation (same `charge_key` scope)
- [ ] Operator can query platform revenue, withdraw to cold wallet (admin signature)
- [ ] Test: 100 transfers with 1% fee → system wallet receives expected total

**Files to Create/Modify**
- `packages/maistro-core/src/maistro/protocols/coins.py` — add fee collection hooks
- `packages/maistro-core/src/maistro/types/wallet.py` — `PlatformFeePolicy`, `SystemWallet`
- `packages/maistro-core/src/maistro/agents/factory.py` — inject system wallet principal
- `packages/maistro-core/tests/agents/test_platform_fee.py` — new fee tests

---

## Dependency Graph

```
#2882 (token-chain authority) ──┐
                                ├──→ Slice 1 (wallet-balance-model)
#2888 (Lightning node) ──────────┘
                                         │
                                         ▼
                    ┌──────────────────► Slice 2 (subagent-wallet-spawn)
                    │                         │
                    │                         ▼
                    │              ┌─────────► Slice 3 (admission-balance-gate)
                    │              │                │
                    │              │                ▼
                    │              │        ┌─────► Slice 4 (revocation-cascade)
                    │              │        │
                    ▼              ▼        ▼
           Slice 5 (settlement) ◄──┐  Slice 6 (credit-exchange)
                    │              │
                    └──────────────┴─────► Slice 7 (platform-fee)
```

---

## Cross-Cutting Concerns

| Concern | Handling |
|---------|----------|
| **Conformance** | Every `CoinLedger` extension adds named rules to `test_coin_ledger_conformance.py`; reference adapter must pass |
| **Commercial boundary** | Engine declares protocol + conformance; Stronghold owns `PgCoinLedger` adapter, schema, migrations (ADR-120826-2711) |
| **Existing quota** | Wallet balance is *separate* from invocation quota (#718); quota tracks provider tokens, wallet tracks sats |
| **Test isolation** | Each slice adds focused unit/integration tests; conformance suite runs against reference adapter in memory |
| **Observability** | Structured logs for every wallet op (balance, transfer, allocation, revocation, settlement, fee) with `principal_id`, `charge_key` |

---

## Out of Scope (Deferred to Child Issues)

| Child Issue | Description |
|-------------|-------------|
| **#2891** | API credit exchange — sats → provider credits at shadow price; self-expansion loop |
| **#2892** | Paid-work marketplace — demand side: customers pay maistros; escrow, attestation, reputation |
| **#2893** | Conductor transaction fee → system conductor wallet (platform revenue; node self-funding) |

These are tracked as separate issues but their **engine-side protocol seams** are designed in Slices 6–7 above.

---

## Validation Checklist

Before marking the epic complete, verify:

- [ ] All 7 slices implemented and tested
- [ ] `uv run pytest packages/maistro-core/tests/agents/test_coin_ledger_conformance.py` passes (all conformance rules)
- [ ] `uv run pytest packages/maistro-core/tests/agents/test_wallet_balance.py` passes
- [ ] `uv run pytest packages/maistro-core/tests/agents/spawner/test_wallet_spawn.py` passes
- [ ] `uv run pytest packages/maistro-core/tests/commercial/test_pre_admission_balance_gate.py` passes
- [ ] `uv run pytest packages/maistro-core/tests/agents/test_revocation_cascade.py` passes
- [ ] `uv run pytest packages/maistro-core/tests/quota/test_wallet_reconciliation.py` passes
- [ ] `uv run pytest packages/maistro-core/tests/fleet_ops/test_credit_exchange.py` passes
- [ ] `uv run pytest packages/maistro-core/tests/agents/test_platform_fee.py` passes
- [ ] Integration test: maistro → subagent (50% balance, strict cap) → subagent spends → revoke maistro → all three axes blocked → settle ledger reconciles
- [ ] Quality gates: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy ...` all pass
- [ ] No commercial ledger code in engine packages (ADR-120826-2711 fitness test passes)