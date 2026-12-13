# Attempt retro — lane L2863, verifier-writer round at head 587eefba77 (post develop-sync merge)

## What I tried
- Inherited state: mid-merge of origin/develop 48254f8d248f (#2869 workshop packs) into the L2863 branch; one conflict, `ATTEMPT-RETRO.md` (per-lane scratch both lanes wrote since merge base f5bf1e6b1d). Resolved by keeping this lane's retro (develop-side rows preserved in origin/develop history at 48254f8d248f), committed merge 587eefba77; no reset/clean/restore used.
- Verified no ledger damage: `git diff --numstat origin/develop -- quality/` empty after the merge.
- Re-ran the gate battery on the merged tree with CI-exact argv: pytest packages/maistro-catalog/tests (40 passed), packages/maistro-design/tests + hive test_design_packs_route.py (787 passed, 1 skipped), `ruff check .`, `ruff format --check .` (7990 files), `mypy` with ci.yml's 10-package argv (Success, 1216 files), `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (exit 0, 1196 = 1196, unclassified 0, trusted base = merge base), radon (124 = 124), suite inventory (exit 0, 22 suites, 41372 identities — no re-baseline needed), ratchet provenance, shipped-surface truth --require-clean, cross-package imports, promotion surface, merge markers, reachability, `uv lock --locked`, verify-monorepo-layout — all exit 0.
- Re-ran live DoD evidence myself rather than trusting prior claims: `uv run maistro-catalog templates`, `uv run maistro-catalog template dragons-new-friend`, `uv run maistro-catalog widgets` — all exit 0.
- First vulture run used bare argv and my `$?` captured `tail`, not the script: re-read vulture-ratchet.yml:81-85 for the true argv and re-ran with a file redirect. Lesson: pipeline `$?` lies; capture the script's exit directly.

## What worked
- The merge salvage: staged auto-merges were intact and correct; only the scratch file needed manual resolution. Branch is now a clean superset of origin/develop (5d68a9bf4c history + merge 587eefba77).
- All four issue bullets have executable evidence at 587eefba77: template variables/validation/wizard/compatible-products/versioning+lineage (tests test_template_* incl. degenerate-path ValidationError pins; live CLI render), ProductFormat spec/pricing/active (picture_book.yaml trim/bleed/binding/paper/page-bounds/pricing/is_active + test_format_*), 3 widget manifests via `create_widget_manifests()` (types.py:449) with static canonical capability refs (types.py:463/478/494; test_cli_widgets_expose_capability_refs), non-book jungle-coloring pattern through the same loader (live `templates` output + tests).
- Suite inventory needed no delta note: this branch's baseline was recorded on a tree already carrying the L2867 test content that 48254f8d248f ships, so the merged scan matches (41372 identities).

## What didn't
- The prior round's `git merge-tree` dry-run claim of "0 conflict markers" was wrong for ATTEMPT-RETRO.md — per-lane scratch files conflict by design; dry-runs over scratch files are unreliable.
- "Renders in the shell" remains proven at terminal scope only (`maistro-catalog` CLI); no hive-conductor code references maistro_catalog (grep clean), so a UI-scope reading would require #2862's core.shell split — owner call still open, recorded across three retros.

## What might work next
- A lane with merge authority can land this branch as-is (merge commit included); resolve the expected ATTEMPT-RETRO.md re-conflict at that time by keeping the landing lane's retro.
- Follow-ups stand: SQLModel persistence + maistro-server catalog endpoints; confirm UI scope of "renders in the shell" with the owner or fold it into #2860's WidgetRegistry/CompositionRuntime (WORKSPACE-CUTOVER-PLAN P0.6); migrating `# noqa: vulture -` rationales into the ledger needs the two-merge grant dance (grant first, then change).
