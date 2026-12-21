---
id: ADR-027
title: "Lightning-Native Federation — Payment-graph reputation and spam resistance"
repo: maistro-engine
kind: adr
status: Accepted
accepted: 2026-12-14
created: 2026-05-07
substrate:
  - maistro-engine#ADR-021
  - maistro-engine#ADR-023
  - maistro-engine#ADR-024
  - maistro-engine#ADR-029
implements: []
related:
  - maistro-engine#ADR-025
  - maistro-engine#ADR-028
supersedes: []
blocks: []
blocked-by: []
contracts:
  - cross-service
tests: []
layer: Crypto
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-05-07
  - status: Deferred
    date: 2026-05-07
  - status: Accepted
    date: 2026-12-14
    reason: "Owner decision 2026-12-14 (recorded on #2882, scoped as epic #2888): mAIstro infra runs a Lightning node and channels — the transport and settlement rail, not in-process identity. Reactivation records the delegated node/chain-data/path/network/liquidity decisions under 'Node-infra decision (2026-12-14)' and supersedes the former 'LN node implementation' out-of-scope note (deconflicted per ADR-074)."
---

# ADR-027: Lightning-Native Federation — Payment-graph reputation and spam resistance

**Date:** 2026-05-07
**Depends on:** ADR-021 (Conductor Seed), ADR-023 (Agent Crypto Ops), ADR-024 (DID/VC Identity), ADR-029 (Networking Substrate)

---

## Context

DID/VC federation (ADR-024) provides identity and signed claims but has a free-rider problem: any conductor can issue a VC saying "trust me," and recipients must evaluate it. Lightning adds **spam resistance via cost** — the act of talking at all costs sats. It also provides implicit reputation via the payment graph itself, with no central registry.

**This spec is opt-in.** Only applies to conductors that have installed Lightning (ADR-023). Federation works without it over DID/VC + substrate (ADR-024, ADR-029). Lightning federation layers payment-bearing semantics onto the same identity primitives.

**Source:** `Project_mAIstro/specs/security/S-156-lightning-federation.md` (189 lines)

## Decision

Layer Lightning Network as a payment-bearing federation transport on top of DID/VC identity. Four parts: (1) friend handshake, (2) message format, (3) use-case primitives, (4) reputation signal.

### 1. Friend handshake protocol

1. **Discovery** — each conductor advertises LN node ID + DID via DID document service entries or out-of-band exchange
2. **Initial keysend** — Conductor A sends 1-sat keysend to B with custom TLV records: DID, BIP-322-signed scope request, ephemeral session key
3. **Handshake reply** — B replies with 1-sat keysend: DID, BIP-322 acknowledgment, B's session key
4. **Mutual VC issuance** — each admin issues a federation-trust VC with scope + quote terms + validity period
5. **Done** — subsequent messages flow over established session with payments attached

Handshake is idempotent: re-running rotates session keys + refreshes VC validity.

### 2. Message format

- **Small messages (<=1300 bytes):** carried in LN keysend TLV records. Sphinx-routed; recipient cannot trivially learn sender identity.
- **Large messages:** LN carries control plane (handshake + payment + session pointer); data plane flows over substrate (ADR-029) with E2E encryption from handshake session keys.

LN is the *checkout counter*; substrate is the *delivery truck*.

### 3. Use-case primitives

| Primitive | Description |
|---|---|
| **Pay-per-query** | 100 sats per federated memory query. Spam dies. Real questions get real answers. |
| **Subscription wisdom** | 1000 sats/month for morning digest stream. Cancel = stop paying. |
| **Skill Forge bounties** | Cross-conductor bounties for skills. First valid + Phantom-passing skill wins. |
| **Federated Red Team** | Pay peer conductors to attack yours. Paid only for novel finds. |
| **Conductor DM** | Sphinx-routed E2E encrypted messages between agents. No humans in the loop. |
| **Tip jar** | Message board posts tipable by other conductors. No platform extracting. |
| **Sensor streaming** | Cross-conductor cooperation signaled by payments rather than free-rider claims. |

