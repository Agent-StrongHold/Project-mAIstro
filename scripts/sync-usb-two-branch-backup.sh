#!/usr/bin/env bash
# Sync a minimal USB backup: only develop + agent/wip-workspaces-home-goal-commit.
# Uses a bare repo (no working tree) to save space on slow/removable media.
set -euo pipefail

USB_ROOT="${USB_ROOT:-/Volumes/USB321FD}"
BACKUP_DIR="${USB_BACKUP_DIR:-${USB_ROOT}/Project-mAIstro-backup.git}"
ORIGIN_URL="${ORIGIN_URL:-https://github.com/Agent-StrongHold/Project-mAIstro.git}"
BRANCHES=(
  develop
  agent/wip-workspaces-home-goal-commit
)

if [[ ! -d "$USB_ROOT" ]]; then
  echo "USB not mounted at $USB_ROOT — plug in the drive or set USB_ROOT." >&2
  exit 1
fi

if [[ ! -d "$BACKUP_DIR" ]]; then
  echo "Initializing bare backup at $BACKUP_DIR"
  git init --bare "$BACKUP_DIR"
  (
    cd "$BACKUP_DIR"
    git remote add origin "$ORIGIN_URL"
    git config remote.origin.fetch '+refs/heads/develop:refs/heads/develop'
    git config --add remote.origin.fetch \
      '+refs/heads/agent/wip-workspaces-home-goal-commit:refs/heads/agent/wip-workspaces-home-goal-commit'
    for b in "${BRANCHES[@]}"; do
      git fetch origin "$b:$b"
    done
  )
fi

echo "Fetching into $BACKUP_DIR ..."
(
  cd "$BACKUP_DIR"
  for b in "${BRANCHES[@]}"; do
    git fetch origin "$b:$b"
  done
  echo "Tips:"
  git for-each-ref --format='%(refname:short) %(objectname:short) %(committerdate:relative)' refs/heads/
  du -sh .
)