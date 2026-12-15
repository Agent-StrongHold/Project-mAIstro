# ATTEMPT-RETRO — #2862 repair round 10 (auto-2862 @ merged develop 330ca84812)

## What I tried
- Salvage check first: `git log --oneline -20` / `git diff --stat` — clean tree at exact head 066984a984 (round 9 fully committed); prior job d62328fe died 2s in on a 429 with zero artifact, nothing to salvage.
- Resolved the develop sync block: `git fetch origin develop` → develop tip moved 09ad85d61e → 330ca84812 (#2898 stale-baseline gate, 15 files). `git merge origin/develop`: single conflict `ATTEMPT-RETRO.md` (this lane primary, L2884 retro as appendix, house pattern) — merge committed `aa4f86c816`; `git diff 066984a984..HEAD -- quality/` shows exactly develop's three rows, zero lane-ledger drift.
- Round-10 battery at merged head aa4f86c816, all executed fresh (details in `2862-REPAIR-ROUND10.md`): ruff check/format (8034 files); CI-exact vulture 1195→1195 exit 0 (no unbanked identities — ledger amendment not applicable); NEW #2898 gates `check-stale-baselines.py` (`ok: 3 artifact(s)`) + `capture-baseline-provenance.py --mode verify` (`verified`) + `check-reachability.py` (1628/75); pytest shell-contract + degraded-mode 14 passed, stale-baseline/provenance + design-loop + time-travel + setup-first-run 79 passed; `node --test tests/ci/shell-boundary.test.cjs` 5/5; `npm run build` green; fresh DoD negative probe (shell file re-exporting canvas DesignStudio) → boundary exit 1 → build exit 1, probe removed same command; `npx playwright test e2e/package-mount-report.spec.ts` 3/3; retirement 89 entries / 78→78; branding, merge-markers, shipped-surface-truth, suite-inventory (21 suites), typed-client (none new) all OK.
- AC1 re-verified against reachable production behavior at the merged head: `src/App.tsx:27-47` still lazy-imports ~21 subsystem pages; fresh build emits Goals 10.38 kB, Backlog 22.75 kB, DagRuns 9.82 kB, DagBuilder 20.89 kB + ~15 more subsystem chunks; all eight gate dependencies OPEN at the dispatch snapshot (#2274, #2551, #2861, #2552, #2553, #2554, #2863, #2864); issue body declares "Depends on #2861, #2551, #2274".
- Documented: `2862-REPAIR-ROUND10.md`, round-10 section in `docs/testing/inventory-notes/2862-core-shell-boundary.md`, this retrospective; single docs+sync commit.

## What worked
- Develop sync completed per lane brief; only ATTEMPT-RETRO.md conflicted; resolution preserved both retros; branch is develop-current (`git merge-base --is-ancestor origin/develop HEAD` true).
- #2898's new stale-baseline gates pass at the merged head alongside this lane's whole battery — the develop delta touches none of this lane's surfaces.
- AC2–AC5 + DoD freshly proven at the merged head; the boundary violation demonstrably fails the build naming the violating shell file.

## What didn't
- AC1 end-state stays unmet at the merged head (evidence above) — externally gated by eight open issues; no in-lane repair exists that does not duplicate another open issue's authority (rejection reasons recorded in `2862-REPAIR-ROUND9.md`, unchanged).
- Hosted CI rollup for PR #2881 not observable from this lane; live multi-service deployment remains UNVERIFIED.

## What might work next
- Land #2861/#2863/#2864, #2553, #2552/#2554, then #2274 route burn; this lane then closes AC1 per ADR-120326-b51e decision 7 with replacement proof.
- Owner decision to re-scope #2862 (split the landed host/shell-boundary slice from the worksurface/burn scope) would close AC1 earlier — an issue-authority change, not an in-lane repair.
- Re-run hosted CI after any actual product change; this round changed only docs/retro plus the develop sync.

## Historical appendices
- **L2884 implement round 2** (develop 330ca84812, #2898 stale-baseline gate): root-caused CI failures to `check-stale-baselines.py` built-but-never-wired; implemented `capture-baseline-provenance.py` (capture = real derivation + frontier-pinned row; verify = re-derivation refusing hand-shaped rows), `quality/stale-baseline-inventory.json` (golden manifest frontier 48ec425421, reachability frontier 78980f73d2 re-derived 1302→1628, egress frontier 82da182405); wired gate + verify into `Quality / Reachability`; registered inventory as `generated` branch-independence surface; pinned 2 job steps in `tests/fixtures/ci_quality_obligations.json`; 4 documented candidate-authored exceptions in `check-ratchet-provenance.py`; 37 new tests (`tests/test_capture_baseline_provenance.py`, note `2884-stale-baseline-capture-adapter.md` +37) at 96–99% coverage. Full battery green at `2fd7ea7b42`. Next: register more artifacts by adding specs to `SPECS`.
- Earlier retros (#2889 salvage round 1, #2888 decomposition, L2886 approval guard, #2862 rounds 1–9) preserved in git history at `683040f48a`, `8bb5b86db7`, `d4b76b287a`, `066984a984`.
