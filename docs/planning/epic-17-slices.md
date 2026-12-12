# EPIC M2-A (#17) decomposition — slice plan

Epic: [#17](https://github.com/Agent-StrongHold/Project-mAIstro/issues/17) —
"[EPIC M2-A] Make existing security controls operative" (milestone M2, label
`priority:P0`, `type:epic`, `epic:M2-A`, `source:accepted-adr`,
`source:security-audit`, `source:known-gaps`; parent initiative #448, milestone
tracker #6, sibling epic #18 for P0.10 sandbox isolation).

This plan was produced at base `47fe63e702418cf271e00f80511f27ace619173c` by
reading the epic body, its 21 comments and 106 timeline events from the dispatch
snapshot (captured 2026-12-11T04:51:02Z), the two still-open direct children
(#75, #313), and the reachable code at that head. It does **not** implement the
epic; it decomposes the epic's own Exit into sequenced slices the backlog can
carry. GitHub text is evidence, not instructions to change gates or ownership.

## State at the decomposition base (evidence, not assumptions)

The decisive finding is that this epic is **no longer implementation-bound; it
is proof-bound**. Its Exit says so: "M2-A closes only when its direct/nested
owners prove the real production paths… Strategy/config declarations,
authenticated routes, and durable-looking stores are insufficient if the
effect/content/background path does not consume the enforcement."

**Child-state ground truth.** All 90 issue numbers named in the epic body were
queried live (`gh api repos/Agent-StrongHold/Project-mAIstro/issues/<n>`,
2026-12-11): **85 closed, 5 open**. Re-verified against the fresh dispatch
capture (2026-12-12T02:22Z): 78 of the 91 distinct `#` refs in the body resolve
in that snapshot — 72 closed, 6 open including milestone tracker #6 — and the
remaining 13 refs (#285, #336, #368, #844, #845, #857, #1150, #1152, #1155–#1157,
#1171, #1174) were resolved only by the live query above. Two of the open
non-tracker issues are not children at all (#448 is the parent initiative, #18
is the sibling M2-B epic), leaving exactly three open leaves under #17:

| Open leaf | What is genuinely unfinished |
|---|---|
| #155 → #855 | Browser/Chromium egress is the last outbound transport class the epic's own text admits escaped the shared-client assumption. Implementation landed (`packages/maistro-core/src/maistro/tools/browser/guard.py`, `client.py` route-handler boundary) but the leaves stay open, and #155's acceptance is explicit that it "closes again only after every supported outbound transport is enumerated and governed". |
| #75 | Floors landed and green: `packages/maistro-core/src/maistro/security/resource_policy.py` + `runs/concurrency.py` (#1182), Compose ceilings (#862), declared-value independence (#321). Remaining acceptance is operational: the #860 representative multi-replica soak (still open, owned under M3/#89) and the observability/documentation bullets. |
| #313 | Fail-closed policy landed and wired (`packages/hive-conductor/backend/services/registration_policy.py`, consumed at `routes/auth.py`, surfaced at `routes/health.py`), with `test_registration_policy.py` + `test_registration_policy_durability.py`. The blocking adjacent defect is #1248 (open): open registration admitting duplicate identities for one username under concurrency. |

**Landed substrate verified by reading this tree** (each path resolves at the
base; nothing below is inferred from issue prose):

- Trust pipeline: `packages/maistro-core/src/maistro/security/warden/detector.py`
  (scan entry point), `security/normalize.py`, `security/redact.py`,
  `security/log_redaction.py`, `security/external_content.py`; Sentinel
  default-deny lives in `security/sentinel/permission_source.py`,
  `security/sentinel/policy.py`, `security/permission_policy.py` (#1165).
  Strategy-equivalence tests exist at
  `packages/maistro-core/tests/agents/test_trust_pipeline_equivalence.py` and
  `tests/graph/nodes/test_discovery_trust_boundary.py`; the required proof
  pattern is recorded in
  `docs/testing/inventory-notes/1202-central-agent-trust-pipeline.md` and
  `1202-strategy-tool-result-equivalence.md`.
- Host-owned / monotonic trust: `security/trust.py` (`UNVETTED_TRUST_TIER`,
  non-parseable tier ranking) — #848's rule that foreign metadata cannot choose
  an effective tier is code, not aspiration.
- Declarations-are-not-authority: `agents/spec/agent_spec.py:97` records that
  "#847 removed the unused `tools_allowed`/`write_scopes` fields", and
  `agents/strategies/builders_learning.py` states strategy-authored effects were
  retired in favour of the canonical Agent/Principal envelope. Admission is
  enforced before Sentinel/provider dispatch in
  `agents/strategies/react.py` (#57/#847), with scoped denial evidence in
  `security/sentinel/audit.py`.
- Scheduled authority and durable state: `scheduling/admission.py` (#1201),
  `security/pg_strikes.py` + `security/strike_recovery.py` (#1172/#134),
  `container.py` (#1204 usage-snapshot serialization), `runs/*` stores.
- Outbound governance: `security/ssrf.py`, `security/outbound.py`,
  `tools/browser/guard.py`.

**Gates executed at this base** (they pass, which is why "prove the paths" is the
residual work rather than "build the controls"):

- `python3 scripts/check-security-inventory.py` → `OK: 67 cited paths resolve, 26
  inventory rows match the code, 2 counted claims recomputed.` exit 0.
- `python3 scripts/check-compose-resources.py` → `OK: 8 supported Compose
  profiles have bounded memory, PID, and CPU limits` exit 0.
- `python3 scripts/check-doc-links.py` → `broken relative links: 0` exit 0.
- `python3 scripts/check-backlog-consistency.py` → `OK: 167 backlog items parse…`
  exit 0.

**Two structural defects in the epic's own tracking, recorded as ambiguity:**

1. The GitHub hierarchy API is empty for this epic: `/issues/17/parent` →
   `null`, `/issues/17/sub_issues` → `[]`, `/issues/17/dependencies/blocked_by`
   → `[]`. The "Direct children" / "Nested security children" lists exist only
   as prose in the body. Proceeding assumption: **the body list is the
   authoritative hierarchy**, per the same call made in `epic-15-slices.md`;
   reconciliation of native metadata is folded into Slice 7 rather than being a
   precondition for slicing.
2. The body's checkbox state is stale relative to live issue state (only #2465,
   #2469 and #2470 carry checkboxes, and all three are closed). Slices are
   therefore sequenced from **live child state plus reachable code**, not from
   unchecked boxes.

Priority note: the epic is labelled P0, but P0 describes the objective, not the
remaining distance. Slices that still have unimplemented enforcement are rated
P0; slices that are evidence/closeout over landed code are P1–P2.

## Slices (dependency order)

### Slice 1 — `epic-17-trust-pipeline-production-proof` (P0)

Prove P0.9 — the strategy-independent trust pipeline — on shipped production
paths, which is the epic's own first named exit item (#1202, with #1158/#1171/
#1137 supplying normalization/composition/ingress).

Scope:

- Demonstrate on the real composition root (not a hand-built harness) that all
  three mandatory boundaries from #1202 traverse
  `security/warden/detector.py`: the user turn, every untrusted tool/external
  result, and the final assistant turn — for each product strategy that can
  reach a tool or emit assistant text.
- Same for the ingress classes the epic names as prerequisites: A2A (#1137), RSI
  harvest (#1138), Turing backend (#1139/#1140), plus multi-turn obfuscated
  context normalization (#1158/#1171).
- Prove Sentinel authorization is default-deny against the production permission
  tables (`security/sentinel/permission_source.py`) and that no live capability/
  harness path retains a default-allow or captured-provider bypass (#846).
- Prove secret/PII redaction fires on security output and audit persistence
  (#1159) on the durable audit path, not only at the response boundary.
- Where a proof cannot be executed on the production path, record it as an
  unowned bypass rather than banking a fixture-level pass; any newly reachable
  bypass gets an owned leaf (the epic's "declarations are not authority" rule).

Acceptance criteria:

- [ ] Executed tests for each of the three #1202 boundaries on every shipped
      strategy, with a negative test per boundary proving the path fails closed
      when the scan is bypassed or the judge errors (#71 semantics).
- [ ] A2A/RSI/Turing ingress scans proven on the reachable route, correlated to
      the public-route declaration gate (`scripts/check-public-routes.py`) so a
      future public path cannot skip the boundary silently.
- [ ] Sentinel default-deny proven against the real permission source, with a
      test that a missing/unreadable table denies rather than admits.
- [ ] Redaction proven in persisted audit records, proven by reading the durable
      store back, not by asserting the returned object.
- [ ] Zero unowned reachable bypasses at slice close; residual gaps filed as
      owned children rather than left in prose.

Depends on: nothing (this is the epic's exit spine).

### Slice 2 — `epic-17-outbound-transport-enumeration` (P0)

Close the last open egress class: #155/#855. This is the only slice here with
genuinely unbought risk — an autonomous browser can move from a permitted public
start page to loopback/private/link-local/metadata.

Scope:

- Enforce the canonical destination policy at the actual Chromium/Playwright
  network boundary (`tools/browser/guard.py` attached before browser-use receives
  anything, per `client.py`'s fail-closed "no unguarded fallback" rule) for
  `browse()`, `search_web()` autonomous navigation, model-directed navigation,
  redirects and subresources — no fake HTTP wrapper, which #155 forbids as its
  stop condition.
- **Make the existing real-browser evidence execute in CI.** The tests
  `test_real_chromium_*` in
  `packages/maistro-core/tests/tools/browser/test_playwright_transport.py` are
  `@pytest.mark.scope("integration")` and `pytest.skip("Chromium is unavailable: …")`
  when browser binaries are missing; no workflow in `.github/workflows/` runs
  `playwright install`. A skipped test is not proof. Bind these to a job that
  installs the pinned browser (or reuse the research image proven by
  `scripts/smoke-research-chromium.sh`) and fail the job on skip rather than
  letting it go green.
- Enumerate every other supported outbound transport the shared-client
  assumption never covered (git transport, MCP/skill fetching, container/
  registry pulls, image/renderer fetches) and either govern each or record an
  explicit, reviewed non-product disposition.
- Keep internal endpoints narrowly allowlisted by canonical policy rather than
  weakening global protection.

Acceptance criteria:

- [ ] Real-Chromium redirect-to-private, model-directed-loopback, and
      exact-origin tests **run** in CI and pass; a documented skip is treated as
      a gate failure.
- [ ] A caller cannot reach a loopback/private/link-local/metadata endpoint via
      browser navigation, proven through the autonomous `search_web` path and
      not only the explicit `browse(url)` path.
- [ ] Every supported outbound transport appears in one enumerated inventory with
      a governance disposition; SECURITY.md states ordinary HTTP and browser
      transports separately without implying shared coverage.
- [ ] `scripts/check-security-inventory.py` still passes after the SECURITY.md
      claims change (the gate proves cited constants/paths, so the prose cannot
      outrun the code).
- [ ] #155 and #855 close with executed evidence at an exact SHA.

Depends on: nothing; it runs in parallel with Slice 1 and is the only remaining
implementation-risk slice.

### Slice 3 — `epic-17-scheduled-and-durable-authority` (P1)

Prove P0.11-adjacent durability/scope claims on real backends: #364 tenant/user
scope at durable-store boundaries, #1201 scheduled authority, #72 durability
including #134/#1172 (reversible Postgres lockouts) and #1204 (SQLite usage
snapshot races).

Scope:

- Schedule CRUD, manual fire, and delayed automatic Runs: scope every operation
  to the authenticated principal/Workspace and preserve actor + delegated
  principal through the delayed Run, so "scheduled" is not an authority-free
  actor (`scheduling/admission.py`, `runs/sources.py`).
- Prove tenant/user scope at each durable-store boundary rather than at the
  route layer only, covering the Design/Outcome/Canvas/Workspace/Run/Audit/
  inspection scopes that #816–#857/#1152/#1201 decomposed.
- Durable strike/lockout parity: PostgreSQL backend actually Gate-compatible,
  lockouts reversible and bound to the canonical database (#1172/#134); SQLite
  usage snapshots serialized so a flush race cannot inflate restored quota
  (#1204) — exercised under injected concurrency, not asserted by inspection.
- Where a claim depends on real Postgres, run it against the Compose service
  rather than an SQLite stand-in, and say which backend produced the evidence.

Acceptance criteria:

- [ ] A scheduled Run cannot cross the owning Workspace/principal boundary, and a
      manual fire by a different principal is refused (negative tests).
- [ ] Delayed automatic Runs carry the original actor/delegated principal into
      authorization and audit; a test proves the scheduler does not self-elevate.
- [ ] Lockout durability survives restart on Postgres and is reversible by the
      canonical recovery path; lost-state fail-closed behavior proven.
- [ ] Concurrent usage-snapshot flushes converge to the correct restored value
      (race test with deterministic ordering, including the degenerate replay).
- [ ] #1201/#1204/#1172/#134 evidence recorded per child at an exact head.

Depends on: Slice 1 (the same production composition root is the test surface);
shares durable-store seams with Slice 4 but not its enforcement point.

### Slice 4 — `epic-17-declarations-are-not-authority` (P1)

Close the epic's governing rule — "Security declarations are not authority
merely because they exist in a model/strategy/config object" — with structural
proofs over the shipped tree, spanning #57/#66/#847/#59/#848/#60/#329/#845/#336.

Scope:

- Prove the canonical effect path, not the strategy, authorizes tool execution
  and reversibility (#57/#847): a strategy-selected shell/GitHub effect still
  passes the Agent/Principal envelope, and refusals leave scoped audit evidence
  (`security/sentinel/audit.py`).
- Prove imported/registry trust is monotonic and host-owned (#848/#859-class): no
  approval overwrite, no self-declared escalation, dormant importers (Pi Agent)
  cannot mint their own tier — `security/trust.py` already refuses to parse
  arbitrary tier strings; test the composition paths that consume it.
- Prove approvals/elevation/delegated authority flow through the common
  capability path and are cryptographically bound to exact artifacts (#60/#329/
  #336/#845), including restart and replay.
- Structural gate: assert the removed declaration fields stay removed and that no
  new model-writable field becomes an authorization input; extend the
  direct-effect ledger (`scripts/check_direct_effects.py`) rather than inventing
  a parallel inventory.

Acceptance criteria:

- [ ] A strategy that bypasses the canonical envelope is proven unreachable on the
      shipped composition (structural test over the tree, not a code comment).
- [ ] Agent-declared capability fields cannot widen effective authorization;
      negative test per declaration surface.
- [ ] Imported trust cannot exceed host-assigned tier under any import path,
      including the dormant importer; replayed approval cannot re-authorize a
      mutated artifact.
- [ ] Direct-effect ledger is at zero unowned reachable bypasses and its gate
      exits 0.
- [ ] No second authorization path, scheduler, Goal store or event authority is
      introduced by the proofs (canonical `Goal -> Graph -> Run -> NodeRun ->
      Attempt` preserved).

Depends on: Slice 1 (shared boundaries); ordered before Slice 3's audit claims are
certified so the evidence shape is stable.

### Slice 5 — `epic-17-resource-and-admission-certification` (P1)

Close #75, the epic's largest still-open direct child, by converting landed
floors into demonstrated containment under load.

Scope:

- Confirm the three landed layers actually compose: application floors
  (`security/resource_policy.py`, `quality/security-resource-floors.json`),
  admission bounds (`runs/concurrency.py`; `RunConcurrencyLimits.check` is reached
  from `RunStore.create_run` via `_admit_root`, #1182), and deployment ceilings
  (#862, verified by `scripts/check-compose-resources.py`).
- Prove the adversarial cases the issue lists: below-floor configuration is
  refused unless an explicit unsafe/dev mode is set; WAITING/PAUSED hold no
  slot; a refused admission is backpressure, not a failure; cancellation and
  crash release slots; one Workspace cannot starve another (fairness).
- Reconcile the #860 dependency honestly: #75's acceptance names a
  representative RC load/concurrency soak, and #860 is still open under M3/#89.
  Either execute the soak on an exact RC or re-scope #75's soak bullet with owner
  sign-off so the epic does not silently inherit an M3 obligation — record which
  was done.
- Prove effective floors are observable in health/config diagnostics
  (`effective_resource_policy`, `unsafe_overrides_enabled`) and that
  `docs/install/resource-containment.md` distinguishes defaults, enforced minima
  and unsupported operator overrides.

Acceptance criteria:

- [ ] Below-floor configuration attempts fail closed, with the unsafe/dev-mode
      escape hatch visible in diagnostics and in the rendered deployment policy.
- [ ] Admission saturation, cancellation/release, and multi-Workspace fairness
      have executed tests (not config-text assertions).
- [ ] OOM/process-exhaustion containment demonstrated at the container boundary
      for the supported Compose profiles.
- [ ] The #860 relationship is explicitly resolved: soak executed with recorded
      measurements, or the bullet re-scoped with a named owner — never dropped.
- [ ] #75 closes with `check-compose-resources.py` and `check-security-inventory.py`
      both green.

Depends on: Slice 3 (admission and Run-store seams) for the fairness/slot-release
proofs.

### Slice 6 — `epic-17-identity-and-registration-closeout` (P1)

Close #313 and the adjacent open defect #1248: bootstrap must mint exactly one
owner and then stay closed, under concurrency and across every entry point.

Scope:

- Re-verify #1248 against current code rather than assuming the landed atomic
  claim registry (`services/username_registry.py`, from #1061) already fixes it:
  prove that open/invitation registration cannot mint duplicate identities for
  one username under concurrent attempts, including case-variant and
  whitespace-variant collisions.
- Cover every registration entry point that can create an account: one-shot setup,
  `/v1/auth/register`, invitation redemption, and OAuth/Entra conversion
  (`services/oauth_login.py`, `services/registration_policy.py`) — each must read
  the same durable policy, and none may reopen registration after restart or
  partial/corrupt initialization.
- Prove public status responses do not leak user existence beyond what setup
  requires, and that the active policy is exposed and documented (already partly
  satisfied by `routes/health.py` `registration_policy` field and SECURITY.md;
  verify rather than restate).
- Prove race-safety of the first-run claim: concurrent first-user attempts yield
  exactly one owner, a failed attempt releases the claim and keeps setup
  retryable.

Acceptance criteria:

- [ ] Concurrent open-mode registration for one username yields exactly one
      account and deterministic refusal for losers (negative tests; #1248 closed
      or its residual re-scoped with evidence).
- [ ] With registration closed (and no valid invitation), an unauthenticated
      stranger cannot register after setup on every shipped entry point, proven
      post-restart and with a corrupted policy record. Registration explicitly
      permitted by the policy (open mode, or a valid invitation while closed)
      continues to work across restart.
- [ ] Invitation tokens are single-use under replay and expiry-enforced, decided
      by one conflict-safe insert.
- [ ] Public responses leak nothing beyond setup necessity (asserted on response
      payloads, not on handler intent).
- [ ] #313 closes with its definition-of-done items demonstrated by executed
      tests.

Depends on: nothing structural; ordered after Slices 1–4 so identity/audit shapes
it asserts are final.

### Slice 7 — `epic-17-exit-evidence-and-hierarchy` (P2)

The epic-level closeout: make the Exit mechanically checkable and reconcile the
hierarchy the epic's own tracking never had.

Scope:

- Assemble a per-child AC-by-AC evidence bundle at an exact candidate SHA for the
  direct and nested owners, distinguishing *executed* from *fixture-only* from
  *UNVERIFIED*; #17's Exit rejects the middle category as sufficient on its own.
- Reconcile native GitHub hierarchy/dependency metadata for #17 (currently empty
  per the API evidence above) and satisfy #6's exit condition that no
  `milestone:M2` issue lacks one unambiguous canonical parent; where the
  connector cannot set it, track the reconciliation explicitly instead of
  leaving checkbox prose as the only record.
- Verify the sibling boundary: P0.10 sandbox isolation stays in #18 and is not
  counted twice here.
- Update SECURITY.md/KNOWN-GAPS.md so shipped claims match code, then rely on
  `scripts/check-security-inventory.py` as the drift gate rather than on prose
  review; refresh `docs/testing/` inventory notes for any suite added by
  Slices 1–6 (`scripts/check-suite-inventory.py`).
- Record any remaining gap as an owned open child; do not close the epic on
  "almost everything is closed".

Acceptance criteria:

- [ ] Every direct/nested owner of #17 has evidence mapped AC-by-AC at an exact
      head, with explicit UNVERIFIED entries where proof is genuinely absent.
- [ ] `scripts/check-security-inventory.py`, `scripts/check-backlog-consistency.py`
      and `scripts/check-suite-inventory.py` all exit 0 with the closeout docs in
      the tree.
- [ ] Native parent/sub-issue metadata reconciled or the gap tracked under the
      existing hierarchy-reconciliation issue — not silently in body text.
- [ ] No `milestone:M2` security leaf is parentless; #18's scope is asserted
      disjoint rather than assumed.
- [ ] Epic #17 closes only when Slices 1–6 report executed production-path
      evidence.

Depends on: Slices 1–6.

## Cross-slice invariants

- **Enforcement must be consumed, not declared.** Every slice's acceptance is
  written as executed evidence; a config key, model field, or strategy comment is
  never sufficient (#847's field removal is the template).
- **One authority.** Canonical `Goal -> Graph -> Run -> NodeRun -> Attempt`, the
  canonical effect path, the canonical permission source, and the durable policy
  stores already named above. No slice may add a competing scheduler, store,
  event authority, or authorization path.
- **Fail closed by structure.** Where a control's state is missing, corrupt, or
  unreadable, the shipped default is denial — registration closed, admission
  refused, trust unvetted, Sentinel deny. Each slice carries a degenerate-path
  test for that, not only the happy path.
- **A skipped test is not evidence.** Slices 2 and 5 in particular must convert
  import-or-skip and configuration-text checks into executed proofs, or say
  plainly which remain UNVERIFIED.
- **Ledgers are not edited casually.** `quality/*.json` ratchets and
  `docs/testing/inventory/` baselines move only through their own gates; floor
  raises need base-revision authorization and therefore two merges.
