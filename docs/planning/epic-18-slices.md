# Epic #18 — Real unattended isolation and sandbox conformance

Planning-only decomposition of M2-B; not an implementation, new ADR, epic closure,
or integration approval. The companion JSON is the slice-seeding projection.

## Frozen scope and evidence

- Synced develop base: `321354779fd11d8005736791e01a99f598c11ed2` (starting head
  `f4927b6028866caba57a7f2dbda920d73c87eed5`, originally branched from `47fe63e702418cf271e00f80511f27ace619173c`;
  zero product-code delta between `47fe63e702` and `321354779f`, only sibling
  `docs/planning/epic-*-slices.{md,json}` and `ATTEMPT-RETRO.md`).
- Source: supplied `dispatch-context.json`, captured 2026-12-11T16:38:29Z.
  No live GitHub queries or mutations; linked PRs are historical evidence, not proof.
- One item: epic #18 and its body-listed children #76, #77, #78, #79, #80, #81,
  #811, #1197, #1198. The native sub-issue summary says zero; the explicit body list
  determines this decomposition. No unrelated issues are added to scope.
- Snapshot states: #76 and #80 open; #77, #78, #79, #81, #811, #1197, #1198 closed.
  Closed status does not discharge acceptance on the eventual integration tree.
- Prior decomposition commit `f4927b6028` produced the initial 7-slice plan;
  subsequent attempts failed on provider quota/model-retirement errors before making
  any commit. This pass merges `origin/develop` (`321354779f`) and independently
  re-verifies every source anchor, ADR, child issue, and local check rather than
  carrying prior claims forward unverified.
- No `check-*.log` files were present in the supplied job directory. The supplied
  prior result records `checks: []`; earlier verification claims are not assumed.

## Architectural constraints

Accepted ADR-093 and SPEC-190 govern the boundary. Preserve the canonical
`Goal -> Graph -> Run -> NodeRun -> Attempt` execution model. The sandbox is a
physical execution substrate, not another scheduler, Run/Goal store, event authority,
credential broker or authorization path. The canonical Run store owns leases/fences
(ADR-081626-f383); the substrate only consumes them.

ADR-093 requires strongest-available selection, hardware VM for untrusted code,
and a minimum user-space-kernel floor for autonomous execution. Interactive Tier 3
use is explicitly supervised; unknown modes use the autonomous floor. A mode floor
never lowers a stricter workload policy. Do not relabel bubblewrap/shared-kernel
containers as VM, permit raw-subprocess fallback, or share the host Docker socket
with a candidate. Historical issue references to a Docker backend are satisfied by
an equivalent canonical adapter or explicit retirement, not a second sandbox API.

## Current-tree observations (source inspection, not live certification)

The reopening audit is historical, not a description to copy blindly:

- `packages/maistro-core/src/maistro/sandbox/wiring.py:58` now registers Kata
  at VM tier; `selector.py:105` builds policy config and preserves `max_processes`.
  `protocol.py:116` rejects `SandboxConfig.network=True`. Reuse these fixes.
- `packages/maistro-core/src/maistro/sandbox/backends/kata.py:150` launches the
  canonical VM with network policy, read-only root, dropped capabilities and
  resource limits. Its configuration/file/exec lifecycle must be proved on real
  Kata, not inferred from argv assertions.
- `packages/maistro-core/src/maistro/tools/sandbox/canonical.py:87` is the
  command/file facade; Builders'
  `packages/maistro-bootstrap/src/maistro_bootstrap/builders/container_sandbox.py:155,:164`
  defaults to `BUILDER_AGENT` and enters through `build_selector()`. Evolve
  `packages/maistro-evolve/src/maistro_evolve/benchmarks/sandbox_exec.py:248` and RSI
  `packages/maistro-rsi/src/maistro_rsi/sandbox/microvm.py:21` already consume the
  canonical facade. A legacy class name alone is not bypass evidence.
- `packages/maistro-core/tests/sandbox/test_single_authority.py:48` scans source
  constructors/imports/CLI patterns with explicit exemptions. This is useful
  regression coverage, not proof of all dynamically loaded runtime dependencies
  or the complete Workspace/Agent/Turing execution path.
- `packages/maistro-core/tests/sandbox/test_kata_live_conformance.py:26` explicitly
  skips absent VM capability. Bubblewrap escape coverage and mocked Kata tests
  must not count as executed VM acceptance. Server SIGTERM orphan cleanup also
  has a capability skip (`packages/maistro-server/tests/test_sigterm_shutdown.py:408`).

