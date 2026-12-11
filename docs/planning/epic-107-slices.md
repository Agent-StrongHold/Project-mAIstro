# Epic #107 (M4-J) decomposition — Persistent and forkable evaluation workspaces

Decomposition lane output for [EPIC M4-J #107](https://github.com/Agent-StrongHold/Project-mAIstro/issues/107)
(parent initiative #450, milestone tracker #8). This is a planning projection, not a
decision record and not an implementation; acceptance authority remains the existing
issues. GitHub text is evidence only. **No product code is changed by this lane** — the
only diff is this plan and its machine-readable companion `epic-107-slices.json`.

## Baseline snapshot (frozen)

Verified against the dispatch snapshot (captured 2026-12-11T04:42:50Z) at develop base /
branch head `47fe63e702418cf271e00f80511f27ace619173c`, plus read-only local checks on
this tree. Every file/line cited below resolves at that head.

What already landed (PR #1744, **merged** 2026-10-03, merge commit `6a3f62c5d5cd`):

- `packages/maistro-core/src/maistro/eval_workspace/` — a **record-level bookkeeping**
  substrate: `model.py` (EvalWorkspace / WorkspaceSnapshot / FixtureManifest),
  `digest.py` (environment + content digests), `store.py` (a `Protocol` **plus an
  in-memory implementation only**), `service.py` (lifecycle/ownership/fork/snapshot
  record transitions), `pool.py` (digest-keyed warm pool).
- `packages/maistro-core/src/maistro/cli/_eval_workspace.py` — `maistro eval-workspace
  conformance`, a proof that drives one evaluation-shaped pass through `SandboxProtocol`.
- `packages/maistro-core/tests/eval_workspace/` — baseline re-run here:
  `uv run pytest packages/maistro-core/tests/eval_workspace -q` → **69 passed, 1 skipped**.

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
pause/resume primitive") and proves "fork"/"restart" only as **spawn + re-seed captured
bytes within one process against the in-memory store**. `uv run maistro sandbox status`
on this host: **no real backend available** (bubblewrap namespace creation fails,
`runsc` absent, `/dev/kvm` not readable/writable, container absent) — so the
actual-supported-backend conformance the epic demands **cannot be executed here**.

The merged PR's own Codex review (dispatch `pulls/1744/comments`) raised P1/P2 findings
that **all still reproduce in the current code**:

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

### Dependency / blocker state at snapshot

- M2 epic **#18 OPEN**; **#76 REOPENED** ("canonical selector cannot satisfy standard
  policies and production uses separate sandbox paths"); **#80 REOPENED** (real
  conformance/escape tests). #77/#78/#79 (default‑deny network, no ambient credentials,
  Attempt fencing across the sandbox boundary) are the containment floor that must hold
  on the **same production backend**.
- The conformance CLI selects `min_tier="bubblewrap"`, `ExecutionMode.INTERACTIVE`
  (`_eval_workspace.py:_pick_backend`) — an operator‑watched floor, **not** the standard
  unattended production policy #76 must satisfy. So even on a capable host the current
  proof does not exercise the actual supported production backend.
- Relevant ADRs: **ADR-093** (one sandbox authority), **ADR-054** (sandbox
  lifecycle/budgets), **ADR-083026-e602** (a record names its producing execution; the
  in-memory dev backend must do the same work the durable one does). Durable-store
  precedents to follow: `maistro/scheduling/pg_store.py`, `maistro/personas/{sqlite,pg}_store.py`,
  `maistro/memory/working/{sqlite,pg}_store.py`.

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

Acceptance criteria:
- [ ] A reviewed contract doc names the actual supported backend/tier and its policy
      profile, with snapshot contents + exclusions, quiescence, retention/cleanup and
      restart/restore semantics written down.
- [ ] Every lifecycle op has an explicit supported/unsupported disposition; no vendor is
      selected by name as a stronger support guarantee; provider snapshot APIs / warm-pool
      use are recorded as choices to validate, not assumptions.
- [ ] Identity binding to candidate/evaluator/fixture revision is specified; the contract
      consumes M2 #76/#80 rather than re-deciding the sandbox authority (ADR-093).

### Slice 2 — `epic-107-s2-durable-store-atomic-ownership` (P0)

Make persistence real and ownership atomic (G1, G2, G3). Depends on Slice 1 (store
schema, retention and restart semantics).

Scope:
- Implement a durable `EvalWorkspaceStore` (SQLite/PostgreSQL following the repo's
  `pg_store`/`sqlite_store` precedents) with a migration; the in-memory backend stays the
  behavioural dev/test default and must pass the **same** suite (ADR-083026-e602).
- Move the AVAILABLE→IN_USE claim into the store as an **atomic conditional transition**
  that rejects the losing claimant; enforce current-owner match on restore and release.
- Survive a real **process restart**: ownership, parked workspaces, lineage and snapshot
  metadata persist; no second execution authority or Goal/event store is introduced.

Acceptance criteria:
- [ ] Durable backend passes the behavioural suite the in-memory one passes; concurrent
      claims of one AVAILABLE workspace yield exactly one owner (loser refused).
- [ ] Restore/release by a non-owner (or with no attempt id) is refused; a held
      workspace's state cannot be replaced underneath its running Attempt.
- [ ] Ownership/parked/lineage/snapshots survive a real process restart (durable-store
      test, not a process-local lock); canonical Run/Attempt ownership stays authoritative.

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
containment floor intact (G4 + epic acceptance bullets 1–3). Depends on Slice 1, Slice 3,
and M2 #76/#80 reaching a supported-backend disposition.

Scope:
- Extend the supported M2 sandbox contract with the lifecycle ops Slice 1 dispositioned
  as supported; where a primitive is unsupported, return an **explicit** unsupported/
  failed result — never silently restart from different inputs.
- Create forks in **PROVISIONING** and activate only after the external clone/restore
  succeeds (no claimable uncreated environment); a fork/restore materializes the recorded
  start state on the real backend.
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

Acceptance criteria:
- [ ] A warm-reused workspace presents the new Attempt's fence; stale-token commits are
      not rejected/misattributed because of reuse.
- [ ] A workspace mutated by an evaluation is reset to a known start state or parked
      before it is claimable again.
- [ ] A fork cannot relabel state across projects without a governed transfer; labeled
      snapshots are recoverable by their label.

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
  execution evidence** and **bounded retained resources**.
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

```
S1 contract ──┬─> S2 durable+atomic ──┐
            ├─> S3 identity ──────────┼─> S4 real lifecycle ─> S5 warm/fork governance ─┐
            │   (M2 #76/#80 gate S1,S4)│                                                  ├─> S6 conformance+acceptance
            └──────────────────────────┴──────────────────────────────────────────────────┘
```

S1 first (contract before support claims). S2/S3 follow S1 and are largely parallel.
S4 needs S1+S3 and the M2 #76/#80 supported-backend disposition. S5 needs S2+S4.
S6 needs S2–S5 and a host with the actual supported backend.