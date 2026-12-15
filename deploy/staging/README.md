# Staging deploy tooling (#2673)

The staging UAT stack was built from the side worktree
`wt/staging-webui-20261128`, pinned at `14acce617c` — 110 commits behind
`origin/develop`. Nothing detected the drift, so UAT ran for days against a
tree that predated the Workspace route table, and every finding described
code that no longer exists as shipped. The correct build context
(`fleet-deploy-tree`, a clean checkout of the tip) was available the whole
time. The three files in this directory are the committed fix.

## Files

| File | Role |
|---|---|
| `docker-compose.staging.yml` | The staging stack under the ratified vocabulary: compose project **`maistro-staging`**, engine service/image/container **`maistro-server`**, Workshop app service **`core-host`** (#2673 AC-4). Every service `extends` the trunk compose's definition, so staging never forks what it must not own. The retired `hive-conductor` app must never reappear here — the stack carries exactly one app. |
| `staging-deploy.sh` | Brings the stack up **only** from a tree pinned to `origin/develop`'s tip (AC-1), stamps the pinned HEAD into `MAISTRO_BUILD_SHA`, and refuses to call the deploy successful unless `GET /health/version` echoes it (AC-3). |
| `staging-drift-check.sh` | Compares the staging build context's HEAD to `origin/develop` and alerts past configurable commit-count / age thresholds (AC-2); also alerts when the recorded deploy is not the context HEAD, or the live stack cites a different SHA than its context. |

## Deploy

```bash
deploy/staging/staging-deploy.sh            # converge to origin/develop's tip and roll
deploy/staging/staging-deploy.sh --check    # plan only
deploy/staging/staging-deploy.sh --force    # redeploy even if the state matches
deploy/staging/staging-deploy.sh --require-current  # refuse unless tree already at tip
deploy/staging/staging-deploy.sh --allow-drift      # deploy the tree's current head,
                                                    # loudly (e.g. reproduce an old build)
```

Defaults (override via environment, all names prefixed `STAGING_`):

| Variable | Default | Meaning |
|---|---|---|
| `STAGING_REPO` | `/home/dev/Git/Project-mAIstro` | canonical clone; the tip is read here |
| `STAGING_TREE` | `/home/dev/Git/fleet-deploy-tree` | the pinned build context |
| `STAGING_BASE_REF` | `origin/develop` | what "current" means |
| `STAGING_PROJECT` | `maistro-staging` | compose project (AC-4) |
| `STAGING_STATE` | `/home/dev/maistro/staging-deployed-revision` | last deployed SHA |
| `STAGING_ENV_FILE` | `$STAGING_REPO/.env` | live secrets/ports |
| `STAGING_MERGED_ENV` | a private `mktemp -d` under `$TMPDIR` | where the merged env (live `.env` + backfilled credentials + stamp) is written; see [Secrets hygiene](#secrets-hygiene) |

### Secrets hygiene

The merged env is a copy of the live secrets, so the deployer treats it as
one: by default it is created `0600` inside a private `0700` directory
(`mktemp -d`), never world-readable whatever the caller's umask, and
removed on **every** exit path — `--check`, a refused context, a failed
smoke, success. `STAGING_MERGED_ENV` may pin it to a path of your choosing,
but never to the live `.env` (refused, exit 2: the merged env is rewritten
and then removed). The restriction is deliberately applied to the file and
not as a process-wide `umask`: the same script checks the build context
out, and `git checkout` creates worktree files as `0666 & ~umask` — a
`umask 077` would land `0600` sources in the tree, which the engine image
`COPY`s verbatim before `USER 65532` (unreadable at runtime, invisible to
`git status`).

Guards, in order: the tree must be a checkout of the canonical repository
(a side clone is exit 6), it must be clean (a dirty UAT tree is exit 4 —
uncommitted edits are the poison that produced #2673 and are never
auto-stashed here), and a tree behind the tip is converged with a loud
warning naming the stale head (`--require-current` refuses instead, exit 5;
`--allow-drift` pins where the tree is and stamps THAT head).

## Drift check

```bash
deploy/staging/staging-drift-check.sh           # check + write alerts
deploy/staging/staging-drift-check.sh --check   # report only, write nothing
```

Alerts land in the fleet alerts feed (`MONITOR-STAGING-*.json`, same schema
as `fleet-drift-check.sh`) and exit 1 when any fired. Thresholds:

| Variable | Default | Predicate |
|---|---|---|
| `STAGING_MAX_DRIFT_COMMITS` | `10` | context HEAD trails the tip by more than this |
| `STAGING_MAX_DRIFT_AGE_SECS` | `86400` | context HEAD is older than this |
| `STAGING_VERSION_URL` | unset | when set, the live stack's `/health/version` build_sha must equal the context HEAD (an unreachable stack is not drift) |

The 110-commit defect would have fired every predicate at once: 110 > 10
commits, 6 days > 1 day, no recorded staging deploy, and (had the endpoint
existed) a live SHA that was not the context's.

## Citing what a UAT session tested

The engine serves `GET /health/version` publicly (provenance, not
operational detail — no paths, no topology, no dependency state):

```json
{"service": "maistro-server", "version": "0.9.0", "build_sha": "<pinned sha>"}
```

Every UAT finding should cite this SHA. A finding whose SHA is `unknown`
was served by a stack no deployer stamped; treat that as a deployment bug,
not a product bug.

## Naming vocabulary (AC-4)

Compose project `maistro-staging`; engine service/image/container
`maistro-server` (`MAISTRO_SERVER_IMAGE` overrides the image tag); Workshop
app service `core-host` (container `maistro-core-host`, UI/API on :8101 —
UI-only bind via `CORE_HOST_UI_BIND_HOST`, loopback by default). The
repo-wide `maistro-engine` → `maistro-server` rename is owned by the
dedicated rename issue; this stack already carries the ratified names, and
when the trunk compose renames, the extends stubs here shrink to a
rename-only diff. Box-side note: `fleet-deploy.sh` still builds the engine
fleet by the trunk service name (`maistro-engine`) and must be updated in
the same ops round that lands the trunk rename.
