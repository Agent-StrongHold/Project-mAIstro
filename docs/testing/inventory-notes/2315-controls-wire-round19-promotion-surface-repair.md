---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 19: promotion-surface repair (constants.py off the promotion closure)

No test added, no test removed, zero suite delta. This round repairs the one
deterministic gate failure the round-18 head (`66f2003c7`) carried:
`scripts/check-ratchet-provenance.py` failed because
`check-promotion-surface-provenance.py` reported `maistro.constants` reachable
from the promotion path and neither protected nor baselined (66 tolerated at
base `13dd8e660` -> 67 unprotected at candidate).

## Why the branch created the edge

`origin/develop` has zero `src` importers of `security.trust_boundary`, so
`trust_boundary.py`'s import of `maistro.constants` never put the constants
module inside the promotion closure there. Round 17 wired `trust_boundary` onto
the production sandbox path (`tools/sandbox/server.py`, `tools/sandbox/microvm.py`
— the substantive #2315 change), which dragged `maistro.constants` into the
closure through two edges: the direct `from maistro.constants import
PERMISSION_TTL` in `server.py`, and the transitive
`trust_boundary.py -> maistro.constants` edge. The two-merges rule forbids
authorizing the new tolerated row inside the same PR (a grant never authorizes
the change that introduces it), so the repair removes the edges instead.

## The repair

1. `tools/sandbox/server.py`: dropped the `PERMISSION_TTL` import. The lazy
   mint fallback now bounds the grant by the container's own TTL period
   (`container.ttl`) instead of a module default — the same derivation
   `_workspace_grant` already uses for the remaining-lifetime branch, so the
   grant can never name a lifetime the container did not have. Behavior is
   unchanged for default-TTL containers (3600) and strictly tighter for
   shorter ones.
2. `security/trust_boundary.py`: dropped the
   `from maistro.constants import PERMISSION_MAX_INPUT, PERMISSION_TTL` edge.
   The defaults are declared in the module that enforces them:
   `DEFAULT_GRANT_TTL_SECONDS = 3600`, `MAX_TASK_DESCRIPTION_CHARS = 50_000`,
   with a comment naming the promotion-surface reason so the import is not
   "helpfully" re-added.
3. `constants.py`: removed `PERMISSION_TTL` and `PERMISSION_MAX_INPUT` — with
   edge (1) and (2) gone they have zero importers repo-wide, and
   `check-vulture-baseline.py` (CI args: `packages/*/src --min-confidence 60
   --exclude '*/third_party/*'`) flagged exactly those two identities as new
   unbanked debt. Deleted as genuinely dead rather than banked, so the vulture
   ledger is untouched.
4. `SECURITY.md`: the two resource-limits rows now cite the enforcing module
   (`security/trust_boundary.py`, `MAX_TASK_DESCRIPTION_CHARS` /
   `DEFAULT_GRANT_TTL_SECONDS`); `check-security-inventory.py` re-run green.

## Gate evidence (CI arguments, this head)

- `uv run python scripts/check-promotion-surface.py` (ci.yml `python3 scripts/check-promotion-surface.py`): RC=0, `promotion surface: ok`, no `constants` in the closure.
- `uv run python scripts/check-ratchet-provenance.py` (vulture-ratchet.yml): RC=0, all ten sub-gates `OK`, including "466 promotion-path module(s), no candidate-approved tolerance expansion".
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (vulture-ratchet.yml exact args): RC=0, 1208 reviewed identities -> 1201 findings.
- `uv run python scripts/check-security-inventory.py`: RC=0, 26 inventory rows match the code.
- `uv run python scripts/check-reachability.py`: RC=0, 1562 production modules, 75 unreachable.
- `uv run ruff check .` / `uv run ruff format --check .`: clean.
- `uv run mypy` over the seven documented package src trees: no issues in 999 files.
- Targeted pytest: the five suites touching the changed modules (sandbox server, microvm, trust_boundary, wire-2315, park-2315): 84 passed. `packages/maistro-core/tests/security` + `tests/tools`: 2047 passed, 29 skipped. Full `packages/maistro-core/tests`: 18530 passed, 1394 skipped, 7 xfailed.
