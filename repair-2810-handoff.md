# Issue #2810 repair snapshot

Scope frozen: issue #2810 only; supplied dispatch-context.json and check-0..4.log; existing merge conflicts, relevant voice production code/tests/ADRs; required vulture repair gate. No GitHub mutations.

Initial state: HEAD 7991d839b906f0a1b0d42ab5d429878c5c8ee40e, MERGE_HEAD 0857318467063b6aff2433620cc0b0e6d7afc84a (assigned develop base). 4330 changed entries from unfinished merge. Preserved unstaged and staged diffs in ../incoming-2810.patch and ../incoming-2810-index.patch. Conflicts: ATTEMPT-RETRO.md, ADR-INDEX.md, frontend types.gen.ts, reachability-baseline.json, stale-baseline-inventory.json.

Driver evidence inspected: check-1 lint passes; check-2 formatting passes; check-3 backend pytest stops at test_csp.py:269 (built index-BJpAb62y.css contains data:font/); check-4 suite inventory passes (5849). These are supplied logs, not fresh validation.

Assumption: existing merge targets the exact assigned base and must be completed in place, preserving both sides. External audio evidence and ADR acceptance must be checked independently; no ratification will be fabricated.

Progress: merged both ADR index entries and both OpenAPI schema definitions; seeded generated ledger conflicts from develop then ran `uv run python scripts/capture-baseline-provenance.py --mode capture` successfully. Required vulture scan found 1256 findings, unclassified=0; trusted comparison currently uses pre-merge base b186f8b8, rejects 70 new/9 removed identities inherited from develop. Recheck after committing merge against assigned base before considering ledger edits. ADR-121226-9f2e remains Proposed and explicitly records AC1–AC4 external evidence outstanding.

Fresh validation: OpenAPI dump (346 paths, 217 schemas), gen:api, production frontend build all passed. Build emitted served font subsets, resolving supplied CSP failure without source changes. Ruff check and format passed (5087 files); focused backend test_csp.py + test_voice_live_sessions.py: 68 passed; transport node tests: 7 passed. Security inventory, enumerations (0 new), frontend typed client (0 new), ADR index, generated provenance verify passed. No new tests authored in this repair; inherited tests and inventory notes preserved by merge.

Acceptance: AC1 UNVERIFIED (no real-provider walkthrough); AC2 UNVERIFIED (no paired device/browser scenario reports); AC3 partial deterministic evidence only (68 backend + 7 transport tests), real-browser audio privacy UNVERIFIED; AC4 UNVERIFIED (Proposed ADR, owner ratification absent). Canonical text read-back semantics in voiceLiveTransport.ts remain an owner decision, not a worker-authorized change to the native audio requirement.
