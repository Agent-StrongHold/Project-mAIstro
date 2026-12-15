#!/usr/bin/env bash
# Fail if expected monorepo paths are missing (CI / local sanity).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

missing=0
need() {
  if [[ ! -e "$1" ]]; then
    echo "missing: $1" >&2
    missing=1
  fi
}

need packages/maistro-core/pyproject.toml
need packages/maistro-server/pyproject.toml
need packages/maistro-turing/pyproject.toml
need packages/maistro-canvas/pyproject.toml
need packages/maistro-bootstrap/pyproject.toml
need packages/maistro-registry/pyproject.toml
need packages/maistro-evolve/pyproject.toml
need packages/maistro-ext-harness/pyproject.toml
need packages/maistro-ext-sdk/pyproject.toml
need packages/core.shell/package.json
need packages/core.host/backend/requirements.txt
# The core.host + core.shell cutover removed the hive-conductor application
# package: neither the old name nor a leftover copy may reappear.
if [[ -e packages/hive-conductor ]]; then
  echo "forbidden: packages/hive-conductor still exists (cutover regression)" >&2
  exit 1
fi
need docs/specs/README.md
need pyproject.toml

if [[ "$missing" -ne 0 ]]; then
  exit 1
fi
echo "ok: monorepo layout"
