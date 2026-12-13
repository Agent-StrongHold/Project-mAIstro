## What I tried
- Froze scope to #2810 at e641a7c72b, assigned develop base 45850601b4; read driver check-0..4.log (uv sync, ruff ×2, 66 voice/CSP pytest, suite inventory 5590 — all green), issue ACs, ADR-121226-9f2e and prior result.json.
- Merged origin/develop (45850601b4, #2821 strict shipped-surface ratchet) into the lane — auto-resolved `quality/shipped-surface-truth.json`; verified the result is the exact union: 307 backend / 69 frontend rows, 0 rows missing from either side, develop's 6 row edits landed, stale RSI.tsx row gone; `quality/vulture-baseline.json` multiset-identical to origin/develop.
- Re-ran CI's exact gate battery at merge commit c097669998: check-ratchet-provenance, check-shipped-surface-truth --require-clean, check-vulture-baseline packages/*/src --min-confidence 60 --exclude '*/third_party/*' (1196/1196, unclassified 0), check_enumerations, check-frontend-typed-client, check-security-inventory, ruff check + format --check, check-suite-inventory.
- Ran pytest: tests/test_ci_vulture_ownership.py + test_shipped_surface_truth.py + test_http_client_sites.py (132 passed) and test_csp/test_voice_live_sessions/test_voice_auth/test_voice_intent_contract/test_chat_voice_gates (150 passed).
- Ran the Playwright voice-live control plate (packages/hive-conductor/tests/e2e, voice-live.config.ts, chromium): 5 passed in 2.4m.

## What worked
- The develop sync: clean auto-merge, no ledger rows lost on any side (verified by row-identity comparison, not just counts).
- Every executable gate passes on the merged tree with CI's exact arguments; all prior dispatch findings (httpx seam, enumeration gaps, typed-client identities, per-user active count, barge-in drift) re-confirmed fixed by gates + the 132-test and 150-test suites.
- The control-plate e2e suite passes at the merged head, including the re-latch race fixed at 8f7e716d03.

## What didn't
- AC1 real-provider walkthrough, AC2 paired device/browser reports, AC3 real-browser wire privacy against a real provider, AC4 owner ratification, and hosted Gate C on the new merge SHA remain owner-run; no consented provider or hosted run exists locally, so they are UNVERIFIED here. ADR-121226-9f2e records the same table.

## What might work next
- Owner: rerun hosted Gate C on this merge SHA (c097669998…); register a consented native provider; run two hands-free turns, natural barge-in, text/voice roundtrip and explicit end; collect paired device/browser distributions; ratify the ADR.
- No local repair remains: all gates that CI can execute are green at this exact SHA.
