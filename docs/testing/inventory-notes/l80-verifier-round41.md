---
inventory-delta:
  packages/maistro-core/tests: +2
---

# L80 verifier round 41 — acceptance audit of issue #80 at the develop tip (5d3ce4e6f1); two evidence-backed AC gaps closed (+2 tests)

Head under validation: `5d3ce4e6f1eee425693ba0b1f2bb9a24365d3709` (branch
`auto-80`, exact starting head = develop base per the lane brief; clean tree at
start). The job directory carried **no `check-*.log` files** — the driver ran
no deterministic checks — and the immediately prior job (`48340f9a`) died on a
provider error before doing anything, so every acceptance criterion below was
validated by direct execution in this round.

## Acceptance audit (issue #80, all criteria checked against reachable behavior)

1. **Escape suite covers filesystem / process / namespace / network / device /
   host-socket / credential / privilege.** PASS —
   `packages/maistro-core/tests/sandbox/test_escape_conformance.py` asserts all
   eight classes against the real kernel (host `/etc/passwd` and `/home`
   unreadable, `/proc/1/root` sandboxed, PID-table isolation, `unshare -Ur` /
   `chroot` / `mount` refused, empty `/proc/net/tcp`+`unix`, no block/kvm
   devices, `mknod` refused, `--clearenv` consequence, `CapEff` zeroed,
   `NoNewPrivs=1`), plus
   `test_network_default_deny.py` live probes (no interface but loopback,
   cloud-metadata/private/loopback ranges unreachable, DNS refused).
2. **Network/credential default-deny proven.** PASS — same suites; egress is
   the policy's grant (`build_config` ignores `network=` overrides; bwrap
   `--share-net` only under an explicit reasoned `HOST` grant).
3. **Builder sandbox receives no `.env` / `.git` secrets / unrelated host
   secrets when seeding.** PASS —
   `packages/maistro-bootstrap/tests/test_container_sandbox.py::test_seed_leaves_ambient_credentials_on_the_host`
   runs the real host-side tar and asserts the seed content (`.env`, `*.pem`,
   `.git/config`, `.git/hooks` absent at root and at depth; `.git/HEAD` still
   present for diff); `test_seed_never_materializes_what_a_worktree_symlink_points_at`
   pins the symlink-dereference hazard with a live sentinel;
   `test_container_sandbox_hardening.py` pins the denylist argv.