### 4. Reputation via payment graph

The payment graph IS the reputation. Dashboard surfaces:
- Direct: "7 friend conductors"
- One-hop: "Conductor C has been paid by 4 of your friends"
- Total flow: "12,400 sats sent, 8,600 sats received in 30 days"
- Confidence: "90 days federated, 312 queries, 2.1s avg response, 0% refund"

No central registry. No signed reputation claims. Payments are the trust signal.

## Node-infra decision (2026-12-14)

Recorded at reactivation. The owner decision of 2026-12-14 (recorded on #2882,
scoped as epic [#2888](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2888))
ratifies that mAIstro infra runs a Lightning node and channels and delegates the
implementation choice ("LND or CLN — decide"); the five decisions below are the
recorded exercise of that delegation, each with its reason and each checked
against ADR-021, ADR-023, ADR-025 and ADR-074 for conflicts. Each names the slice
issue under epic [#2888](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2888)
that implements it (#3074–#3080, mapped in `docs/planning/epic-slice-issues-created.json`;
the original slice ledger `docs/planning/epic-2888-slices.md` is retired to git history
since #3092, when the slices became native sub-issues); nothing here is
implemented behavior until those slices land.

**1. Node implementation: LND, as an opt-in sidecar service.** Reasons: native
keysend support on both send (custom TLV records via `lnrpc.SendPayment`) and
receive (spontaneous payments), which is the transport primitive this ADR's
handshake (§Decision 1–2) is built on; a mature programmatic surface (`lnrpc`
gRPC) for channel open/close and policy enforcement; first-class signet support,
which the acceptance criteria of this ADR and of SPEC-018 assume; and the largest
operational/deployment tooling pool of the candidates. The ADR-023 clause "LDK
embedded or sidecar" named a library option: embedding LDK would put LN state
machines inside the engine process, which the newer, more specific owner decision
(run by the mAIstro infra as infra) supersedes — the deconfliction is recorded
here per ADR-074 rather than silently contradicting an Accepted ADR; ADR-023's
spending-policy clauses (hot-channel cap, admin signature, auto-receive) remain
authoritative and are adopted verbatim as defaults in decision 5. CLN is the
recorded fallback: if slice-7 signet certification hits an LND-specific blocker,
this decision is re-pointed by a dated amendment, not by silent drift.

**2. Chain-data source: LND's embedded Neutrino (BIP-157/158) for the
signet/testnet posture.** Reasons: an opt-in compose service must not require a
second heavy service (a pruned bitcoind adds ~10 GB chain state per ADR-025's own
numbers); public Electrum servers leak every queried address, so the private
light client is the privacy-preserving default; and ADR-025 (Electrum
server/Bitcoind backend) is Deferred, so it cannot be baseline authority for this
decision — the interaction is recorded, not depended on: ADR-025's "Lightning
plugin gets local chain-data source" pairing remains the upgrade path when/if
ADR-025 is reactivated, reachable through LND's bitcoind/electrs configuration
(a configuration change, not a protocol change).

**3. Lightning derivation-path naming (slice 2 contract): `lightning_node` →
`m/44'/9002'/0'`, `lightning_hot` → `m/44'/9002'/1'`, both secp256k1.** Reasons:
Lightning is a protocol, not a SLIP-44 chain, so no registered coin type exists;
the engine already uses the unregistered 9000 range for engine purposes (ADR-021
uses `9000` for identity/vault-anchor paths; SPEC-070626-5341 claims `9001` for
the local CA), so `9002` is the next free value; LN node identity keys are
secp256k1, so slice 2 must route coin type `9002'` through the secp256k1 curve
selector in `maistro/identity/_crypto.py` (`_SECP256K1_COIN_TYPES`) rather than
the Ed25519 default. Each conductor derives both keys from its own conductor seed
(ADR-021), so per-principal node/wallet keying holds by construction; the
extension follows ADR-021's amendment philosophy — opt-in only, baseline
deployments without the `identity` extra keep working unchanged.

**4. Network posture: signet default, testnet permitted, mainnet out of scope for
this epic.** Reasons: this ADR's own acceptance criteria are signet-based ("friend
handshake in <60s on signet"); ADR-023's Phantom-via-testnet rule requires
successful testnet/signet history before any mainnet operation; and keeping real
sats out of the epic bounds the blast radius of every policy bug while the rail
is being certified (slice 7 produces the signet evidence pack).

**5. Default channel-liquidity policy parameters (slice 4 contract).** Anchored
on ADR-023's Accepted clauses: hot-channel balance cap default **$50 worth**;
channel open/close requires **admin (cold) signature**; auto-receive enabled,
spending unlocked by admin. Recorded defaults for slice 4's durable policy:
per-channel open cap = hot cap ($50 worth); total hot exposure cap = hot cap;
refill/auto-rebalance from cold disabled by default (admin-signed only); policy
state missing or breached ⇒ **deny** (fail closed); unsolicited keysend receive
budget defaults of **100,000 sats/day per peer** and **1,000,000 sats/day
aggregate** — order-of-magnitude headroom over this ADR's 1-sat handshake and
100-sat pay-per-query primitives, tunable by the admin in slice 4's durable
settings.

## Interface (spec)

```python
@dataclass
class FriendHandshake:
    peer_did: str
    peer_ln_node_id: str
    scope: list[str]
    quote_terms: dict[str, int]  # e.g., {"memory_query": 100}
    session_key: bytes
    trust_vc: VerifiableCredential | None


class FederationTransport:
    def initiate_handshake(self, peer_did: str, scope: list[str]) -> FriendHandshake: ...
    def send_message(self, peer_did: str, message: bytes, sats: int) -> str: ...
    def receive_message(self) -> tuple[str, bytes]: ...  # (peer_did, message)
    def get_reputation(self, peer_did: str) -> ReputationScore: ...
    def close_session(self, peer_did: str) -> None: ...
```

## Acceptance criteria

- [ ] Federation works without Lightning installed (DID/VC + substrate only)
- [ ] Two LN-enabled conductors complete friend handshake in <60s on signet
- [ ] Pay-per-query: A pays 100 sats, B returns memory entries as signed VCs, A verifies
- [ ] Subscription streaming works for one billing cycle with auto-rebalance
- [ ] Conductor DM via Sphinx routing; message opaque to substrate intermediaries
- [ ] Tip jar results in payment record + audit-log VC linking payment to post
- [ ] Reputation graph: dashboard shows direct friends, one-hop, total flow, confidence
- [ ] Spam test: conductor without handshake cannot send federation messages
- [ ] Mixed federation: LN conductor federates with non-LN peer over DID/VC + substrate
- [ ] Hot-channel balance cap (ADR-023) respected; federation doesn't bypass spending policy

## Out of scope

- ~~LN node implementation (ADR-023 covers LDK/sidecar)~~ — superseded by the
  owner decision of 2026-12-14: mAIstro infra runs the node (LND sidecar); see
  "Node-infra decision (2026-12-14)" above. Recorded here per ADR-074 so the
  corpus does not carry a silent contradiction with ADR-023.
- Tor routing configuration (documented option, not required)
- Universal Resolver for cross-network DID resolution

## Source references

- `~/maistro-engine/specs/security/S-156-lightning-federation.md` — full 189-line spec

## Links

- Source spec: S-156
- Related ADRs: ADR-021 (Conductor Seed), ADR-023 (Agent Crypto Ops), ADR-024 (DID/VC), ADR-025 (Electrum Server), ADR-028 (Privilege Separation), ADR-029 (Networking Substrate)
