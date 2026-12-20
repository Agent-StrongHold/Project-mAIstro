# ATTEMPT-RETRO — L2810 verifier/writer round at 7146c6116f (base 0857318467)

## What I tried
- Read driver check-0..4.log (all RC=0): uv sync, ruff check, ruff format, pytest test_csp+test_voice_live_sessions (66 passed), suite inventory 5607 ok/0 dup.
- Re-ran CI-exact gates first-hand at HEAD: vulture packages/*/src --min-confidence 60 --exclude '*/third_party/*' (1195=1195, unclassified 0, RC=0); check_enumerations (1 tolerated, 0 new); check-security-inventory (OK); check-frontend-typed-client (14/67 tolerated, none new); pytest tests/test_http_client_sites.py tests/test_shipped_surface_truth.py (52 passed); pytest test_csp.py+test_voice_live_sessions.py (66 passed, first-hand); node --test voice-live-transport.test.mjs (7/7); check-reachability (1632/75); check-stale-baselines (ok 3); capture-baseline-provenance --mode verify (verified).
- check-ac-state --run-tests --ratchet at HEAD: RC=1, design_coverage 41.5529 < floor 46.1598.
- Proved the failure develop-wide at THIS round's base: git archive 0857318467 → /tmp/base2810-round, ran the same gate there: RC=1, 42.2035 < 46.3207 — develop is itself below its floor; not branch debt. Banking needs repo-level --bank (owner action).
- Verified prior fixes in code: voice_live.py:188 shared_client; :619/:661 per-user active count; voiceLiveTransport.ts:245/:257/:354-362 response.cancel + interrupt() call site; ADR-121226-9f2e still `status: Proposed` with evidence table.
- Gate C feasibility: docker ps shows live shared maistro-engine/maistro-postgres/maistro-litellm/maistro-hive-conductor with the exact fixed container_names (docker-compose.yml:7,204,245,317); gate-c.yml:63 runs `docker compose down -v --remove-orphans` — teardown prohibited. Voice-live frontend + e2e spec byte-identical since the recorded 6/6 Chromium e2e run at 0c8223bd43 (only unrelated Attention files changed via develop merge).

## What worked
- Every locally-reproducible failure from prior rounds stays fixed and green at HEAD; no regression introduced by the develop reconciliation merge (8075c4aee1).
- Develop-wide ac-state proof refreshed at the current base 0857318467 (was b186f8b8 in the prior round) — both fail, so the branch cannot be blamed.

## What didn't
- AC1/AC2/AC3 external evidence still absent per ADR-121226-9f2e:116-118 ("Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected", "Real-browser audio-privacy verification still required"). Not producible by a worker.
- AC4: ADR `status: Proposed`; owner ratification outstanding (:119).
- Gate C: unrunnable locally without prohibited teardown of the shared stack; CI status in_progress (not failed). Captured success exists only for old head 6ca72a8e65ed.

## What might work next
- Owner: decide native-duplex vs canonical-text readback semantics; ratify/amend ADR-121226-9f2e (AC4).
- Owner/consented user: real-provider two-turn/barge-in/text/return/end walkthrough + paired #2809 device/browser reports + real-browser privacy verification (AC1–AC3).
- CI/owner: bank the develop-wide design_coverage fall with `--bank` at repo level (identical FAIL at 0857318467 proves it is not branch debt).
- Push the reconciled branch so Gate C runs canonically at 7146c6116f (worker push prohibited).
