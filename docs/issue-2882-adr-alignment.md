# #2882: ADR alignment before implementation

**Status:** investigation and re-spec input, not an implemented security boundary.
The earlier [Workshop Agent authority design](architecture/WORKSHOP-AGENT-AUTHORITY.md)
contains superseded proposals; do not implement its `wa_` identity, request
proof, or Project-capability-map scheme without reconciling the decisions below.
ADR-024, ADR-028 and ADR-068 are **Accepted**; ADR-058 is **Proposed**, not an
accepted implementation mandate. ADR-068 expressly amends ADR-028's fixed
role model. File references below are relative to the repository root.

## Agent identity

- **Governance:** ADR-024 specifies a conductor `did:key` derived from the
  ADR-021 identity path and a DID document with Ed25519 verification methods;
  ADR-068 §A requires an Agent principal with an owning human and no more than
  that human's authority.
- **Existing:** `packages/maistro-core/src/maistro/identity/_crypto.py:50`
  names the identity path; `:86`, `:101` and `:118` derive, sign and produce
  a `did:key`. `identity/lifecycle.py:93`, `:226` and `:280` define a local
  Agent identity and create a separate Ed25519 `did:key`. The identity module
  is an optional extra. `security/sentinel/authz_types.py:22` requires an
  owner on an agent `Principal`.
- **Missing / smallest extension:** bind an authenticated Agent identity to
  its owner and Workspace and to canonical Run admission using the identity
  and Principal seams; reconcile local Agent `did:key` lifecycle with the
  conductor DID document and verification-method lifecycle. The code cited
  does not establish that an Agent is already a verification method on the
  conductor document; ADR-024's example names conductor methods, not an
  Agent-to-method assignment. Specify that binding and its key lifecycle
  before adding one. Do not mint a parallel `wa_<uuid4>` key identity.

## Proof of possession

- **Governance:** ADR-024 lists BIP-322 for arbitrary message signing and
  Ed25519 DID verification methods. ADR-058 proposes signed federation; it
  is not evidence that request authentication is implemented.
- **Existing:** `_crypto.py:101-113` signs and verifies raw messages using
  Ed25519; `identity/lifecycle.py:308-350` signs capability tokens over their
  own canonical form. Neither is a BIP-322 request-proof implementation.
- **Missing / smallest extension:** use the ADR-decided signing substrate to
  bind the request and delegation chain, verify the Agent's identity and
  reject expired/replayed proofs before admission. **Decision required:**
  BIP-322 is a Bitcoin message-signing standard, while the cited DID keys are
  Ed25519; these existing methods are not interchangeable or a demonstrated
  BIP-322 implementation. Specify the key/verification method and compatible
  BIP-322 binding before implementation; do not claim raw Ed25519 is BIP-322.
  The prior custom `AgentRequestProof` canonicalizer is not the decided path.

## Authority vocabulary

- **Governance:** ADR-028's role-keyed capability envelope is amended by
  ADR-068 §§A–F: configurable roles/scopes, capability authorization, budget,
  and the gating-tier ladder in that order.
- **Existing:** `security/sentinel/authz_types.py:12-35` defines tiers and
  owned principals; `security/sentinel/policy.py:271-305` resolves tier and
  starts authorization, with permission denial before budget/gating at
  `:313-356`. `security/sentinel/elevation.py:134-151` constructs a scoped
  owner-2FA request; `:154-158` explicitly leaves signature verification to
  an auth-substrate integration point.
- **Missing / smallest extension:** connect the authenticated principal and
  Workspace/Project scope to the existing Sentinel decision and capability
  envelope at canonical admission, without granting on the basis of a role or
  tier alone. Preserve the human approval gate rather than allowing agents to
  self-elevate. The earlier standalone `{project_id: set[str]}` authority
  contract is not a substitute for ADR-068's action/role/scope resolution.

## Attenuation check

- **Governance:** ADR-068 §§A,F require agent authority to be no greater than
  its owner's; ADR-058 §3 proposes attenuating A2A hops.
