# ATTEMPT-RETRO — L2810 (issue #2810, latching hands-free native audio)

## What I tried
- Resolved the preserved develop-sync conflict (the assigned previous block):
  merged origin/develop d1564fe1e2 (#2841 pack-search) — ATTEMPT-RETRO.md
  resolved in place (this lane's retro primary, L41 + #2829 retros kept as
  labeled appendices); merge commit `8a5142de9c`, tree clean, 0 conflicts left.
- Re-ran every gate first-hand at the merged head (trusted neither driver logs
  nor prior retros): ruff check + format --check; check-security-inventory;
  check_enumerations (1 tolerated baselined gap, none new); check-shipped-
  surface-truth (matrix complete — both sides' json entries merged correctly);
  check-frontend-typed-client (14 raw fetch + 67 hand-typed tolerated, none
  new); check-vulture-baseline with CI-exact argv (1196==1196, unclassified 0);
  check-ratchet-provenance with RATCHET_BASE_REV=origin/develop (all
  sub-ratchets OK); check-suite-inventory hive backend (5590 match) +
  maistro-core (match); CI's exact OpenAPI-types triple (dump-hive-openapi.py
  → gen:api → git diff --exit-code, clean); hive frontend lint + tsc/vite
  build; and check-ac-state.py --ratchet.
- Re-proved the suites at the merged head: test_http_client_sites +
  test_shipped_surface_truth 49 passed (3 FAILED before the #2810 repair);
  test_voice_live_sessions + test_csp 66 passed; pause_reason_wakers 34
  passed; full hive backend 5468 passed/122 skipped; root tests/ 7216
  passed/141 skipped.
- Re-verified the acceptance criteria in source, not by claim: routes mounted
  at `/v1/voice/live` (main.py:471); consent gate + single-active latch
  (`_ACTIVE_BY_CHAT`) + scoped expiring credentials; `shared_client` +
  `configure_outbound_policy` (voice_live.py:188/:359); per-user `active`
  count (:658); barge-in `speech_started` → `interrupt()` → `response.cancel`
  (voiceLiveTransport.ts:237-243/:313) with the e2e spec driving the whole
  barge-in→end flow; usage_report distributions + failures-not-averages
  (voice_live.py:611-669); ADR-121226-9f2e Proposed with #2809 comparison,
  privacy/cost, rollback, owner recommendation.

## What worked
- The develop sync did not reintroduce any branch-caused gate failure: every
  previously failing gate passes at `8a5142de9c` (evidence above), and the
  merge cleanly combined both sides' shipped-surface-truth entries.
- The acceptance-state ratchet — a standing external residual for three
  rounds — now PASSES post-merge (RC=0; design_coverage floor 46.1598 folded
  from 59 notes at d1564fe1e275). Refutation turned into proof: the branch's
  only corpus delta vs origin/develop is the Proposed ADR, which
  `design_coverage()` explicitly excludes.
- Full-suite interaction check of the #2829 merge: 5468 hive-backend tests
  and 7216 root tests green; inventory gates match on both suites.

## What didn't
- The vulture per-identity ledger repair clause again did not apply: the
  CI-exact vulture gate passes; `quality/vulture-baseline.json` untouched.
- AC1–AC3 real-provider/real-browser walkthroughs and AC4 owner ratification
  remain UNVERIFIED from this seat — no code path here can produce them;
  they are owner-run items by the ADR's own evidence table.
- Gate C itself (canonical clean install) is a CI-run queue evaluation;
  this seat can only deliver the resolved head for it.

## What might work next
- Re-run the merge queue so Gate C evaluates head `8a5142de9c`.
- Owner: ratify ADR-121226-9f2e and run the AC1–AC3 real-provider/
  real-browser walkthroughs per the ADR's evidence table; those are the only
  open acceptance items.

## Historical appendix A — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired in source at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment (+90 lines) validated with check-doc-links.py (0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.

## Historical appendix B — retro from develop d1564fe1e (#2829/#2841 repair round, writer)
- Regenerated `types.gen.ts` for the two new POST `/pack-promotions/{id}/approve|reject` routes with CI's exact commands (`e30b67445b`, +106 lines) — CI's OpenAPI types step is maskable because steps run in order.
- Proved `exact-debt-ledger` with CI's exact three steps (check-ratchet-provenance, check-shipped-surface-truth, check-vulture-baseline CI-exact argv) — all exit 0, no ledger amendment.
- PG-gated legs must run on a disposable pgvector:pg18 container, never the shared stack DB while `maistro-hive-conductor` runs (due run stolen cross-process: `resumed == 0`).
- `npm run gen:api` without `npm ci` silently no-ops (`openapi-typescript: not found`), making a naive "TYPES MATCH" echo claim falsely.
