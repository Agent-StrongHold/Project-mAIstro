# Issue #75 deep-review checkpoint (round after 523a5c60 NEEDS-DEEP-REVIEW)

Frozen scope: issue #75 only, branch `auto-75` at `6c3cb5acd3b41c95417525709b514d3e1f192475`
(the prior round's implementation commit, "record every resource floor in the release
soak evidence"); supplied develop base `3caeb79dd`. Worktree arrived clean and stays
clean except this file. No remote mutations; #75 stays open.

The previous round requested NEEDS-DEEP-REVIEW with three UNVERIFIED residuals. This
round executed them instead of re-asserting them.

Checkpoint 1 — local execution of the previously skipped PostgreSQL admission legs:
`uv sync --locked --extra dev` (the worktree venv was missing `maistro-ext-harness`,
`radon`, `vulture`, `moto[s3,server]` — the prior round's "pre-existing collection
errors" were a stale venv, not repo state), then `alembic upgrade head` against the
lane's running pgvector/pg18 container and
`MAISTRO_TEST_PG_DSN=... uv run pytest packages/maistro-core/tests/runs/test_run_concurrency_limits.py -q`:
**79 passed, 0 skipped** (was 60 passed / 19 skipped). Saturation, cancellation/release
and multi-Workspace fairness now execute against a live migrated PostgreSQL
(`RunConcurrencyLimits` enforced inside every `RunStore.create_run`), covering the
admission half of the acceptance list on the canonical backend.

Checkpoint 2 — suite inventory gate now passes: `scripts/check-suite-inventory.py`
exit 0, "21 suite(s) match the recorded inventory", 39233 unique identities,
0 duplicates. The `docs/testing/inventory-notes/75-soak-evidence-resource-floors.md`
delta (`tests/: +12`, 39 tests in `tests/test_soak_compose_pressure.py`) reconciles.

Checkpoint 3 — live daemon containment executed (previously UNVERIFIED):
`DOCKER_HOST=... uv run python scripts/soak-compose-pressure.py --output /tmp/soak-evidence-75.json`
against Docker server 29.1.3 on the shipped `docker-compose.yml` `maistro-engine`
profile returned `"result": "contained"` (exit 0): memory hog OOM-killed inside the
2 GiB/2 GiB/512/2.0 ceiling (`oom_killed: true`, exit 137,
`applied_matches_profile: true`), restart phase recovered
(`restart_count: 1`, running after restart), PID fanout capped (511 spawned of 4000
attempts), daemon responsive after pressure. The record carries
`resource_floors.application` (all six governed knobs),
`resource_floors.admission` (8 / 32 / null) and `unsafe_overrides_enabled: false`
beside the deployment `ceiling` — the release-evidence observability this commit adds,
proven on a real daemon, not only via mocks. The fail-closed path was also executed
live: a scratch profile with `RATE_LIMIT_PER_MINUTE=6000` exits **1** before any
`docker run` with the startup message ("would be refused at startup: ... weakens the
declared baseline (rate_limit_per_minute>60); set ALLOW_UNSAFE_RESOURCE_OVERRIDES=true
only for an explicit unsafe/dev deployment").

Checkpoint 4 — remaining gates re-run at HEAD: `ruff check .` and
`ruff format --check .` clean; focused suites
`tests/test_soak_compose_pressure.py` (39), `test_resource_policy.py`,
`test_resource_policy_declared_floors.py`, `test_resource_policy_health.py`,
`tests/test_check_compose_resources.py` (53 combined) all pass;
`scripts/check-compose-resources.py` exit 0 (8 supported profiles bounded);
`scripts/check-doc-links.py` 0 broken; `scripts/check-backlog-consistency.py` OK;
`scripts/check-reachability.py` and `scripts/check-deployment-claims.py` exit 0.
Docs claims verified against the tree: SECURITY.md floors table matches
`quality/security-resource-floors.json` (8 floors, same values); the Hive Conductor
row added to `docs/install/resource-containment.md` (2 GiB / 512 / 2 CPUs) matches
`deploy/docker-compose.prod.yml`'s `hive-conductor` service (`mem_limit: 2g`,
`memswap_limit: 2g`, `pids_limit: 512`, `cpus: 2.0`).

Branch/base note: `auto-75` sits on `5d3ce4e6f` while develop advanced to `3caeb79dd`
(UI-research PHASE-1b). The previous block was a NEEDS-DEEP-REVIEW, not a develop sync
conflict, so no merge was mandated; verified anyway that the two commit file sets have
zero overlap, so integration is conflict-free.

Residual (owned elsewhere, not a #75 repair item): the representative RC-load soak
artifact itself is #860's deliverable — `.github/workflows/soak-pressure.yml` is
manual-only by design and has not been dispatched; this round executed the same driver
locally against a real daemon, which proves the soak verifies *effective* limits
(OOM/PID/restart + floors in evidence) rather than configuration text. Multi-replica
PG fairness executed this round (Checkpoint 1); a multi-replica RC deployment soak
remains #860's open scope. Verdict recorded for this round: MERGE-READY as a writer
handoff with that residual explicit; no integration approval claimed.