- **Existing:** `security/sentinel/delegation.py:20-61` models an exact-scope
  host grant and `:102-123` intersects requested actions with that grant.
  `a2a/broker.py:180-212` passes an action envelope through host delegation.
  Project-scope `projects/authorization.py:35-70` independently resolves
  inherited grants and denies; it is not by itself Sentinel's tier decision.
- **Missing / smallest extension:** enforce the owner/agent intersection and
  each delegated hop against the applicable existing policy, at the canonical
  write boundary, with scope and current revocation checked in the same
  transaction. No proposed `ProjectMembership` capability set alone proves
  the complete ADR-068 policy decision. Membership or role reads used by the
  eventual resolver must serialize with writes, including first inserts; the
  precise shared-lock integration remains to be specified and tested.

## Chain recording

- **Governance:** ADR-058 §3 proposes `DelegationBudget.chain` for hop and
  cycle tracking; ADR-068 requires Agent actions to carry owner identity.
- **Existing:** `a2a/broker.py:43-77` defines the tuple, depth, deadline,
  token budget, cycle check and hop append. `runs/model.py:354-365` persists
  actor, initiating and acting principal IDs and generic provenance;
  `runs/access.py:73-105` binds the existing admission identity fields.
- **Missing / smallest extension:** carry the authenticated, verified chain
  using the existing budget vocabulary and persist its evidence on the Run
  without treating caller-supplied `chain` as proof. The current chain is an
  A2A agent/peer loop guard, not a durable user-root-to-actor authorization
  chain; including the human root and binding it cryptographically needs an
  explicit adapter/contract. Replacing `initiating_principal_id` outright
  would remove existing origin attribution; retain compatibility until an
  approved migration specifies otherwise. PostgreSQL prepared insertion at
  `runs/pg_store.py:526-550` currently does not re-resolve delegation.

## Revocation

- **Governance:** ADR-028 specifies time-boxed, revocable delegation and
  ADR-024/068 require signed audit evidence. ADR-068's subset rule applies
  throughout the chain.
- **Existing:** `identity/lifecycle.py:148-155`, `:197-220`, `:353-375`
  define token revocation and verification; the reference token store is
  in-memory and verification can be called without a store. Offboarding at
  `:428` revokes issuer tokens. `security/sentinel/delegation_durable.py:72-85`
  persists host grants and lists unexpired rows, but exposes no explicit
  grant revocation or ancestor-chain walk.
- **Missing / smallest extension:** add durable, Workspace-scoped revocation
  and ancestor revalidation to the existing authority seam, re-read under
  the Run write/resume transaction, and persist correlated audit evidence.
  A child must fail closed when any ancestor is revoked; a preexisting Run
  keeps its actor but cannot resume under invalid authority. Token expiration
  alone is not immediate revocation, and optional revocation checks do not
  establish the requested fail-closed contract.

## Contract conflicts and unresolved points

1. The earlier user-session impersonation model conflicts with ADR-068's
   distinct owned Agent principal and attributable action; it is withdrawn.
2. The committed `wa_` namespace guards (`runs/access.py:82-83,94-95`,
   `security/auth_jwt.py` and `security/sentinel/authz_types.py`) implement
   the superseded namespace proposal, not a DID credential boundary. They do
   not protect `runs/pg_store.py:526` prepared inserts. Their removal or
   replacement requires the follow-up implementation decision.
3. An Agent being a verification method **on the conductor DID document** is
   not explicitly established by ADR-024's example or the cited code. Local
   Agent `did:key` identities already exist; decide how they relate before
   making a stronger claim.
4. BIP-322 and Ed25519 request verification are not shown to compose in the
   code. Choose the standards-compliant key and verification binding rather
   than silently treating an Ed25519 signature as BIP-322.
5. `DelegationBudget.chain` is proposed A2A hop/cycle metadata, not by itself
   authenticated or persisted Run authority. Reuse requires defining its
   owner-root inclusion, proof binding, and storage semantics.
6. The independent Project membership set model does not replace the
   ADR-068 policy ladder; Project resolution may be an input to it, subject to
   the approved policy integration and transaction/locking contract.
