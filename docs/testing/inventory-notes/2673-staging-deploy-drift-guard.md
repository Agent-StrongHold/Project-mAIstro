---
inventory-delta:
  tests/: +37
  packages/maistro-server/tests: +5
---

# 2673 staging deploy tree drift guard

Issue #2673 ([FLEET-TOOLING][M3] staging deploy tree drifted 110 commits
behind develop) at head `3d5b2d5af1f092369d92e49889a31545d1369f2b` (base
identical). The staging UAT stack was built from a dated side worktree
(`wt/staging-webui-20261128` @ `14acce617c`); nothing detected the drift, so
UAT ran against a tree without the Workspace route. The change lands the
committed fix plus the tests that hold it to its contract.

## Production changes

- `packages/maistro-server/src/maistro_server/api/health.py` — public
  `GET /health/version` build-provenance endpoint (#2673 AC-3): reports
  `{service, version, build_sha}` from the `MAISTRO_BUILD_SHA` deploy stamp;
  an unstamped process reports `"unknown"` (honest absence, #367).
- `docker-compose.yml` — the engine service carries
  `MAISTRO_BUILD_SHA=${MAISTRO_BUILD_SHA:-}` so every composition (fleet,
  installer, staging) inherits the provenance plumbing through the staging
  compose's `extends`.
- `deploy/staging/docker-compose.staging.yml` (new) — the staging stack under
  the ratified vocabulary (project `maistro-staging`, engine
  service/image/container `maistro-server`, #2673 AC-4); every service
  `extends` the trunk compose so staging forks nothing it must not own.
- `deploy/staging/staging-deploy.sh` (new) — converges the pinned build
  context (`fleet-deploy-tree` default) to `origin/develop`'s tip, stamps the
  built head into `MAISTRO_BUILD_SHA`, and smoke-tests that `/health/version`
  echoes it before recording the deploy (#2673 AC-1/AC-3). Refuses dirty
  trees (never auto-stashes) and trees from another repository; a behind tip
  converges loudly, `--require-current` refuses, `--allow-drift` pins where
  the tree is and stamps that head.
- `deploy/staging/staging-drift-check.sh` (new) — alerts past configurable
  commit-count / age thresholds (`STAGING_MAX_DRIFT_COMMITS` default 10,
  `STAGING_MAX_DRIFT_AGE_SECS` default 86400), on a recorded deploy that is
  not the context HEAD, and on a live `/health/version` build_sha that is not
  the context HEAD (#2673 AC-2).
- `deploy/staging/README.md` (new) — the operational contract.
- `docs/product/2549-evidence-inventory-3d5b2d5af1.md` (new) — #2549's
  evidence inventory re-verified and re-labelled with the tip commit
  (#2673 AC-5).
- `packages/maistro-server/src/maistro_server/api/health.py` (repair,
  salvage round) — `/health/version`'s decorator carries `# noqa: V103`:
  FastAPI registers the handler for dispatch where import scanning cannot
  see it, and the exact-debt-ledger gate reads authorizations from the
  merge base, so a ledger floor-raise could not be authorized inside this
  PR. Inline marker instead of ledger debt, the same disposition as this
  package's backlog route handlers (api/backlog.py).

## Tests added (the deltas above)

`tests/test_staging_deploy_tooling.py` (new, +18): the staging compose renders
the ratified vocabulary via real `docker compose config` (project name,
service/image/container names, inherited `MAISTRO_BUILD_SHA`, conductor
`MAISTRO_BASE_URL`/`depends_on` override, no `maistro-engine` residue,
re-declared volumes — skipped where the CLI is absent, mirroring
test_llm_gateway_compose.py); the trunk compose stamps
`MAISTRO_BUILD_SHA=${MAISTRO_BUILD_SHA:-}`; the drift check fires commit/age/
stack-lag predicates against scratch git repos with configurable thresholds
both ways, is silent at zero drift, and `--check` writes no alerts; the
deployer refuses dirty trees (exit 4, no auto-stash), foreign repositories
(exit 6), missing env files (exit 3), converges a behind tip by default with
a warning naming the stale head, refuses under `--require-current` (exit 5),
pins under `--allow-drift`, stamps the BUILT head (not the tip) into the
merged env, and no-ops when the state already matches.

The salvage round adds five more (+18 → +23): the no-op decision moved
after the AC-1 build-context guards, so the suite pins that a state file
matching the tip never masks a stale context (the re-run converges the
tree), never weakens `--require-current` (still refuses, never
converges), and never skips a requested `--allow-drift` deploy of the
older head the tree sits on; the running-stack env backfill inspects
`maistro-langfuse` and maps its runtime names back to the compose inputs
(`LANGFUSE_NEXTAUTH_SECRET`, `LANGFUSE_SALT`) without leaking the raw
container names into the merged env, and still exits 3 loudly when no
langfuse container is running to backfill from.

`packages/maistro-server/tests/api/test_health.py` (+5): `/health/version`
reports the deployer stamp, reports `"unknown"` when unstamped, treats blank
stamps as unknown, is public without credentials, and names nothing
operational (`{service, version, build_sha}` exactly).

## Salvage round 2: the merged env is a secrets copy (+23 → +37)

The Codex review of `138f9cf732` raised a P1 the committed head still had:
the merged env (the live `.env` plus the credentials backfilled from the
running stack) was written to `/tmp/staging-deploy.env` as `0644` under a
`022` umask and outlived the run. The orphaned working-tree attempt fixed
that with a process-wide `umask 077`, which this round **rejected on
evidence**: the same script checks the build context out, git creates
worktree files as `0666 & ~umask` (reproduced: `git checkout` under `umask
077` lands `0600` files that `git status` cannot see), and the root
`Dockerfile` does `COPY packages/maistro-server packages/maistro-server`
before `USER 65532` (reproduced with a real `docker build`: the file is
`600 root` in the image and uid 65532 gets `Permission denied`). That would
have broken the engine image on exactly the AC-1 converge path.

`deploy/staging/staging-deploy.sh` instead applies the restriction to the
file: by default the merged env lives in a private `mktemp -d` (0700), is
created through `os.open(..., 0o600)` plus `fchmod` (a pre-existing file
keeps its old mode on `open(2)`), its `.tmp` restamp replacement is created
under a *subshell* umask, and the `EXIT` trap that removes it is installed
before anything can create it — so `--check` and every refusal exit through
it. `STAGING_MERGED_ENV` still pins the path, but never to the live `.env`
(refused, exit 2: that file is rewritten and then removed). Both the AC-3
stamp and the rollback re-stamp go through one `restamp` helper, which
refuses to replace the secrets with an empty file when `grep` cannot read
them.

Tests (+14 nodes net). The fake `docker` now records every
`compose --env-file` it is handed (content, file mode, parent-directory
mode) — the env the stack would really boot with — because the merged env is
owner-only and removed on exit, so the four tests that read it after a
`--check` were asserting on the very leak being fixed; they were reworked to
the recorded env. New: the merged env is removed on every exit path
(`--check`, success, dirty tree, `--require-current`, foreign repo, missing
env, failed smoke → rollback; 7 nodes); it is `0600` in a `0700` directory
by construction under both a `022` and a `000` caller umask through the
default `TMPDIR` path (2 nodes); a pre-existing `0644` file is tightened
and its stale content dropped; a merged env pointed at the live `.env` is
refused before anything is written; the rollback re-stamps the restored
revision (exactly one stamp, the failed one gone), verifies it through
`/health/version`, leaves the failed deploy unrecorded, and warns rather
than claims success when it cannot (2 nodes); and converging the context
leaves worktree file modes at `0644` — the assertion that encodes the
`COPY` + `USER 65532` hazard above.

Each new node was run against the three prior versions of the script (same
test file, script swapped): committed head `613948b945` fails the 9 hygiene
nodes (`644`, "outlived the run", overwrites the live `.env`); the orphaned
`umask 077` attempt fails the converge-modes node (`0o600`), the `--check`
leak and the directory-mode node (`/tmp` is `1777`); `138f9cf732` additionally
fails the Langfuse backfill and both rollback nodes (restored env still
stamped with the failed pin; no verification at all).

## Verification

- `uv run pytest tests/test_staging_deploy_tooling.py -q` — 37 passed
  (23 after the first salvage round).
- `uv run pytest packages/maistro-server/tests/api/test_health.py -q` —
  33 passed (28 prior + 5 new).
- `bash -n` + `shellcheck -S warning` on both scripts — clean.
- `docker compose -f deploy/staging/docker-compose.staging.yml config`
  renders project `maistro-staging` with the ratified names (run manually and
  by the docker-CLI-gated tests).