The slices below retain existing behavior and seek missing integration evidence;
they do not presume every historical finding still needs a code fix.

## Executed planning validation

- `uv sync --locked --extra dev`: passed; created the worktree-local environment.
- `uv run pytest packages/maistro-core/tests/sandbox -x -q -ra`: **238 passed,
  50 skipped**. All 10 selected-Kata live cases skipped because `/dev/kvm exists
  but is not readable/writable by this process`; bubblewrap cases also skipped
  for unavailable namespace construction (including `Resource temporarily unavailable`).
  This proves baseline unit/regression behavior only, **not** VM conformance or
  production epic acceptance. No hardware/configuration changes were attempted.
- `uv run --extra bootstrap pytest` on
  `packages/maistro-bootstrap/tests/test_agent_loop_run_tests_args.py`,
  `test_container_sandbox_hardening.py`, `test_container_sandbox_output_bound.py`
  and `test_sandbox_preflight.py` with `-x -q -ra`: **60 passed**. These are
  parser/adapter/helper/preflight regression results, not live Builder containment.
- `uv run ruff check .`: passed (`All checks passed!`); `uv run ruff format --check .`:
  passed, 7,935 files already formatted.
- `uv run python scripts/check-convergence-matrix.py`: passed, 52 subsystems,
  1,611 production modules, 75 unreachable attributed.
- `uv run python scripts/check-reachability.py`: passed, 1,611 modules,
  75 unreachable. This census does not certify dynamic dependency closure.
- `uv run python scripts/check-suite-inventory.py`: passed, all 21 suites match,
  40,977 unique test identities, zero duplicate evidence. No inventory note is
  needed because this decomposition adds/removes no tests.
- `uv run python scripts/check-doc-links.py`: passed, 3,981 markdown files scanned,
  0 broken relative links. `scripts/check-adr-index.py` and
  `scripts/check-backlog-consistency.py` (167 items): both passed.
- Executed inline `uv run python` schema/content validation: seven JSON objects,
  exactly `slug/title/p`, unique kebab slugs and valid priorities; Markdown ordered
  headings/priorities match JSON; each slice has owner mapping, dependencies, scope,
  acceptance and evidence; all nine children covered; every cited file:line anchor
  was re-read on the synced tree.

## Slices (dependency order)

Each slug and priority matches the JSON exactly. Existing closed children are
regression obligations, not requests to reopen them or duplicate their implementation.
Where behavior already holds, the slice delivers executed evidence and gap closure.
Future test additions require an `inventory-delta:` note under
`docs/testing/inventory-notes/`; no tests or inventory counts change in this lane.

### 1. `epic-18-supported-backend-policy` — P0

**Owner mapping:** #76. **Depends on:** none within this decomposition.

**Scope:** Establish the exact retained Kata deployment profile through canonical
`detect -> build_selector -> select -> build_config -> spawn`. Reuse current Kata,
mode floors and policy clamping; do not add another backend unless evidence demands
it. Reconcile advisory probe configuration with final execution configuration,
including callers that modify config after detection. Keep detected-only gVisor and
operator-wired launcher support explicitly distinct from shipped host-selectable Kata.

**Acceptance:**
- All four epic-named policies (`UNTRUSTED_CODE`, `BENCHMARK_EVAL`, `TRUSTED_TOOL`,
  `BROWSER_AUTOMATION`) plus `BUILDER_AGENT` have explicit supported/unsupported
  dispositions. Each declared-supported policy selects and launches real work on
  the named profile; unsupported hosts refuse without downgrade/fake fallback.
- Non-default memory/time/CPU/file/process requests, especially `max_processes`,
  traverse the complete caller/probe/selector/config/backend path. Each is preserved,
  explicitly policy-normalized or rejected, never silently reset. Do not invent a
  resource ceiling without the governing architectural decision.
- Strongest-available ordering and autonomous/unknown-mode floors remain enforced;
  stricter untrusted-code VM policies cannot be weakened by selecting interactive mode.
- Egress has one authority. The current `SandboxConfig.network=True` rejection and
  compatibility overrides cannot silently grant network access; all retained knobs
  have documented effective or mechanically rejected behavior.

**Evidence to extend:** core sandbox `test_selector.py`, `test_real_backend.py`,
`test_kata_backend.py`, `test_launcher_vm_backend.py`, and
`test_kata_live_conformance.py::test_supported_policy_launches_real_work`.

