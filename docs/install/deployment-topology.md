# Production deployment topology, backup, and disaster recovery

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. This runbook describes the current tree.

Runbook for the production (multi-instance) profile of maistro-engine. Implements
[SPEC-070226-fbe3](../specs/SPEC-070226-fbe3-deployment-topology.md) and
[ADR-081](../adr/ADR-081-deployment-backup-dr.md). For single-host homelab sizing see
[sizing.md](./sizing.md); for the installer path see [default-installer.md](./default-installer.md).
Resource ceilings and OOM recovery are in [resource-containment.md](./resource-containment.md).
Reference artifacts live in [`deploy/`](../../deploy/).

Per ADR-081 this document sets **no hard RPO/RTO or throughput numbers** — capacity is
measure-first, and the local backup is the required floor; everything off-host is an
optional connector.

---

## 1. Topology

```
load balancer (nginx, deploy/nginx.conf)
├── maistro-server replica 1 (stateless)
├── maistro-server replica 2 (stateless)
└── ... replica N

Persistent layer (outside instances):
├── PostgreSQL primary  ── streaming replication ──> hot-standby replica
│     (wal_level=replica, archive_mode=on → WAL archive volume)
├── Redis (AOF on-instance + daily RDB snapshot; Sentinel/Cluster for HA at scale)
└── File store (shared volume; S3 or NFS in real deployments)
```

