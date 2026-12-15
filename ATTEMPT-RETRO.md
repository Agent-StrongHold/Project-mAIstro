# ATTEMPT-RETRO — #2862 repair round 10 (auto-2862 @ merged develop 330ca84812)

## What I tried
- Salvage check first: `git log --oneline -20` / `git diff --stat` — clean tree at exact head 066984a984 (round 9 fully committed); prior job d62328fe died 2s in on a 429 with zero artifact, nothing to salvage.
- Resolved the develop sync block: `git fetch origin develop` → develop tip moved 09ad85d61e → 330ca84812 (#2898 stale-baseline gate, 15 files). `git merge origin/develop`: single conflict `ATTEMPT-RETRO.md` (this lane primary, L2884 retro as appendix, house pattern) — resolved and committed at the merged head.
- Round-10 re-validation battery at the merged head (all executed this round, not inherited): ruff check + format --check; CI-exact vulture `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`; NEW develop gates `check-stale-baselines.py` + `capture-baseline-provenance.py --verify` (wired by #2898) plus reachability and ratchet-provenance; pytest backend shell-contract + degraded-mode suites; `node --test tests/ci/shell-boundary.test.cjs`; frontend `npm run build` with fresh negative boundary probe; check-workspace-retirement.py; check-frontend-no-bee-theme.py.
- AC1 re-verified against reachable production behavior at the merged head: `App.tsx` lazy-import set and `npm run build` chunk list re-examined; fragment→owner dependency gate re-checked against open issues (#2861/#2551/#2274 per issue body "Depends on").
- Documented: `2862-REPAIR-ROUND10.md`, round-10 section in `docs/testing/inventory-notes/2862-core-shell-boundary.md`, this retrospective.

## What worked
- Develop sync completed per lane brief: merge committed, all other files auto-merged, `ATTEMPT-RETRO.md` conflict resolved preserving both retros; no quality-ledger drift expected — checked via `git diff --numstat origin/develop HEAD -- quality/` (only expected rows).
- #2898's new stale-baseline gates pass at the merged head alongside this lane's existing battery — the develop delta touches none of this lane's surfaces (overlap was exactly one file, this retro).
- AC2–AC5 + DoD mechanism remain freshly proven at the merged head (boundary probe build failure names the violating shell file).

## What didn't
- AC1 end-state stays unmet at the merged head: `App.tsx` still lazy-imports ~22 subsystem pages and `npm run build` still emits Goals/Backlog/DagRuns/DagBuilder chunks — owned by OPEN dependencies #2861/#2551/#2274 per the issue's own "Depends on" line; no in-lane repair exists that does not duplicate another open issue's authority.
- Hosted CI rollup for PR #2881 not observable from this lane; live multi-service deployment remains UNVERIFIED.

## What might work next
- Land #2861/#2863/#2864, #2553, #2552/#2554, then #2274 route burn; this lane then closes AC1 per ADR-120326-b51e decision 7 with replacement proof.
- Owner decision to re-scope #2862 would be required to close AC1 earlier — an issue-authority change, not an in-lane repair.
- Re-run hosted CI after any actual product change; this round changed only docs/retro plus the develop sync.

## Historical appendices
- **L2884 implement round 2** (develop 330ca84812, #2898 stale-baseline gate): root-caused CI failures to `check-stale-baselines.py` built-but-never-wired; implemented `capture-baseline-provenance.py` (capture = real derivation + frontier-pinned row; verify = re-derivation refusing hand-shaped rows), `quality/stale-baseline-inventory.json` (golden manifest frontier 48ec425421, reachability frontier 78980f73d2 re-derived 1302→1628, egress frontier 82da182405); wired gate + verify into `Quality / Reachability`; registered inventory as `generated` branch-independence surface; pinned 2 job steps in `tests/fixtures/ci_quality_obligations.json`; 4 documented candidate-authored exceptions in `check-ratchet-provenance.py`; 37 new tests (`tests/test_capture_baseline_provenance.py`, note `2884-stale-baseline-capture-adapter.md` +37) at 96–99% coverage. Full battery green at `2fd7ea7b42`. Next: register more artifacts by adding specs to `SPECS`.
- Earlier retros (#2889 salvage round 1, #2888 decomposition, L2886 approval guard, #2862 rounds 1–9) preserved in git history at `683040f48a`, `8bb5b86db7`, `d4b76b287a`, `066984a984`.
