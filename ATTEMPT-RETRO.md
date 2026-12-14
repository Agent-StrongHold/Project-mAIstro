# ATTEMPT-RETRO — L2870 (#2870) CI-repair round at `2386844afa` (develop-sync conflict resolved + acceptance-state gate fixed)

## What I tried

- **Resolved the preserved develop-sync conflict (the named previous block)**: merged `origin/develop` `5fe850ae09` (#2883 parity oracle v2, #2894 epic-2888 slices) — single `ATTEMPT-RETRO.md` conflict resolved L2870-primary with the develop-side round as a labeled appendix → `a22ab8e5db`. `git diff --numstat origin/develop -- quality/` = 30+/0− (only the branch's shipped-surface-truth generation-route classifications); all six #2870 services/routes files byte-identical to `579cfb1604cb`.
- **Reproduced the hosted "Quality / Acceptance state" failure locally** with CI's exact step (`uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate 5fe850ae09…`, dedicated pg container `maistro-2870-pg` on :5487, `alembic upgrade head`): two real findings, neither cosmetic — (1) decision mandate FAIL: ADR-113026-8c41's #2870 amendment rewrote the normative decision with no owned evidence; (2) ratchet FAIL `markers_without_criterion: 15 exceeds the ceiling of 2` — 13 invented `#2870/<scenario>` markers in `test_evolution_generation_stack.py` named no declared criterion (the other 2 are the pre-existing ADR-070126-6386 rows at the ceiling).
- **Fixed both by declaring criteria, not touching ledgers** (`2386844afa`): **AC-10** newly claims the amended `cadence_authority` token vocabulary (`agent-authorized` / `no agent authority`), pinned by co-marking the existing AC-1/2/5 tests; new **Decision §6** records the stacked dependent-generation contract with **AC-11…AC-23** claimed and proven by the same 14 stack tests, re-marked with real ids + `ac-modules` anchors (identities verified against check-reachability's module universe: `services.evolution_graph` / `evolution_generations` / `decision_stream_registry` / `evolution` / `attention` / `routes.evolution`).
- **Gate battery at the final head**: acceptance-state **EXIT=0** (ratchet: "10 debt counters sit exactly on their ceilings and 1 progress counter sits exactly on its floor"; acceptance/chain/decision mandates all OK); ratchet-provenance battery OK (adr-status-language 0→0, citation, lifecycle 0→0); shipped-surface-truth complete; vulture 1195=1195; suite-inventory hive 5565 + tests/ ok; doc-links resolve; ruff + format clean (8019 files).
- **Test runs**: driver's 4 evolution files 76 passed; charter+stack 25; develop-side parity v2 + golden baselines 54; root gates tree with CI's exact pytest argv (`MAISTRO_PROD_PROBE_DOCKER=0`, no pg server) 7339 passed + 1 failure (environmental, below); full hive backend suite **5441 passed, 124 skipped**.

## What worked

- The gate's own failure text named the sanctioned remedies; **owned evidence** (newly claimed + proven criteria) fit because the branch genuinely implements and proves the amended decision — the mandate now reports "closed with owned evidence: 1".
- Counter-exactness mattered: every counter sits exactly on its bound, so the fix had to move orphans 15→2 (exact ceiling), add no document, and keep design_coverage at 46.1598 (the ADR was already tier-reachable at 100%). Extending the existing taken ADR achieved all three; a new ADR would have tripped `adrs_without_implementing_spec` (ceiling 31, at bound) or an unbanked design_coverage improvement.
- The root-tree failure was environmental, not the diff: `quality/ac-state.json` is gitignored output of the gate I ran, and develop's folded-notes regime deleted the tracked aggregate, so the leftover collides. Backed it up to the job dir (`stale-ac-state-backup.json`), removed it, module + ac-state neighborhood re-passed (152 tests); a fresh checkout cannot see this failure.

## What didn't

- Hosted-only legs `hive-conductor-e2e`/`e2e-ui` remain locally unproven: host port 8101 is held by another lane's 3-day stack (`maistro-hive-conductor`); the compose images build but cannot bind — unchanged from every prior round.

## What might work next

- Hosted merge-queue run on `2386844afa`: the named root-cause leg (quality-acceptance) is proven locally with CI's exact argv; "Quality gate (Pillars)", "Coverage gate" and the cancelled "coverage (root gates tree)" were pure dependency cascade of it; docker-build/wheel-imports carry first-hand local equivalents from the prior round (files untouched since); e2e/e2e-ui remain the only unproven legs.
- #2828's durable decision-stream store and #804's canonical delegation record remain the two recorded follow-ups (no behavior change expected).
