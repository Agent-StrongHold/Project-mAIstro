#!/usr/bin/env bash
# staging-drift-check.sh — alarm when the staging build context silently
# diverges from trunk (#2673 AC-2).
#
# The defect this catches: the staging stack was built from
# wt/staging-webui-20261128 @ 14acce617c and nobody noticed it was 110 commits
# (6 days) behind origin/develop until UAT had run for days against a tree
# without the Workspace route. This check compares the staging build context's
# HEAD to origin/develop and alerts past configurable commit-count and age
# thresholds — the two properties the 110-commit defect violated at once.
#
# Thresholds (environment):
#   STAGING_MAX_DRIFT_COMMITS   commits the context may trail the tip (default 10)
#   STAGING_MAX_DRIFT_AGE_SECS  seconds the context HEAD may be old (default 86400)
#
# Drift predicates:
#   A  COMMIT-DRIFT       context HEAD trails the tip by more than MAX_COMMITS
#   B  AGE-DRIFT          context HEAD is older than MAX_AGE_SECS
#   C  STACK-LAG          the last recorded staging deploy (state file) is not
#                         the context HEAD — the stack did not come from the
#                         context it should have come from (missing state =
#                         the deployer never ran = fail-closed alert)
#   D  LIVE-SHA-MISMATCH  the running stack's /health/version (#2673 AC-3)
#                         answers with a build_sha that is not the context
#                         HEAD (only when STAGING_VERSION_URL is set and
#                         answers; an unreachable stack is not drift)
#
# Alerts are written into the fleet alerts feed (MONITOR-STAGING-*.json, same
# schema as fleet-drift-check.sh; escalation is the alert-consumer's job).
#
# Usage:
#   staging-drift-check.sh            # check and alert
#   staging-drift-check.sh --check    # check only; print, write nothing
# Exit codes: 0 no drift, 1 drift detected, 2 usage/environment failure.
set -euo pipefail

REPO=${STAGING_REPO:-/home/dev/Git/Project-mAIstro}
TREE=${STAGING_TREE:-/home/dev/Git/fleet-deploy-tree}
BASE_REF=${STAGING_BASE_REF:-origin/develop}
ALERTS=${STAGING_ALERTS:-/home/dev/maistro/alerts}
STATE=${STAGING_STATE:-/home/dev/maistro/staging-deployed-revision}
MAX_COMMITS=${STAGING_MAX_DRIFT_COMMITS:-10}
MAX_AGE_SECS=${STAGING_MAX_DRIFT_AGE_SECS:-86400}
VERSION_URL=${STAGING_VERSION_URL:-}

MODE=run
case "${1:-}" in
  "") MODE=run ;;
  --check) MODE=check ;;
  *) echo "usage: $0 [--check]" >&2; exit 2 ;;
esac

step() { printf '[staging-drift] %s\n' "$*"; }

DRIFT=0
alert() { # $1=type $2=severity $3=message
  local msg=${3//\"/\\\"}
  DRIFT=1
  if [ "$MODE" = "check" ]; then
    step "WOULD ALERT [$2] $1: $3"
    return
  fi
  mkdir -p "$ALERTS"
  local f
  f="${ALERTS}/${1}-$(date -u +%Y%m%dT%H%M%SZ).json"
  printf '{\n "severity": "%s",\n "type": "%s",\n "message": "%s",\n "source": "staging-drift-check"\n}\n' \
    "$2" "$1" "$msg" > "$f"
  step "ALERT -> $f : $3"
}

if [ ! -d "$TREE" ]; then
  step "FATAL: staging build context $TREE does not exist" >&2
  exit 2
fi

# Learn the tip (network only when the ref is not already local).
if [ "${STAGING_FETCH:-1}" = "1" ]; then
  timeout 30 git -C "$REPO" fetch "$BASE_REF" --quiet 2>/dev/null \
    || timeout 30 git -C "$REPO" fetch origin develop --quiet \
    || true
fi
TIP=$(git -C "$REPO" rev-parse "$BASE_REF" 2>/dev/null || echo "")
if [ -z "$TIP" ]; then
  step "FATAL: cannot resolve $BASE_REF in $REPO" >&2
  exit 2
fi

TREE_HEAD=$(git -C "$TREE" rev-parse HEAD)

# Drift A: commit-count drift (the 110-commit property).
BEHIND=$(git -C "$REPO" rev-list --count "$TREE_HEAD..$TIP" 2>/dev/null || echo "")
if [ -n "$BEHIND" ] && [ "$BEHIND" -gt "$MAX_COMMITS" ]; then
  alert "MONITOR-STAGING-COMMIT-DRIFT" "high" \
    "STAGING COMMIT DRIFT: staging build context $TREE is $BEHIND commits behind $BASE_REF ($TREE_HEAD vs $TIP) — threshold $MAX_COMMITS. UAT findings from this tree describe code that no longer exists as shipped. Re-pin: staging-deploy.sh"
fi

# Drift B: age drift (the 6-days property).
HEAD_CTIME=$(git -C "$TREE" log -1 --format='%ct' "$TREE_HEAD" 2>/dev/null || echo 0)
AGE=$(( $(date -u +%s) - HEAD_CTIME ))
if [ "$AGE" -gt "$MAX_AGE_SECS" ]; then
  alert "MONITOR-STAGING-AGE-DRIFT" "high" \
    "STAGING AGE DRIFT: staging build context HEAD $TREE_HEAD is ${AGE}s old (threshold ${MAX_AGE_SECS}s). The context predates recent trunk work; re-pin: staging-deploy.sh"
fi

# Drift C: the recorded deploy is not the context HEAD (or was never recorded).
DEPLOYED=""
if [ -f "$STATE" ]; then DEPLOYED=$(cat "$STATE"); fi
if [ -z "$DEPLOYED" ]; then
  alert "MONITOR-STAGING-STACK-LAG" "medium" \
    "STAGING STACK LAG: no staging deploy recorded in $STATE — the staging deployer has never run, so what the stack actually serves is unknown. Run deploy/staging/staging-deploy.sh"
elif [ "$DEPLOYED" != "$TREE_HEAD" ]; then
  alert "MONITOR-STAGING-STACK-LAG" "high" \
    "STAGING STACK LAG: recorded staging deploy $DEPLOYED != staging build context HEAD $TREE_HEAD — the stack did not come from the pinned context. Re-run deploy/staging/staging-deploy.sh"
fi

# Drift D: the live stack cites a SHA that is not the context HEAD (AC-3 loop).
if [ -n "$VERSION_URL" ]; then
  LIVE_SHA=$(timeout 10 python3 -c "
import json, sys, urllib.request
try:
    print(json.load(urllib.request.urlopen('$VERSION_URL', timeout=8)).get('build_sha', ''))
except Exception:
    pass
" 2>/dev/null || echo "")
  if [ -n "$LIVE_SHA" ] && [ "$LIVE_SHA" != "unknown" ] && [ "$LIVE_SHA" != "$TREE_HEAD" ]; then
    alert "MONITOR-STAGING-LIVE-SHA-MISMATCH" "high" \
      "STAGING LIVE SHA MISMATCH: the running stack reports build_sha $LIVE_SHA but the staging build context is $TREE_HEAD — the served stack and its build context disagree. Re-run deploy/staging/staging-deploy.sh"
  fi
fi

if [ "$DRIFT" = "0" ]; then
  step "no drift: context $TREE_HEAD, tip $TIP (behind=${BEHIND:-?}, age=${AGE}s)"
fi
if [ "$DRIFT" = "1" ]; then
  exit 1
fi
step "check complete ($(date -u +%H:%M:%SZ))"
