---
inventory-delta:
  packages/maistro-core/tests: +47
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
  landed `077`–`080`); a wallet-scoped child
  upserted, reloaded through `list_active`/`get` and handed to the production
  `_instantiate` path comes out holding a `PrincipalWallet` for *its own*
  principal wrapped over the raw adapter; a reloaded root still gets the raw
  ledger. Before the migration this module failed on its first upsert with
  `UndefinedColumnError: column "wallet_principal_id" of relation "agents"
  does not exist` — the #297 shape, where `_persist_agent_record` logs the
  `SQLAlchemyError` and every built-in silently stops reaching the registry.

## Repair round 2 (lane L3082, salvage of PR #2906 onto `7bb896043`) — +9

The salvage was re-verified AC by AC against reachable production behaviour
before being adopted. Four of five slice acceptance criteria held on the
evidence above; the identity-axis one did not, and the failure was concrete:

- **The "derived Lightning key path" named no key position.** At the salvage
  commit `derive_child_lightning_key_path("m/44'/0'/1'", "subagent-1")`
  returned `m/44'/0'/1'/subagent-1` — a label — which the repo's own ADR-021
  `ConductorSeed.derive` rejects with `Bip32PathError: Invalid path element
  (subagent-1)`. The function's own test passed because it asserted the label
  shape; nothing checked that a seed could derive at the position, so "child
  receives derived Lightning key" could not hold even structurally.
- **Reconciliation with the slice text.** "BIP-322 delegation" is the
  message-*signing* proof a wallet gives for an address (ADR-023/ADR-024),
  not a derivation scheme. Derivation is BIP32 under ADR-021 (`_crypto.py`,
  numeric optionally-hardened indices); that is what the seam now fixes.
  BIP-322 signing stays with #2888 (Lightning node, deferred).
- **Fix.** The child position is one *hardened* BIP32 index — the first 32
  bits of the child principal id's SHA-256 masked to 2^31 — appended to the
  parent's path (`m/44'/0'/1'/243622007'`). Hardened so the child's public key
  is not derivable from the parent's public key plus the child id. A pure
  function of the child id: the same grant names the same position under
  every seed. `require_lightning_key_path` now validates the BIP32 shape
  (`^m(/[0-9]+['hH]?)+$`), so a cap ref or a label is refused as a key path.
  The engine still mints no key material: `ConductorSeed.derive` at that
  position is the seed holder's call (ADR-120826-2711 Decision 1).
- **Collision bound, recorded.** 31-bit index space: two distinct child ids
  collide with probability ~n²/2³² for n children under one parent (50% at
  ~46k). A collision is one position for two grants, which the ledger's
  child-id idempotency cannot see; the minting side (#2888) must refuse a
  second grant at an already-minted position. Slice 4's revocation walk is
  per position and unaffected.

+9 in `tests/agents/spawner/test_wallet_spawn.py`:

- **The position mints a key below the parent under the ADR-021 seed** (1,
  `importorskip("bip_utils")` like `tests/identity/`): `ConductorSeed.derive`
  at the child path returns a secp256k1 key whose `path` is that position,
  deterministically for the same seed, differently under another seed (the
  material is the seed's, not the engine's), and differently for a sibling id;
  the chain is continuous (the parent's own position derives too). Against
  the salvage commit this test fails with the `Bip32PathError` above.
- **The position is a pure function of the child id** (1): same id → same
  path under any parent; 2000 distinct ids → 2000 distinct indices.
- **Shape** (1): the child path is exactly `parent/<index>'` with
  `0 ≤ index < 2³¹`, matching a BIP32 regex spelled independently of the
  module under test, down two levels.
- **Refusals** (7, parametrized): `""`, `m`, `m/`, the salvage's own label
  form, a cap ref, a dangling separator, and a wrong-case master are all
  refused by both `lightning_key_fingerprint` and
  `derive_child_lightning_key_path` — the guard's narrowness is asserted,
  not assumed.
- **A child without a principal id is refused** (1).

The `_child_identity` fixture now records the fingerprint of the real derived
position rather than of the cap ref (an authority ref is not a key path).
