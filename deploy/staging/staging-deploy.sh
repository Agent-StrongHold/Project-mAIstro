#!/usr/bin/env bash
# staging-deploy.sh — bring the staging UAT stack up from a tree pinned to
# origin/develop's tip (#2673).
#
# The defect this prevents: the staging stack (compose project
# `webui-staging`) was built from the side worktree `wt/staging-webui-20261128`
# pinned at 14acce617c — 110 commits behind develop. Nothing detected it, so
# UAT ran for days against a tree without the Workspace route, and every
# finding described code that no longer exists as shipped. The correct build
# context (`fleet-deploy-tree`, a clean checkout of the tip) was available the
# whole time.
#
# Policy (AC-1):
#   * The build context is a dedicated pinned tree (default:
#     /home/dev/Git/fleet-deploy-tree) — never a dated side worktree. This
#     script refuses a dirty tree (an uncommitted edit in a UAT tree is
#     exactly the poison that produced the defect — it is not auto-stashed)
#     and refuses a tree that is not a checkout of the canonical repository.
#     A tree left behind the tip is converged loudly (that is the healing
#     path); pass --require-current to assert the tree must already be at
#     the tip, or --allow-drift to deploy from its current head (e.g. to
#     reproduce an older build) with a warning that names the SHA to cite.
#   * The stack reports what it runs (AC-3): the deployer stamps
#     MAISTRO_BUILD_SHA with the pinned HEAD and the smoke test refuses to
#     call the deploy successful unless GET /health/version echoes that SHA.
#   * Ratified vocabulary (AC-4): compose project `maistro-staging`, engine
#     service/image/container `maistro-server`, Workshop app service
#     `core-host` (via deploy/staging/docker-compose.staging.yml).
#
# Usage:
#   staging-deploy.sh                 # converge staging to origin/develop's tip
#   staging-deploy.sh --check         # print what would happen; deploy nothing
#   staging-deploy.sh --force         # redeploy even if the state file matches
#   staging-deploy.sh --require-current # refuse unless the tree is already at tip
#   staging-deploy.sh --allow-drift   # deploy from the tree's current head,
#                                     # loudly, without converging
# Exit codes: 0 ok/already-current, 1 deploy or smoke failure, 2 usage,
#   3 missing env, 4 dirty tree, 5 tree not at tip (--require-current),
#   6 tree is not a checkout of the canonical repository.
set -euo pipefail

REPO=${STAGING_REPO:-/home/dev/Git/Project-mAIstro}
TREE=${STAGING_TREE:-/home/dev/Git/fleet-deploy-tree}
BASE_REF=${STAGING_BASE_REF:-origin/develop}
PROJECT=${STAGING_PROJECT:-maistro-staging}
STATE=${STAGING_STATE:-/home/dev/maistro/staging-deployed-revision}
ENV_FILE=${STAGING_ENV_FILE:-$REPO/.env}                 # live secrets/ports
# Secrets hygiene. The merged env is a copy of the live .env plus the
# credentials backfilled from the running stack, so it is created owner-only
# inside a private directory and removed on EVERY exit path (success, --check,
# a refused context, a failed smoke). The restriction is applied to the file
# itself, never as a process-wide umask: this script also checks the build
# context out, git creates worktree files as 0666 & ~umask, and the engine
# image COPYs packages/ verbatim before USER 65532 — a global `umask 077`
# would land 0600 source files in the tree that the non-root runtime cannot
# read. STAGING_MERGED_ENV pins the file to a path of the operator's
# choosing (never the live .env: the merged env is rewritten, then removed).
SMOKE_TIMEOUT=${STAGING_SMOKE_TIMEOUT:-180}
STAGING_OVERRIDE="$TREE/deploy/staging/docker-compose.staging.override.yml"

MODE=deploy
REQUIRE_CURRENT=0
ALLOW_DRIFT=0
for arg in "$@"; do
  case "$arg" in
    --check) MODE=check ;;
    --force) MODE=force ;;
    --require-current) REQUIRE_CURRENT=1 ;;
    --allow-drift) ALLOW_DRIFT=1 ;;
    *) echo "usage: $0 [--check] [--force] [--require-current] [--allow-drift]" >&2; exit 2 ;;
  esac
done

