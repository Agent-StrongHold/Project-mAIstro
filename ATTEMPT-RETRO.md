# ATTEMPT-RETRO — #2888 slice 1+2 lane (auto-2888-2888-lightning-node-decision-1, repair round: design_coverage fixed in-branch)

## What I tried
- Salvaged the inherited mid-merge state: worktree held an in-progress `git merge b186f8b8f5`
  (develop tip, #2901/#2885 stacked-run-decisions), sole conflict `ATTEMPT-RETRO.md`, all
  #2901 files auto-staged. Backed the state up first (`../salvage-2888-1797357043/`:
  `incoming-2888-combined.patch` + all three conflict stages), resolved per house pattern
  (this lane primary, appendix pointers), committed merge `0cbc75b8bc`;
  `git diff --numstat b186f8b8 -- quality/` empty (0 rows lost).
- Did not trust prior retros' "in-branch unfixable" claim — re-derived the gate from source:
  `design_coverage()` (`scripts/check_ac_state_impl.py:843`) is the mean over taken decisions
  of reachable-criteria fractions; ADR-027 links SPEC-018 but SPEC-018 had `criteria_total: 0`
  (prose bullets, no `**AC-N**` ids), and ADR-021 contributed `Fraction(0)` with 0 criteria.
  Floor folds max over notes at the base (`--show-bounds`: 46.1598 at b186f8b8); grants read
  at the base. The gate's own failure message names the third legitimate move prior rounds
  missed: *prove the claim* (add an AC id + a `@pytest.mark.ac` test).
- Implemented issue #2888 **slice 2** (`lightning-seed-derivation-path`, commit `7688b79e6a`):
  `lightning_node m/44'/9002'/0'` + `lightning_hot m/44'/9002'/1'` in `_PATHS`, `"9002'"` in
  `_SECP256K1_COIN_TYPES` (`packages/maistro-core/src/maistro/identity/_crypto.py`), per
  ADR-027 Node-infra decision 3. Opt-in-only philosophy unchanged (lazy ImportError guard
  untouched). ADR-021 records the dated amendment + declares AC-3/AC-5 with `ac-modules`
  anchors; 4 new tests incl. byte-exact golden vectors (canonical all-abandon vector).
- Banked the measured improvement (the gate's printed remedy, not a grant):
  `quality/ac-state-notes/auto-2888-2888-lightning-node-decision-1.json` (design_coverage
  46.4747, measured_with_tests). Inventory note
  `docs/testing/inventory-notes/auto-2888-2888-lightning-node-decision-1-c68a.md` (+4).
- origin/develop moved mid-run (b186f8b8 → `91c7118ae9`, #2903 conductor fee; adds no ADR/SPEC
  so the coverage corpus is unchanged). Merged it (`5998c503af`, sole retro conflict, 0 quality
  rows lost) and re-ran the whole battery at the merged head.

## What worked
- The fix is real, in-branch, and proven with CI's exact argv at final head `5998c503af`,
  both modes: `check-ac-state.py --run-tests --ratchet` → `OK: 10 debt counters sit exactly on
  their ceilings and 1 progress counter sits exactly on its floor (folded from 59 note(s) at
  91c7118ae96e)`, design coverage 46.4747% ≥ floor 46.1598 (171 taken decisions, 86 at zero);
  `--mandate $(git merge-base origin/develop HEAD)` → "OK: every criterion this change
  declares is proven" + chain mandate OK. Corpus shows ADR-021/AC-3 and AC-5 `rung: reachable`,
  tier reachable; markers 772→774; markers_without_criterion stays 2.
- Full battery green at `5998c503af`: ruff check+format; vulture CI argv (base 91c7118,
  1195→1195); reachability 1631/75; capture-provenance verify; stale-baselines; suite-inventory
  (21 suites) + test-duplicates; adr-index, citation-status-provenance, adr-status-language,
  doc-links, backlog-consistency, ratchet-provenance (60 consumers), shipped-surface-truth
  --require-clean, spec-ac-defined-index (no drift), compliance, merge-markers,
  cross-package-imports, radon (124→124); mypy strict 1048 files; diff-coverage vs 91c7118
  (1 measured ≥90%/80%, test file exempt); targeted pytest identity+protocols 139 passed.
- `git diff --numstat origin/develop -- quality/` = only this branch's own ac-state note
  (+17/0); no baseline rows touched by this lane.

## What didn't
- First ac-state run after the code fix failed the other half: "unbanked improvement — the
  recorded bound holds slack a regression could spend" — expected; the ratchet demands banking
  any improvement. Banked, re-ran clean. Not a grant; no authorization file edited.
- `mypy packages/maistro-core/src` alone failed `maistro_bootstrap.cli` import-not-found —
  documented venv gap (L2889 retro); fixed by `uv sync --locked --all-extras` (CI parity),
  then green over CI's full 7-package list.
- The design_coverage floor was never actually in-branch unfixable: three prior rounds held
  the two-merge/grant analysis while the gate itself points at the prove-the-claim remedy.

## What might work next
- SUPERVISOR: re-queue CI on `5998c503af` — the previously failing "Quality / Acceptance
  state" job should pass with zero grant PRs needed; no `ratchet-authorizations.json` edit
  was made or is now required for design_coverage.
- Slices 3–7 remain for the epic (#2888): opt-in compose/bootstrap node service, channel
  liquidity policy, keysend send/receive transport, ADR-027 friend handshake (each with its
  slice-plan ACs); per-principal keying groundwork (slice 2) is now in place.
- If develop moves again: merge tip first, then re-run `check-ac-state --show-bounds` — the
  floor only moves if a merged change adds notes or taken ADR/SPEC criteria.
