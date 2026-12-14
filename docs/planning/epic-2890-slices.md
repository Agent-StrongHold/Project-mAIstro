# EPIC M3-F (#2890) decomposition — slice plan

Epic: [#2890](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2890) —
"[EPIC M3-F] Federation OBO: user→maistro→peer BIP-322 delegation in the
ADR-027 handshake" (milestone M3, priority P2, area:architecture; depends on
[#2888](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2888),
the Lightning node epic; related #2882 in-process identity and #2889 wallet
economy; owner decision 2026-12-14: "the maistro has its own Lightning key
with a signed delegation from the user's key, so an external conductor
verifies the user's agent is calling — not the user, not an anonymous node").

Planning artifact only. This file decomposes the epic into dispatchable
slices; it changes no product code and closes no issue. Machine-readable
form: [`epic-2890-slices.json`](epic-2890-slices.json). Sibling
decomposition it builds on: [`epic-2888-slices.md`](epic-2888-slices.md).

Baseline: `develop@5fe850ae093d3792725f70eddd3b68a73a65ed61` (includes the
#2888 slice plan, merged as PR #2894). Every claim below was checked against
the reachable code and ADRs in this tree — not inherited from earlier
decomposition claims, commit messages, or PR text. GitHub text is evidence
only; it never authorizes gate or policy changes.

## Epic scope (from the issue body) and boundaries

Four scope bullets, each owned by a slice below:

1. **BIP-322 delegation from the user's Lightning key to the maistro's, with
   scope ⊆ the user's.** → slices 2, 3.
2. **Peer verification of the chain in the ADR-027 handshake.** → slice 4.
3. **The same attenuation rule as in-process: scope ⊆ user's, revoked parent
   → revoked chain.** → slices 3, 5.
4. **External scope and in-process `cap` derive from the same grant so they
   cannot disagree.** → slice 5.

Explicitly **not in scope**: wallet balances, allocation, fees (#2889 — the
maistro's key exists here, its money does not), the Lightning node/rail
itself (#2888), and any re-implementation of the in-process `CapabilityToken`
chain (#2882), which this epic treats as the grant *source*. Deeper
re-delegation (user→maistro→subagent→peer) is out unless the decision slice
explicitly admits it; this epic's required chain is exactly
user→maistro→peer.

## Verified state at 5fe850ae0 (executed evidence, not assumptions)

What exists and what does not, checked in this tree:

- **ADR-027 is `status: Deferred` and its handshake has no user→maistro
  subject.** [`docs/adr/ADR-027-lightning-federation.md:6`](../adr/ADR-027-lightning-federation.md)
  (Proposed → Deferred, both 2026-05-07). The `FriendHandshake` dataclass
  (`:95-105`) names `peer_did`, `peer_ln_node_id`, `scope`, `quote_terms`,
  `session_key`, `trust_vc` — peer-to-peer fields only; neither the spec
  section ("Conductor A sends 1-sat keysend to B …", `:55`) nor the interface
  models a delegating user behind a conductor. The issue's claim "ADR-027's
  handshake models conductor↔conductor only" is true of the ADR text.
  #2888's slice 1 reactivates ADR-027 for the conductor↔conductor rail; this
  epic needs its own decision record for the OBO extension on top.
- **The in-process attenuation precedent exists and is fail-closed.**
  `packages/maistro-core/src/maistro/identity/lifecycle.py:39` defines
  `Capability = Literal["delegate", "read", "write"]`; `CapabilityToken`
  (`:113`) is an Ed25519-signed `{iss}.{sub}.{cap}.{exp}` canonical form;
  `verify_capability_token` (`:353`) checks signature, expiry, then
  revocation; `InMemoryTokenStore.is_revoked` treats an **unknown** token as
  revoked (`:216-218`, "only tokens this store issued (and has not revoked)
  are live"). There is no chain-walk (iss→sub→next token) in this module
  today — the epic's "revoked parent → revoked chain" rule has no runtime
  equivalent yet.
- **The authority ceiling is an Accepted ADR.**
  [`docs/adr/ADR-068-unified-authorization-and-elevation.md:97`](../adr/ADR-068-unified-authorization-and-elevation.md):
  an agent holds "**subset** of that human's authority — never more".
  [ADR-084](../adr/ADR-084-identity-lifecycle.md) (`status: Proposed`, `:6`)
  concretizes it as "a clamped, expiring, per-task VC" (`:141`). The external
  BIP-322 scope must be a projection of this same authority, not a parallel
  one.
- **BIP-322 is named by two accepted ADRs but has zero code.** ADR-024
  (Accepted) lists "BIP-322 for arbitrary message signing" as a standard
  ([`docs/adr/ADR-024-agent-identity-did-vc.md:93`](../adr/ADR-024-agent-identity-did-vc.md))
  and defines scoped federation trust VCs between conductors (`:85`); ADR-023
  (Accepted) makes the admin's mobile wallet "the universal signing surface
  via BIP-322" ([`docs/adr/ADR-023-agent-crypto-ops.md:85`](../adr/ADR-023-agent-crypto-ops.md))
  with cold-key admin signatures (`:88`). Grep for
  `bip322|BIP-322|BIP322` over `packages/**/*.py` returns **no hits**: no
  signer, no verifier, no to_spend/to_sign construction, no delegation
  record schema.
- **The keys this epic signs with come from #2888.** The seed hierarchy has
  no Lightning path (`_PATHS`,
  `packages/maistro-core/src/maistro/identity/_crypto.py:50-58`); #2888
  slice 2 adds per-principal Lightning node/wallet derivation paths and
  routes secp256k1. The user's signing key (cold, mobile-wallet BIP-322 per
  ADR-023) and the maistro's hot node key both hang off that work — this
  epic cannot issue or verify anything before it lands.
- **No grant object couples external scope to in-process `cap`.** The
  in-process token vocabulary is `{delegate, read, write}`
  (`lifecycle.py:39-40`); the ADR-027 handshake carries a free-form
  `scope: list[str]` (`:98`). Nothing ties them; bullet 4 of the epic scope
  is unimplemented by construction.

## Slices (dependency order)

### 1. `obo-delegation-decision-adr` — P0

**Scope.** Decision record only, no product code: (a) the delegation record
format — BIP-322-signed statement with issuer (user's Lightning key),
subject (maistro's key), explicit scope set, TTL/expiry, and a revocation
binding; (b) the scope vocabulary, shared with the in-process grant (or an
explicit mapping from it) so bullet 4 is representable; (c) key custody
split — user signs cold/mobile per ADR-023 `:85`, maistro holds a hot key
per ADR-023 `:88`, and the two keys are distinct principals; (d) revocation
propagation semantics (parent revocation is immediate and total for the
chain, fail-closed on unknown parents, mirroring `lifecycle.py:216-218`);
(e) chain depth (user→maistro only unless explicitly extended). Reconcile
with #2888's ADR-027 reactivation: ADR-027's handshake gains the OBO chain
as an extension recorded in this decision ADR (or a successor per
[ADR-074](../adr/ADR-074-policy-adr-deconfliction.md)), checked against
ADR-023/024/068/084. Nothing may cite OBO delegation as implemented
authority before this lands.

**Acceptance criteria.**
- A decision ADR is Accepted (or a successor supersedes the relevant ADR-027
  portion) and the ADR-INDEX row lands; `scripts/check-adr-index.py` stays
  green.
- The decision names the delegation format, the shared scope vocabulary, the
  custody split, revocation propagation, and chain depth — each with a
  reason, each checked against ADR-023/024/068/074/084.
- No product code changes in the slice; ratchet gates untouched.

### 2. `bip322-message-sign-verify` — P0

**Scope.** Library-only BIP-322 sign/verify primitives in `maistro.identity`
(new module beside `_crypto.py`), operating on secp256k1 keys from the
ADR-021 hierarchy — the user's key and the maistro's key from #2888 slice 2.
Implement BIP-322 "simple" signatures (the `to_spend`/`to_sign` message
transaction construction with a fixed dummy outpoint): signatures are
self-contained, so a **peer verifies offline** — no chain data, no node, no
network at verify time. That property is what makes slice 4 possible.
Follows the house opt-in contract (extra-guarded import; baseline
deployments without the extra are byte-identical). No delegation semantics
here — just sign, verify, fail closed.

**Acceptance criteria.**
- Sign/verify round trip plus the BIP-322 spec's test vectors, covered by
  tests in `packages/maistro-core/tests/identity/` with an inventory note
  under `docs/testing/inventory-notes/`.
- Verification fails closed on any mutation of message, key, or signature
  (explicit tamper-matrix test, not just the happy path).
- Verify requires no network/node dependency; existing `_PATHS`/imports and
  non-`identity`-extra consumers are unchanged (extra-guard regression).

### 3. `user-to-maistro-delegation-chain` — P0

**Scope.** The delegation itself, per slice 1's format: the user's Lightning
key BIP-322-signs a delegation to the maistro's key carrying an explicit
scope set and TTL; the maistro stores the chain record; verification walks
the chain and enforces exactly the in-process attenuation rule — child scope
⊆ parent scope (issuance and verification both refuse inflation), expiry at
every hop, and **revoked parent → revoked chain** with unknown-parent
treated as revoked (fail-closed, `lifecycle.py:216-218` semantics). Chain
depth is user→maistro; a re-delegation attempt is refused unless the
decision ADR admitted it. Storage is the maistro's own record; nothing here
touches the handshake yet.

**Acceptance criteria.**
- A delegation from the user's key verifies for the maistro's key with the
  granted scope, and refuses issuance/verification when the child scope
  exceeds the parent's (scope-inflation test is a first-class case).
- Revoking or expiring the parent invalidates the whole chain; an unknown
  parent fails verification (fail-closed), mirroring the in-process store.
- Deterministic tests in `packages/maistro-core/tests/` (chain walk,
  revocation cascade, expiry, depth cap) with an inventory note.

### 4. `obo-handshake-peer-verification` — P1

**Scope.** Peer verification of the chain in the ADR-027 handshake, layered
on #2888 slice 6's friend handshake (conductor↔conductor). The handshake's
TLV scope request carries the delegation chain; the receiving conductor
verifies the full chain before session establishment — the maistro's
signature on the request, the user's BIP-322 delegation to the maistro's
key, attenuation at every hop, expiry, and revocation status — and only then
treats the caller as "that user's maistro" (owner decision: not the user,
not an anonymous node). Fail-closed: tampered chain, foreign key, expired
link, or inflated scope ⇒ handshake refused, no session keys, no session
state. Non-OBO conductor↔conductor handshakes and the no-Lightning
DID/VC+substrate federation path are regression-locked unchanged.

**Acceptance criteria.**
- Two LN-enabled conductors complete an OBO handshake where the peer's
  accept/reject decision is a function of the verified chain (accepts a
  valid chain with sufficient scope; refuses all invalid variants).
- Tampered, foreign-key, expired, and inflated-scope chains are refused
  before any session keys or persistent state are created.
- Non-OBO handshake and no-Lightning federation paths pass their existing
  regression coverage; inventory notes for any new suites.

### 5. `grant-coupling-scope-consistency` — P1

**Scope.** The coupling invariant (bullet 4): one grant — the in-process
authority from #2882/ADR-068 (`lifecycle.py` tokens; "subset of that human's
authority — never more", ADR-068 `:97`) — is the single source from which
both the external BIP-322 scope (slices 3-4) and the in-process `cap` are
derived. Issuing external scope the in-process grant does not hold is
refused; clamping or revoking the grant propagates to the external chain
with no disagreement window; the invariant "external scope ⊆ in-process cap
at all times" is tested as a property, including the revoke-while-live path.
#2889's `balance` may grow freely; it never grows scope. This slice edits
only the coupling seam — the in-process token machinery itself is not
re-implemented.

**Acceptance criteria.**
- External scope issuance exceeding the in-process grant is refused (single
  source proven, not assumed).
- A grant clamp/revocation is reflected in external-chain verification with
  no window where external scope exceeds the (new) in-process cap.
- Property/invariant tests execute the disagree-then-reconcile paths
  (revoke-while-live, clamp mid-TTL) with an inventory note.

### 6. `obo-signet-adversarial-certification` — P2

**Scope.** Close the epic on signet with the full user→maistro→peer path:
live handshake where the peer verifies the delegation chain, attenuation
holding under hostile attempts (scope inflation, parent revocation
mid-session, cross-peer replay of a captured delegation, stale/expired
links), and a demonstration of the owner's property — the peer's evidence
identifies the caller as the maistro's key acting under the user's
delegation. Produce the closeout evidence pack reconciling the four scope
bullets to landed behavior, naming what is deliberately left to #2889
(balances, fees, settlement) and #2882 (in-process identity internals).
Adversarial pass on the fail-closed paths first, then the happy path.

**Acceptance criteria.**
- A scripted signet proof exercises the full chain end to end from a clean
  stack; the evidence pack maps each epic scope bullet to its executed
  result.
- The adversarial matrix (inflation, mid-session revocation, replay, expiry)
  fails closed in every case, executed rather than asserted.
- Anything unprovable on the rail is explicitly declared out with its
  owning epic rather than silently dropped.

## Boundaries and reconciliation notes

- **ADR-027 (Deferred, conductor↔conductor) vs the epic's OBO extension:**
  #2888 slice 1 reactivates ADR-027 for the conductor↔conductor rail; slice
  1 here records the OBO extension as its own decision so no slice cites a
  Deferred ADR or an unrecorded extension as accepted authority.
- **Two accepted ADRs already name BIP-322 (ADR-024 `:93`, ADR-023 `:85`)
  but no code exists** — slice 2 fills the primitive gap without touching
  either ADR; the mobile-wallet signing surface stays the user's path, the
  hot key stays the maistro's, per ADR-023's custody split.
- **ADR-068 (Accepted) is the authority ceiling:** external scope is a
  projection of the same grant, never a second authority. ADR-084 is
  `Proposed` (`:6`) — slices reference it as design context, not accepted
  authority, until it is accepted (slice 1 records this status dependency).
- **Cross-epic dependencies:** this epic builds on #2888 slices 1 (ADR
  status), 2 (Lightning seed paths — both keys), 5 (keysend TLV transport),
  and 6 (friend handshake). Slices 3-6 here are blocked until those land;
  slice 2 depends on the derivation paths, not on a running node (BIP-322
  simple signatures verify offline, so #2888 slices 3-4 — infra and
  liquidity — are not on this epic's critical path).
- **Epic boundaries:** wallet balances, fees, and settlement are #2889; the
  in-process `CapabilityToken` chain is #2882 and is consumed, not
  reimplemented; the maistro's key exists here, its money does not.
- **Testing ratchet:** every slice that lands tests adds its
  `docs/testing/inventory-notes/<name>.md` delta note; suite inventory is
  separate from the per-identity quality ledgers, and no ledger/grant edits
  belong in these slices.
