## What I tried
- Frozen scope: issue #2724; salvage-first diagnosis. Found the worktree mid-merge from a rate-limited prior attempt: MERGE_HEAD `5fe850ae09` (#2894), conflicted `ATTEMPT-RETRO.md`, staged `docs/planning/epic-2888-slices.{md,json}` — preserved and completed, not restarted.
- Resolved the develop-sync conflicts preserving every side (L2724 retro primary; #2888 and L2886 lane retros as labeled full-text appendices): `dc22f00ec1` (sync to `5fe850ae09`) then `200708b451` (sync to origin/develop `0d811a2355`, the lane-base develop commit).
- Verified the merge introduced zero quality-ledger rows: `git diff dc22f00ec1..200708b451 -- quality/` empty; the 24-row `durable-table-retention.json` delta vs develop predates the sync (this branch's own prior rounds) and is in the safe direction.
- Ran the full #2724 battery at `200708b451`: ruff check/format (8137 files), CI-exact vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`), certification `--json` preflight + strict `--gate`, suite inventory, doc links, `git diff --check`, focused acceptance pack (prior 301-pack + develop's new `test_unattended_effect_approval_refusal.py`), 169-node hive HITL/interaction regression, and the 7-path real-PG pack on a FRESH pg18 database migrated zero → alembic `077` with `MAISTRO_REQUIRE_PG_LEGS=1`.
- Checked the latest issue comments (dispatch captured 2026-12-14T18:27Z): only prior attempt retros; no new owner CI/UAT evidence.
- Wrote `docs/testing/issue-2724-validation-200708b4.md` with exact commands, paths, acceptance limits and candidate SHA. No tests added; inventory unchanged (21 suites match; develop's +4 already recorded).
## What worked
- Salvage-first: both ATTEMPT-RETRO conflicts resolved as primary + labeled full-text appendices (house pattern), zero work lost; tree ended clean and synced to the develop base `0d811a2355`.
- All local gates green at the new head: vulture exit 0 (1195=1195, unclassified 0); preflight ADMISSIBLE, landed 9/9, missing=[], certified=False; strict `--gate` exits 1 as the intended unclaimed-ledger refusal; focused pack **305 passed, 1 xfailed** (the known in-memory reference-store boundary); real-PG pack **47 passed**, no skips, on a genuinely fresh migration to `077` (stronger evidence than prior rounds' reused databases); hive HITL/interaction **169 passed**; 21 suite inventories match; doc links resolve.
## What didn't
- Supplied job directory contains no `check-*.log`; driver verification is unavailable, not assumed green.
- AC4 remains owner-blocked: hosted CI and deployed email → Entra AND Google → scoped UI → exact-effect signing positive/negative UAT pinned to a candidate do not exist in dispatch; strict certification therefore cannot be truthfully claimed.
- The pre-existing branch-side `durable-table-retention.json` delta (24 rows vs develop) is outside the explicit vulture-ledger exception; not edited.
## What might work next
- Owner must supply green hosted CI and deployed Entra AND Google → scoped UI → exact-effect signing UAT pinned to a candidate SHA; then run `python scripts/check-external-interaction-certification.py --gate` against truthful claims.
- Do not repeat local-only repairs without an actual failing gate or new owner evidence; no vulture/ledger amendment warranted.
- Checked 1 issue; bounded validation complete; certified 0; skipped 0; unexpected errors 0. BLOCKED on owner artifacts.

## Historical appendices (full text preserved in git history at `dc22f00ec1` / `200708b451`)
- **L2724 prior rounds (through `9ab9147442`)**: eb86a486 battery — vulture exit 0 (no ledger amendment justified), 301+47+169 packs green, real-PG at reused DB `cert2724_c7d49` alembic 077, AC4 owner-blocked.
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
