## What I tried
- Froze issue #2824, assigned worktree/branch, HEAD `3b448c31fb27`, base `b51b303cface`; initial tree clean. Read supplied check-0..4 logs and frozen dispatch issue body.
- Read ADR-033, ADR-093, accepted ADR-081226-69ee, SPEC-180, boundary implementation/tests, workflow, production install routes and loop callers.
- Ran `uv sync --locked --all-extras`; all three exact-debt-ledger steps with `RATCHET_BASE_REV=b51b303cfaced2402ce528fe1c4ab2a3850e9c94`: check-ratchet-provenance.py, check-shipped-surface-truth.py, check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'.
- Ran scoped bootstrap, boundary/reachability and Hive install tests; boundary, suite-inventory and model-egress gates; minimal-answers CLI JSON; ruff check/format and git diff --check.
- Updated `REPAIR-2824.md`, inventory evidence and this retrospective only. No demonstrated source/ledger defect: no speculative code, gate, grant or ledger edits.

## What worked
- All exact-debt-ledger steps pass at the assigned HEAD/base: 1196 reviewed Vulture findings, zero unclassified; provenance 56 consumers and reachability 75/75. Reported CI failure not reproduced.
- Bootstrap: 278 passed, 5 skipped. Focused boundary/reachability: 58 passed. Hive actual-app install tests: 3 passed, 32 deselected, no skips.
- Boundary passes (12 install/8 builders); inventories pass (283/7376); CLI prints parsed maistro_install_plan with shell_commands list. Both ruff commands and diff whitespace check pass.
- Empty source diff against frozen base for non-builders wizard modules and Hive install routes supports unchanged behavior for this slice.

## What didn't
- Full issue acceptance remains unmet: `packages/maistro-bootstrap/pyproject.toml:29` still points the CLI to maistro_bootstrap.cli; no relocated wizard parity is proven.
- Core `_builders_tui.py:192-202`, RSI `local_loop.py:815-816`, `__main__.py:561`, `contained_validation.py:87,159`, evolve example `builders_swebench_live.py:36-38` still import the loop.
- Model-egress gate passes but prints "REACHABLE_ESCAPE maistro_bootstrap.builders.responses_callable" and the same for model_selector; raw calls remain at responses_callable.py:583 and model_selector.py:186,231. Ledger rows cannot honestly be removed yet.
- Guessed Hive path read failed: "ENOENT: no such file or directory" for backend/app/routes/install.py; skipped, then located/read backend/routes/install.py.
- SPEC-180's old /plan HTTP requirement conflicts with existing regression test "test_install_plan_endpoint_retired"; no endpoint resurrected. Owner walkthrough/merged acceptance evidence unavailable locally.

## What might work next
- Stop repeating the already-green exact-debt-ledger repair; use this reproduction evidence to separate CI status from missing issue behavior.
- Sequence the sibling pack-driven lanes/governed-completion seam; migrate core/RSI/evolve consumers without introducing a competing execution authority.
- Relocate wizard with CLI/session parity, delete the unused loop, then prune only genuinely removed model-egress identities and run exact CI gates/inventories again.
- Owner must supply integration/merged-commit evidence and walkthrough. This local handoff is NEEDS-REPAIR for full #2824, not integration approval.
