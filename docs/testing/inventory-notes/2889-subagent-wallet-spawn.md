---
inventory-delta:
  packages/maistro-core/tests: +38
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

## Review repairs (PR #2906 Codex review: 1×P1, 2×P2) — +21

Each repair below is pinned by a test that fails against the committed HEAD
the review ran on; the failure is reproduced there, not inferred.

+14 in `tests/agents/spawner/test_wallet_spawn.py`:

- **Wire amounts are exact integers** (12): `SpawnWalletAllocation` refuses
  `True`, `False`, `1.0`, `250.5`, `"500"` and `None` on the Python wire and
  `true`/`1.0`/`1e3`/`"500"` on the JSON wire — structurally, as pydantic's
  `int_type` refusal located on `wallet_allocation.amount_microchips` — before
  a coercing `int` can launder them into a valid 1-microchip grant that passes
  `require_positive_microchips` (at HEAD, all three did). The field is a
  `StrictInt`, chosen over an explicit validator method because the latter is
  a new unbankable vulture identity; a validated amount is asserted to be a
  plain `int` (the downstream guard is `type(value) is not int`), and an exact
  integer still validates *and* mints through the funnel (the guard is narrow).
- **An unknown parent is a dependency failure** (2): a spec whose
  `parent_principal_id` names no principal is answered with the result
  envelope (`DEPENDENCY_FAILED`, no model call, nothing minted) instead of
  `KeyError` escaping `spawn()` (at HEAD it escaped — `get_balance`'s
  documented failure is `KeyError`, which the `except ValueError` missed). The
  direct seam keeps the ledger's own `KeyError`; converting it is the funnel's.

+4 in `tests/persistence/test_pg_agents_roundtrip.py` (SQLite mirror, which
now carries the two columns the registry writes):

- **The wallet axes survive the registry** (4): an `AgentIdentity` and a
  mapping row both round-trip `wallet_principal_id` and
  `lightning_key_fingerprint` (at HEAD `_to_params` never wrote them and
  `_coerce_row` rebuilt `''`); a row naming no wallet stays unscoped; and a
  row rewritten without the axes drops the stale grant (the conflict path
  takes the incoming row, as it does every column).

+3 in `tests/persistence/test_pg_agents_real_schema.py` (migrated
PostgreSQL — the leg that showed the salvage alone was broken):

- **A reloaded child keeps its billing account** (3): the shipped `agents`
  table carries both columns (migration `081`, renumbered past develop's
  landed `077`–`080` per the repo's renumber-past-landed-revisions
  convention); a wallet-scoped child
  upserted, reloaded through `list_active`/`get` and handed to the production
  `_instantiate` path comes out holding a `PrincipalWallet` for *its own*
  principal wrapped over the raw adapter; a reloaded root still gets the raw
  ledger. Before the migration this module failed on its first upsert with
  `UndefinedColumnError: column "wallet_principal_id" of relation "agents"
  does not exist` — the #297 shape, where `_persist_agent_record` logs the
  `SQLAlchemyError` and every built-in silently stops reaching the registry.
