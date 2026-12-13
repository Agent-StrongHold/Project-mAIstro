## What I tried
- Verifier/writer round for #2724 at job `499831c651a6432bb66de248f7465dd9`, starting head `72482cf95a` (tree dirty with an in-progress develop sync merge, MERGE_HEAD `48254f8d248f`, conflict only on per-lane scratch `ATTEMPT-RETRO.md`, #2867/#2869 implementation staged).
- Salvaged the merge: resolved the documentation-only conflict preserving both lanes' retro content, committed the merge as `8f07e4d98d` with the staged implementation intact. No reset/clean/restore.
- Re-ran the #2724 acceptance battery at the merged head (all `uv run`, long timeouts): ruff check+format; CI-exact vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`); CI-exact xenon after installing it (`uv pip install xenon` — worktree venv ships base deps only; first run was a masked false green); radon/promotion/reachability/shipped-surface/suite-inventory gates; mypy 7-package argv; certification gate default + `--gate`; targeted pytest: maistro-design suite, `test_design_packs_route.py`, #2724 composition/settlement/OIDC/certification pack, hive `hitl or interaction`, `tests/test_complexity_gate_scope.py`; real-PG battery (`MAISTRO_REQUIRE_PG_LEGS=1`, DSN from `docker inspect` of `maistro-2724-fe241628-pg`, asyncpg-verified `alembic_version=077`).
- Checked the stale driver finding (job a4641f0 `check-1.log`, ruff C901 `lifespan` in `hive-conductor/backend/main.py`) against this head; updated `docs/testing/issue-2724-current-attempt.md` with this round's evidence.

## What worked
- Merge commit `8f07e4d98d`: tree clean; #2867 packs/pins/inventory notes preserved.
- All gates green: ruff clean; vulture 1196=1196 unclassified 0; xenon 124 blocks = `XENON_BASELINE: 124` (module+average clean); radon 124=124; promotion/reachability/shipped-surface exit 0; inventory ok (21 suites / 41628 identities); mypy clean (1042 files).
- Certification gate: default exit 0 — ADMISSIBLE 9/9 at `8f07e4d98d9678cf0bdc23b19a657dc7acc76ee0`; strict `--gate` exit 1 as designed (`exit_ready=false`, `candidate_sha=null`, `claims={}`).
- Tests: design 782 passed/1 skipped; design packs route 5; #2724 pack 199 passed; hive hitl-or-interaction 169 passed; complexity scope 5; real-PG battery **146 passed, 0 skipped** (interactions, human-branch, replicas, continuation, OIDC door, process restart, composition).
- Stale C901 finding does not reproduce: `ruff check packages/hive-conductor/backend/main.py` passes at this head.

## What didn't
- This job's directory again contains **no `check-*.log` files** — driver validation cannot be inspected; recorded honestly.
- First xenon invocation passed vacuously (spawn failure masked by `|| true`, count 0 vs baseline 124); caught by inspecting the log and re-running after install.
- Owner-evidence boundary unchanged: deployed email → Entra AND Google → scoped browser UI → policy-required exact-effect signing → canonical continuation UAT, and green hosted CI at the exact candidate, remain UNVERIFIED and unproducible from a lane that may not push and has no deployed provider test bed. No code defect is evidenced anywhere in the tree.

## What might work next
- Release owner supplies completed green hosted CI pinned to the candidate and the deployed email → Entra AND Google → scoped UI → exact-effect signing → canonical continuation positive/negative UAT; only then record truthful pinned claims and rerun strict certification (`--gate`).
- Do not bank missing evidence, weaken gates, or repeat local-only rounds expecting release certification — four consecutive rounds now confirm the same owner boundary.
- If a future lane sees a masked gate green, verify gate output content (e.g. xenon count vs baseline), not just exit status.
