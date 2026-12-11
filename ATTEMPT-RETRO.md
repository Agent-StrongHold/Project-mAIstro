## What I tried
- Revision 5 of the epic #15 decomposition lane (L15): only `ATTEMPT-RETRO.md`,
  `docs/planning/epic-15-slices.md` and `epic-15-slices.json` touched; no product
  code, tests, ledgers, or ADR/spec edits; no GitHub requests or mutations.
- Inherited state: merge of `origin/develop` (`321354779f`) in progress with
  `both modified: ATTEMPT-RETRO.md`. Backed the conflict text up to
  `../incoming-15-retro-conflict-r3.txt` before resolving (no checkout/restore/clean).
- Proved zero product-code drift between revision-4 base `444e6f4a5d` and the
  assigned base `321354779f`: `git diff --stat 444e6f4a5d 321354779 -- packages/
  scripts/ alembic/ quality/` is empty (only sibling `docs/planning/epic-*` + retro).
- Revalidated the deliverable at the merged head: JSON schema script (7 items,
  exact keys `{slug,title,p}`, unique kebab slugs, valid priorities); MD/JSON 1:1
  heading/priority match; `check-doc-links.py` (0 broken); `check-adr-index.py`
  (OK); `check-backlog-consistency.py` (167 items); Ruff check/format clean.
- Re-ran all four egress gates with identical counts (49 sites 2/33/10/4; 16
  model modules 9 escapes/6 unreachable/1 approved; design 38+4; harness exit 0),
  model gate with `RATCHET_BASE_REV=<321354779f full SHA>`.
- Re-opened all production citations at the synced head; re-ran the eight core
  suites (134 passed, 45 skipped, all PG-DSN skips) and eval-judge authorization
  (32 passed).
- Updated the MD provenance to revision 5 and resolved the retro to this lane.

## What worked
- The conflict was the known shared-retro collision; resolving to the L15 side
  preserved all prior work. The merge commit will land with a clean tree.
- Every revision-4 evidence claim reproduced green at the new head with identical
  numbers — the plan needed no substantive change, only provenance lines.
- The base-advance delta being docs-only made re-validation cheap and decisive.
- `git show HEAD:ATTEMPT-RETRO.md` reconstruction avoided any destructive git op.

## What didn't
- Inherited status: "You have unmerged paths." Conflict: `ATTEMPT-RETRO.md`
  (both modified against `321354779f`). Resolved in place this attempt.
- First heading-regex probe (`^## Slice \d`) found 0 headings — the MD uses
  `### N. `slug` — P?`; corrected the checker rather than the plan.
- `services/graph_runner.py:33` is abbreviated relative to
  `packages/hive-conductor/backend/`; verified content is exact (`_build_llm_call
  = _legacy_dag_node._build_llm_call`) — noted, not an error.
- PostgreSQL skips persist ("set MAISTRO_TEST_PG_DSN to a PostgreSQL DSN"):
  quota/prompt/PG behavior stays UNVERIFIED in this docs-only lane.

## What might work next
- Supervisor validates `docs/planning/epic-15-slices.json` (7 slugs, priorities
  P0×5/P1×2) and seeds them; owner reviews `docs/planning/epic-15-slices.md`.
- Slice 1 first: mounted-route regression forbidding the legacy builder, shown
  failing pre-fix; governed seam or zero-dispatch refusal. Never mistake
  injected-caller authorization tests for default-egress proof.
- Slice 5 needs real PostgreSQL evidence (`MAISTRO_TEST_PG_DSN`); slices 2–4
  current reachability/ownership with no ordinary-lane ledger edits/self-grants.
- Slice 6: replay adversarial harness cases. Merge approval, implementation
  acceptance and issue closure remain owner actions. Progress: checked=1, done=1,
  skipped=0, errors=0 (decomposition handoff only).
