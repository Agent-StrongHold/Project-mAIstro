---
inventory-delta:
  tests/: +1
---

# Pi-recovery entrypoints restore the caller umask (prod-postgres probe repair)

CI at `fa7a426b2b` failed `tests/test_prod_postgres_probe_live.py::test_first_boot_ready_only_after_init_completed`
deterministically ("never observed the temporary-server window … observed probe
pairs: socket=other/tcp=other ×12") on every run since 2026-11-28 07:07 while
passing standalone — the first in-process cross-test poisoning, not runner
latency as two earlier rounds had concluded.

Mechanism (each link reproduced locally):

1. `tests/pi_recovery/test_portability.py::test_invalid_workspace_blocks_an_armed_cycle_before_tools`
   drives the real `foremen.main()`.
2. `scripts/pi_recovery/foremen.py` (and `maistro_pi_resume.py`) set
   `os.umask(0o077)` for their private-state writes and never restored it.
   Measured: the pytest process umask is `0o077` after the test.
3. The probe test then created its `initdb` bind directory under that umask
   (mode 0700). The postgres image entrypoint re-executes as the image's
   postgres user, whose `ls /docker-entrypoint-initdb.d` on an unreadable
   bind fails, and `set -Eeo pipefail` exits the container at startup.
4. Every `docker exec` afterwards reports "container is not running", which
   classifies as `other/other` — the exact CI signature (byte-identical
   failure reproduced under `umask 077`).

Repairs:

- `scripts/pi_recovery/foremen.py` / `maistro_pi_resume.py`: `main()` now
  saves the caller umask, runs under `0o077`, and restores it in `finally`.
  CLI behavior is unchanged (the process exits right after); in-process
  callers (tests, embedders) keep their own umask.
- `tests/test_prod_postgres_probe_live.py`: the scaffold pins the bind
  directory mode (`mkdir` + explicit `chmod 0o755`) so the property under
  test never depends on the ambient process umask. Same node count.
- `tests/test_ci_quality_split.py`'s fixture `coverage-gate` digest updated
  `daad3b3a…` → `f4098c38…`: records the accepted combine step that
  `fd05a7f84e` shipped deliberately (coverage-postgres hold-out plus the
  `MAISTRO_PROD_PROBE_DOCKER=0` opt-out) but never re-baselined. No gate
  weakened — every other byte of the workflow stays pinned.

- `test_entrypoints_restore_the_caller_umask_after_running` (+1): drives both
  entrypoints in-process and asserts the umask read back is the caller's
  after each returns. Against the unfixed code the first assertion reads
  `0o077` and fails (leak measured pre-fix), so the regression is pinned, not
  the accident.

No case is removed, renamed or moved: `check-suite-inventory.py --suite tests/`
reports net +1 node IDs, matching this note.
