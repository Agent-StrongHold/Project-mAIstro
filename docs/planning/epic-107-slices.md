# Epic #107 (M4-J) decomposition — Persistent and forkable evaluation workspaces

Decomposition lane output for [EPIC M4-J #107](https://github.com/Agent-StrongHold/Project-mAIstro/issues/107)
(parent initiative #450, milestone tracker #8). This is a planning projection, not a
decision record and not an implementation; acceptance authority remains the existing
issues. GitHub text is evidence only. **No product code is changed by this lane** — the
planning deliverables are this plan and its machine-readable companion
`epic-107-slices.json`. The existing `ATTEMPT-RETRO.md` is retained and updated as
required by the worker instructions; it is not a product or backlog change.

## Baseline snapshot (frozen)

Scope frozen to issue #107 and these existing planning artifacts. Reviewed the supplied
`dispatch-context.json` captured **2026-12-11T09:41:17.661407+00:00**, without GitHub
requests. Exact starting head: `a7ab92afbcfe3bcfe6e46d2cd4002883a904f6ad`;
dispatch develop base: `358e845776ddf85a8a4f6121cc6e39db94fc425f`.
The existing plan is salvaged, not replaced with an epic implementation. Source anchors
below refer to the starting head; subsequent changes in this lane are documentation only.
No `check-*.log` files were supplied in this job directory; validation below was rerun
locally rather than inferred from earlier attempts.

What already landed (PR #1744, **merged** 2026-10-03, merge commit `6a3f62c5d5cd`):

- `packages/maistro-core/src/maistro/eval_workspace/` — a **record-level bookkeeping**
  substrate: `model.py` (EvalWorkspace / WorkspaceSnapshot / FixtureManifest),
  `digest.py` (environment + content digests), `store.py` (a `Protocol` **plus an
  in-memory implementation only**), `service.py` (lifecycle/ownership/fork/snapshot
  record transitions), `pool.py` (digest-keyed warm pool).
- `packages/maistro-core/src/maistro/cli/_eval_workspace.py` — `maistro eval-workspace
  conformance`, a proof that drives one evaluation-shaped pass through `SandboxProtocol`.
- `packages/maistro-core/tests/eval_workspace/` — baseline re-run here:
  `uv run pytest packages/maistro-core/tests/eval_workspace -x -q -rs` → **69 passed,
  1 skipped** (real bubblewrap conformance unavailable on this host).

What the substrate explicitly does **not** do (its own docstrings): it never spawns,
pauses, forks or kills a real environment — "the environment's real lifecycle is the
caller's, driven through `SandboxProtocol`" (`service.py` module docstring). The only
execution lifecycle remains `Goal -> Graph -> Run -> NodeRun -> Attempt`; a retained
environment is provider/workspace state, never a second Run or scheduler.

### Ground-truth gaps verified on this tree (not guessed)

`SandboxProtocol` (`packages/maistro-core/src/maistro/sandbox/protocol.py`) exposes only
`spawn / exec / write_file / read_file / destroy` — **no** environment-level
snapshot/fork/pause/resume/checkpoint primitive. Confirmed by
`uv run maistro eval-workspace conformance --allow-fake`, which reports
`pause-resume-environment-level = unsupported` ("SandboxProtocol defines no environment
pause/resume primitive"). Its fork materializes captured bytes, but its "restart"
check writes the fixed `START_STATE` constant (`_eval_workspace.py:492`), all **within
one process against the in-memory store**; it is not durable process-restart evidence.
`uv run maistro sandbox status` on this host: **no real backend available** (bubblewrap namespace creation fails,
`runsc` absent, `/dev/kvm` not readable/writable, container absent) — so the
actual-supported-backend conformance the epic demands **cannot be executed here**.

The existing plan's G1–G11 gaps were rechecked against source and adjacent tests.
These are source-level observations, not claims of newly reproduced exploits:

| # | Gap | Current evidence (file:line) |
|---|---|---|
| G1 | No durable store; restart loses ownership/parked/lineage/snapshots | `store.py:70` `InMemoryEvalWorkspaceStore` is the only concrete store; no SQLite/PG impl or migration |
| G2 | Claim is read‑check‑write, not atomic AVAILABLE→IN_USE | `service.py:139` `claim_for_attempt`; store has no conditional claim op |
| G3 | Restore does not enforce ownership (rejects only RETIRED; `attempt_id` log‑only) | `service.py:211` `restore` |
| G4 | Fork marks child AVAILABLE before any backing clone exists | `service.py:372` `status=EvalWorkspaceStatus.AVAILABLE` in `_record_fork` |
| G5 | Warm release returns to AVAILABLE without resetting to a known start state | `service.py:169` `release_from_attempt` (`keep_warm=True`) |
| G6 | Warm claim does not rebind the execution fence | `pool.py:34`/`pool.py:52` `claim` → `claim_for_attempt` only |
| G7 | Digest folds the caller's mutable image string, not a resolved immutable identity | `digest.py:108` `"image": image`; CLI default `python:3.12-slim` |
| G8 | Fixture bytes never verified against the declared hash | `model.py:71` `FixtureEntry.content_sha256` is caller‑declared; provisioning checks only duplicate names |
| G9 | `EvalWorkspace` mutable; `environment_digest` editable; store returns the same instance | `model.py:116` `ConfigDict(extra="forbid")` (not frozen), `model.py:121` |
| G10 | Snapshot `label` silently discarded | `service.py:273` `del label` |
| G11 | Fork accepts arbitrary `project_id`; no parent‑scope preservation / governed transfer | `service.py:295`/`328`/`350` |
| G12 | Snapshot records contain no durable payload/provider locator | `model.py:175` `WorkspaceSnapshot` holds digests/provenance; `service.py:279` records a digest only |
| G13 | Outside the package, only the conformance CLI consumes this service/pool | `cli/__init__.py:67` exposes the command; `_eval_workspace.py:551` constructs an in-memory store; source search found no evaluation Run integration |

### Dependency / blocker state at snapshot

- M2 **#18/#76/#80** are the epic's explicit upstream dependencies. The supplied #76
  body/state is **OPEN**, requiring convergence on a real supported unattended backend
  and same-backend conformance. This plan does not infer #80 closure/readiness from the
  older plan's reopened-state claim; its final disposition must be consumed in Slice 1.
  #77/#78/#79 (default-deny network, no ambient credentials, Attempt fencing across the
  sandbox boundary) are the containment floor on the **same production backend**.
- The conformance CLI selects `min_tier="bubblewrap"`, `ExecutionMode.INTERACTIVE`
  (`_eval_workspace.py:_pick_backend`) — an operator‑watched floor, **not** the standard
  unattended production policy #76 must satisfy. So even on a capable host the current
  proof does not establish conformance under the required standard production profile.
- Relevant ADRs: **ADR-093** (one sandbox authority), **ADR-054** (sandbox
  lifecycle/budgets), **ADR-083026-e602** (a record names its producing execution; the
  in-memory dev backend must do the same work the durable one does). Durable-store
  precedents to follow: `maistro/scheduling/pg_store.py`, `maistro/personas/{sqlite,pg}_store.py`,
  `maistro/memory/working/{sqlite,pg}_store.py`.

**ADR reconciliation (implementation gate):** ADR-054 currently specifies ephemeral
sandbox scratch, teardown per task, and defers warm pools to a follow-up ADR. The epic's
retention wording is not authorization to override that accepted decision. Slice 1 must
classify retained provider state versus external durable artifacts, preserve canonical
budgets across restart, and obtain an accepted amendment/follow-up for any departure
before Slices 4/5 enable retained environments or warm reuse. ADR-093's tiers and mode
floors remain unchanged. No new scheduler, Goal/event authority or authorization path is
permitted; project/Workspace scope checks reuse canonical authority.

Ambiguity recorded (proceeding assumption): #107 has **no GitHub sub-issues**
(`sub_issues` empty) and its body names no numeric children; it was reopened by the
closeout audit because "referenced child issues include open items." The epic body's
scope bullets and acceptance evidence are treated as the authoritative decomposition
source; the slices below are a planning projection the supervisor seeds into the
backlog, not new GitHub child links.

## Slice plan (dependency order)

### Slice 1 — `epic-107-s1-backend-lifecycle-contract` (P0)

Settle the backend/profile and lifecycle contract **before** claiming production support
(the epic's explicit pre-implementation requirement and non-goal).

Scope:
- Document the supported M2 backend/tier (consuming #76/#80's disposition, not selecting
  a vendor by name as a stronger guarantee), the snapshot **contents**, the **excluded**
  secrets/host resources, **quiescence** rules, **retention/cleanup**, and
  **restart/restore** semantics.
- Bind environment identity to the exact candidate/evaluator/fixture revision; state how
  the digest is computed from resolved (immutable) identity, not mutable tags.
- Give each lifecycle op (snapshot/fork/pause/resume/restore) an explicit
  **supported / unsupported** disposition on that backend, extending the M2
  #18/#76/#80 `SandboxProtocol` contract rather than inventing a parallel one.
- Name the retained evaluation consumer and its existing canonical Run/NodeRun/Attempt
  binding, durable artifact storage and provider-handle recovery boundary; no CLI-only
  demonstration may stand in for production reachability.
- Reconcile ADR-054's ephemeral-FS/teardown and deferred-warm-pool decisions through
  the existing ADR process before enabling conflicting behavior; retain canonical
  resource limits and cumulative budgets across restarts.

Acceptance criteria:
- [ ] A reviewed contract doc names the actual supported backend/tier and its policy
      profile, with snapshot contents + exclusions, quiescence, retention/cleanup and
      restart/restore semantics written down.
- [ ] Every lifecycle op has an explicit supported/unsupported disposition; no vendor is
      selected by name as a stronger support guarantee; provider snapshot APIs / warm-pool
      use are recorded as choices to validate, not assumptions.
- [ ] Identity binding to candidate/evaluator/fixture revision is specified; the contract
      consumes M2 #76/#80 rather than re-deciding the sandbox authority (ADR-093).
- [ ] ADR-054 compatibility is demonstrated or the required amendment/follow-up is
      accepted before retained environments/warm pools are enabled; no budget reset
      on restore/restart.

### Slice 2 — `epic-107-s2-durable-store-atomic-ownership` (P0)

Make persistence real and ownership atomic (G1, G2, G3, G12). Depends on Slice 1 (store
schema, retention and restart semantics).

Scope:
- Implement a durable `EvalWorkspaceStore` (SQLite/PostgreSQL following the repo's
  `pg_store`/`sqlite_store` precedents) with a migration; the in-memory backend stays the
  behavioural dev/test default and must pass the **same** suite (ADR-083026-e602).
- Move the AVAILABLE→IN_USE claim into the store as an **atomic conditional transition**
  that rejects the losing claimant; enforce current-owner match on restore and release.
- Persist integrity-checked snapshot artifact/provider locators using existing durable
  artifact storage under the approved contract, not digest-only metadata or host scratch.
- Survive a real **process restart**: ownership, parked workspaces, lineage, snapshot
  metadata and recovery locators persist; no second execution authority or Goal/event
  store is introduced.

Acceptance criteria:
- [ ] Durable backend passes the behavioural suite the in-memory one passes; concurrent
      claims of one AVAILABLE workspace yield exactly one owner (loser refused).
- [ ] Restore/release by a non-owner (or with no attempt id) is refused; a held
      workspace's state cannot be replaced underneath its running Attempt.
- [ ] Ownership/parked/lineage/snapshots survive a real process restart (durable-store
      test, not a process-local lock); captured state is retrievable by persisted locator
      and verified against its digest, or restoration explicitly fails. Canonical
      Run/Attempt ownership stays authoritative.

### Slice 3 — `epic-107-s3-environment-identity-integrity` (P0)

Make the environment digest trustworthy (G7, G8, G9). Depends on Slice 1 (identity
binding); largely independent of Slice 2.

Scope:
- Freeze `environment_digest` post-provision (immutable field or write-door rejection of
  any change relative to the stored value); stop exposing mutable stored instances.
- Resolve mutable image tags to an **immutable** image digest before hashing (or refuse
  mutable tags); a republished tag must not silently keep the same environment identity.
- Verify fixture **bytes** against the declared hash before activation (compute from
  supplied content, or require the fixture-loading layer to verify every entry).

Acceptance criteria:
- [ ] A provisioned workspace's digest cannot be edited; the pool/`start_states_match`
      cannot be fooled by mutating identity on a stored record.
- [ ] Two provisions of a republished mutable tag do not compare as the same environment
      (resolved immutable identity, or an explicit refusal).
- [ ] Fixture bytes that diverge from the declaration are refused before activation; a
      matched pair cannot be faked by a self-declared fixture hash.

### Slice 4 — `epic-107-s4-real-environment-lifecycle` (P0)

Deliver real snapshot/fork/pause/resume/restore on the actual supported backend, with the
containment floor intact (G4 + epic acceptance bullets 1–3). Depends on Slices 1–3
(including durable ownership) and M2 #76/#80 reaching a supported-backend disposition.
The ADR-054 reconciliation from Slice 1 is a hard gate.

Scope:
- Extend the supported M2 sandbox contract with the lifecycle ops Slice 1 dispositioned
  as supported; where a primitive is unsupported, return an **explicit** unsupported/
  failed result — never silently restart from different inputs.
- Create forks in **PROVISIONING** and activate only after the external clone/restore
  succeeds (no claimable uncreated environment); a fork/restore materializes the recorded
  start state on the real backend.
- Wire the retained evaluation consumer identified in Slice 1 to this lifecycle via
  existing canonical Attempt/lease/fence ownership and selector policy (G13), with
  recovery for failures between provider operations and record activation. Do not add
  another scheduler or authorization route.
- Hold the containment floor across snapshot/fork: no ambient host credentials copied, no
  widening of Workspace/principal access, writable roots, network policy or execution-mode
  isolation floor (#77/#78/#79 on the same backend).

Acceptance criteria:
- [ ] Two branches restore/fork from one recorded environment/fixture digest and begin
      with identical declared inputs on the real backend; writes in one branch alter
      neither the other nor the source snapshot.
- [ ] Pause/resume and process restart preserve the declared state or return an explicit
      unsupported/failed result; a forked record is not claimable until its sandbox exists.
- [ ] Snapshot/fork cannot copy ambient host credentials or widen access, writable roots,
      network policy or the isolation floor (escape/containment tests on the same backend).
- [ ] A canonical evaluation Run reaches provision/claim/fork/restore through the selected
      production backend; provider failure cannot leave an AVAILABLE phantom environment.

### Slice 5 — `epic-107-s5-warm-pool-and-fork-governance` (P1)

Make warm reuse and fork lineage safe (G5, G6, G10, G11). Depends on Slice 2 (atomic
claim/fence) and Slice 4 (real clone/reset). Warm pools remain "where justified," not
mandatory without measurement.

Scope:
- **Rebind the execution fence** on a warm claim (or restart the sandbox) so attempt B
  never presents attempt A's fencing token (#79 fencing across the boundary).
- **Reset to a recorded start state** (or park dirty by default) before a released
  workspace returns to AVAILABLE; a dirty workspace is never served as a clean start.
- Preserve the parent **project scope** on fork (derive from parent, or an explicit
  governed transfer path mirroring the canonical Run path's `validate_child_scope`).
- Persist snapshot **labels** as non-digest metadata (or remove the parameter) instead of
  silently discarding them.
- Measure cold-versus-warm cost under the approved contract; if reuse is unjustified,
  disable it explicitly and preserve fresh/parked behavior instead of mandating a pool.

Acceptance criteria:
- [ ] A warm-reused workspace presents the new Attempt's fence; stale-token commits are
      rejected after lease loss/reassignment, while valid new-owner writes succeed
      and are attributed to the new canonical Attempt.
- [ ] A workspace mutated by an evaluation is reset to a known start state or parked
      before it is claimable again.
- [ ] A fork cannot relabel state across projects without a governed transfer; labeled
      snapshots are recoverable by their label (or the label parameter is removed).
- [ ] Measured cold/warm evidence justifies enabling reuse under ADR-054's accepted
      disposition, or reuse is explicitly disabled; neither path weakens containment.

### Slice 6 — `epic-107-s6-conformance-and-acceptance-evidence` (P0)

Prove the epic on the actual supported backend and discharge its acceptance at one exact
head. Depends on Slices 2–5. **Blocked on this host** (no real backend; see baseline) and
on M2 #76/#80 — record that honestly rather than passing on the fake.

Scope:
- Run the conformance proof on the **actual supported production backend** (not fake, not
  bubblewrap-interactive-only) with a **durable** store, real source/environment/
  candidate/evaluator identities and **measured** snapshot/restore cost; the fake backend
  proves protocol shape only and is labeled as such.
- Prove cancellation, lease loss, provider failure and cleanup leave **truthful canonical
  execution evidence** and **bounded retained resources**, exercising the retained
  production evaluation entry point rather than only the conformance CLI. Verify
  orphan cleanup, retention expiry and interrupted activation recovery on the backend.
- Discharge every #107 acceptance box with exact-head commands/results; empty KNOWN-GAPS,
  skipped backends and unmerged PRs are not closure evidence.

Acceptance criteria:
- [ ] Conformance runs on the named supported backend with measured snapshot/restore cost
      and real identities; a fake run is explicitly shape-only, never counted as proof.
- [ ] Cancellation/lease-loss/provider-failure/cleanup evidence is truthful and retained
      resources are bounded (cleanup verified, no non-terminal leak).
- [ ] All #107 acceptance boxes dischargeable at one exact head; no second execution
      lifecycle, scheduler, Goal/event store or authorization path introduced.

## Explicitly out of scope (per epic)

- Provider-specific orchestration as a **new authority**; the canonical
  `Goal -> Graph -> Run -> NodeRun -> Attempt` model and ADR-093 sandbox authority stay
  authoritative.
- **Mandatory warm pools without measurement** — warm reuse is justified by measured
  cold-vs-warm cost, not assumed.
- **Relaxing M2 containment** to make persistence work — network default-deny, credential
  isolation, fencing and the isolation floor are not weakened.
- Selecting a vendor or a stronger support guarantee **by name**; provider snapshot APIs
  and warm-pool mechanisms are revalidated before implementation, not copied blindly.

## Dependency summary

| Slice | Prerequisites |
|---|---|
| S1 contract | M2 #18/#76/#80 disposition; ADR-054 compatibility or accepted amendment |
| S2 durable + atomic | S1 |
| S3 identity | S1 (parallel with S2) |
| S4 real lifecycle | S1 + S2 + S3; approved backend and ADR-054 disposition |
| S5 warm/fork governance | S2 + S4; measurement before enabling warm reuse |
| S6 conformance + acceptance | S2–S5; host with the actual supported backend |

## Epic acceptance coverage (future implementation, not proven by this plan)

| #107 requirement | Slice acceptance / required evidence |
|---|---|
| Pre-implementation backend/lifecycle contract | S1: reviewed contract and ADR disposition |
| Identical-start branches, isolated writes | S3 + S4: verified inputs and same-backend branch/source isolation |
| Pause/resume and process restart, or explicit unsupported/failure | S2 + S4: durable subprocess restart and backend lifecycle checks |
| No credentials/access/roots/network/floor widening | S4 + S5: negative containment/scope tests under canonical authority |
| Cancellation, lease loss, provider failure, bounded cleanup | S2 + S5 + S6: stale-fence rejection and non-skipped failure/cleanup evidence |
| Actual-backend proof, identities and measured costs | S6: exact-head supported-profile conformance; fake is shape-only |

## Validation of this decomposition

- `uv sync --locked --extra dev`: succeeded.
- `uv run pytest packages/maistro-core/tests/eval_workspace -x -q -rs`: 69 passed,
  1 skipped (`test_conformance_cli.py:267`, host cannot build bubblewrap).
- `uv run maistro eval-workspace conformance --allow-fake`: passed, explicitly
  **SHAPE ONLY**; environment-level pause/resume **unsupported**.
- `uv run maistro sandbox status`: no backend available; actual-backend acceptance
  remains **UNVERIFIED**, an implementation prerequisite, not a decomposition blocker.
- `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run python scripts/check-backlog-consistency.py`: passed (existing ruff
  invalid-noqa warnings; no gate changes).
- No test files/counts changed, so no inventory-delta note is required. Existing tests
  cover records/fake faults, not durable process restart or production containment.
- Inline `uv run python` assertions passed: six JSON items, exact `{slug,title,p}`
  keys, unique kebab slugs, short titles, allowed priorities, ordered Markdown parity,
  and per-slice scope/acceptance. Merge-base diff scope is exactly the two planning
  documents plus the mandatory existing retrospective; no product/test/ledger/backlog
  edits. The supplied develop base is not an ancestor of this lane, so scope uses the
  verified merge base `47fe63e702418cf271e00f80511f27ace619173c`, not a direct two-tree
  comparison that would misattribute other lanes' planning documents.