### 2. `epic-18-consumer-convergence` — P0

**Owner mapping:** #76; consumers of #18. **Depends on:** 1.

**Scope:** Trace shipped entry points for Workspace/Agent, Builders, Evolve/RSI and
Turing to the canonical substrate. Preserve the existing MCP/Builder/RSI/Evolve
adapters rather than rebuilding them. Trace the remaining Hive
`packages/hive-conductor/backend/services/hyperlight_executor.py` surface, which still defines its own
backend detection/dispatch (`:114`, `:174`) and subprocess helper (`:432`): if reachable
from supported code execution, adapt it under the canonical authority; otherwise
explicitly retire/disposition it with caller evidence. Source existence alone does
not prove current product reachability. Turing likewise needs an actual entry-point
trace, not a claim inferred from absent constructor names.

**Acceptance:**
- Every supported consumer's startup, dispatch, fallback, restart and teardown uses
  the same `SandboxProtocol`/selector policy authority; independent Docker/process/
  microVM paths are adapted or retired with behavior mapped to retained tests.
- Runtime dependency proof accounts for eager `importlib` loads and subprocess
  `-m` targets, while preserving import-order guarantees and canonical
  `StaleExecutionFence` class identity (`test_import_layering.py`, `test_import_cycles.py`).
- Convergence CI rejects seeded direct constructions, aliases, CLI launches and
  dynamic import/exec targets outside the backend boundary, including product trees
  not under `packages/*/src`. Existing `test_single_authority.py` scans only those
  `src` trees (`:62–66`); a green scan is not complete Workspace adoption evidence.
- No product-private selector, weaker fallback, alternate execution authority,
  authorization route or undispositioned reachable bypass remains.

**Evidence to extend:** `test_single_authority.py`, core tools
`test_canonical_sandbox.py`, bootstrap `test_container_sandbox_hardening.py`, RSI
`test_canonical_convergence_wiring.py`, and real caller-path tests for the retained
Workspace/Agent/Turing entry points. Use existing reachability/convergence gates,
not a parallel authority or ledger exemption.

### 3. `epic-18-network-credentials-test-tools` — P0

**Owner mapping:** #77, #78, #811; consumes existing credential and containment
owners referenced by those issues. **Depends on:** 1, 2.

**Scope:** Carry default-deny network, scoped secret handling and constrained
Builder test argv across the selected production boundary. Reuse the egress grant,
environment sanitation, host-side seed filter and parsed pytest allowlist already
present (`builders/agent_loop.py:177`, dispatch at `:370`). Do not use an unrestricted
shell/command path to bypass the safe-tool restriction.

**Acceptance:**
- A command inside the real unattended Builder environment cannot reach external,
  internal, DNS, host loopback, link-local or private-network destinations under
  default policy. Recovery/restart does not widen policy; supervised exceptions are
  separately declared. Test isolated guest loopback according to its stated contract,
  without confusing it with access to host loopback services.
- Allowed egress is explicit, scoped and auditable through existing policy/Binding;
  unsupported scoped grants fail closed, never become unrestricted host networking.
- Host/provider secrets are not inherited or discoverable through env/files/processes;
  cross-Workspace/Project sentinel secrets remain isolated. Any permitted credential
  uses the existing capability/broker path, minimal scope/lifetime and log redaction;
  candidate code cannot widen either network or credential grants.
- Seeded Builder work excludes `.env`, unrelated host secrets and unsafe `.git`
  material. Current seed logic retains HEAD/index/objects for diff parity
  (`container_sandbox.py:70–72`); reconcile #80's literal no-`.git` criterion explicitly:
  either remove all metadata and preserve diff via a host-owned mechanism or obtain
  owner-reviewed reclassification. Do not silently count partial filtering as no-`.git`.
- Parsed argv rejects `-p`, `-c`, config/plugin loading, import-path mutation and
  equivalent extension-loading forms before any executor call; selection/verbosity
  parity remains tested. Run those constrained calls on the retained backend, not
  only a recording fake. Test/helper environment cannot reopen the rejected route.

**Evidence to extend:** core `test_network_default_deny.py`,
`test_credential_boundary.py`; bootstrap `test_agent_loop_run_tests_args.py`,
`test_container_sandbox.py`, `test_container_sandbox_hardening.py`; selected-VM and
actual-Builder adversarial tests added to slice 6's lane.

### 4. `epic-18-output-filesystem-boundaries` — P0

**Owner mapping:** #1197, #1198. **Depends on:** 1, 2.

