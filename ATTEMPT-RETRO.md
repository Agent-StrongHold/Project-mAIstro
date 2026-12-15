# ATTEMPT-RETRO — L2863 round 9 (salvage: develop-sync conflict resolution + full re-validation, head 41d2209c44)

## What I tried
- Found the worktree mid-merge with origin/develop `2d35c37280` (PR #2905 Per-Principal Balance & CoinLedger
  Integration): 7 files staged, 3 conflicted (ATTEMPT-RETRO.md, quality/reachability-baseline.json,
  quality/stale-baseline-inventory.json). No check-*.log files existed in the job dir — ran all validation myself.
- Resolved ATTEMPT-RETRO.md preserving both lanes (L2863 round-8 primary, #2889 wallet round-3 appendix —
  full text committed in merge `c6c7681a25`; both also recoverable in git history).
- Resolved the two quality ledgers to HEAD's side, then re-derived with the sanctioned adapter:
  `capture-baseline-provenance.py --mode capture` (FULL, not --only — the #2889 retro proved --only drops rows)
  → `_generated_from` 1633→1634 (merged tree = catalog lane 1633 + #2905 wallet module), unreachable set
  byte-identical to origin/develop (75 entries), inventory sha256 + frontier re-pinned. Committed the re-derivation
  as `41d2209c44` (merge itself is `c6c7681a25`; `git diff --numstat origin/develop -- quality/` = exactly 1/1 + 2/2).
- Gate battery at committed head, CI argv: ruff check / format --check clean (8042 files);
  check-suite-inventory ok (22 suites, 41681 ids); check-reachability 1634/75 exit 0; check-stale-baselines ok 3;
  capture --mode verify ok 3; check-reachability-dispositions OK (28 groups / 75 modules);
  vulture (RATCHET_BASE_REV=origin/develop, `packages/*/src --min-confidence 60 --exclude '*/third_party/*'`)
  1195→1195 exit 0, baseline byte-identical to develop; check-ratchet-provenance OK (60 consumers);
  check-shipped-surface-truth complete; mypy (7-package AGENTS.md command) clean (1047 files).
- Tests: `packages/maistro-core/tests/agents/test_wallet_balance.py + test_coin_ledger_conformance.py` → 41 passed
  (incoming #2905 surface); `packages/maistro-catalog/tests` → 43 passed; merged `protocols/__init__.py`
  semantically clean (catalog package: 0 files changed by the merge).
- Re-proved the formal-conformance merge_group payload on a dedicated pgvector/pg18 container (:54329,
  CI's image/credentials/DSN): alembic upgrade head rc=0 (→ rev 076); `pytest formal/models/ -q --timeout=300
  --hypothesis-seed=0` → **672 passed** (82s); `extension_lifecycle_proof.py` → PROVED 13/13 stages, 62/62 checks.
- Live acceptance smoke at this head: `maistro-catalog template dragons-new-friend` (typed required/optional vars,
  4 wizard_steps, compatible_products, version 1); `--json widgets` → 3 widgets, canonical refs only
  (`catalog.product.configure`, `catalog.template.wizard_step`, `catalog.browse`/`catalog.select`);
  `--json format picture_book` → trim/binding/page_bounds [32,800]/retail/is_active.

## What worked
- The "develop sync conflict preserved" block is fully resolved: merge committed (`c6c7681a25`) + capture
  re-derivation committed (`41d2209c44`); tree clean; origin/develop now an ancestor of HEAD.
- All locally-runnable gates green at the committed head (list above with exit codes/counts).
- formal-conformance: every step except the pull_request-only freeze re-proven green on the merged tree;
  freeze reproduced with CI semantics (`--base 2d35c37280`, no label) → exit 1 "…require the
  m1-convergence-exception label: Product catalog" — exactly the known PR-side-only failure (rounds 5–8).

## What didn't
- The freeze cannot be cleared in-tree: the exception comes from the PR #2873 label + the four body markers —
  GitHub mutations are prohibited for workers. Nothing left to repair in the tree.
- `uv venv` does not seed pip (`/tmp/venv-2863r9/bin/pip: No such file or directory`) — used
  `uv pip install --python <venv>` instead; replica venv then matched CI's installs.
- First CLI smoke used wrong arg order/slug (`--json` must precede the subcommand; slug is `dragons-new-friend`).

## What might work next
- Supervisor (GitHub-side, only remaining step): add label `m1-convergence-exception` to PR #2873 AND append
  to the PR body the four markers required by quality/m1-convergence-freeze.json (`Architecture rationale:` /
  `Canonical owner:` / `Disposition owner:` / `Retirement/convergence path:`) — label alone never authorizes;
  `validate_exception_plan` fails closed on missing markers. After that, formal-conformance passes on pull_request.
- Follow-ups unchanged from rounds 5–8: SQLModel persistence + maistro-server catalog endpoints for the catalog package.
- Any future slice adding a production module must end with a FULL `capture-baseline-provenance.py --mode capture`
  plus a quality/ row-count diff vs origin/develop (proven twice now: #2905 lane and this round).