- **Task receipts are readable from any replica; dispatch is per-replica.**
  Agents, sessions, memory, audit and every canonical Run live in PostgreSQL/Redis;
  the only local files are config (in git) and the shared file store. The
  `TaskQueue` is still an in-process singleton — a replica dispatches only what it
  admitted or recovered at startup — but a task **receipt** is no longer trapped
  on the replica that accepted the `POST`: `GET /v1/tasks/{id}` and
  `GET /v1/tasks/{id}/result` fall through from process memory to the durable
  tier every replica shares (the TaskRecord row and the canonical Run, committed
  before admission answers), and `DELETE /v1/tasks/{id}` cancels through the same
  canonical Run authority from any replica (#1690). Reads are scoped to the
  originating principal — a foreign caller gets 404s through the durable lookup,
  exactly as in-process. What a replica takes with it when it dies is its
  dispatch loop, not the work: the Run survives, the receipt stays queryable
  through surviving replicas, and a booting replica's recovery re-enqueues the
  pending task, where the canonical consumer claim lets exactly one worker own
  the physical Attempt (verified on the two-process PostgreSQL composition in
  `packages/maistro-server/tests/test_task_cross_replica_visibility.py`). Sticky
  routing (`ip_hash`) is therefore not required for create-then-poll to work;
  polling any replica converges on the canonical Run's terminal truth — a stale
  durable row cannot resurrect a success the Run never recorded, and a
  non-terminal Run caps the projection at not-done.
- **Rate limits are per-process, not cluster-wide (#842).** The request limiter
  (`maistro_server.api.rate_limit`) keeps its sliding window in process memory,
  keyed to the authenticated principal (ADR-085) — or, in the auth-disabled
  development configuration (`API_KEYS` empty), to the connecting client's
  address; Authorization header content never changes the bucket there (#1101).
  Each of the N replicas
  enforces `RATE_LIMIT_PER_MINUTE` independently, so the effective aggregate
  budget is N × the configured limit. A cluster-wide floor would need the
  shared store (e.g. the Redis above); none is claimed today.
- **Health gating.** The LB routes only to replicas passing `/health/ready`
  (nginx passive checks + compose healthchecks). `/health/live` is the unconditional
  liveness probe (ADR-038). `stop_grace_period: 30s` gives replicas a connection-drain
  window on rolling updates.
- **SIGTERM semantics (#819).** Uvicorn owns SIGTERM/SIGINT for the server
  process: on receipt it stops accepting connections and runs the lifespan
  shutdown, which drains in-flight tasks for up to `SHUTDOWN_DRAIN_TIMEOUT`
  (30s, `maistro_server/main.py`) — tasks still running when that window
  closes are cancelled and marked FAILED — then tears down MAIstro-owned
  sandbox containers, closes shared outbound clients, flushes the usage log
  and disposes the DB engine before the process exits. A signal-driven stop
  exits with the conventional "died of SIGTERM" status (Uvicorn re-raises the
  captured signal after shutdown completes), which is what orchestrators
  expect. Size `stop_grace_period` to cover the drain window **plus** that
  teardown — a deployment whose tasks legitimately run longer than 30s must
  raise the grace period (or the tasks keep getting cancelled at the drain
  deadline), and SIGKILL must remain only the runaway backstop, never the
  normal path.
- **Reference stack:** `deploy/docker-compose.prod.yml` (LB + 2 replicas +
  primary/replica PostgreSQL + Redis). Stronghold-scale deployments map the same
  shape onto Kubernetes + Helm (ADR-081).
- **Failover automation:** the compose reference uses a manually promoted replica
  (§4.1). Deployments needing sub-second automated failover add Patroni/etcd (Postgres)
  and Redis Sentinel; the runbook steps below are the manual equivalent.
- **Resource containment:** every service has finite `mem_limit`, matching
  `memswap_limit`, `pids_limit`, and `cpus` values in the effective Compose
  configuration. These are security ceilings, not performance targets; see
  [resource-containment.md](./resource-containment.md). The API replicas are
  removed from LB rotation when readiness fails after an OOM or PID breach, and
  `restart: unless-stopped` recreates them without claiming the interrupted
  request or graph work succeeded.

Bring it up:

```bash
cp deploy/.env.example deploy/.env   # then set every change-me, LITELLM_BASE_URL and LITELLM_API_KEY
docker compose -f deploy/docker-compose.prod.yml up -d
curl -fsS http://localhost:8080/lb-health
curl -fsS http://localhost:8080/health/ready
```

The `.env` goes in `deploy/`, beside the compose file, because that is where
Compose looks: with `-f deploy/docker-compose.prod.yml` the project directory is
`deploy/`, not the directory you run the command from. These steps used to say
`cp deploy/.env.example .env`, which leaves every variable unread and fails the
second command with `required variable POSTGRES_PASSWORD is missing a value`.

---

## 2. Backup strategy

| What | How | Cadence |
|---|---|---|
| PostgreSQL | `pg_dump -Fc` full dump + continuous WAL archival (`archive_command`) | daily full, WAL continuous |
| Redis | `SAVE` → copy `dump.rdb` off-volume; AOF enabled on each instance | daily |
| Files | copy/rsync of the file-store volume | nightly |
| Conductor durable state | consistent SQLite snapshot of `state.db` (via the running `hive-conductor`) + `secrets.age` + `user_credentials.enc` from the `conductor-data` volume | daily (same script) |
| Credential escrow | `admin.key` + `credential_master.key` copied to `ESCROW_ROOT` (default `/var/lib/maistro-escrow`), **never into the backup artifact itself** | daily; replicate off-host via your secret manager |
| Config | version-controlled in git; backup records the deployed ref | on change |

All of this is one script: [`deploy/scripts/backup.sh`](../../deploy/scripts/backup.sh)
(cron it daily). It writes a self-contained backup under `${BACKUP_ROOT}/YYYY-MM-DD/`
including the custom-format archive, semantic verification evidence (schema inventory
+ exact per-table row counts, all bound to one exported snapshot — see the #1881
oracle), provenance (snapshot id, server and tool versions), `sha256` integrity
hashes, and an integrity manifest over every component (including the Conductor
capture) that the verify drill re-checks before restoring anything, and optionally
ships off-host (`REMOTE_TARGET` — rsync/S3/wal-g, per the ADR-081
pluggable-connector rule).

### 2.1 Conductor durable state and the credential escrow

The backup above is not only the engine's PostgreSQL/Redis/file-store: the
Conductor's own authoritative state rides the `conductor-data` volume
(`CONDUCTOR_DATA_DIR=/data` in `deploy/docker-compose.prod.yml`) and **cannot
be reconstructed from the PostgreSQL/Redis/file-store backups**:

| File | What it holds | Restored from |
|---|---|---|
| `state.db` | SQLite: canonical Workspaces/Memberships, Runs/NodeRuns/Attempts, graph continuations (fencing versions), sessions, schedules, audit log | the backup's consistent snapshot |
| `secrets.age` | age-encrypted secrets vault (SPEC-011) | the backup (ciphertext) |
| `user_credentials.enc` | Fernet-encrypted per-user provider tokens (Jira, GitHub, …) | the backup (ciphertext) |
| `admin.key` | the age/X25519 identity — **the only key that decrypts `secrets.age`** | the credential escrow, **not** the backup |
| `credential_master.key` | Fernet root for `user_credentials.enc` | the credential escrow, **not** the backup |

The decrypting identity must never live only beside the ciphertext it opens, so
`backup.sh` writes the keys to a separate escrow root (`ESCROW_ROOT`, default
`/var/lib/maistro-escrow`), dated and `0600`, with its own `manifest.sha256`.
The off-host backup stream carries ciphertext only; replicate the escrow off-host
through your secret manager by a separate path.

The Conductor capture is allowlisted: the online `state.db` snapshot, regular
`secrets.age` / `user_credentials.enc` files, and the optional
`persona_templates/*.yaml` directory (wizard-authored persona definitions under
`CONDUCTOR_DATA_DIR`) enter `conductor-data/`. Live SQLite files, WAL/SHM/journal
sidecars, decryption keys, hidden files and unknown volume contents are not
copied. Symlink or non-regular ciphertext, key, or persona-template inputs fail
the backup rather than being followed or silently skipped. The restore verifier
rejects unexpected or linked Conductor capture entries, even if their hashes
match or `SKIP_CONDUCTOR_BACKUP=1` is set.

`BACKUP_ROOT` and `ESCROW_ROOT` must resolve to disjoint directory trees: neither
may contain the other, including through symlink aliases. Both dated destinations
must be owned by the invoking user, owner-only, non-symlink directories and empty
before Docker runs. An existing empty private directory is supported. Re-running
on the same date after success or partial failure refuses to merge or overwrite
files: preserve that run and choose a fresh, separate pair of roots before retrying.
Existing permissions are not recursively repaired. These checks assume trusted
operator-managed ancestors and no concurrent mutation of the directories; they
are not a defense against an attacker racing path replacement on the host.

This enforces the existing artifact/escrow boundary, not a new persistence
architecture or proof of coordinated key rotation. The weekly decrypt drill
still verifies that the escrowed roots open the captured ciphertext. Old backups
that contain keys or SQLite sidecars must not be treated as isolated artifacts;
keep them private and create a fresh verified backup, rather than merely
regenerating their manifests.

**What becomes unrecoverable if the escrow is lost:** every value in
`secrets.age` is gone permanently — age/X25519 has no recovery path, so a
restored Conductor fails closed on its vault (`SECRET_MISSING`) — and every
provider token in `user_credentials.enc` must be re-entered by hand. `state.db`
survives (it is not key-protected), but identities tied to vault material are
broken. There is no fallback: this is the documented cost of losing the escrow.

**Validate the escrow before a disaster, not during one:** the weekly drill
below decrypts the backed-up vault with the escrowed key. Run it (or the
one-liner `age --decrypt -i <escrow>/admin.key <backup>/conductor-data/secrets.age`)
whenever `admin.key` or the vault changes, and confirm it prints the decrypt
proof. An escrow that has never proven a decrypt is a hope, not an escrow.

**Fencing survives restore as data.** Continuation versions, attempt ordinals
and lease epochs live in `state.db` and restore byte-for-byte, so resumed work
is bounded by the same compare-and-set fences as before the incident. Do not
"reset" or renumber those columns during a restore — a fresh-looking fence
value is how a stale replica wins a race it already lost.

**Retired compatibility stores do not come back.** The PostgREST
`user_profiles` table was retired (#699): profiles live only in `state.db`, and
the backup contains no PostgREST data, so a restore cannot resurrect the old
duplicate lifecycle as canonical. Anything still sitting in a leftover
`user_profiles` table stays dead after restore, exactly as the
`PROFILE_STORE_CUTOVER` warning says.

Monitoring: alert on backup-script failure (non-zero exit / missing today's directory)
and on replication lag > 5s:

```sql
-- on the primary
SELECT client_addr, write_lag, replay_lag FROM pg_stat_replication;
```

---

## 3. Weekly restore-and-verify drill

Run [`deploy/scripts/verify-restore.sh`](../../deploy/scripts/verify-restore.sh) weekly
(cron). It:

1. Takes yesterday's dump, restores it into a throwaway scratch PostgreSQL container.
2. Recomputes the semantic verification evidence recorded at backup time — a schema
   inventory plus exact per-table row counts — and compares it against the restored
   database. At backup time the archive and its evidence are bound to the same
   exported snapshot (`pg_export_snapshot` + `pg_dump --snapshot`), so concurrent
   writes cannot make them describe different states. The drill does NOT compare raw
   dump bytes: plain dumps embed a random psql restrict key (PostgreSQL ≥ 17) and
   unconstrained dumps can describe different snapshots, so byte equality is neither
   stable nor a proof of semantic fidelity (#1881).
3. Prints per-table row counts and fails if zero user tables were restored. Failures
   are classified: `artifact` (missing/corrupt backup files), `restore` (pg_restore
   failed), `semantic` (restored schema/row counts differ from the backup evidence),
   `verifier` (the drill itself could not run). Limits: the oracle proves structure
   and cardinality, not cell-level content.
4. Checks the backup's integrity manifest — any missing or corrupt component
   (including an empty Conductor capture) fails the drill before anything restores.
5. Verifies the Conductor durable state: `state.db` integrity + canonical tables,
   historical Run IDs printed as inspectable, fencing versions present. `secrets.age`
   and `user_credentials.enc` are optional stores — the vault is provisioned lazily and
   `user_credentials.enc` appears with the first persisted credential — so each is
   verified, together with its escrow root, only when it was actually captured: when
   `secrets.age` is captured, the decrypt proof demands the escrowed `admin.key` actually
   decrypt it (set `EXPECTED_SECRET_NAME` to pin a known secret), and when
   `user_credentials.enc` is captured, `credential_master.key` must be escrowed. A
   captured ciphertext without its escrow root is a hard failure (`artifact` class, as
   is a missing or empty `state.db`; set `SKIP_CONDUCTOR_BACKUP=1` only for stacks that
   run no Conductor).
6. (staging extension) Point a staging maistro-server at the scratch DB and check
   `GET /health/ready` + a smoke request.

A failing drill is a paging alert: your backups are not restorable.

---

## 4. Recovery procedures

### 4.1 Primary PostgreSQL fails — promote the replica

1. Confirm the primary is dead (do NOT promote while it may still take writes):
   ```bash
   docker compose -f deploy/docker-compose.prod.yml exec postgres-primary pg_isready || echo "primary down"
   ```
2. Check the replica is current (replayed the latest WAL it received):
   ```bash
   docker compose -f deploy/docker-compose.prod.yml exec postgres-replica \
     psql -U maistro -c "SELECT pg_last_wal_receive_lsn(), pg_last_wal_replay_lsn();"
   ```
3. Promote:
   ```bash
   docker compose -f deploy/docker-compose.prod.yml exec postgres-replica \
     psql -U maistro -c "SELECT pg_promote();"
   ```
4. Repoint the app: set `DB_HOST=postgres-replica` for both `maistro-server-*`
   services (env/.env) and `docker compose ... up -d maistro-server-1 maistro-server-2`.
   (With Patroni/pgbouncer this step is automatic.)
5. Verify: `curl -fsS http://localhost:8080/health/ready`.
6. Rebuild a new standby from the promoted node before considering the incident closed:
   wipe the old primary volume, then re-run its container with the `pg_basebackup -R`
   bootstrap pattern (see the `postgres-replica` command in `docker-compose.prod.yml`)
   pointed at the new primary.

### 4.2 App-instance failure

No action required for data: state is in PostgreSQL/Redis (and the Conductor's
durable state is on the persistent `conductor-data` volume — §2.1). nginx ejects
the failing replica (`max_fails=3 fail_timeout=10s`); `restart: unless-stopped`
brings it back. To replace manually: `docker compose -f deploy/docker-compose.prod.yml up -d --force-recreate maistro-server-1`.

### 4.3 Data corruption — point-in-time restore (PITR)

1. Stop writes: `docker compose -f deploy/docker-compose.prod.yml stop maistro-server-1 maistro-server-2 hive-conductor`.
2. Preserve the corrupted data directory (copy the `pgdata-primary` volume aside for forensics).
3. Restore the last daily base into a fresh data directory. Simple path (logical, loses
   sub-day changes unless you replay WAL):
   ```bash
   pg_restore -U maistro -d maistro --clean --if-exists --no-owner \
     /var/backups/maistro/<DATE>/postgres-maistro.dump
   ```
   PITR path (physical): restore a `pg_basebackup` base, then create
   `recovery.signal` and set in `postgresql.conf`:
   ```
   restore_command = 'cp /var/backups/maistro/<DATE>/wal_archive/%f %p'
   recovery_target_time = '<timestamp just before corruption>'
   ```
   Start postgres; it replays WAL to the target, then pauses for promotion
   (`SELECT pg_wal_replay_resume();` / `pg_promote()`).
4. Run the §3 verify steps (schema inventory + row counts vs. backup evidence) against
   the restored DB.
5. Restart the app replicas and check `/health/ready`.

### 4.4 Full disaster — rebuild from scratch

1. Provision a host with Docker; clone the repo (config is in git — ADR-081) at the
   ref recorded in `deployed-git-ref.txt` inside the backup.
2. Recreate `.env` from the secrets manifest (age-encrypted, `vault.py` — ADR-081).
3. Start only the persistent layer:
   ```bash
   docker compose -f deploy/docker-compose.prod.yml up -d postgres-primary redis
   ```
4. Restore PostgreSQL from the latest backup (§4.3 step 3).
5. Restore Redis: stop redis, copy `redis-dump.rdb` from the backup into the
   `redis-data` volume as `/data/dump.rdb`, start redis.
6. Restore the file store: copy the backup's `files/` into the `file-store` volume.
7. Restore the Conductor durable state: copy the backup's `conductor-data/`
   (including the `state.db` snapshot) into the `conductor-data` volume, then copy
   `admin.key` and `credential_master.key` **from the escrow** (`ESCROW_ROOT`, not
   from the backup) into the same volume. Start `hive-conductor` and confirm the
   vault opens — the readiness probe reflects vault availability.
8. Start the standby, replicas, and LB:
   ```bash
   docker compose -f deploy/docker-compose.prod.yml up -d
   ```
9. Verify: `curl -fsS http://localhost:8080/health/ready`, replication catching up
   (`pg_stat_replication`), and run the §3 drill against the restored state — which
   re-proves the escrow decrypts the restored vault. IDs and provenance (Workspace,
   Run, Attempt, continuation fencing values) come back exactly as backed up, so
   historical Runs are inspectable and resumed work respects the restored fences.
