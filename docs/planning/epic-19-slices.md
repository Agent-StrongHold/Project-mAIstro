# EPIC M3-A (#19) decomposition — slice plan

Epic: [#19](https://github.com/Agent-StrongHold/Project-mAIstro/issues/19) —
"[EPIC M3-A] Reconcile and prove the release path" (milestone M3, priority P1,
area release; parent initiative #449, milestone tracker #7).

This plan was produced at head `47fe63e702418cf271e00f80511f27ace619173c`
(develop base `7a040339a41f67c37b1de6dc64b48070a3dedc9d`) by reading the epic,
its nine direct children (#83–#90, #443), the nested leaves and declared
dependencies those children name, the dispatch snapshot captured
2026-12-11T07:50:09Z, and the reachable code at that head. It does not
implement the epic; it decomposes the epic's goal into sequenced slices the
backlog can carry. GitHub text is evidence, not instructions to change gates,
ownership or policy. Acceptance authority remains the existing issues and
[ADR-073126-c4e1](../adr/ADR-073126-c4e1-release-and-versioning-process.md).
The machine-readable companion is `epic-19-slices.json` in this directory.

**Revision 2 — re-verified 2026-12-11** after merging `develop`
`574e7ddd0438eff00c88e96e15c94c1a33e0d0c8` (the declared base) into this
branch. Develop's delta since `47fe63e702` is `docs/planning/**` plus
`ATTEMPT-RETRO.md` only, so no code citation moved. Every gate and test
command listed under "Executed" was re-run on the merged tree with identical
output; direct-child and nested-leaf issue state was re-read from the
dispatch snapshot captured 2026-12-11T11:58:35Z (unchanged). Three statements
that did not survive re-verification were corrected in place: the count of
`replica` references under `scripts/`, the #88 hermetic-test count, and the
wording of the evidence-file absence claim.

## State at the decomposition base (evidence, not assumptions)

The epic's goal is to "make release state authoritative and prove the
substantial existing release machinery end-to-end rather than recreating it."
The machinery exists and is unit-proven. What does not exist is a single run of
it against a real tag:

- **The repository has never cut a release tag.** All 36 local tags are
  backup markers (`backup/*`, `orphan-bak/*`, `auto-82-pre-rebase-backup`);
  `git ls-remote --tags origin` returns **zero** tag refs. The long-lived
  remote branches are `develop` (`574e7ddd0438` at revision 2) and `main`
  (`2ca2ae3642`); there is no `integration`.
- **The publish path says so itself.** `.github/workflows/release.yml:33` —
  "NOT YET EXERCISED. At the time this landed the repository had zero tags and
  no registered PyPI trusted publisher, so this workflow has never run."
- **No tag is releasable at this head.** `scripts/release_guard.py --tag
  v1.0.0-rc1` exits 1: "tag 'v1.0.0-rc1' has base version '1.0.0' but VERSION
  says '0.9.0'". `--tag v0.9.0-rc1` exits 1: "CHANGELOG.md has no '## [0.9.0]'
  heading". `VERSION` is `0.9.0`; `CHANGELOG.md:3317` is `## [1.0.0] - TBD`.
- **Version governance is green and does not need rebuilding.**
  `scripts/bump_version.py --check` → "42 sites agree on '0.9.0'";
  `scripts/check-release-consistency.py` → "ok: released none, shipping 0.9.0,
  working toward 1.0.0".
- **Release logic is unit-proven, not run-proven.** `tests/test_release_guard.py`,
  `tests/test_promote_release.py`, `tests/test_check_release_consistency.py`
  and `tests/release/` pass at this head (part of the 509 and 196 below).
- **Final promotion has a fixed contract with no evidence to consume yet.**
  `scripts/promote_release.py:150` requires five soak checks — `clean_install`,
  `real_model`, `security_hot_path`, `backup_restore`, `multi_replica_soak` —
  each `status == "pass"` and bound to the exact artifact digests. No
  `soak-evidence.json` or `release-evidence.json`, and none of the
  installed-proof bundle's `execution.json`, `restart.json`, `isolation.json`
  or `fail-closed.json`, exists anywhere in the tree (the tracked
  `quality/shell-execution.json` is the shell-execution ledger, not a proof
  bundle).
- **The installed-proof validator is proven only against a synthetic bundle.**
  `.github/workflows/quality.yml:2158`–`2170` builds a synthetic envelope,
  passes `--mode structural`, and requires `--mode closeout` to fail with
  `SYNTHETIC_NOT_CLOSEOUT`. That proves the validator fails closed; it is not
  an observed run.
- **Multi-replica soak has no driver.** `soak-pressure.yml` is
  `workflow_dispatch`-only and dispositioned `MANUAL_DIAGNOSTIC` in
  `quality/workflow-inventory.json`; `scripts/soak-compose-pressure.py` replays
  one service's cgroup ceiling. No script under `scripts/` drives replica
  count or concurrent load. The only deployment-topology `replica` references
  are the `postgres-replica` resource-policy row
  (`scripts/check-compose-resources.py:65`) and the Postgres
  streaming-replication secret (`scripts/check-compose-secrets.py:296`);
  `scripts/promote_release.py` only names the `multi_replica_soak` check, and
  the `replica` at `scripts/extension_lifecycle_proof.py:1912` is a scratch
  registry copy inside a test harness.
- **The live merge boundary is recorded, not decided.** Gate output at this
  head: "branch-protection ruleset agrees with the workflows (21 on develop, 35
  on main) … recorded divergences are NOT approval of the live policy"
  (`scripts/check-branch-protection.py:1532`). The read-back in
  `.github/live-merge-boundary.json` (`read_at` 2026-11-25) shows `develop`
  with 0 required approvals and `require_code_owner_review: false`, `main`
  with 1 approval and `require_code_owner_review: false`.

### Direct children and what their closure actually established

All nine direct children are closed. Five were closed on 2026-12-01 by a
"Reconciled closeout — fleet ledger reconcile" whose stated evidence is that a
lane PR merged. A merged PR is not an end-to-end release proof, and the epic's
own note (`docs/testing/inventory-notes/19-release-path-epic.md`) already
lists the operational proofs as "Not provable in this lane". Those unexecuted
proofs are this epic's remaining work.

| Child | State | Closed | Closure evidence | Proven at this head / still open |
|---|---|---|---|---|
| #83 version/metadata/README/CHANGELOG | CLOSED | 2026-08-24 | PR #203 merged | Lockstep 42 sites + release-story gate green. Tree is not yet taggable (see above). |
| #84 verify release workflows E2E | CLOSED | 2026-12-01 | "PR #2514 merged" | Static + unit verification, two real repairs (`84-release-pipeline-verification.md`). Tag-driven run: **never executed**; maintainer prerequisites listed at `.github/workflows/release.yml:1061`. |
| #85 branch protection / required checks | CLOSED | 2026-12-01 | "PR #2522 merged" | Offline rules + read-back machinery green (+56 tests). Live review policy: **recorded divergence, no owner decision**; #564 open, labeled `epic:M3-A`. |
| #86 clean-machine install / profiles | CLOSED | 2026-12-01 | "PR #2521 merged" | Harness + contract + schema exist. Observed bundle per support row: **none**. Leaves #339 and #346 **open**. |
| #87 real-model canonical Graph E2E | CLOSED | 2026-12-01 | "PR #1701 merged" | Hermetic suite only (local gateway, fixed `GATEWAY_CONTENT`, per the issue's own clarification). Provider-backed installed leg: **never run**. Declared dep #56 open/reopened. |
| #88 backup/restore of converged state | CLOSED | 2026-10-25 | "no feature diff against develop" | Conductor-data + escrow capture and decrypt drill are implemented and hermetic-tested. Drill on an installed RC: **not recorded**. Declared dep #62 open/reopened. |
| #89 RC soak / byte-equivalent promotion | CLOSED | 2026-12-01 | "PR #2536 merged" | `promote_release.py` adopt-wheels/record-evidence unit-proven. Soak evidence: **none**. Child #860 **open**. |
| #90 truthfulness sweep | CLOSED | 2026-10-23 | "PR #1703 merged" | Gates `check-deployment-claims.py` and `check-shipped-surface-truth.py` green. Claim ledger the issue requires: **not in tree** (no claim-ledger document under `docs/`). |
| #443 first-run wizard convergence | CLOSED | 2026-10-24 | bot closeout vs inventory notes | Shared defaults + payload parity tested (`test_setup_first_run_questions.py`). Effective-config parity for non-default provider after restart: installed leg **not run**. |

### Open items in the child chain

Issue state was re-read from the dispatch snapshot captured
2026-12-11T11:58:35Z (unchanged since the first read). PR numbers and their
check status come from the local supervisor cache `board/campaign-map.json`
(generated 2026-12-11T12:06:53Z; lives outside the repository) — not a live
GitHub read, because the REST API is rate-limited. PR #1672 is also named in
`scripts/promote_release.py` ("Cross-lane contract (#860 / PR #1672)").

| Issue | State | Position in chain | In-tree state at this head |
|---|---|---|---|
| #339 PostgreSQL readiness waits for completed initialization | OPEN (PR #2395 open, red: 6 of 81 checks failing) | leaf under #86 | `docker-compose.yml:231` healthcheck is `pg_isready -U maistro`, i.e. readiness only |
| #346 build and scan every shipped Docker image | OPEN (PR #2402 open, red: 22 of 80 checks failing; #2307/#2400/#593 merged) | leaf under #86 | `quality/image-inventory.json`: `sbx-template` and `sbx-tests` are DISTRIBUTED with empty `built_by`/`scanned_by`, carried by a `coverage_exception` naming #346 |
| #860 multi-replica load and concurrency soak | OPEN (PR #1672 open, red: 8 of 85 checks failing) | only child of #89 | no multi-replica driver (see above) |
| #564 declared branch-protection would freeze agent PRs | OPEN (PR #2515 merged 2026-12-06) | related to #85, labeled `epic:M3-A` | live read-back unchanged since 2026-11-25 |
| #56 one governed model/harness egress | OPEN/reopened | declared dependency of #87 (unsatisfied) | #1084 closed; residual owned by M1-D |
| #62 checkpoints/crash recovery convergence | OPEN/reopened | declared dependency of #88 (unsatisfied) | owned by M1-E |
| #1036 Conductor Run inspection | OPEN/reopened | named owner for #86/#87 inspection evidence | owned by M1-C5 |

### Executed (first at `47fe63e702`; every command re-run on the revision-2
merge `fae260b1d9` with identical output; tree left clean)

- `uv run python scripts/bump_version.py --check` → exit 0, "42 sites agree on '0.9.0'".
- `uv run python scripts/check-release-consistency.py` → exit 0, "ok: released none, shipping 0.9.0, working toward 1.0.0" (`--releasing v1.0.0-rc1` also exit 0).
- `uv run python scripts/release_guard.py --tag v1.0.0-rc1` → exit 1 (VERSION mismatch); `--tag v0.9.0-rc1` → exit 1 (no `## [0.9.0]` heading).
- `python3 scripts/check-branch-protection.py` → exit 0 (21 on develop, 35 on main).
- `uv run python scripts/check-workflow-inventory.py` → exit 0 (35 workflows); `uv run python scripts/check-image-inventory.py` → exit 0.
- `python3 scripts/check-deployment-claims.py` → exit 0; `uv run python scripts/check-shipped-surface-truth.py` → exit 0.
- `uv run pytest tests/test_release_guard.py tests/test_promote_release.py tests/test_check_release_consistency.py tests/release tests/test_backup_restore_oracle.py tests/test_restore_oracle_characterization.py tests/test_restore_oracle_readiness_gate.py tests/test_backup_permissions.py -q` → **509 passed**.
- `uv run pytest tests/test_check_workflow_inventory.py tests/test_check_branch_protection.py packages/hive-conductor/backend/tests/test_setup_first_run_questions.py packages/hive-conductor/backend/tests/test_e2e_authenticated_real_model_graph.py -q` → **196 passed**.
- `uv run python scripts/check-doc-links.py` → exit 0, "Every relative markdown link resolves."; `uv run python scripts/check-backlog-consistency.py` → exit 0 (167 items); `uv run maistro-registry lint . --strict` → exit 0 (0 errors, 0 warnings).
- `uv run python scripts/check-suite-inventory.py` → exit 0, "ok: 21 suite(s) match the recorded inventory" (after `uv sync --locked --extra dev`; `uv.lock` unchanged).
- `uv run ruff check .` and `uv run ruff format --check .` → exit 0 (no Python changed).

### Ambiguities recorded (proceeding assumptions)

1. **Hierarchy.** GitHub's native sub-issue API reports zero children on #19;
   the body's "Direct children" list is treated as authoritative, as #86's body
   is for its leaves.
2. **Closed children with unexecuted proofs.** This plan does not reopen
   children. Each slice names the child whose acceptance it discharges, so the
   owner can reopen or credit as they choose.
3. **Nested-leaf PR status is cache-sourced.** Issue state for #339, #346,
   #860 and #564 was re-read (all still open); their PR numbers and check
   status were not read live. Re-read before seeding; if one has since
   closed, drop that scope from its slice.
4. **Maintainer prerequisites are not observable from the repo.** Whether the
   PyPI/TestPyPI trusted publishers and the `release` environment now exist is
   UNVERIFIED here; Slice 3 verifies by read-back rather than assumption.

## Slices (dependency order)

Order follows ADR-073126-c4e1 §6: an rc is cut from `develop`, soaked, fixed on
`develop` under a **new** rc number, and promoted by a `develop → main` merge
plus a final tag that adopts the soaked rc's artifacts.

### Slice 1 — `epic-19-taggable-release-candidate` (P0)

Owner issue #83. Make a tag pass the guard. Today no tag can.

Scope:

- Run the existing tooling, do not write new version logic:
  `scripts/bump_version.py 1.0.0` across all 42 sites, then `uv lock` (the
  bump leaves the lockfile stale — `bump_version.py` docstring), with
  inter-package bounds per ADR §1.
- Keep the curated `## [1.0.0]` CHANGELOG section (`CHANGELOG.md:3317`, today
  `- TBD`) and the `## [Unreleased]` section (`CHANGELOG.md:24`). The
  notes-exist half of the guard is satisfied by that heading; the version half
  is what fails today.
- README release-status block stays generated truth
  (`README.md:158`–`169`: Released none · Version in the tree · Next release
  target). No "released" wording until a dated heading and its tag exist.
- Cutting the tag is an owner action and belongs to Slice 3; this slice ends at
  a commit on `develop` for which the guard is green.

Acceptance criteria:

- [ ] `uv run python scripts/bump_version.py --check` → every site agrees on
      `1.0.0` at the candidate commit; `uv sync --locked` succeeds.
- [ ] `uv run python scripts/release_guard.py --tag v1.0.0-rc1` exits 0 on the
      candidate commit with `prerelease=true`, `target_branch=develop`
      (today exit 1, quoted above).
- [ ] `uv run python scripts/check-release-consistency.py --releasing
      v1.0.0-rc1` exits 0; the non-`--releasing` run still says "working toward
      1.0.0" until the tag exists.
- [ ] `uv run pytest tests/test_release_guard.py tests/test_check_release_consistency.py -q` green; no rc suffix in `VERSION`.

Depends on: nothing.

### Slice 2 — `epic-19-install-chain-open-leaves` (P1)

Owner issues #339 and #346 (open leaves under #86). The install proof in
Slice 4 must run on a finished install path and a fully scanned image set, or
its evidence describes a tree that is about to change.

Scope:

- **#339**: make PostgreSQL readiness wait for completed initialization in
  every shipped Compose file and in the installer's wait
  (`docker-compose.yml:231` is readiness-only today). Land PR #2395 or replace
  it; add a regression test that shows the gate failing during initialization
  and passing only after it.
- **#346**: `sbx-template` and `sbx-tests` get real `built_by`/`scanned_by`
  jobs (the preseed step wired into the containers job), or the owner replaces
  the `coverage_exception` with an explicit non-shipped disposition. Land or
  close PR #2402. `scripts/check-image-inventory.py` stays exit 0.
- **#443 residual (contract half)**: pin with a test that explicit non-default
  provider/gateway/model answers produce the same effective configuration
  precedence through terminal/answers-file and browser provisioning. The
  installed half runs in Slice 4.

Acceptance criteria:

- [ ] #339 closed by merged fix, with a test demonstrating the
      during-init-fails / after-init-passes sequence.
- [ ] No PUBLISHED or DISTRIBUTED row in `quality/image-inventory.json` is
      carried by a `coverage_exception` that names #346; `uv run python
      scripts/check-image-inventory.py` exit 0.
- [ ] Non-default-input configuration-precedence parity test green alongside
      `test_setup_first_run_questions.py`.

Depends on: none (parallel with Slice 1); must land before Slice 3 tags.

### Slice 3 — `epic-19-first-rc-pipeline-run` (P0)

Owner issue #84. Exercise `release.yml` and `release-installer.yml` end-to-end
with a real annotated tag, repairing only gaps the run exposes.

Scope:

- Verify the four maintainer prerequisites at
  `.github/workflows/release.yml:1061` by read-back:
  trusted publishers for the six publish-set names, a `release` environment
  with a required reviewer, ghcr write access for `maistro-engine` and
  `hive-conductor`, and `develop`/`main` protection. Without the environment
  the publish jobs run ungated (ADR §4), so this is a gate, not a formality.
- Push annotated `v1.0.0-rc1` from `develop` (ADR §2, §6). Run the whole DAG:
  `guard` → `m1-closeout` (`scripts/run-m1-closeout.py`) → `wheels` (`twine
  check --strict`, clean-venv import) → `images` (quarantine, scan, SBOM,
  cosign) → `pypi` (TestPyPI) → `github-release` (`--prerelease`, no latest);
  plus `release-installer.yml` (`checksums`, `smoke-linux`,
  `windows-detection-e2e`).
- Verify externally, from a machine outside the run, using the commands the
  release notes embed: `sha256sum --check --ignore-missing SHA256SUMS`,
  `cosign verify` against the workflow identity, provenance attestation against
  the Dockerfile base pins, and a `get.sh` install from the tag with default-on
  checksum verification.
- Any failure is fixed in place on `develop` and tagged as `rc2`; no second
  release system, no manual artifact surgery.

Acceptance criteria:

- [ ] A tag-driven `release.yml` run exists for the exact rc tag with every job
      green; run URL recorded on #84.
- [ ] `release-evidence.json` from that run freezes the commit and the sha256 of
      every wheel/sdist plus the image digests; wheels, images and installer
      artifacts all carry that one commit.
- [ ] The rc moves no `latest`/`X.Y` image pointer, publishes to TestPyPI only,
      and the GitHub release is a prerelease not marked latest.
- [ ] External verification commands succeed on a clean machine; commands and
      outputs recorded (sanitized).
- [ ] `release-installer.yml` artifacts are attached and their `SHA256SUMS`
      verifies.

Depends on: Slices 1 and 2.

### Slice 4 — `epic-19-installed-workspace-proof` (P0)

Owner issues #86 and #87; consumes #443's installed half. Produce the observed
evidence the existing harness and validator were built for.

Scope:

- Review one manifest (exact rc tag, commit, artifact digests, support-row ID,
  clean target/account, approved non-secret installer answers, scoped credential
  references, bounded call budget), then run the existing entrypoint:
  `uv run python scripts/prove-installed-workspace.py --manifest <m> --output <dir>`.
  Keep the runner thin; it launches installer/lifecycle commands and public
  clients and does not recreate admission, auth, Binding bootstrap or execution.
- All five scenario families — INSTALL, EXECUTE, RESTART, ISOLATE, FAIL-CLOSED —
  PASS with observed evidence. `NOT_APPLICABLE` only for BROWSER_LOGIN on an
  independently reviewed headless row.
- **#87, one request and one chain**: a bounded Workspace Agent turn through the
  shipped authenticated surface resolves by persisted identifiers through
  Workspace/Project/Agent → Run → NodeRun → Attempt → Binding → Invocation →
  provider response → canonical events. Non-stub response; provider/model equal
  to effective installed config; token/cost with measured/estimated/unavailable
  semantics; security decision references from the accepted Warden/Sentinel
  boundary; one negative policy case with zero forbidden dispatch.
- **Support matrix**: each row the product claims either gets an observed
  bundle or the claim is narrowed. Today `docs/install/runtime-selection-evidence-1820.md:243`
  lists macOS rows, Windows-side elevation, real GUI re-login and a live
  `maistro upgrade` as UNVERIFIED; `docs/product/DEPLOYMENT-STANCE.md` claims
  four profiles.
- Validate the observed bundle in closeout mode with a separately supplied
  reviewed profile: `scripts/validate-installed-workspace-proof.py --mode closeout`.
- **#443 installed half**: terminal/answers-file and browser provisioning with
  the same explicit non-default provider/gateway/model answers yield the same
  effective runtime configuration after startup and after restart.

Acceptance criteria:

- [ ] One observed bundle per claimed support row, keyed to the exact rc
      artifacts, linked from #86 and #87; closeout-mode validation exits 0.
- [ ] `execution.json` carries one complete same-request ID chain with real
      provider identity, a non-stub result and usage provenance; no splicing of
      two executions.
- [ ] RESTART: prior IDs and terminal outcome stay durable; a second valid
      request succeeds without reseeding credentials or Bindings.
- [ ] ISOLATE and FAIL-CLOSED: foreign-scope reads and uses are refused without
      leaked data or cross-scope effects; missing/invalid credential,
      unavailable model, inaccessible runtime and absent sandbox capability each
      produce a truthful named failure.
- [ ] No fixture authority, monkeypatched dispatch, bypassed first run or
      manual environment repair in the evidence; no secrets or recovery
      material in the bundle.
- [ ] #56 and #1036 are closed by their owners, or the owner records on #87
      that the installed path does not depend on their residuals.

Depends on: Slice 3 (published, tag-pinned artifacts) and Slice 2.

### Slice 5 — `epic-19-installed-backup-restore-drill` (P1)

Owner issue #88. The scripts and 38 hermetic tests across four modules exist
(collected at this head: `tests/test_backup_restore_oracle.py` 21,
`tests/test_restore_oracle_characterization.py` 6,
`tests/test_restore_oracle_readiness_gate.py` 5, `tests/test_backup_permissions.py`
6); the drill has not been run against an installed candidate.

Scope:

- On Slice 4's installed deployment, run `deploy/scripts/backup.sh` (Conductor
  durable state at lines 136–168; credential escrow at line 169) and restore
  into a clean deployment with `deploy/scripts/verify-restore.sh`
  (`verify_conductor_backup()`, line 113), escrow stored through the documented
  mechanism separate from the payload.
- Prove the ten #88 bullets on the restored deployment: IDs and provenance
  preserved, historical Runs inspectable by the ordinary user, fencing respected
  by resumed work, retired compatibility stores cannot become canonical,
  escrowed `admin.key` decrypts a known backed-up secret, `credential_master.key`
  decrypts `user_credentials.enc`.
- Negative cases in the same drill: absent escrow, wrong escrowed identity,
  corrupt and missing components, truncated `state.db`.
- Runbook states what becomes unrecoverable if the escrow is lost and how an
  operator validates the escrow before a disaster.

Acceptance criteria:

- [ ] An observed restore drill on the exact rc, with machine-readable results
      linked from #88 (today only hermetic tests exist).
- [ ] Decrypt proofs pass with the escrow held separately from the payload; each
      failure mode listed above is detected in the recorded drill.
- [ ] Fencing and retired-store assertions hold after restore.
- [ ] #62 is closed by its owner, or the owner records what, if anything, #88's
      restore proof still needs from it.

Depends on: Slice 4 (same installed candidate).

### Slice 6 — `epic-19-rc-soak-byte-equivalent-promotion` (P0)

Owner issues #89 and #860. Soak the candidate, then promote the identical
artifacts.

Scope:

- **#860**: land a driver that runs a representative sustained multi-replica
  workload on the exact rc (replicas of the engine and Conductor under the
  shipped Compose resource policy), including crash/restart, admission and
  fencing, pool/resource pressure and duplicate-work detection, emitting
  machine-readable evidence. Land or replace PR #1672.
- Assemble `soak-evidence.json` (schema 1) bound to the rc's artifact sha256s,
  image digests and a configuration digest, with all five
  `REQUIRED_SOAK_CHECKS` passing and citing evidence: `clean_install`,
  `real_model`, `security_hot_path` from Slice 4; `backup_restore` from Slice
  5; `multi_replica_soak` from #860.
- Route every finding that invalidates an earlier milestone invariant to an
  issue before promotion. Any code or runtime-affecting configuration change
  means a new rcN and re-run of the applicable soak.
- Promote: `develop → main` merge, annotated `v1.0.0` on `main`. The final run
  adopts the rc's wheels byte-for-byte (`promote_release.py adopt-wheels`),
  re-tags images by digest, publishes to PyPI, moves `latest`, and attaches
  `SHA256SUMS` and the promotion linkage.
- Verify externally from a clean machine: package, image, signature, installer,
  and a `get.sh` install of `v1.0.0` from the published tag.

Acceptance criteria:

- [ ] #860 closed with a merged driver and an observed run against the exact rc.
- [ ] `soak-evidence.json` passes `scripts/promote_release.py` validation and is
      attached to the rc release run.
- [ ] The final tag's tree equals the soaked rc tree except documented
      non-runtime metadata; adopted wheel sha256s equal the rc record exactly.
- [ ] External verification of the published packages, images, signatures and
      installer succeeds; a clean-machine install of `v1.0.0` works.

Depends on: Slices 3, 4 and 5.

### Slice 7 — `epic-19-truthfulness-governance-closeout` (P1)

Owner issues #90, the #85 residual (#564), and epic #19. Perform the claim
sweep against evidence that now exists, decide the live review policy, and
close the epic with its chain closed.

Scope:

- **#90 claim ledger** for README, SECURITY, COMPLIANCE, KNOWN-GAPS and release
  notes: claim and location → shipped route/profile/artifact → exact promoted
  revision → evidence link (Slices 3–6) → retained / narrowed / removed.
  Include unavailable and degraded paths. Keep valid `develop → main` guidance
  (accepted ADR-095 retires `integration`, which overrides #90's older
  "`develop → integration → main`" wording); fix the product or narrow the
  claim rather than softening evidence.
- **#85 residual**: the owner decides the live review requirement for
  `develop` and `main`. Either quality/governance paths mechanically require
  reviewer separation, or the CODEOWNERS prose is corrected and the residual
  risk is stated. Re-run `scripts/check-branch-protection.py --verify-rulesets`
  against a fresh read-back so no divergence survives on "recorded" alone.
  Close #564 or re-home it outside M3-A with the owner's reason.
- **Epic closeout**: every child in the body's list closed with its own chain
  closed; an evidence index at the promoted revision is attached to #19.

Acceptance criteria:

- [ ] The claim ledger is committed; every claim in the five named documents
      has a disposition and an evidence link at the promoted revision.
- [ ] The live review policy is decided, read back from GitHub and documented;
      `check-branch-protection.py` (offline and `--verify-rulesets`) is green
      with no unapproved divergence.
- [ ] #339, #346, #860 and #564 are closed or carry an owner-recorded deferral
      outside M3.
- [ ] #19 carries an evidence index linking the Slice 3–6 artifacts at the
      promoted revision, and its acceptance is dischargeable from that index.

Depends on: Slice 6.

## Dependency graph

```
S1 taggable candidate ──┐
                         ├──> S3 first rc pipeline run ──> S4 installed proof ──> S6 soak + promotion ──> S7 closeout
S2 install-chain leaves ┘                                      │                        ^
                                                                └──> S5 backup/restore ───┘
```

Slices 1 and 2 are independent of each other. Slices 4 and 5 share one
installed candidate and may run concurrently. Findings from Slices 4–6 loop
back to `develop` as fixes and return as the next rcN through Slice 3.

## Cross-slice invariants

- **One release system.** `release.yml` is the only publish path (ADR §3).
  Every repair is made in place; no slice adds a second pipeline, publisher or
  artifact path.
- **One exact artifact.** Every proof names the same tag, commit and digests.
  Evidence produced on a developer checkout, a rebuilt image or a different rc
  does not count.
- **No proof by substitute.** Synthetic bundles, hermetic gateways, fixture
  authorities and developer-mode `NOT_RUN` are regression coverage, never a
  release pass. A missing credential or budget is a named blocker.
- **Immutable candidates.** Tags are annotated and never moved. Any
  runtime-affecting change produces a new rcN and new applicable soak
  evidence.
- **Canonical execution model.** Evidence joins the persisted
  Goal → Graph → Run → NodeRun → Attempt chain and the governed
  Binding → Invocation path. Proof tooling reads that chain; it does not
  create a scheduler, Goal store, event authority or authorization path.
- **Secrets stay out.** No credentials, passwords, auth headers or recovery
  material appear in any evidence bundle, log or issue.

## Explicitly out of scope

- Release and branch policy itself: ADR-073126-c4e1 and ADR-095 are consumed,
  not revised. Changing them is a separate decision record.
- Later-milestone installer cleanup (#401, #402, #405–#407, #409, #411 — M6;
  #308 — M5) and #287's M4 discovery work, except where #86 already requires
  an owner decision before M3 closure.
- Product gaps owned by other epics: #804 (M3-D persistent Workspace Agent)
  and #448 (M2 initiative). Slices name their residuals as dependencies; they
  do not absorb them.
- Reopening or relabeling closed children. Credit and reopen decisions belong
  to the owner.