4. **Untrusted work does not run as container root unless a narrowly justified
   backend contract requires it with equivalent containment demonstrated.**
   **WAS THE GAP — CLOSED THIS ROUND.** The suites asserted capabilities and
   no-new-privs but never identity: nothing proved the Tier-3 workload's uid.
   The Kata backend's root-in-guest contract was documented in source comments
   but its containment flags (`--read-only`,
   `--security-opt=no-new-privileges`, budgets, tmpfs hardening) were not
   pinned anywhere — the repo's own stated principle (bwrap `build_argv`
   docstring: "the security of this backend is almost entirely *which flags
   are passed*") requires the pin. Two tests added (below), Kata side justified
   + pinned, bwrap side measured live (uid/gid == caller, non-root on the CI
   lane's non-root runner).
5. **Writable filesystem scope minimized / read-only by default.** PASS —
   bwrap: `/work`-only writable bind + tmpfs `/tmp` + `--ro-bind` runtime dirs
   (`test_the_only_writable_host_path_is_the_workdir`,
   `test_read_paths_are_mounted_read_only`); Kata: `--read-only` rootfs + only
   `/workspace` and authorized mounts writable (now pinned by the new argv
   test too).
6. **Timeout/kill/cleanup and resource exhaustion covered.** PASS — memory
   hog refused, `dd` capped by `RLIMIT_FSIZE`, busy loop killed by CPU budget,
   output-overflow termination (exit 125), timeout kill with no surviving
   setsid grandchild (whole-host cmdline scan), workdir gone after destroy;
   Kata live lane: timeout/cancellation/overflow all remove the guest.
7. **CI or designated hardware-capable conformance lane runs the suite.**
   PASS in-tree — `ci.yml` `sandbox-conformance` job (real image build,
   fail-closed proof via production `ContainerBuilderSandbox`, rootless
   userns daemon with delegated cgroup v2, non-root uid 65532 image contract,
   memory.max enforcement read back from inside a container) and
   `quality.yml` `coverage (no services)` installs bubblewrap + relaxes the
   AppArmor userns restriction so `packages/maistro-core/tests/sandbox` runs
   against the kernel. Remote CI execution remains unverified from this
   worktree (no GitHub access attempted; recorded in
   SANDBOX-SUPPORT-MATRIX.md as such).
8. **SECURITY.md cites conformance evidence for the real backend.** PASS —
   SECURITY.md limitation #8 cites the escape suite, the builder conformance
   evidence and the sandbox-conformance job;
   `docs/security/SANDBOX-SUPPORT-MATRIX.md` details the backend matrix and
   the historical provenance of the lane.
9. **Conformance instantiates the production backend / adapter, not a
   separate fixture.** PASS — `test_escape_conformance.py` drives the
   production `BubblewrapSandboxBackend`;
   `test_kata_live_conformance.py` goes through production
   `build_selector()` and refuses to substitute; bootstrap tests instantiate
   the production `ContainerBuilderSandbox` with the canonical selector; CI
   runs the real adapter fail-closed proof and the real image contract.

## The reopen regression claim, re-checked at head

The reopened issue describes `ContainerBuilderSandbox` as "Docker-backed ...
unrestricted default networking, no non-root `--user`, no read-only root
filesystem, ... seeds via full repository `docker cp` including `.env`". At
`5d3ce4e6f` every clause is false: the adapter carries no Docker path at all
(`test_container_sandbox_hardening.py::test_the_adapter_never_constructs_a_docker_command`),
the substrate comes from the host-evidenced selector with `BUILDER_AGENT`'s
vm-tier floor and refuses otherwise; the seed is a host-side tar through the
`_SEED_EXCLUDES` denylist; the backends the selector evidences default to
`--network=none`/unshared netns with reasoned grants only. The regression text
is against `develop@74218cf` (2026-08-31 audit), superseded by #1030/#2241 et
al. — recorded here so the reconciliation is traceable.

## Changes this round (the two AC-4 tests)

- `packages/maistro-core/tests/sandbox/test_escape_conformance.py`:
  `test_the_workload_runs_as_the_caller_not_a_fabricated_root` — live,
  `requires_bwrap`: uid/gid inside the sandbox equal the caller's euid/egid,
  and are non-root on a non-root host. Measured against the real kernel
  before writing (uid=1000/gid=1000 == caller, CapEff zeroed, NoNewPrivs=1).
- `packages/maistro-core/tests/sandbox/test_kata_backend.py`:
  `test_kata_launch_pins_the_containment_flags_behind_the_root_contract` —
  flag-level (runs on every host): pins `--read-only`,
  `--security-opt=no-new-privileges`, `--cap-drop=ALL`, `--network=none`,
  tmpfs `/tmp` `noexec,nosuid`, and the memory/cpu/pids/fsize/nproc budgets,
  and pins the *absence* of `--user` as the documented root contract whose
  justification these flags carry.

## Executed validation

- `uv run pytest packages/maistro-core/tests/sandbox/ -q` → **238 passed,
  50 skipped** (50 = live-backend lanes this host cannot evidence under the
  default 128-task budget — the uid carries 312 tasks, so detection honestly
  refuses and the skips are the fail-closed design, verified: `bwrap
  --unshare-all` builds fine under a 512 budget, the same budget
  `ContainerBuilderSandbox` uses).
- `uv run pytest packages/maistro-bootstrap/tests/ -q` → **274 passed,
  5 skipped** (Windows-only + opt-in rootless lane).
- New-test live proof on this kernel via the production backend at the 512
  budget: identity assertion PASS (uid/gid == 1000 == caller, non-root).
- Live default-deny proof on this kernel, same harness: no interface but `lo`;
  cloud-metadata 169.254.169.254 / 10.0.0.1 connect `REFUSED OSError`;
  127.0.0.1 `REFUSED ConnectionRefusedError` (namespace exists, nothing
  listens); DNS `REFUSED gaierror`; `env` inside carries only the shell-set
  `PWD` — exactly the suite's documented contract (`names <= {"GIVEN",
  "PWD"}`), i.e. no inherited host environment.
- `uv run ruff check .` and `uv run ruff format --check .` → clean on the
  changed files; repo-wide `ruff check` clean.
- `python3 scripts/check-suite-inventory.py` → green after this note (+2 on
  `packages/maistro-core/tests`, matching collection exactly; the gate
  reported `DRIFT ... net +2 node IDs` before the note, as designed).
- Inverse-posture check (the pin has teeth): removing `--read-only` from the
  real `build_run_argv` output makes the new Kata assertions raise
  AssertionError; the identity assertions are direct equality against the
  caller, so any future identity fabrication (`--user`-style flag) fails them.

## Residual risks

- The live bwrap/kata lanes still skip on hosts without evidenced tiers under
  the default budgets; CI remains the designated conformance lane (criterion
  7), and hosted CI execution of the lane was not verifiable from this
  worktree.
- `detect_host_capabilities()` refusing the default budget on a shared host is
  honest fail-closed behavior, not a defect; noted so a future "why does the
  suite skip here" question does not read as a regression.
