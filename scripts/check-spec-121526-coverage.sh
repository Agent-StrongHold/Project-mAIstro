#!/usr/bin/env bash
# SPEC-121526-2cb5: 95% line coverage on implementation modules (excludes full agent_loop).
set -euo pipefail
cd "$(dirname "$0")/.."
MODULES=(
  packages/maistro-core/tests/builders/test_named_ops_turn.py
  packages/maistro-core/tests/builders/test_model_pack_schema.py
  packages/maistro-core/tests/builders/test_compound_bash.py
  packages/maistro-core/tests/builders/test_compound_bash_properties.py
  packages/maistro-core/tests/builders/test_hunk_approval.py
  packages/maistro-core/tests/builders/test_pack_refinery.py
  packages/maistro-core/tests/builders/test_spec121526_coverage.py
  packages/maistro-core/tests/builders/interactive/test_inferred_pack_dispatch.py
  packages/maistro-core/tests/builders/test_bash_guard_sandbox.py
  packages/maistro-core/tests/builders/test_interactive_execution.py
)
uv run pytest "${MODULES[@]}" \
  --cov=maistro.builders.named_ops \
  --cov=maistro.builders.packs \
  --cov=maistro.builders.lane_permissions \
  --cov=maistro.builders.hunk_apply \
  --cov=maistro.builders.bash_guard \
  --cov=maistro.security.sentinel.bash_split \
  --cov-report=term-missing \
  --cov-fail-under=95 \
  -q