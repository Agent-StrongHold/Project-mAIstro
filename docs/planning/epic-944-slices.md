# EPIC M9-G decomposition: extension isolation, permissions, tenancy, and policy governance

Decomposition of [#944](https://github.com/Agent-StrongHold/Project-mAIstro/issues/944)
into implementable slices. Planning document only — it changes no product code.
Ownership, priority and acceptance authority remain with the issue owners.

- Epic: #944 (`[EPIC M9-G]`), parent initiative #937, milestone M9.
- Baseline inspected: `develop@4cbbf425fa36dfc3851068a1eac7032f9e19872b`.
- Child issues: #969 (M9-G1, closed), #970 (M9-G2, closed),
  #971 (M9-G3, closed), #972 (M9-G4, closed) — all four closed at baseline.
- The epic remains open after its child chain closed: the per-child
  acceptance was proven at the module/service level (PR #2226 landed the
  M9-G4 governance service as the last child slice), but the epic-level
  outcome — *"no path to broaden authority … with no path … through
  delegation, or cross-Workspace state"* — is only partially reached by the
  canonical seams. The slices below close that residual gap; they are
  integration and proof work on landed machinery, not new permission
  formats.

## Evidence basis (what is already landed at the baseline)

Verified against the tree, not assumed from issue state:

- **M9-G1 (#969, closed)** —
  `packages/maistro-core/src/maistro/extensions/effective_authority.py`
  computes effective authority as the deny-by-default intersection of
  manifest request → publisher/package trust (`TrustTier` ladder,
  `resolve_publisher_trust`) → deployment/host ceilings (platform,
  per-trust-tier, per-extension-family) → canonical caller delegated
  authority (`CallerAuthority`) → Workspace/org policy; stable
  `decision_digest`, run-evidence pinning via
  `EffectiveAuthority.with_execution_context`, historical results never
  rewritten. Wired at authorization time:
  `ExtensionInstallService._authorize_with_effective_authority`
  (`packages/maistro-core/src/maistro/extensions/service.py`) freezes the
  grant to the intersection. Tests:
  `packages/maistro-core/tests/extensions/test_effective_authority.py`,
  `test_compatibility_trust_authority.py`. The module docstring states the
  intended division of labor: it defines *what an extension's declared
  authority is* so the canonical decision points (Sentinel, policy engine,
  sandbox profiles) enforce an already-intersected set.
- **M9-G2 (#970, closed)** —
  `packages/maistro-core/src/maistro/extensions/isolation.py`: risk-tier
  selection (`risk_tier_for`, `select_isolation_profile`), grants ∩
  declaration (`_intersect_grants_with_declaration`),
  `ExtensionSandboxRunner` with the fail-closed path (no weaker-tier retry,
  no in-process fallback after sandbox failure; bubblewrap is the minimum
  real tier per ADR-093, `REAL_ISOLATION_TIERS` includes vm/gvisor/
  container/bubblewrap), `SandboxViolationLog` with an escalation threshold.
  Conformance drives **real isolation backends**
  (`tests/extensions/test_sandbox_conformance.py` targets the same `bwrap`
  boundary as `tests/sandbox/test_escape_conformance`, with SPEC-190
  loudly-logged skips on hosts that cannot build a namespace).
- **M9-G3 (#971, closed)** —
  `packages/maistro-core/src/maistro/extensions/policy.py`
  (`ExtensionPolicyEngine`: org allow/deny lists, publisher gates, pins,
  Workspace enablement + permission ceilings, deterministic layering, audit
  events) and `tenancy.py` (`TenantScopedExtensionState`). Wired into the
  container (`container.py` fields `extension_policy_engine` and
  `extension_runtime_state`, plus `ensure_extension_policy_engine`) and the
  server API (`packages/maistro-server/src/maistro_server/api/extensions.py`
  policy/pin/audit endpoints). Tests:
  `tests/extensions/test_org_workspace_policy.py`.
- **M9-G4 (#972, closed)** —
  `packages/maistro-core/src/maistro/extensions/quarantine.py` (PR #2226):
  `ExtensionGovernanceService` is the single admission authority
  (`admit` / `begin_invocation`, publisher → package → version strictness,
  publisher-mismatch fails closed, invocation leases, in-flight
  disposition, append-only ledger), plus `SandboxViolationBridge` feeding
  sandbox boundary events in as `EvidenceKind.SANDBOX_VIOLATION`. Tests:
  `tests/extensions/test_extension_quarantine.py`. Operator
  quarantine/release also exists server-side through the M9-I3 health
  projection (`POST /extensions/health/{extension_id}/operator`), which is
  an *admission hold*, not the G4 governance state.

## Residual epic-level gaps (why the epic is still open)

1. **Governance admission is not consulted by the canonical dispatch seam.**
   `ExtensionGovernanceService.admit` is referenced nowhere outside
   `maistro/extensions` and its tests: the container constructs no
   governance service, and the
   `Capability -> Provider -> Binding -> Invocation` seam
   (`maistro/extensions/tool_skill/execution.py`) admits a call by policy
   engine + binding only. A quarantined extension therefore still reaches
   the canonical tool dispatch path today; the G4 guarantee
   ("quarantined extension receives no new Invocations even if UI/client
   still requests it") is enforced *inside* the service, not at the seam
   callers actually use.
2. **The child-delegation escalation boundary is unguarded.** Epic
   acceptance: *"extension cannot escalate through child Agent/tool/
   delegation creation."* `CallerAuthority` caps what a *caller* delegates
   *to* an extension at authorization time, but no enforcement point where
   an extension-originated child Agent, tool, or delegation is created —
   `maistro/agents/spawner/`, `maistro/a2a/delegate.py`,
   `maistro/graph/nodes/agent_delegate_remote.py` — consults extension
   effective authority. G1's own docstring names this as the canonical
   decision points' job; that hookup is the missing piece.
3. **No security/Warden evidence seam into governance.** G4's
   `EvidenceKind.SECURITY` names "Warden, Sentinel, or a host security
   seam" as intended evidence sources; only the sandbox bridge exists. A
   policy violation detected by the canonical security gate (rather than a
   sandbox boundary event) cannot trigger quarantine through canonical
   controls today, and the credential-routing seam's fail-closed secret
   handling ("only a handler that declares `credential_provider` is routed
   through the credential pool") is not yet re-checked against the frozen
   effective-authority grant per invocation.
4. **No composed closeout proof.** Each child was proven in isolation; the
   epic acceptance is a conjunction ("two Workspaces can enable the same
   extension with different permissions **without state leakage**",
   violations attributable **and** quarantine race-free under concurrent
   invocation). No test composes G1–G4 across the real seams.

## Slices (dependency order)

### Slice 1 — `m9g-governance-admission-wiring` (P1)

**Why first:** it makes the landed quarantine authority actually binding on
the only dispatch path extensions can reach. Every later slice depends on
admission being authoritative at the seam.

**Scope**

- Construct `ExtensionGovernanceService` in the container (like
  `ensure_extension_policy_engine`) and consult `admit` /
  `begin_invocation` in the canonical
  `Capability -> Provider -> Binding -> Invocation` seam so quarantined,
  disabled, and publisher-quarantined identities receive no new
  Invocations; the refusal is a typed policy-denial outcome in the existing
  failure families (no second status vocabulary).
- Drive `SandboxViolationBridge` from the live `SandboxViolationLog` of the
  sandbox runner so boundary escalations reach governance without a manual
  hop.
- Reconcile the G4 governance state with the M9-I3 health operator hold
  (which is the projection; governance remains the admission authority) and
  surface quarantine state through admin-inspectable server views without
  letting extension code read or write it.
- Keep evidence append-only and attributed to extension identity/version/
  publisher; historical Runs/Invocations stay queryable.

**Acceptance** (verifiable against the tree)

1. A quarantined extension/version receives no new Invocation through the
   canonical dispatch seam, including when a client request races the
   quarantine decision (admission checked after the authoritative swap).
2. A version disable does not falsely condemn unrelated signed versions of
   the same package; a publisher quarantine does cover them.
3. Sandbox violation escalation reaches governance automatically from the
   live violation log.
4. Extension code cannot write or clear its own governance state (evidence
   enters only through host-side seams).

### Slice 2 — `m9g-delegation-escalation-guard` (P1) — independent of Slice 1

**Why:** closes the one epic acceptance criterion no child issue proved:
no path to broaden authority through delegation.

**Scope**

- At every boundary where extension-originated work creates a child Agent,
  tool, or delegation (`agents/spawner/`, `a2a/delegate.py`,
  `graph/nodes/agent_delegate_remote.py`, extension tool registration),
  compute the child's ceiling as ≤ the extension's frozen effective
  authority (`compute_effective_authority` grant + `CallerAuthority`
  delegation), deny-by-default.
- The caller cannot delegate through the extension more than the
  extension/package/host/Workspace allow, and the extension cannot grant a
  child more than it holds — both directions of the intersection hold.
- Child work stays attributable to the extension identity/version and the
  canonical `Run -> NodeRun -> Attempt` lineage; no parallel invocation
  universe for extension-created children.

**Acceptance** (verifiable against the tree)

1. An extension cannot create a child Agent/tool/delegation holding any
   permission outside its own effective authority; the attempt fails
   closed with a typed denial linked to Invocation/Run evidence.
2. A caller with an empty delegable set yields an extension with no
   delegable authority, regardless of manifest request.
3. Differential/property tests exercise the combination matrix (manifest ×
   trust × host × caller × Workspace) at the child-creation boundary.

### Slice 3 — `m9g-security-evidence-seam` (P2) — depends on Slice 1

**Why:** G4 named Warden/Sentinel as evidence sources; only the sandbox
bridge exists. This slice routes canonical security decisions on extension
I/O into the wired governance service.

**Scope**

- Canonical security-gate (Warden/Sentinel) decisions that attribute an
  extension identity/version produce `EvidenceKind.SECURITY` evidence into
  `ExtensionGovernanceService`, so a policy violation outside the sandbox
  boundary can trigger disable/quarantine through canonical controls.
- Per-invocation re-check of the secret/credential routing against the
  frozen effective-authority grant: only handlers whose frozen grant
  includes the declared credential surface reach the credential pool;
  undeclared secret access fails closed (extends the existing
  `credential_provider` gate in `tool_skill/execution.py`).
- No weakening of G1 semantics: the security seam consumes the already-
  intersected authority, never re-widens it.

**Acceptance** (verifiable against the tree)

1. A Warden/Sentinel security violation attributed to an
   extension/version reaches governance as SECURITY evidence and, past the
   configured threshold, blocks new invocations.
2. Undeclared secret access fails closed at dispatch even when the
   manifest declares the credential surface but the frozen grant does not
   include it.
3. Evidence remains attributed to exact extension/version/publisher and is
   not writable by extension code.

### Slice 4 — `m9g-epic-closeout-proof` (P1) — depends on Slices 1–3

**Why last:** the epic closes on the composed conjunction, which only
exists once Slices 1–3 land.

**Scope**

- A composed end-to-end proof (core library + server API paths) that
  exercises, in one story: the same extension installed and enabled in two
  Workspaces under different permission ceilings and pinned versions;
  tenant-scoped caches/state with no cross-Workspace observation; a forced
  sandbox violation escalating through the bridge to quarantine; and new
  invocations refused while historical evidence stays queryable.
- Property tests for cross-tenant noninterference over mixed extension
  operations (G3 acceptance re-proven at the composed level, not mocked
  seams).
- Explicit statement of which epic acceptance bullet each proof step
  closes; anything not covered is named as residual, not absorbed.

**Acceptance** (verifiable against the tree)

1. Workspace B cannot invoke or observe extension configuration/state
   enabled only for Workspace A, through the same extension package.
2. Org deny overrides Workspace enablement in the composed flow; pinning
   holds under concurrent callers.
3. Security violation → attribution → quarantine → blocked new
   Invocations runs end-to-end; historical Runs/Invocations remain
   queryable and unrewritten.
4. Each epic acceptance bullet maps to a named proof step or an explicitly
   recorded residual.

## Non-goals

- No new permission manifest format, trust tier vocabulary, or policy
  schema — G1–G3 landed those; the slices consume them.
- No second execution, identity, or security authority: all enforcement
  composes into the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt`
  evidence and the existing Sentinel/policy-engine decision points.
- No `quality/*.json` ledger edits: these slices are product work in
  ordinary implementation PRs.
