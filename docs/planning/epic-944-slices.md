# EPIC M9-G decomposition: extension isolation, permissions, tenancy, and policy governance

Decomposition of [#944](https://github.com/Agent-StrongHold/Project-mAIstro/issues/944)
into implementable slices. Planning document only — it changes no product code.
Ownership, priority and acceptance authority remain with the issue owners.

- Epic: #944 (`[EPIC M9-G]`), parent initiative #937, milestone M9.
- Original baseline: `develop@4cbbf425fa36dfc3851068a1eac7032f9e19872b`.
  Reverified at `8b20dc39e8` after preserving the inherited planning-only
  merge; assigned starting head was `76aeb9d641`.
- Frozen dispatch evidence: issue #944 and children #969–#972, captured
  2026-12-11 in job `8662e25cf96540f0be5a9f42abec2b0d`; no live issue
  state or prior verification claim is used as implementation proof.
- Child issues: #969 (M9-G1, closed), #970 (M9-G2, closed),
  #971 (M9-G3, closed), #972 (M9-G4, closed) — closed in that snapshot.
- The epic remains open after its child chain closed: child suites exercise
  module/service contracts (PR #2226 landed the M9-G4 governance service as
  the last child slice), but closed issues do not establish the epic-level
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
  rewritten. Conditionally wired at authorization time:
  `ExtensionInstallService._authorize_with_effective_authority`
  (`packages/maistro-core/src/maistro/extensions/service.py`) freezes the
  grant to the intersection **only when `authority_inputs` is supplied**;
  otherwise `_authorize_approved` grants `requested_permissions`. This is
  not proof that every production admission uses all five ceilings. Tests:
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
  no in-process fallback after sandbox failure;
  `REAL_ISOLATION_TIERS` includes vm/gvisor/container/bubblewrap),
  `SandboxViolationLog` with an escalation threshold. ADR-093 decisions 5–6
  govern selection: prefer the strongest backend; Tier 3 is interactive-only,
  autonomous/unspecified mode requires gVisor-or-better, and hostile code's
  required guarantee is a hardware VM. `DEFAULT_MIN_TIER = bubblewrap` is
  not permission to lower the execution-mode floor.
  `tests/extensions/test_sandbox_conformance.py` drives a real backend in
  **interactive** mode, with SPEC-190 loudly-logged skips when unavailable;
  it is not autonomous-floor or hardware-VM closeout evidence.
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

1. **The five-ceiling calculation is optional, not composed admission.**
   `service.py:_authorize_approved` has a requested-permissions fallback when
   authority inputs are absent. Its policy-aware install route alone does
   not prove current caller/host/trust ceilings at each operation. The
   effect routes in `tool_skill/execution.py:invoke_extension_tool` and
   `host.py:GovernedEffectRoute.dispatch` do not consume `EffectiveAuthority`.
   Missing inputs and policy changes need an explicit fail-closed runtime
   contract, not a claim that pure calculation tests prove dispatch safety.
2. **Governance admission is not consulted by canonical effect routes.**
   `ExtensionGovernanceService` and `SandboxViolationBridge` have no runtime
   consumers outside their defining module (exports/whitelist are not calls).
   The container constructs no governance service. Tool dispatch and
   `GovernedEffectRoute` cross the canonical governed Invocation service but
   do not consult quarantine. Thus G4's admission guarantee is implemented
   *inside* its service, not composed with these routes. Wiring must also
   cover host lifecycle/sandbox admission; tool dispatch is not the only
   extension execution surface (ADR-104).
3. **Extension-originated delegation lacks composed authority proof.**
   `CallerAuthority` caps delegation *to* an extension, but that calculation
   does not establish the ceiling on host-mediated child work. Candidate
   boundaries include `agents/spawner/`, `agents/base.py:_delegate` and
   `graph/nodes/agent_delegate_remote.py`. Their lack of references to
   extension authority is not itself proof of an exploitable path: ADR-104's
   context exposes only declared/granted services and effects, not a child
   factory or container. Trace which host-granted routes can reach these
   boundaries, cap those routes, and prove the rest remain unreachable.
