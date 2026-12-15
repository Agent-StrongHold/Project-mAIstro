---
inventory-delta:
  packages/maistro-core/tests: +17
---

# #2889 slice 2 — subagent spawn with wallet allocation (`subagent-wallet-spawn`, P0)

Implements the second slice of the agent wallet economy epic (#2889): the
spawn seams where a child agent comes to hold money of its own. Slice 1
shipped the money state (`maistro.types.wallet`) and the ledger operations
(`maistro.protocols.coins`); this slice wires them into the spawn funnel and
the roster factory, and adds the identity axis's structural containment.

+17 in the new `tests/agents/spawner/test_wallet_spawn.py`:

- **The spawn funnel allocates before the model call** (5): a spec carrying
  `wallet_allocation` is minted on the wired `CoinLedger` before any model
  call — the epic's AC-1 shape asserted end to end (a maistro holding half
  of the root, the subagent holding half of *that*, cap ref a strict subset
  of the maistro's, parent debited exactly); a replayed spawn is the same
  grant (one debit, one child row); and the direct
  `allocate_spawn_wallet` seam returns the child's scoped view.
- **Every refusal fails closed, before the model, minting nothing** (4):
  a spec that demands its own balance with no wired ledger is refused as a
  dependency failure (never run on another principal's money); an overdrawn
  parent, a cap ref outside the parent's chain, and a walletless spec that
  must not touch the ledger each leave the ledger exactly as they found it,
  with the model call provably absent (`FakeLLM.calls == []`).
- **The roster factory scopes the child's ledger view** (4): a subagent
  identity gets a `PrincipalWallet` scoped to the principal it names (see
  only that row, move only that money); roster roots keep the raw ledger
  object unchanged (`is`-identity); and a half grant — money axis without
  the identity axis or the reverse — is refused with `ConfigError` (one
  grant, three subsets).
- **The billing half stays with the charge seam** (2): an agent holding a
  principal-scoped wallet view fails its charge with a loud
  `RuntimeError` naming slice 3 rather than billing through the shared
  ledger, while the raw-ledger charge path is unchanged and still persists
  its Outcome — the guard's narrowness is asserted, not assumed.
- **The identity axis is structural containment** (2): the child's
  Lightning key position is the parent's path extended by one clean segment
  (chains verified down two levels), its fingerprint is deterministic and
  position-bound, and blank/segment-violating positions are refused.

The durable ledger stays Stronghold's (ADR-120826-2711): the tests drive
the in-memory reference adapter from `tests/agents/_coin_ledger.py`, and
no money store is added under `packages/*/src`. One banked vulture row
(`agent_spec.py::unused variable 'DEPENDENCY_FAILED'`) is pruned in the
same change — the spawn funnel's refusal path now *uses* that enum member,
so the debt is fixed, not reclassified (the gate's own "fixed debt must be
pruned" instruction).
