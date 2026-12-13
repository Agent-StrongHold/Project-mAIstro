# Issue #2824 repair checkpoint

Frozen scope: issue #2824 only; assigned branch `auto-2824-2824-split-maistro-bootstrap-the-install-wizard`, starting HEAD `3b448c31fb27e1ce783c3fe4a86250ffbf67b95a`, base `b51b303cfaced2402ce528fe1c4ab2a3850e9c94`. No GitHub mutations or re-enumeration. Worktree initially clean.

Assigned repair: reproduce `exact-debt-ledger` with CI arguments; repair only demonstrated defects (reviewed vulture ledger amendments explicitly permitted). Inspect current wizard/builders boundary, relevant ADRs, tests, and frozen dispatch issue criteria. Validate existing slice separately from full issue completion. Planned deliverables: evidence-driven source/ledger fixes if needed, this checkpoint, ATTEMPT-RETRO.md, and a local commit.

Driver logs inspected: check-0 dependency sync removed bootstrap and optional tooling; check-1 ruff passed; check-2 format passed (7953 files); check-3 14 boundary tests passed; check-4 bootstrap inventory 283 passed. These logs do not prove the reported failing gate or issue completion. Prior retrospective claims are unverified until rerun.

Assumption: this is the writer repair round (not the read-only verifier role). Prior incomplete relocation and coding-loop retirement will not be declared complete merely because the CI repair passes.

## Reproduction checkpoint

- Read frozen issue body: five acceptance criteria require a bidirectional boundary gate; relocated SPEC-180 parity; migrated consumers; removed/truthfully dispositioned model-egress entries with no retired raw HTTP; unchanged install UX. Evidence also requires merged commits and an owner walkthrough (not available in this local writer lane).
- Read ADR-033, SPEC-180, boundary implementation and its 19 parameter-expanded tests, workflow `vulture-ratchet.yml`, existing inventory note. Existing production slice only freezes/builds a boundary; it does not relocate or retire the loop.
- `uv sync --locked --all-extras` passed (restored bootstrap and 10 optional tools removed by driver sync).
- `RATCHET_BASE_REV=b51b303cfaced2402ce528fe1c4ab2a3850e9c94 uv run python scripts/check-ratchet-provenance.py` passed: 56 consumers classified, all delegated ratchets green, reachability 75/75. Full log: `/tmp/2824-provenance.log`.
- `RATCHET_BASE_REV=b51b303cfaced2402ce528fe1c4ab2a3850e9c94 uv run python scripts/check-shipped-surface-truth.py` passed; same environment with `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` passed: 1196 findings, 1196 reviewed, zero unclassified. All three exact-debt-ledger steps are green at the assigned starting HEAD; no ledger amendment is warranted.
- `uv run pytest packages/maistro-bootstrap/tests -x -q`: 278 passed, 5 skipped; focused boundary/reachability tests (`tests/test_check_bootstrap_boundary.py tests/test_check_reachability.py tests/test_reachability_baseline_identity.py`): 58 passed. Warnings: pytest-asyncio unset fixture-loop scope and anyio deprecated CallSpec2.
- `uv run python scripts/check-bootstrap-boundary.py`: passed (12 install / 8 builders). `check-suite-inventory.py --suite packages/maistro-bootstrap/tests --suite tests/`: passed (283 / 7376; 7659 unique IDs). No tests added, so inventory delta unchanged.
- `uv run python scripts/check-model-egress.py`: passed but explicitly classifies both bootstrap modules as REACHABLE_ESCAPE. Raw calls remain at model_selector.py:186,231 and responses_callable.py:583. A green ratchet is NOT retirement evidence.
- CLI SPEC-180 command with minimal YAML and `--json` passed; parsed kind=maistro_install_plan and shell_commands list. Git diff against the frozen develop base is empty for non-builders wizard Python and Hive install routes: no install behavior change in this slice.
- Consumer migration criterion fails structurally: core `_builders_tui.py:192-202`, RSI `local_loop.py:815-816`, `__main__.py:561`, `contained_validation.py:87,159`, evolve example `builders_swebench_live.py:36-38` still import the loop. Relocation criterion fails at `packages/maistro-bootstrap/pyproject.toml:29` (entry point still maistro_bootstrap.cli).
- Read ADR-093 and accepted ADR-081226-69ee: no competing loop/scheduler will be introduced to conceal migration gaps. Missing guessed Hive `backend/app/routes/install.py` path: not found; skipped. Located actual `backend/routes/install.py` and read it. SPEC-180's old `/plan` HTTP criterion conflicts with the existing route and regression test `test_api.py:277-288`, which intentionally retire it; this predates this branch. Validate actual session behavior without resurrecting that endpoint.
- `uv run ruff check .` and `uv run ruff format --check .` both passed. `git diff --check` passed.
- `uv run pytest packages/hive-conductor/backend/tests/test_api.py -k 'install_' -x -q`: 3 passed, 32 deselected, no skips. Actual app tests cover authenticated session GET/POST, unknown-key 422, and the intentionally retired `/plan` endpoint (404/405).

## Final handoff

Reported CI failure is **not reproduced** on the frozen branch/base. No source, gate, grant, or ledger edits are justified by the current evidence; only verification/handoff documentation is changed. Do not equate this with issue completion. Verdict: **NEEDS-REPAIR** for the full issue, not MERGE-READY.

Acceptance:
1. Bidirectional package-boundary enforcement: proven by live gate and existing negative tests (19 boundary tests included in 58 focused passes), wired at `.github/workflows/ci.yml:791`.
2. Relocated SPEC-180 parity: **UNMET** (wizard remains in bootstrap). Existing-location parity passes (278 bootstrap tests, CLI JSON command, 3 HTTP tests); no relocated package was tested.
3. Former consumers migrated/no loop imports: **UNMET** (production imports listed above).
4. Model-egress retirement: **UNMET** (both rows remain at `quality/model-egress.json:8-9`, scanner reports reachable raw model calls). The ledger comment already calls model_selector an intentional operator diagnostic; responses_callable remains a product escape, and the no-raw-HTTP condition is not satisfied.
5. Unchanged install behavior for this slice: proven by empty wizard/route source diff and existing CLI/API tests. Full relocated behavior remains unverified.
6. Merged-commit evidence and owner walkthrough: **UNVERIFIED**; local writer lane cannot approve integration or perform owner acceptance.

Next actionable work: owner/coordinator must sequence the sibling pack-driven lanes/governed-completion seam and migrate core/RSI/evolve consumers, relocate the wizard with CLI/API parity, delete the loop, and prune only model-egress identities actually removed by that migration. Do not re-run this same CI repair unchanged expecting it to deliver those missing features. No new tests in this attempt; existing inventory deltas remain unchanged.

Progress: checked=1 issue, done=0 full issues (CI reproduction complete), skipped=0 issues, errors=0 validation commands; next=relocation and consumer migration/retirement. Local commit will include this report, updated inventory evidence, and the mandatory retrospective.
