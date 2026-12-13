# ATTEMPT-RETRO — L2810 (issue #2810, latching hands-free native audio)

## What I tried
- Re-ran every gate named in the verify findings at head f9ba372c4380 myself
  (did not trust either the driver logs or prior retros): check-security-
  inventory (RC=1, private httpx client), check_enumerations (RC=1, 3 gaps),
  check-shipped-surface-truth (RC=1, 6 unclassified surfaces),
  check-frontend-typed-client (RC=1, 7 hand-typed), vulture CI-exact (RC=0),
  pytest tests/test_http_client_sites.py + test_shipped_surface_truth.py
  (3 FAILED), tests/test_branch_independence_repository (ac-state.json artifact).
- Fixed the backend seam: `services/voice_live.py` now uses `maistro.http`
  `shared_client` and registers the operator-configured provider origin via
  `configure_outbound_policy(base_url)` at provider construction
  (HomeAssistantIntegration precedent); `usage_report["active"]` is now
  per-user, not `len(_LIVE)`.
- Classified the 3 voice-live mutating routes with a pinned ROUTE_EXEMPT
  entry in `scripts/check_enumerations.py` (per-user chat-surface class) and
  added 6 shipped-surface-truth entries (3 backend routes + 3 frontend calls).
- Removed frontend typed-client debt: type-only imports rewritten as
  `import type`, and the 3 genuinely client-only shapes (Phase/PendingTurn/
  Props) carry reviewer-visible waivers; no ledger/grant edit.
- Made barge-in match its documented contract: `speech_started` now calls
  `interrupt()` so `response.cancel` is actually sent (ADR-121226-9f2e).
- Added 3 tests (+inventory note): per-user active count (proven failing
  against the pre-fix service) and the two uncovered
  `_live_voice_connect_origins` branches (explicit port, malformed endpoint).

## What worked
- All 6 previously failing branch-caused gates now pass locally: security
  inventory, enumerations ("no new enumeration gaps"), shipped-surface-truth
  ("matrix is complete"), typed-client ("none new"), vulture (1196==1196),
  ratchet-provenance — plus ruff check/format clean, tsc/eslint/a11y clean,
  `check-frontend-api-routes` ok, `check-diff-coverage.py --base b51b303…` ok
  ("every measured file … 90% lines / 80% branches").
- Full backend suite 5400 passed / 120 skipped; root tests/ 7121 passed after
  removing my own `quality/ac-state.json` run artifact (untracked, gitignored).
- Refuted with corpus evidence: the Quality/Acceptance-state design_coverage
  fall (46.0127 < floor 46.1598 from the auto-2315 note) is NOT branch-caused —
  specs, criteria, markers and `load_unreachable()` are byte-identical to
  origin/develop (b51b303) except the added `Proposed` ADR, which
  `design_coverage()` explicitly excludes.

## What didn't
- The exact-debt-ledger vulture repair clause never applied: the CI-exact
  vulture gate passes at this head; `quality/vulture-baseline.json` untouched.
- Quality/Acceptance state cannot be fixed from this seat: the floor fall is
  develop-side drift against a stale banked floor; banking it (--bank) would
  be a ledger edit outside the CI-repair exception.
- Compose e2e (Playwright) not re-run this round — mock-provider frame
  handling was read to confirm the added `response.cancel` is recorded
  harmlessly (assertions are `includes`-based); tsc/eslint cover the frontend.

## What might work next
- Re-run the merge queue so Gate C evaluates the new head.
- Owner ratification of ADR-121226-9f2e + the AC1–AC3 real-provider/
  real-browser walkthroughs remain the only open acceptance items (ADR table).
- Develop-side: restore or bank the design_coverage fall so every PR off
  develop stops inheriting the stale 46.1598 floor.

## Historical appendix A — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired in source at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment (+90 lines) validated with check-doc-links.py (0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.

## Historical appendix B — retro from develop d1564fe1e (#2829/#2841 repair round, writer)
- Regenerated `types.gen.ts` for the two new POST `/pack-promotions/{id}/approve|reject` routes with CI's exact commands (`e30b67445b`, +106 lines) — CI's OpenAPI types step is maskable because steps run in order.
- Proved `exact-debt-ledger` with CI's exact three steps (check-ratchet-provenance RATCHET_BASE_REV=origin/develop, check-shipped-surface-truth, check-vulture-baseline CI-exact argv) — all exit 0, no ledger amendment.
- PG-gated legs must run on a disposable pgvector:pg18 container, never the shared stack DB while `maistro-hive-conductor` runs (due run stolen cross-process: `resumed == 0`).
- `npm run gen:api` without `npm ci` silently no-ops (`openapi-typescript: not found`), making a naive "TYPES MATCH" echo claim falsely.
