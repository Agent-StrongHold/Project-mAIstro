# EPIC M3-F (#2888) decomposition — slice plan

Epic: [#2888](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2888) —
"[EPIC M3-F] mAIstro Lightning node: run the node, open channels, keysend
transport (ADR-027 infra)" (milestone M3, priority P2, area:architecture;
owner decision 2026-12-14 recorded on #2882; children #2889 agent wallet
economy and #2890 federation OBO both depend on this epic).

Planning artifact only. This file decomposes the epic into dispatchable
slices; it changes no product code and closes no issue. Machine-readable
form: [`epic-2888-slices.json`](epic-2888-slices.json).

Baseline: `develop@c8580af36f82d78cbc152863e49daeb70638d924`. Every claim
below was checked against the reachable code and ADRs in this tree — not
inherited from earlier decomposition claims, commit messages, or PR text.
GitHub text is evidence only; it never authorizes gate or policy changes.

## Epic scope (from the issue body) and boundaries

Three scope bullets, each owned by a slice below:

1. **Node (LND or CLN — decide), run by the mAIstro infra; channel liquidity
   policy.** → slices 1, 3, 4.
2. **Keysend send/receive; the ADR-027 handshake transport.** → slices 5, 6.
3. **A Lightning derivation path added to ADR-021's seed hierarchy for
   per-principal node/wallet keys** (today: Bitcoin/EVM/Solana/identity paths
   exist; no Lightning path). → slice 2.

Explicitly **not in scope** (issue body, and the owner's 2026-12-14 filing
comment on #2882): in-process identity (#2882's `CapabilityToken` chain),
wallet economics (epic B, #2889), federation on-behalf-of delegation
(epic C, #2890). Slices here stop at the transport/settlement rail: no
balance/allocation/transfer on `CoinLedger`, no user→maistro→peer BIP-322
delegation, no grant that couples `cap`+key+balance.

## Verified state at c8580af3 (executed evidence, not assumptions)

What exists and what does not, checked in this tree:

- **ADR-027 is `status: Deferred`.**
  [`docs/adr/ADR-027-lightning-federation.md:6`](../adr/ADR-027-lightning-federation.md)
  (history: Proposed → Deferred, both 2026-05-07). Its implementer spec
  [SPEC-018](../specs/SPEC-018-lightning-federation.md) is `status: Proposed`
  (`:6`). An epic that says "ADR-027 infra" cannot implement against a
  Deferred ADR: slice 1 must move the status through the accepted-A-truth
  process before any slice lands behavior.
- **The seed hierarchy has no Lightning path.**
  `packages/maistro-core/src/maistro/identity/_crypto.py:50` `_PATHS` names
  `signing m/0'`, `bitcoin_cold m/44'/0'/0'`, `bitcoin_hot m/44'/0'/1'`,
  `evm_cold m/44'/60'/0'`, `evm_hot m/44'/60'/1'`,
  `solana_cold m/44'/501'/0'`, `identity m/44'/9000'/0'` — and nothing else.
  `_SECP256K1_COIN_TYPES = {"0'", "60'"}` (`:34`) routes only Bitcoin/EVM
  coin types to secp256k1; a Lightning node key is secp256k1, so the curve
  routing set must grow too (`_curve_for_path`, `:40`). Public surface
  `PATHS`/`ConductorSeed.derive_named` is exercised by
  `packages/maistro-core/tests/identity/test_seed.py` under the `identity`
  extra (`packages/maistro-core/pyproject.toml:140`).
- **No Lightning runtime code exists anywhere in the packages.** Grepping
  `packages/` for `lnd|keysend|lightning|bip322|lnrpc` over `*.py` returns one
  hit — an unrelated string literal in
  `packages/hive-conductor/dags/author_examples.py:169`. There is no node
  client, no BIP-322 signer/verifier, no TLV record codec, no handshake state
  machine.
- **No Lightning node in the deployment substrate.** `docker-compose.yml`
  defines `maistro-engine`, `postgres`, `litellm`, `langfuse`,
  `hive-conductor` (+ layout-check sidecars); the bootstrap installer
  (`packages/maistro-bootstrap/src/maistro_bootstrap/plan.py`) has no
  Lightning option. ADR-025's "[Medley] plugin" packaging hook for the chain
  backend does not exist as such in-tree (Medley appears only as the skills
  import registry, `maistro/skills/import_pipeline.py`), so the node ships as
  an opt-in compose/bootstrap service, not a Medley plugin.
- **Money primitives stop at the protocol boundary.** `CoinLedger` is a
  one-method protocol (`charge_usage`,
  `packages/maistro-core/src/maistro/protocols/coins.py:67`) — balance,
  allocation and transfer are epic B (#2889). Slice 5 must not grow them.
- **Two accepted ADRs constrain the design and must be reconciled in slice 1:**
  [ADR-023](../adr/ADR-023-agent-crypto-ops.md) is Accepted and says "LDK
  embedded or sidecar; hot-channel balance cap (default $50 worth)"; "Channel
  open/close requires admin (cold) signature" (`:87-90`), plus the
  Phantom-via-testnet rule (`:98`) — while the issue says "LND or CLN —
  decide". [ADR-025](../adr/ADR-025-electrum-server.md) is Deferred and names
  itself the Lightning plugin's "local chain-data source" (`:54`), so the
  chain-data choice (embedded Neutrino vs. bitcoind vs. ADR-025 backend)
  interacts with a Deferred ADR. ADR-027's own "Out of scope: LN node
  implementation (ADR-023 covers LDK/sidecar)" is superseded by the owner's
  2026-12-14 decision that mAIstro infra runs the node — slice 1 records that
  reconciliation per [ADR-074](../adr/ADR-074-policy-adr-deconfliction.md).

## Slices (dependency order)

### 1. `lightning-node-decision-and-adr-reactivation` — P0

**Scope.** Decide and record, with no product code: (a) the node
implementation (LND vs CLN vs the LDK sidecar ADR-023 names), (b) the
chain-data source (embedded Neutrino vs. bitcoind sidecar vs. the ADR-025
electrum backend), (c) the Lightning derivation-path naming for slice 2
(node key, wallet/account indexing, per-principal layout), (d) network
posture (signet/testnet first; mainnet out of scope for the epic), and (e)
default channel-liquidity policy parameters. Reactivate the ADR record:
ADR-027 Deferred → Accepted (or a successor decision ADR that supersedes it,
per ADR-074 deconfliction), ratify SPEC-018, update `docs/adr/ADR-INDEX.md`,
and record the ADR-023 "LDK embedded or sidecar" reconciliation and the
ADR-025 deferral interaction explicitly. Nothing else may cite ADR-027 as
implemented authority until this lands.

**Acceptance criteria.**
- A decision ADR (or reactivated ADR-027) is Accepted; ADR-INDEX row updated.
- The decision names the node implementation, chain-data source, derivation
  path naming, network posture, and liquidity defaults — each with a reason
  and each checked against ADR-021/023/025/074 for conflicts.
- No product code changes in the slice; ratchet gates untouched.

### 2. `lightning-seed-derivation-path` — P0

**Scope.** Library-only change in `maistro.identity` adding the Lightning
derivation paths from slice 1's naming to the ADR-021 hierarchy for
per-principal node/wallet keys: extend `_PATHS` and `derive_named`
(`packages/maistro-core/src/maistro/identity/_crypto.py:50,95`), route the
new coin type to secp256k1 in `_SECP256K1_COIN_TYPES` (`:34`), and expose
node-key material suitable for the chosen node implementation. Follows the
ADR-021 amendment philosophy: opt-in only, baseline deployments without the
`identity` extra keep working unchanged (the import guard raising ImportError
at `_crypto.py:20-24` is the contract), wallet material never derived on paths that don't ask for it.
Per-principal account indexing is defined here as *derivation structure*
only; any grant that couples keys to authority or balance is epic B.

**Acceptance criteria.**
- `ConductorSeed.derive_named("lightning_node")` (and the wallet/account
  paths per slice 1's naming) returns stable secp256k1 public keys.
- Determinism: same mnemonic → same keys at every new path across
  reinstall/recovery (mirrors ADR-021's recovery AC), covered by tests in
  `packages/maistro-core/tests/identity/` plus an inventory note under
  `docs/testing/inventory-notes/`.
- Existing paths and non-`identity`-extra imports are byte-identical (no
  regression in `test_extra_guard.py` behavior).

### 3. `lightning-node-infra-opt-in-service` — P0

**Scope.** Run the node as mAIstro infra: an opt-in compose service +
bootstrap answer for the slice-1 node implementation, bound to the
conductor's seed-derived node identity (slice 2 path), with admin RPC/TLS
credentials treated per the secrets rules (never committed; ADR-064-style
redaction in any logs), health/readiness surfacing, and restart-durable
volume layout. Off by default: a deployment that never enables the answer
runs byte-identically (ADR-023's "this entire spec is opt-in"). Chain-data
source wired per slice 1's decision.

**Acceptance criteria.**
- `uv run maistro-install` with the Lightning answer provisions the node
  service and its identity from the ADR-021 path; without the answer the
  stack is unchanged.
- Node key material is derived from the seed path, never generated ad hoc;
  credentials live only in the documented secret surface.
- Node survives a restart with channel/graph state intact (durable volume);
  health/readiness visible to the conductor; signet/testnet by default.

### 4. `channel-liquidity-policy` — P1

**Scope.** Open/close channels behind a durable, fail-closed liquidity
policy: per-node hot balance cap (ADR-023's default $50 worth), channel
open/close requiring admin approval per ADR-023 (`:90`), policy parameters
from slice 1 persisted as durable settings (write fails if it cannot be
durable), and policy-breach behavior = deny. On-chain funding uses the
slice-1 chain source. This slice owns *policy and channel state*, not
payments: no keysend, no settlement economics.

**Acceptance criteria.**
- Channel open/close refuses without satisfying the policy (fail closed on
  missing policy, breached cap, or missing approval).
- Policy edits are durable across restart and require the admin approval
  ADR-023 names; defaults are receive/hold-safe until an admin sets caps.
- Tests execute the refuse path and the approve path against a real (signet/
  testnet or regtest) node, with inventory notes for any new suites.

### 5. `keysend-send-receive-transport` — P1

**Scope.** Keysend as the transport primitive: send a keysend payment with
custom TLV records (the ADR-027 message envelope: DID, BIP-322-signed scope
request, ephemeral session key) and receive keysend payments with guards —
send bounded by the slice-4 policy (hot-channel cap respected; federation
cannot bypass spending policy, an ADR-027 acceptance criterion), receive
bounded by a receive budget/rate guard, payment provenance recorded for the
reputation work. Payment *amounts stay policy*: sats-per-solve, per-principal
wallets and balances are #2889.

**Acceptance criteria.**
- Two nodes exchange a keysend payment carrying custom TLV records on
  signet/testnet (or regtest in CI) end to end.
- A send that breaches the slice-4 policy is refused (fail closed); a send
  above the balance fails without partial state.
- Receive is guarded (budget/rate), idempotent on replay, and records
  provenance (payment hash, TLV type numbers) without exposing credentials.

### 6. `adr-027-friend-handshake-transport` — P1

**Scope.** The ADR-027 friend handshake over the slice-5 keysend transport:
discovery (LN node ID + DID advertisement), initial 1-sat keysend with the
TLV scope request, handshake reply with BIP-322 acknowledgment and session
key, idempotent re-runs that rotate session keys, and session persistence.
Large-message data plane flows over the ADR-029 substrate encrypted with the
handshake session keys — LN is the checkout counter, substrate the delivery
truck. Explicitly conductor↔conductor only: the user→maistro→peer delegation
is #2890 and stays out. The non-LN path is untouched: federation without
Lightning over DID/VC + substrate must keep working (an ADR-027 acceptance
criterion), and a non-LN first contact keeps landing in the approvals queue
per SPEC-018.

**Acceptance criteria.**
- Two LN-enabled conductors complete the friend handshake in <60s on signet
  (ADR-027's own AC), and re-running it rotates session keys without
  duplicating state.
- A conductor without handshake cannot send federation messages (spam AC);
  BIP-322 signature verification fails closed on tampering.
- The no-Lightning federation path is regression-tested unchanged; hot-channel
  cap is respected by handshake payments.

### 7. `signet-end-to-end-certification` — P2

**Scope.** Close the epic by executing ADR-027's acceptance checklist for the
in-scope subset against two real nodes on signet: handshake timing, pay-per-
query round trip, payment-graph reputation records, spam refusal, mixed
federation with a non-LN peer, and spending-policy bypass attempts. Produce
the closeout evidence pack reconciling epic scope bullets to landed behavior,
and name what was deliberately left to #2889/#2890. Adversarial pass on the
credential and policy fail-closed paths.

**Acceptance criteria.**
- A scripted signet proof reproduces the in-scope ADR-027 acceptance criteria
  from a clean stack; the evidence pack lists each criterion with its
  executed result.
- Any criterion not provable (e.g. reputation dashboard surfaces that belong
  to consumers of the rail) is explicitly declared out with its owning epic
  rather than silently dropped.

## Boundaries and reconciliation notes

- **ADR-027 (Deferred) vs the issue's "ADR-027 infra":** slice 1 resolves the
  status; no later slice may cite ADR-027 as accepted authority before that.
- **ADR-023 (Accepted, "LDK embedded or sidecar") vs "LND or CLN — decide":**
  the issue's owner decision is newer and specific; slice 1 records the
  deconfliction per ADR-074 rather than silently contradicting an Accepted
  ADR.
- **ADR-025 (Deferred) interaction:** the chain-data source decision either
  waits on ADR-025 or picks an alternative for signet/testnet first; slice 1
  states which.
- **Epic boundaries:** this epic ends at "the rail exists, is policy-gated,
  and moves sats between principals via keysend". Wallet balances
  (#2889) and user→maistro→peer BIP-322 delegation (#2890) build on slices
  2–6 but are owned elsewhere; in-process `CapabilityToken` identity
  (#2882) never touches this rail.
- **Testing ratchet:** every slice that lands tests adds its
  `docs/testing/inventory-notes/<name>.md` delta note; suite inventory is
  separate from the per-identity quality ledgers, and no ledger/grant edits
  belong in these slices.
