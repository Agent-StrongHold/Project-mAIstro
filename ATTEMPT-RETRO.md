# ATTEMPT-RETRO — #2810 native-audio graduation lane (auto-2810-2810-graduate-a-latching-hands-free-native)

## What I tried
- Worked only on #2810 in assigned worktree; incoming tree was mid-merge of `origin/develop` 5fe850ae0 (develop base) with one conflict (`ATTEMPT-RETRO.md`, both-modified) and staged develop-side `docs/planning/epic-2888-slices.{md,json}`.
- Resolved the conflict in place following repo precedent: L2810 retro primary, develop-side #2888 decomposition retro preserved verbatim as a labeled historical appendix; committed merge `84b8440036a711289e31366e5bc7cb38683b5aa7` (tree clean afterwards). Verified `quality/` had zero merge drift (`git diff --numstat` vs pre-merge HEAD empty; the 60-row `shipped-surface-truth.json` delta vs develop is this lane's own addition).
- Read supplied driver logs check-0..4 (all RC=0: sync, ruff, format, 66 focused tests, suite inventory ok), prior result.json (failure was a gemini provider API error, not a tree defect), dispatch issue body (AC1–AC4), ADR-121226-9f2e evidence table (:114–119), and prior result artifact `5862e4323b874a28be34ca13394111be/result.json`.
- Re-ran every gate named in prior findings at the merged head: ruff check, ruff format --check, focused voice/CSP pytest, suite inventory, exact vulture CI argv + `check-vulture-baseline.py`, `check_enumerations.py`, `check-frontend-typed-client.py`, `check-security-inventory.py`, root `tests/test_http_client_sites.py` + `tests/test_shipped_surface_truth.py`, `node --test` transport suite. Re-verified stale-finding refutations in code (`voiceLiveTransport.ts:238-244,324-329` speech_started→interrupt→response.cancel; `services/voice_live.py` usage_report per-user `active` filter).
- Appended the round's evidence to REPAIR-2810-CURRENT.md; no production/test/ledger edits (none justified by reproduced evidence).

## What worked
- Develop-sync conflict resolved and committed: merge `84b8440036`, working tree clean, `git rev-parse HEAD` = committed merge.
- Every deterministic gate passes at merged head 84b8440036: ruff check/format (8029 files), 66 focused pytest, backend suite inventory 5591 identities ok, vulture 1195/1195 zero unclassified (base 5fe850ae0 vs candidate 84b8440036), enumerations "no new gaps", typed-client "none new", security-inventory "67 paths / 26 rows match", root surface tests 52 passed (supersedes stale "3 FAILED" finding), node transport 3 passed.
- Preserved canonical Run execution; no competing authority introduced. No tests changed → no suite-inventory delta required (inventory gate confirms baseline match).

## What didn't
- AC1–AC4 remain unproved by design: ADR-121226-9f2e:114–119 records "Real-provider walkthrough still required" (:116), "Paired device/browser scenario reports not yet collected" (:117), "Real-browser audio-privacy verification still required" (:118), "Owner ratification outstanding" (:119). These require owner-supplied authorized native-provider deployment, consented browser/device walkthroughs, and owner review — not producible by a lane worker.
- Hosted Gate C supplied as "in_progress" is not a reproducible failure or completion; no remote refresh performed (no GitHub mutations permitted).
- Acceptance-state gate (`design_coverage` floor) writes `quality/ac-state.json` in CI and cannot be run locally; last attribution to develop-base measurement stands untested at this head.

## What might work next
- Owner supplies authorized native-provider deployment and runs consented two-turn/barge-in/text↔voice/End walkthrough at final SHA 84b8440036, comparing canonical authorized artifacts.
- Collect paired browser/device measurements and complete outgoing-audio/failure-matrix evidence, including revoked membership and late completion.
- Owner reviews comparison with #2809 and the graduation recommendation; confirm hosted Gate C at final SHA.
- Do not repeat scanner-only repair dispatch without a concrete new failure: all deterministic checks pass; missing owner acceptance evidence is the only blocker.

## Historical appendix — develop-side #2888 decomposition lane retro (landed via merge of origin/develop 5fe850ae0; preserved verbatim per merge-resolution precedent)

### ATTEMPT-RETRO — #2888 decomposition lane (auto-2888-2888-decomposition)

**What I tried**
- Read the full dispatch context (`/home/dev/maistro/jobs/0a835340778a43bb9025566bc9653729/dispatch-context.json`): issue #2888 body + its one comment (children #2889/#2890 dependency note) + the relevant #2882 owner-decision thread (three-chains model, "no Lightning derivation path yet").
- Grounded the plan in reachable evidence: `docs/adr/ADR-021-conductor-seed.md`, `ADR-023-agent-crypto-ops.md:87-98`, `ADR-025-electrum-server.md` (Deferred, `:54`), `ADR-027-lightning-federation.md` (Deferred, `:6`), `docs/specs/SPEC-018-lightning-federation.md` (Proposed, `:6`), `packages/maistro-core/src/maistro/identity/_crypto.py` (`_SECP256K1_COIN_TYPES:34`, `_PATHS:50-58`, `derive_named:95`, import guard `:20-24`), `protocols/coins.py:67` (CoinLedger one-method boundary), `docker-compose.yml` (no Lightning service), bootstrap `plan.py` (no Lightning answer), and a repo-wide grep proving no `lnd|keysend|lightning|bip322|lnrpc` runtime code exists (one unrelated string literal hit).
- Matched the house format of prior decompositions (`docs/planning/epic-2703-slices.md`, `epic-948-slices.md`, JSON item schema).
- Wrote `docs/planning/epic-2888-slices.md` (7 slices, dependency order, per-slice scope + acceptance criteria, verified-state section, reconciliation notes) and `docs/planning/epic-2888-slices.json` (7 items, exact `{slug,title,p}` schema).
- Validated: JSON schema assertion script (7 items, kebab slugs, P0–P3), `uv run python scripts/check-doc-links.py` → 0 broken relative links (4017 files), `uv run ruff check .` → passed, `uv run ruff format --check .` → 8011 files already formatted.

**What worked**
- Evidence-first decomposition: every gap claim in the MD is a verified file:line (e.g. no Lightning path in `_PATHS` at `_crypto.py:50-58`; ADR-027 `status: Deferred` at `:6`), so slices cite real state, not issue-text assumptions.
- Prior-epic format conventions made the JSON contract trivially satisfiable on the first schema check.

**What didn't**
- First draft cited "the import guard at `:26`" in `_crypto.py`; the raise is at `:20-24`. Caught it by re-checking line numbers before committing and fixed via edit.

**What might work next**
- Supervisor validates `epic-2888-slices.json` and seeds the 7 slices into the backlog; the epic owner reviews scope boundaries (slice 5 must not grow CoinLedger balances — that stays #2889).
- When slice 1 (ADR reactivation) lands first, slices 2–6 can proceed in order; none of this plan touches product code, ledgers, or gates.
