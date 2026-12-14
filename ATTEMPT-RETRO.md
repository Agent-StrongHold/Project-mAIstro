# ATTEMPT-RETRO — #2810 native-audio graduation lane (auto-2810-2810-graduate-a-latching-hands-free-native)

## What I tried
- Worked only on #2810 in assigned worktree at aa83d4d75cad30790fd37ea85f67a2d07a5ccb0c; starting tree clean.
- Read supplied dispatch issue body, check-0.log through check-4.log, Proposed ADR-121226-9f2e and Accepted ADR-083026-5fab; inspected routes, report, transport, controls and adjacent fake-provider tests.
- Ran exact vulture gate, focused backend/CSP pytest, Node transport tests, enumeration, typed-client, security-inventory, ruff check and format check.
- Added REPAIR-2810-CURRENT.md and rewrote this retrospective; no production/test/ledger edits without reproduced defect.

## What worked
- Exact vulture command passed: 1195 reviewed identities / 1195 findings, zero unclassified; no ledger amendment needed.
- Focused pytest: 66 passed; Node transport tests: 3 passed.
- Enumeration, typed-client and security-inventory gates passed; ruff check and format check passed (8024 files).
- Current code refutes stale findings: speech_started calls interrupt() and sends response.cancel; usage_report active count filters by caller at services/voice_live.py:658.
- Preserved canonical Run execution; no competing authority introduced. No tests changed, hence no inventory delta.

## What didn't
- AC1 remains unproved: ADR-121226-9f2e:116 says "Real-provider walkthrough still required".
- AC2 remains unproved: ADR:117 says "Paired device/browser scenario reports not yet collected."
- AC3 remains unproved: ADR:118 says "Real-browser audio-privacy verification still required."
- AC4 remains unproved: ADR:119 says "Owner ratification outstanding; recommendation cannot be self-accepted."
- First ADR lookup guessed a nonexistent filename: "ENOENT: no such file or directory"; resolved actual filename locally and read it successfully.
- Hosted Gate C supplied as "in_progress" is not a reproducible failure or completion; no remote refresh performed.

## What might work next
- Owner supplies authorized native-provider deployment and runs consented two-turn/barge-in/text↔voice/End walkthrough at final SHA, comparing canonical authorized artifacts.
- Collect paired browser/device measurements and complete outgoing-audio/failure-matrix evidence, including revoked membership and late completion.
- Owner reviews comparison with #2809 and graduation recommendation; confirm hosted Gate C at final SHA.
- Do not repeat scanner-only repair dispatch without a concrete new failure: current deterministic checks pass; missing acceptance evidence is the blocker.

## Historical appendix — develop-side #2888 decomposition lane retro (landed via merge of origin/develop 5fe850ae0, preserved verbatim on develop-side request)

# ATTEMPT-RETRO — #2888 decomposition lane (auto-2888-2888-decomposition)

## What I tried
- Read the full dispatch context (`/home/dev/maistro/jobs/0a835340778a43bb9025566bc9653729/dispatch-context.json`): issue #2888 body + its one comment (children #2889/#2890 dependency note) + the relevant #2882 owner-decision thread (three-chains model, "no Lightning derivation path yet").
- Grounded the plan in reachable evidence: `docs/adr/ADR-021-conductor-seed.md`, `ADR-023-agent-crypto-ops.md:87-98`, `ADR-025-electrum-server.md` (Deferred, `:54`), `ADR-027-lightning-federation.md` (Deferred, `:6`), `docs/specs/SPEC-018-lightning-federation.md` (Proposed, `:6`), `packages/maistro-core/src/maistro/identity/_crypto.py` (`_SECP256K1_COIN_TYPES:34`, `_PATHS:50-58`, `derive_named:95`, import guard `:20-24`), `protocols/coins.py:67` (CoinLedger one-method boundary), `docker-compose.yml` (no Lightning service), bootstrap `plan.py` (no Lightning answer), and a repo-wide grep proving no `lnd|keysend|lightning|bip322|lnrpc` runtime code exists (one unrelated string literal hit).
- Matched the house format of prior decompositions (`docs/planning/epic-2703-slices.md`, `epic-948-slices.md`, JSON item schema).
- Wrote `docs/planning/epic-2888-slices.md` (7 slices, dependency order, per-slice scope + acceptance criteria, verified-state section, reconciliation notes) and `docs/planning/epic-2888-slices.json` (7 items, exact `{slug,title,p}` schema).
- Validated: JSON schema assertion script (7 items, kebab slugs, P0–P3), `uv run python scripts/check-doc-links.py` → 0 broken relative links (4017 files), `uv run ruff check .` → passed, `uv run ruff format --check .` → 8011 files already formatted.

## What worked
- Evidence-first decomposition: every gap claim in the MD is a verified file:line (e.g. no Lightning path in `_PATHS` at `_crypto.py:50-58`; ADR-027 `status: Deferred` at `:6`), so slices cite real state, not issue-text assumptions.
- Prior-epic format conventions made the JSON contract trivially satisfiable on the first schema check.

## What didn't
- First draft cited "the import guard at `:26`" in `_crypto.py`; the raise is at `:20-24`. Caught it by re-checking line numbers before committing and fixed via edit.

## What might work next
- Supervisor validates `epic-2888-slices.json` and seeds the 7 slices into the backlog; the epic owner reviews scope boundaries (slice 5 must not grow CoinLedger balances — that stays #2889).
- When slice 1 (ADR reactivation) lands first, slices 2–6 can proceed in order; none of this plan touches product code, ledgers, or gates.