export DOCKER_HOST=${DOCKER_HOST:-unix:///run/user/1000/docker.sock}

COMPOSE_FILES=(-f "$TREE/deploy/staging/docker-compose.staging.yml")
[ -f "$STAGING_OVERRIDE" ] && COMPOSE_FILES+=(-f "$STAGING_OVERRIDE")
compose() { docker compose -p "$PROJECT" "${COMPOSE_FILES[@]}" --env-file "$MERGED_ENV" "$@"; }

step() { printf '[staging-deploy] %s\n' "$*"; }
die() { printf '[staging-deploy] FATAL: %s\n' "$*" >&2; exit "${2:-1}"; }

# Restamp provenance ($1 = the revision the stack must cite): strip any
# previous MAISTRO_BUILD_SHA, then append the given one. The replacement is
# created owner-only by a SUBSHELL umask (never the script's own — see the
# secrets-hygiene note) and `mv` promotes it over the old file, so the merged
# env never widens. grep's rc 1 (nothing to keep) is fine; rc 2 (unreadable)
# aborts instead of replacing the secrets with an empty file.
restamp() {
  local rc=0
  ( umask 077; grep -v '^MAISTRO_BUILD_SHA=' "$MERGED_ENV" > "$MERGED_ENV.tmp" ) || rc=$?
  if [ "$rc" -gt 1 ]; then rm -f -- "$MERGED_ENV.tmp"; return 1; fi
  mv "$MERGED_ENV.tmp" "$MERGED_ENV"
  printf 'MAISTRO_BUILD_SHA=%s\n' "$1" >> "$MERGED_ENV"
}

if [ -n "${STAGING_MERGED_ENV:-}" ]; then
  MERGED_ENV=$STAGING_MERGED_ENV
  [ "$(realpath -m "$MERGED_ENV")" != "$(realpath -m "$ENV_FILE")" ] \
    || die "STAGING_MERGED_ENV must not be the live .env ($ENV_FILE) — the merged env is rewritten and removed on exit" 2
  ENV_DIR=""
else
  ENV_DIR=$(mktemp -d "${TMPDIR:-/tmp}/staging-deploy.XXXXXX") \
    || die "cannot create a private directory for the merged env" 1
  MERGED_ENV=$ENV_DIR/staging-deploy.env
fi
# Installed before anything below can create the merged env, so --check and
# every refusal exit through it: no copy of the live secrets outlives the
# run that needed it.
cleanup() {
  if [ -n "$ENV_DIR" ]; then rm -rf -- "$ENV_DIR"; else rm -f -- "$MERGED_ENV" "$MERGED_ENV.tmp"; fi
}
trap cleanup EXIT

# --- 1. learn the target -------------------------------------------------------
if [ "${STAGING_FETCH:-1}" = "1" ]; then
  git -C "$REPO" fetch origin develop --quiet
fi
TIP=$(git -C "$REPO" rev-parse "$BASE_REF") || die "cannot resolve $BASE_REF in $REPO" 2
OLD=$(cat "$STATE" 2>/dev/null || echo "")
step "trunk tip: $TIP (recorded deploy: ${OLD:-none})"

# --- 2. build-context guards (AC-1) -------------------------------------------
if [ ! -d "$TREE/.git" ] && ! git -C "$TREE" rev-parse --git-dir >/dev/null 2>&1; then
  die "build context $TREE is not a git checkout; create the pinned tree: git -C $REPO worktree add --detach $TREE $TIP" 6
fi
# Same repository (not a clone of a clone, not an unrelated tree): a worktree
# and its main repo share --git-common-dir. A dated side worktree of THIS repo
# fails the tip guard below; a tree of some other repository fails here.
COMMON_OF_TREE=$(cd "$TREE" && git rev-parse --git-common-dir)
COMMON_OF_TREE=$(cd "$TREE" && realpath "$COMMON_OF_TREE")
COMMON_OF_REPO=$(cd "$REPO" && git rev-parse --git-common-dir)
COMMON_OF_REPO=$(cd "$REPO" && realpath "$COMMON_OF_REPO")
if [ "$COMMON_OF_TREE" != "$COMMON_OF_REPO" ]; then
  die "build context $TREE belongs to repository $COMMON_OF_TREE, not $COMMON_OF_REPO — a side worktree is never a staging build context" 6
fi
if ! git -C "$TREE" diff --quiet || ! git -C "$TREE" diff --cached --quiet || [ -n "$(git -C "$TREE" status --porcelain)" ]; then
  die "build context $TREE is dirty — uncommitted edits in a UAT tree are the #2673 defect class. Land them on trunk or stash them deliberately; this script does not auto-stash." 4
fi
TREE_HEAD=$(git -C "$TREE" rev-parse HEAD)
# The requested build SHA is fixed here — after the context guards, before any
# no-op decision: --allow-drift requests the tree's current head, every other
# mode the tip. Deciding the no-op on the tip/state match alone (the shortcut
# this replaced) could leave a stale tree unhealed, let --require-current
# bless a non-tip context, or silently skip a requested --allow-drift older
# build — and the drift checker's "re-run staging-deploy.sh" advice could
# never repair any of those.
if [ "$TREE_HEAD" = "$TIP" ]; then
  REQUESTED=$TIP
else
  BEHIND=$(git -C "$REPO" rev-list --count "$TREE_HEAD..$TIP" 2>/dev/null || echo "?")
  if [ "$REQUIRE_CURRENT" = "1" ]; then
    die "build context $TREE is at $TREE_HEAD, not the tip $TIP ($BEHIND commits behind) — --require-current forbids deploying a non-tip context; converge it first (run without flags)" 5
  elif [ "$ALLOW_DRIFT" = "1" ]; then
    step "WARNING: deploying from the tree's current head $TREE_HEAD ($BEHIND commits behind $BASE_REF) without converging. Every UAT finding must cite $TREE_HEAD, not the tip."
    REQUESTED=$TREE_HEAD
  else
    step "WARNING: build context was $BEHIND commits behind $BASE_REF ($TREE_HEAD) — converging to $TIP. If this was unexpected, run staging-drift-check.sh and find out what moved the tip."
    REQUESTED=$TIP
  fi
fi
# No-op only when the *requested* build SHA is already recorded as deployed.
if [ "$REQUESTED" = "$OLD" ] && [ "$MODE" != "force" ]; then
  if [ "$TREE_HEAD" != "$TIP" ]; then
    # The stack already serves the requested tip but the context was stale:
    # converge the tree so the next drift check is quiet, then stop.
    git -C "$TREE" checkout --detach --quiet "$TIP"
    step "already deployed: $TIP — converged stale context $TREE_HEAD; nothing to rebuild"
  else
    step "already deployed: $REQUESTED"
  fi
  exit 0
fi
step "staging target: $REQUESTED (previous: ${OLD:-none})"

# --- 3. pin the tree to the target ---------------------------------------------
if [ "$ALLOW_DRIFT" = "0" ]; then
  git -C "$TREE" checkout --detach --quiet "$TIP"
fi
# The SHA this deploy actually builds — the tip, except under --allow-drift.
# Every downstream citation (stamp, smoke, state) uses this, never the tip:
# provenance that names a different commit than the one built is the defect
# this tooling exists to kill.
PIN=$(git -C "$TREE" rev-parse HEAD)
[ "$PIN" = "$REQUESTED" ] || die "internal: pinned $PIN but requested build was $REQUESTED" 1

# The staging composition ships with the tree; an old checkout without it is
# exactly a dated side worktree (checked out before this script existed).
if [ ! -f "$TREE/deploy/staging/docker-compose.staging.yml" ]; then
  die "build context $TREE has no deploy/staging/docker-compose.staging.yml after checkout of $TIP — the tree does not carry the staging composition" 6
fi

# --- 4. merged env: live .env, backfilled from running staging containers ------
# Trunk may add new required compose variables; the authoritative current
# values are the ones the running staging stack already uses. MAISTRO_BUILD_SHA
# is force-stamped AFTER the merge: the provenance must be the pin, never a
# stale value remembered by .env.
python3 - "$ENV_FILE" "$MERGED_ENV" "$TREE" <<'PYEOF'
import os, re, subprocess, sys
env_path, out_path, tree = sys.argv[1], sys.argv[2], sys.argv[3]
required_re = re.compile(r'\$\{([A-Z_]+):\?')
composes = [f"{tree}/deploy/staging/docker-compose.staging.yml", f"{tree}/docker-compose.yml"]
req = set()
for c in composes:
    try:
        req |= set(required_re.findall(open(c).read()))
    except OSError as exc:
        print(f"FATAL: cannot read compose file {c}: {exc}", file=sys.stderr)
        sys.exit(6)
live = {}
try:
    env_lines = open(env_path).readlines()
except OSError:
    print(f"FATAL: env file {env_path} not readable — staging deploys read the live .env for secrets", file=sys.stderr)
    sys.exit(3)
for ln in env_lines:
    ln = ln.strip()
    if ln and not ln.startswith('#') and '=' in ln:
        k, v = ln.split('=', 1)
        live[k] = v
running = {}
for c in ('maistro-server', 'maistro-core-host', 'maistro-litellm', 'maistro-postgres'):
    r = subprocess.run(['docker', 'inspect', '--format',
                        '{{range .Config.Env}}{{println .}}{{end}}', c],
                       capture_output=True, text=True)
    for ln in r.stdout.splitlines():
        if '=' in ln:
            k, v = ln.split('=', 1)
            running.setdefault(k, v)
# Langfuse holds two required compose inputs under different runtime names
# (NEXTAUTH_SECRET, SALT), so neither adding its container to the loop above
# nor a same-name lookup recovers them; inspect it separately and map its
# runtime names back to the compose input names. Mapping before insertion
# keeps the generic SALT key out of the shared running-env namespace.
langfuse_aliases = {'NEXTAUTH_SECRET': 'LANGFUSE_NEXTAUTH_SECRET',
                    'SALT': 'LANGFUSE_SALT'}
r = subprocess.run(['docker', 'inspect', '--format',
                    '{{range .Config.Env}}{{println .}}{{end}}', 'maistro-langfuse'],
                   capture_output=True, text=True)
for ln in r.stdout.splitlines():
    if '=' in ln:
        k, v = ln.split('=', 1)
        if k in langfuse_aliases:
            running.setdefault(langfuse_aliases[k], v)
merged = dict(live)
missing = []
for k in sorted(req):
    if k not in merged:
        if k in running:
            merged[k] = running[k]
        else:
            missing.append(k)
if missing:
    print(f"FATAL: required compose vars unavailable: {missing}. "
          "Add them to " + env_path + " or start the stack so they can be backfilled.",
          file=sys.stderr)
    sys.exit(3)
# Owner-only by creation (0600 & ~umask cannot widen) and by an explicit
# fchmod, because open(2) keeps the mode of a file that already exists — e.g.
# one an older revision of this script left world-readable in /tmp.
fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.fchmod(fd, 0o600)
with os.fdopen(fd, 'w') as f:
    for k, v in merged.items():
        f.write(f'{k}={v}\n')
PYEOF
# The deploy stamp (AC-3): what /health/version must report after this deploy.
restamp "$PIN"

if [ "$MODE" = "check" ]; then
  step "CHECK: would build+roll maistro-server & core-host from $PIN in project $PROJECT"
  exit 0
fi

rollback() {
  step "SMOKE FAILED — rolling back to ${OLD:-unknown}"
  if [ -n "$OLD" ] && [ "$OLD" != "$PIN" ]; then
    git -C "$TREE" checkout --detach --quiet "$OLD" || true
    # Re-stamp provenance with the restored revision (the same helper as the
    # AC-3 stamp): $MERGED_ENV still carries MAISTRO_BUILD_SHA=$PIN, and a
    # rollback that cites the failed revision is the wrong-tree defect this
    # script exists to kill.
    restamp "$OLD" || true
    compose build maistro-server core-host >/dev/null 2>&1 || true
    compose up -d --no-deps maistro-server core-host >/dev/null 2>&1 || true
    if docker exec maistro-server python -c "import json,urllib.request; assert json.load(urllib.request.urlopen('http://localhost:8000/health/version', timeout=5))['build_sha'] == '$OLD'" >/dev/null 2>&1; then
      step "rollback verified: /health/version reports $OLD"
    else
      step "rollback WARNING: could not confirm /health/version reports $OLD — cite the running tree manually before any UAT finding"
    fi
  fi
  exit 1
}
trap rollback ERR

# --- 5. build + roll ------------------------------------------------------------
compose build maistro-server core-host
compose up -d

# --- 6. smoke: engine healthy -> provenance matches the pin -> app ready -------
smoke() { # $1=description $2=max-seconds $3=test-command
  local i=0
  while [ $i -lt "$2" ]; do
    if eval "$3" >/dev/null 2>&1; then step "smoke ok: $1"; return 0; fi
    sleep 5; i=$((i + 5))
  done
  step "smoke TIMEOUT: $1"; return 1
}
smoke "engine healthy" "$SMOKE_TIMEOUT" \
  "docker inspect --format '{{.State.Health.Status}}' maistro-server | grep -q healthy"
# AC-3, load-bearing: the stack must CITE its build. A deploy whose
# /health/version does not echo the pinned SHA is a deploy from the wrong tree
# wearing the right name.
smoke "engine /health/version reports the pinned SHA" "$SMOKE_TIMEOUT" \
  "docker exec maistro-server python -c \"import json,urllib.request; assert json.load(urllib.request.urlopen('http://localhost:8000/health/version', timeout=5))['build_sha'] == '$PIN'\""
smoke "app /health/ready 200" "$SMOKE_TIMEOUT" \
  "docker exec maistro-core-host python -c \"import urllib.request; urllib.request.urlopen('http://localhost:8101/health/ready', timeout=5)\""

trap - ERR
echo "$PIN" > "$STATE"
step "staging deployed $PIN (project $PROJECT; cite it via GET /health/version)"