**Scope:** Preserve `capture.py`, protocol output metadata and `paths.py` descriptor-
relative primitives; prove every retained backend/adapter uses them correctly.
Explicitly include read-only mounts (`kata.py:198`), workspace binds, writable grants,
permission widening and host-side sync-back in the host-boundary review.

**Acceptance:**
- Host-owned stdout/stderr ceilings, retained byte counts, per-stream truncation and
  overflow termination are truthful through consumer results/audit. Simultaneous
  excessive stdout/stderr, multibyte output, infinite output, timeout and cancellation
  cannot cause unbounded host buffering or wedge cleanup. Candidate input cannot
  raise the host ceiling; lifecycle commands are bounded too.
- Readable/writable roots are positively host-authorized; reject arbitrary absolute
  mounts, `/`, home, repo secrets, host sockets, traversal and platform edge cases.
  Valid scratch/workspace grants work. A string blocklist alone is insufficient.
- Symlink resolution rules cannot widen allowed roots; mount validation through final
  use and host read/write/chmod operations resist symlink-swap/TOCTOU attacks.
  Concurrent exec/transfer/destroy ownership and serialization are documented and tested.
- Execute the same boundaries against the selected production VM, including malicious
  mount requests, read-only secret exposure, outside symlinks and concurrent swaps;
  mocked launch argv and helper-only tests do not discharge live conformance.

**Evidence to extend:** `test_capture.py`, `test_host_path_boundary.py`,
`test_kata_backend.py`, bootstrap `test_container_sandbox_output_bound.py`, plus
selected-VM boundary cases in slice 6.

### 5. `epic-18-attempt-fenced-publication` — P0

**Owner mapping:** #79 (consumes #45's canonical fencing contract). **Depends on:** 1, 2.

**Scope:** Prove Attempt identity/epoch/token propagation on actual production
execution and every mutable publication boundary. Respect ADR-081626-f383 and
ADR-082426-e3ff: canonical stores issue/enforce leases; worker-authored writes and
acceptance require current authority. Domain-authored transitions are not casually
redefined as worker writes. The sandbox must not mint replacement leases.

**Acceptance:**
- Only the minimal current Attempt fence enters the guest; token/identity is not
  leaked into public logs/events or unrelated Workspaces.
- Mutable result writes, branch promotion, artifacts, sync-back and accepted outcomes
  validate current authority at their actual commit boundary, not just at spawn.
- Delayed/stuck workers completing after retry/recovery, forged/missing tokens,
  mismatched epoch and supersession races cannot publish over the current Attempt;
  a current worker still succeeds. Test a takeover between validation and publication.
- `sandbox/commit.py:14–16` explicitly says check-before-publish is not atomic. Its
  helper passing unit tests is not proof of stale external-side-effect prevention;
  resolve that race via the existing authoritative publication/store mechanism or
  document a blocking architectural dependency, never a sandbox-local lease store.
- Demonstrate behavior through the selected backend and real publisher, retaining
  backend-independent canonical error identity and fencing semantics.

**Evidence to extend:** `test_fence_across_boundary.py`, runs
`test_execution_fencing.py` / `test_spine_conformance.py`, plus production publisher
integration tests and selected-VM delayed-worker tests.

### 6. `epic-18-live-conformance-lifecycle` — P0

**Owner mapping:** #80 and #76 lifecycle/retirement parity. **Depends on:** 1–5.

**Scope:** Make one exact-revision conformance record for the same backend/profile
and configuration selected by production. Extend existing live Kata coverage; keep
unit/fake/bubblewrap tests labeled as narrower evidence. Designate a hardware-capable
CI lane that actually exercises the supported VM profile and actual Builder adapter.

**Acceptance:**
- Execute filesystem, process, namespace/kernel boundary, device/host socket,
  privilege, network, credential, resource exhaustion, output overflow, mount/path
  and stale-worker tests appropriate to the VM backend. Demonstrate non-root work,
  or explicitly justify guest-root necessity and equivalent containment for #80;
  dropped-capability argv alone is not a justification. Rootfs is read-only with
  only explicitly authorized scratch/workspace writes.
- Exercise successful lifecycle, spawn failure, kill, timeout, cancellation,
  simultaneous operations, idempotent destroy and detached descendants. Check both
  host process and guest/VM resources: killing the transport client is insufficient.
  Async/threaded startup is safe; no unsafe `preexec_fn` reliability regression.
