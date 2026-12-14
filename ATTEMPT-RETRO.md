## What I tried
- Salvage-first (the named previous block): found the worktree mid-merge — MERGE_HEAD `09ad85d61e` (the lane's develop base, one commit: #2889 decomposition), conflicted `ATTEMPT-RETRO.md`, staged `docs/planning/epic-2889-slices.{md,json}`. Completed the merge, did not restart: resolved the conflict per house pattern (L2724 retro primary, #2889 retro as labeled full-text appendix below), kept develop's planning files → commit `5b13362dee`.
- Ledger safety proven, not assumed: `git diff 0d811a2355..09ad85d61e -- quality/` is empty (develop added no rows since the merge base), so the branch-side 24-row `durable-table-retention.json` delta (this lane's own alembic-077 invite rows) survives; post-merge `git diff --numstat 09ad85d61e HEAD -- quality/` = exactly those 24 rows, nothing lost.
- Re-ran the full #2724 battery at `5b13362dee`: ruff check/format (8139 files), CI-exact vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`, 1195=1195, never_allowlist 0), certification `--json` preflight (ADMISSIBLE, landed 9/9, missing=[], certified=false) + strict `--gate` (exit 1, intended unclaimed-ledger refusal), suite inventory (21 suites match, 0 duplicates), doc links (0 broken), `git diff --check`, focused pack **305 passed, 1 xfailed**, real-PG pack **47 passed** on a FRESH pg18 DB `cert2724_5b1336` (port 55562) migrated zero→alembic `077` with `MAISTRO_REQUIRE_PG_LEGS=1`, hive HITL/interaction **169 passed**.
- Checked issue comments through dispatch capture 2026-12-14T21:57Z (710 total): only prior attempt retros + progress markers; no new owner CI/UAT evidence.
- Wrote `docs/testing/issue-2724-validation-5b13362d.md` (exact commands, paths, acceptance disposition, candidate SHA). No tests added; no inventory delta required.
## What worked
- Merge completion at the exact lane base: `git log --oneline -3` = `5b13362dee` (merge), `09ad85d61e` (develop base), `5dd8b4e45c` (prior battery) — zero work lost from the six prior aborted attempts.
- Every gate green at the new head with counts identical to the `200708b451` battery (305+1xf / 47 / 169 / 1195=1195 / 21 suites), so the develop sync is validated non-regressive.
## What didn't
- Supplied job directory contains no `check-*.log`; driver verification is unavailable, not assumed green.
- AC4 remains owner-blocked: hosted CI and deployed email → Entra AND Google → scoped UI → exact-effect signing positive/negative UAT pinned to a candidate do not exist in dispatch; strict certification therefore cannot be truthfully claimed.
- The pre-existing branch-side `durable-table-retention.json` delta (24 rows vs develop) is outside the explicit vulture-ledger exception; not edited.
## What might work next
- Owner must supply green hosted CI and deployed Entra AND Google → scoped UI → exact-effect signing UAT pinned to a candidate SHA; then run `python scripts/check-external-interaction-certification.py --gate` against truthful claims.
- Do not repeat local-only repairs without an actual failing gate or new owner evidence; no vulture/ledger amendment warranted.
- Checked 1 issue; bounded validation complete; certified 0; skipped 0; unexpected errors 0. BLOCKED on owner artifacts.

## Historical appendices (full text preserved in git history at `dc22f00ec1` / `200708b451` / `5dd8b4e45c`)
- **L2724 prior rounds (through `9ab9147442`)**: eb86a486 battery — vulture exit 0 (no ledger amendment justified), 301+47+169 packs green, real-PG at reused DB `cert2724_c7d49` alembic 077, AC4 owner-blocked.
- **L2724 `200708b451` round** (`5dd8b4e45c`): synced develop base `0d811a2355`; full battery green (305+1xf focused, 47 real-PG fresh-migrated to 077, 169 hive, vulture 1195=1195, preflight ADMISSIBLE 9/9); AC4 owner-blocked.
- **#2888 decomposition lane** (`5fe850ae09`): epic-2888-slices.{md,json}, evidence-first, doc links/ruff green.
- **L2886 lane** (`0d811a2355`): run-scoped approval decision — ADR-121426-1c9d, `_enforce_approval` identity guard, 4 refusal tests (+4 inventory recorded), full local battery green at `02b0b9749b`.

---

## Historical appendix — #2889 decomposition repair round 2 (auto-2889-2889-decomposition @ 8bb5b86db7), full text at `09ad85d61e`

**# ATTEMPT-RETRO — #2889 decomposition repair round 2 (auto-2889-2889-decomposition @ 8bb5b86db7)**

**What I tried**
- Develop sync (the named previous block): found the worktree mid-merge with a stale MERGE_HEAD (`5fe850ae09`, one commit behind `origin/develop` `0d811a2355`) and a conflicted `ATTEMPT-RETRO.md`. Resolved per house pattern (this lane primary, other lanes' retros as appendices) and committed `683040f48a`; then `git merge origin/develop` brought `0d811a2355` (L2886 approval guard + ADR-121426-1c9d), same single-file conflict, resolved and committed `8bb5b86db7`. Branch now 4 ahead / 0 behind origin/develop; `git diff --numstat origin/develop -- quality/` = 0 rows (no ledger drift); worktree clean.
- Focused re-validation of the deliverables at the merged head: JSON+MD contract assertion (7 slices, exact `{slug,title,p}`, P0–P3, kebab slugs, slugs match md headings); `uv run ruff check .` pass; `uv run ruff format --check .` 8022 files formatted; `uv run python scripts/check-doc-links.py` 4026 files / 0 broken; `uv run pytest packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py packages/maistro-core/tests/agents/test_coin_ledger_conformance.py -x -q` → 13 passed.
- Claim re-verification against reachable production code: `protocols/coins.py:67` CoinLedger still exactly one method (`charge_usage`), matching the issue's premise; `runs/admission.py:85 admit_direct_work` + `runs/chat_admission.py` exist, no `graph/admission.py`; no `quota_pacing`/`shadow_price`/`fleet_ops` in packages/*/src (Slice 6 "new in this epic" annotation holds); all 7 cited ADRs exist — note the issue body's "ADR-004 (CoinLedger)" is actually `ADR-004-agent-spec.md`; the doc correctly cites `ADR-100826-c0e1-coin-ledger-billing-identity.md` (confirmed by the `coins.py:74` docstring); all 5 cited src paths exist; issue-body AC-1..AC-4 match the doc's acceptance criteria verbatim.

**What worked**
- Two-merge resolution preserved every lane's retro (full texts in git history at `683040f48a`/`8bb5b86db7`) while fully syncing develop; zero quality-ledger drift.
- The develop sync introduced nothing that contradicts the slice plan: governed_invocation guard, golden-baseline v2, and parity oracle landings touch none of the 11 paths/ADRs the plan references — re-verified, not assumed.

**What didn't**
- The driver's promised `check-*.log` files are absent from the job directory (only dispatch-context.json / events.jsonl / manifest.json / state.json) — deterministic checks were re-run locally instead, all green.
- "Container scan + SBOM + cosign" CI gate was still `in_progress` at dispatch: an infra gate a docs-only lane cannot affect, and not a failure.

**What might work next**
- Supervisor validates `docs/planning/epic-2889-slices.json` (7 items) and seeds the slices into the backlog; implementation lanes start with `wallet-balance-model` (P0).
- Slice 6 implementer decides where the shadow-price board lives (no `fleet_ops` package exists in-repo yet); Slice 3 implementer keeps the gate outside the spine per ADR-120826-2711 and adds a negative fitness assertion if it ever drifts.

## Historical appendices (full text preserved in git history at `683040f48a` / `8bb5b86db7`)
- **#2889 salvage round 1** (`f7f4497819`→`192eeb06be`): salvaged Slice 3 zero-balance-gate placement outside the admission spine per ADR-120826-2711 Decisions 2–3; fixed nonexistent `graph/admission.py`→`runs/admission.py`; marked `fleet_ops/quota_pacing.py` new-in-epic; fitness gate 5 passed.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices with evidence-first file:line citations (`epic-2888-slices.{md,json}`).
- **L2886 round** (`0d811a2355`): run-scoped approval refusal guard in `governed_invocation.py` + ADR-121426-1c9d (Proposed) + 4 refusal tests.