4. **No security/Warden evidence seam into governance.** G4's
   `EvidenceKind.SECURITY_VIOLATION` names "Warden, Sentinel, or a host security
   seam" as intended evidence sources; `security_evidence` constructs that
   kind but has no production consumer, and only the sandbox bridge exists. A
   policy violation detected by the canonical security gate (rather than a
   sandbox boundary event) cannot trigger quarantine through canonical
   controls today, and the credential-routing seam's fail-closed secret
   handling ("only a handler that declares `credential_provider` is routed
   through the credential pool") is not yet re-checked against the frozen
   effective-authority grant per invocation.
5. **No composed closeout proof.** Child suites exercise separate seams; the
   epic acceptance is a conjunction ("two Workspaces can enable the same
   extension with different permissions **without state leakage**",
   violations attributable **and** quarantine race-free under concurrent
   invocation). No test composes G1–G4 across the real seams.

## Slices (dependency order)

Order: 1 and 2 may proceed independently; 3 requires 1; 4 requires 1 and 2;
5 requires 1–4. Priorities are proposed slice priorities, not changes to the
epic's labels or ownership.

### Slice 1 — `m9g-effective-authority-runtime-wiring` (P1)

**Scope**

- Resolve applicable manifest/trust/host/caller/Workspace inputs through the
  existing authorization plane at host admission, tool invocation and SDK
  effect routing; do not make absent inputs equivalent to requested grants.
- Consume `compute_effective_authority`, not a duplicate permission engine.
  Feed the admitted grant into context service/effect/config composition,
  credential routing and sandbox profile selection. Current policy governs
  new work; freeze its digest and execution correlation as historical evidence.
- Keep extension ceilings distinct from canonical structural grants:
  ADR-081226-6e34 allows scoped grants to accumulate with deny-wins; this
  extension intersection may only restrict that legal candidate set.

**Acceptance** (new boundary tests, not only pure-function tests)

1. Each reachable extension route refuses missing authority inputs and
   permissions excluded by any of the five ceilings before dispatch; a
   permissive manifest/Binding alone cannot grant authority.
2. Current caller or Workspace policy narrowing affects the next operation,
   while completed Invocation/Run evidence and its decision digest stay intact.
3. Differential/property tests drive the real admission routes over the five
   inputs, including omitted declarations, empty delegable authority, stale
   install grants and cross-Workspace inputs; the dispatched set never exceeds
   any applicable ceiling.

### Slice 2 — `m9g-governance-admission-wiring` (P1) — independent of Slice 1

**Why:** makes the existing quarantine service binding on reachable host and
canonical effect admission, without becoming a competing authorization plane.

**Scope**

- Construct `ExtensionGovernanceService` in the container (like
  `ensure_extension_policy_engine`) and consult `admit` /
  `begin_invocation` at host lifecycle/sandbox admission and the canonical
  effect routes (`tool_skill/execution.py`, `host.py:GovernedEffectRoute`)
  so quarantined, disabled, and publisher-quarantined identities receive no new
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
  publisher; historical Runs/Invocations stay queryable. Reuse the existing
  durable health/operator admission path rather than assuming the G4 service's
  in-memory dictionaries survive restart. Close invocation leases on every
  terminal/cancellation path and honor the configured in-flight disposition.

**Acceptance** (verifiable against the tree)

1. A quarantined extension/version receives no new work through host admission
   or either canonical effect route, including when a client request races
   quarantine (admission checked after the authoritative swap). Use barriers,
   not timing bounds, to prove the race; no handler or new Invocation starts.
2. A version disable does not falsely condemn unrelated signed versions of
   the same package; a publisher quarantine does cover them.
3. Sandbox violation escalation reaches governance automatically from the
   live violation log.
4. Extension code cannot write or clear its own governance state. Re-enable
   requires the canonical authorized operator path, retains strike/history
   evidence and cannot bypass a publisher hold. Restart preserves admission
   holds; cancellation/failure closes leases without weakening quarantine.

### Slice 3 — `m9g-delegation-escalation-guard` (P1) — depends on Slice 1

**Why:** establishes the epic's no-escalation criterion on reachable routes,
not merely the calculation's caller-to-extension intersection.

**Scope**

- Trace extension-originated work into reachable child Agent/tool/delegation
  boundaries (`agents/spawner/`, `agents/base.py:_delegate`,
  `graph/nodes/agent_delegate_remote.py`, extension tool registration).
  Treat `a2a/delegate.py` as a library seam, not evidence that the retired
  container A2A broker is a production path. At each reachable boundary,
  compute the child's ceiling as ≤ the extension's frozen effective
  authority (`compute_effective_authority` grant + `CallerAuthority`
  delegation), deny-by-default. If no extension route reaches an entry
  point, test its denial/unreachability instead of wiring a dormant API or
  expanding the public SDK authority surface.
- The caller cannot delegate through the extension more than the
  extension/package/host/Workspace allow, and the extension cannot grant a
  child more than it holds — both directions of the intersection hold.
- Child work stays attributable to the extension identity/version and the
  canonical `Run -> NodeRun -> Attempt` lineage; no parallel invocation
  universe for extension-created children. Reconcile ADR-082426-6201:
  in-agent delegation stays inside the current Attempt (no synthetic
  NodeRun), while agent-backed Binding/remote delegation uses a child Run.

**Acceptance** (verifiable against the tree)

1. An extension cannot create a child Agent/tool/delegation holding any
   permission outside its own effective authority; the attempt fails
   closed with a typed denial linked to Invocation/Run evidence.
2. A caller with an empty delegable set yields an extension with no
   delegable authority, regardless of manifest request.
3. Differential/property tests exercise the combination matrix (manifest ×
   trust × host × caller × Workspace) at the child-creation boundary.

### Slice 4 — `m9g-security-evidence-seam` (P2) — depends on Slices 1–2

**Why:** G4 named Warden/Sentinel as evidence sources; only the sandbox
bridge exists. This slice routes canonical security decisions on extension
I/O into the wired governance service.

**Scope**

- Canonical security-gate (Warden/Sentinel) decisions that attribute an
  extension identity/version produce `EvidenceKind.SECURITY_VIOLATION` evidence into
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
   extension/version reaches governance as SECURITY_VIOLATION evidence and, past the
   configured threshold, blocks new invocations.
2. Undeclared secret access fails closed at dispatch even when the
   manifest declares the credential surface but the frozen grant does not
   include it.
3. Evidence remains attributed to exact extension/version/publisher and is
   not writable by extension code.

### Slice 5 — `m9g-epic-closeout-proof` (P1) — depends on Slices 1–4

**Why last:** the epic closes on the composed conjunction, which only
exists once Slices 1–4 land.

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
- Run real sandbox conformance through the composed host profile: undeclared
  network/filesystem/process access is denied and CPU/memory/PID ceilings
  stop workloads. Prove interactive Tier-3 allowance separately from
  autonomous/unspecified Tier-3 refusal and strongest-backend selection.
  Require supported gVisor/VM evidence for autonomous closeout and hardware-VM
  conformance for ADR-093's hostile-code guarantee; an unavailable backend
  is an explicit unverified residual, not a passing isolation claim.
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
   recorded residual. Required real-backend skips block epic closeout.

## Epic acceptance coverage (future slice proof, not present completion)

| #944 acceptance bullet | Owning slices | Required reachable proof |
|---|---|---|
| Authority = manifest ∩ trust ∩ host ∩ caller ∩ Workspace | 1, 5 | Five-ceiling matrix at both effect routes and host admission, not just `compute_effective_authority` |
| Undeclared capability/network/filesystem/secret access fails closed | 1, 4, 5 | Negative SDK/tool calls, frozen credential grant refusal, real sandbox escape/conformance cases |
| No escalation via child Agent/tool/delegation | 3, 5 | Extension-originated calls reach real child boundaries and cannot widen the grant; in-agent lineage remains in one Attempt |
| Same extension, different Workspace permissions, no leakage | 1, 5 | Two-Workspace install/API/invoke sequence plus mixed-operation noninterference properties |
| CPU/memory/PID/network sandbox floors | 5 | Live limits/denied egress, interactive vs autonomous selection, gVisor/VM evidence under ADR-093; no mock/skip substitution |
| Attributable security violations trigger canonical disable/quarantine | 2, 4, 5 | Security/sandbox event → host attribution → governance swap → blocked admission on both routes; version/publisher scope and history preserved |

Each implementation slice must include regression tests and a suite inventory
note with `inventory-delta:` front matter. This decomposition adds no tests and
changes no inventory counts. Completion of this plan is a handoff for owner
review and supervisor backlog seeding, **not** epic acceptance or closure.

## Reverification performed for this planning handoff

Executed in the assigned worktree after `uv sync --locked --extra dev`:

- JSON/Markdown contract check: five unique kebab slugs, exact
  `{slug,title,p}` keys, matching order/priorities, per-slice scope/acceptance,
  backward-only dependencies and all six epic coverage rows — passed.
- `uv run pytest packages/maistro-core/tests/extensions -x -q -rs` —
  **1351 passed, 5 skipped**. Skips were opt-in scaffold build/venv tests;
  sandbox conformance did not skip. This verifies existing contracts, not
  the future composed authority/quarantine/delegation behavior above.
- `uv run ruff check .` and `uv run ruff format --check .` — passed
  (pre-existing invalid-noqa warnings; 7930 files formatted).
- `uv run python scripts/check-doc-links.py` — 3975 Markdown files,
  zero broken relative links; `check-backlog-consistency.py` — 167 items OK.
- Logs and the contract validator are retained in the assigned job directory
  as `check-writer-*.log` and `validate-944-plan.py`; no driver `check-*.log`
  files were supplied at the start. No GitHub access was needed.

Epic-level runtime acceptance, autonomous/hardware-VM closeout and the new
composed proofs remain **UNVERIFIED** by this documentation-only handoff.

## Non-goals

- No new permission manifest format, trust tier vocabulary, or policy
  schema — G1–G3 landed those; the slices consume them.
- No second execution, identity, or security authority: all enforcement
  composes into the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt`
  evidence and the existing Sentinel/policy-engine decision points.
- No `quality/*.json` ledger edits: these slices are product work in
  ordinary implementation PRs.
