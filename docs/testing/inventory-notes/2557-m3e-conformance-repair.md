---
inventory-delta:
  tests/: +30
---

# #2557 focused repair checkpoint

Scope frozen: issue #2557 only; existing conformance checker, its adjacent tests,
and inventory notes. No sibling implementations, ledger/grant edits, or GitHub
mutations. Starting head: `e3c2fdf8bb8453bffbd5db1dbaeca90c46bcfc99`.
The initial worktree was clean; both prior commits are preserved.

Prior attempt diagnosis: the previous worker implemented the exit instrument but
could not prove issue-wide completion because the Project-first production
implementation and browser/UAT evidence were absent. Do not repeat an open-ended
sibling implementation attempt. Inspect the existing instrument for concrete
fail-open behavior, repair the smallest evidenced defect, and report the remaining
acceptance blockers honestly.

The supplied job directory contains no `check-*.log` files. Driver-check results
are therefore unavailable; validation below must be executed locally.

## Evidence and bounded repair

Repository instructions, full issue/comment snapshot, adjacent checker/tests,
accepted ADR-081226-9944 (canonical ownership) and ADR-081226-69ee (execution)
were read. This change only validates exit evidence; it neither executes work nor
changes Project ownership or authorization. No ADR/issue reconciliation needed.

A fresh CLI reproduction found a real false-positive: `exit_ready=true`, all five
specialized claims `null`, and `uat={"evidence_class":"uat-record"}` printed
`closure claim substantiated by real evidence` and returned **0**, even against
an empty temporary root. `validate()` only checked missing keys, then silently
skipped non-object claims. This round repairs that claim-shape bypass and adds
negative controls through the public CLI for each required claim's malformed
shape. Existing production implementations remain out of scope.

Independent production inspection: `AppShell.tsx:39-99` still has legacy
subsystem navigation and no Projects destination; the e2e directory still has
nine legacy-surface specs. The full acceptance sweep and validation outcomes
are recorded below.

## Regression evidence and counts

Added 30 collected cases: each of six required claims is independently replaced
with JSON null, an array, a string, a number, or a boolean in an otherwise valid
synthetic claim. Tests invoke `main()` and require both exit 1 and the specific
malformed-claim diagnostic (not some unrelated evidence failure). The synthetic
tree is a structural-validator fixture, **not** production acceptance evidence.

- `uv run pytest tests/test_check_m3e_conformance_exit.py -x -q`: **52 passed**.
- Regression control: loaded the unmodified checker from starting commit
  `e3c2fdf8bb8453bffbd5db1dbaeca90c46bcfc99` in memory and injected it into the
  new parameterized test via a pytest collection plugin. `-x` fails immediately
  at `[None-nav-gate]`: original CLI returns 0 where 1 is required. No checkout
  files were reverted, replaced, or discarded to execute this control.
- `uv run ruff check .`: **passed**.
- `uv run ruff format --check .`: **7667 files already formatted**.

An initial guessed ADR filename was not found; skipped. The actual referenced
`docs/adr/ADR-081426-b1d3-project-scope-tree.md` was then read in full.

## Final validation

- `uv run pytest tests/test_check_m3e_conformance_exit.py tests/test_check_workspace_retirement.py tests/test_check_suite_inventory.py -x -q`:
  **160 passed**; only existing pytest/asyncio deprecation warnings.
- `uv run python scripts/check-suite-inventory.py --suite tests/`: **passed**,
  **7179 collected**, matching the existing 7149 plus this note's 30; no copied
  test evidence. Only the affected root suite was collected, not service suites.
- `uv run python scripts/check-doc-links.py`: **passed**, 0 broken relative links.
- `uv run python scripts/check-workspace-retirement.py`: **passed**, 89 entries,
  tolerated imports unchanged at **78 -> 78** versus supplied base `3caeb79dd`.
- Public `main()` with the committed honest-incomplete ledger: **exit 0**, prints
  NOT exit-ready. The original empty-root/null-claim reproduction after repair:
  **exit 1**, five specific non-object claim findings.
- Actual-tree nav control: **19 findings**, including no Projects entry and 18
  unapproved legacy destinations (only Settings approved in this control).
- No `ModuleRegistry`, `module_registry`, or `CompositionRuntime` matches in
  `packages/hive-conductor`; no checker wiring in `.github/workflows`. Naming
  searches are discovery evidence, not proof of behavioral conformance.

## Acceptance sweep and handoff

| Issue criterion | Executed evidence / limitation |
| --- | --- |
| Home/Projects primary navigation, extensible module registration, reject subsystem pages | Actual `AppShell.tsx:39-99` still has the legacy rail; nav control rejects it. Extensible registration **UNVERIFIED**, not implemented by this repair. |
| Versioned owner HTML/provenance, faithful canonical fixture, desktop/mobile light/dark visual/accessibility checks | Checker-resolved `docs/product/reference/rooted-craft-co.html` **does not exist**. Production fixture fidelity and full visual matrix **UNVERIFIED**; no screenshots manufactured. |
| All named production browser journeys | Nine existing specs; inspected term matches only find old Widget Endpoints in `platform.spec.ts`, not Project composition. `App.tsx:192` routes Home; no Projects route match. Required journeys **UNVERIFIED**, not run against a production deployment. |
| Identity, two instances, revision conflict, Project isolation, stale streams, hostile payload, immutable pin | All seven required production scenarios **UNVERIFIED**. Structural gate tests are not runtime/browser acceptance evidence. |
| Complete migration inventory, no mock/skipped/unavailable/token-only/isolated closure, merged commit/AC/test links, staged features and M1/M2 preserved | **Partial only**: 52 checker tests pass, including forbidden-class controls and 30 new shape controls; retirement ratchet unchanged. Migration completeness, merged ancestry, staged-feature parity and all M1/M2 gates **UNVERIFIED**. |
| DoD: production browser tests and negative controls in CI; integrated UAT | **UNVERIFIED / blocked**: no M3-E checker wiring in workflows; no new production runs or owner UAT artifact supplied. |

Residual risk: this remains a structural evidence checker, not proof that a CI
URL really ran the cited test at a merged SHA, that artifact contents establish
visual fidelity, or that an arbitrary admissible-class label is truthful. Its
synthetic positive fixture deliberately uses placeholder files, so a green unit
suite must never be called production exit proof. No quality ledgers or grants
were edited, and no sibling implementation was attempted.

Disposition: **BLOCKED for issue-wide completion**, with a locally repairable
false-positive fixed. Next work is production sibling convergence and real
CI/UAT evidence binding, not another cosmetic verification note. Snapshot
progress: checked 1 issue; done 1 bounded repair; skipped 0 issues; unresolved
issue-wide acceptance blockers as listed above.