- Run server `test_sigterm_shutdown.py`'s real sandbox orphan-cleanup and stop/restart
  path **without skipping**. Map each still-relevant retired implementation/test
  guarantee to an executed canonical replacement; unchanged test counts prove nothing.
- Artifact names exact git revision, runtime/image versions, required host profile,
  commands and pass/fail/skip counts. A required supported-profile lane fails if
  missing capability would skip its acceptance cases. Ordinary unsupported-host
  skips remain explicit but count as no conformance evidence.
- SECURITY.md cites this same backend evidence, not a separate hardened fixture.

**Evidence to extend:** core `test_kata_live_conformance.py` plus broader escape
cases currently in `test_escape_conformance.py`; bootstrap actual-Builder conformance;
server `test_sigterm_shutdown.py`. `.github/workflows/ci.yml:811` currently has a
Builder fail-closed/rootless-container lane: neither that nor a green quality job
with skipped VM tests substitutes for required VM/Builder acceptance.

### 7. `epic-18-deployment-closeout` — P1

**Owner mapping:** #81 and epic #18 reconciliation. **Depends on:** 1–6.

**Scope:** Align installer, compose/deployment, health/status and security/support
docs with the profile proved in slice 6. Reconcile actual drift rather than repeating
historic claims: `platform_detect.py:145–171` still describes only bubblewrap as
shipped and no Tier-1 backend, and `SECURITY.md:430` says no Tier-1/2 backend ships,
while canonical wiring and the support matrix name Kata. The matrix's
`BUILDER_AGENT` row (`docs/security/SANDBOX-SUPPORT-MATRIX.md:53`) also needs an
unambiguous supported-on-Kata/otherwise-refused disposition.

**Acceptance:**
- Clean-machine install and restart prove supported profile readiness and a real
  workload; required runtime/image/`setpriv`/KVM/device permissions are checked when
  selected, absent requirements give actionable refusal, and inventory hints never
  masquerade as launch capability. Unsupported profiles do not fall back silently.
- Remove/fix nonexistent service names; docs, installer, compose and health checks
  agree with runtime. No supported unattended profile depends on an ambient host
  Docker socket unless explicitly accepted; no candidate ever receives it. Distinguish
  operator-controlled Kata transport from exposing the daemon to untrusted work.
- One evidence table maps every epic exit criterion and all nine children to exact-
  revision executed evidence or an explicit owner-reviewed reclassification/blocker.
  #76/#77/#78/#79/#80/#81/#811/#1197/#1198 must be closed or explicitly reclassified
  before the owner can close #18. Snapshot closure, PR association and this plan
  alone authorize neither closure nor integration.
- Relevant reachability/convergence checks reject new bypasses; dead/duplicate knobs
  are removed, authoritative or rejected. No quality-ledger/grant edits are used to
  hide a reachable path. Owner reviews the final acceptance record.

**Evidence to extend:** bootstrap `test_sandbox_preflight.py`, canonical
`maistro sandbox status`, clean-machine deployment smoke test, support-matrix/security
consistency checks and slice 6's exact-profile conformance artifact.

## Coverage and handoff

| Epic requirement | Responsible slices |
|---|---|
| One real supported backend; satisfiable policy dispositions | 1, 6, 7 |
| Workspace/Agent/RSI/Turing/Builders adoption; no bypasses | 2, 6 |
| #77 network, #78 credentials on the same backend | 3, 6 |
| #79 canonical Attempt fencing | 5, 6 |
| #80 escape/conformance and lifecycle | 6 |
| #1197 bounded truthful output | 4, 6 |
| #1198 host roots and symlink/TOCTOU boundaries | 4, 6 |
| #811 parsed test/helper/plugin argv restriction | 3, 6 |
| #81 deployment/preflight supply | 7 |
| One network/config authority; no dead knobs | 1, 2, 7 |
| Convergence/reachability CI rejects direct sandbox authority | 2, 7 |
| Nine-child closure/reclassification reconciliation | 7 |

Execution order: **1 -> 2 -> {3, 4, 5} -> 6 -> 7**. Slices 3–5 may proceed in
separate worktrees after 2, but must integrate before the common conformance run.
External credential/lease prerequisites referenced by #78/#79 are consumed, not
reimplemented; RSI fitness containment remains with its existing M5 owner.

This lane validates the decomposition/schema and baseline regressions only. Live VM,
real Builder isolation, publication races and clean-machine install acceptance remain
**UNVERIFIED here** and are explicit implementation-slice exit requirements, not
reasons to call this planning artifact proof that the epic is complete.
