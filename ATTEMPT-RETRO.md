## What I tried
- Froze issue #2810 at assigned clean HEAD 0c8223bd433f; read supplied dispatch issue body and check-0..4.log. No GitHub refresh/mutation.
- Read Proposed ADR-121226-9f2e and Accepted ADR-083026-5fab; inspected shipped voice transport, controls, routes, session service and adjacent tests.
- Ran exact vulture repair command, ruff check/format, voice pytest, transport Node tests, enumeration/security/typed-client gates, scoped suite inventory, HTTP-client/shipped-surface pytest, git diff --check.
- Wrote REPAIR-2810-CURRENT.md and this retrospective only; no speculative code/ledger amendment or test inventory change.

## What worked
- Exact vulture CI argv: 1195 findings / 1195 reviewed identities, zero unclassified; no repair warranted.
- Ruff check/format passed (8052 files); enumeration, security inventory and typed-client gates passed.
- Voice sessions: 37 passed; transport tests: 7 passed; HTTP-client/shipped-surface tests: 52 passed.
- Scoped inventory: 5591 identities, zero duplicate evidence, matches baseline.
- Canonical execution preserved: controls dispatch finalized transcript through chat and speak canonical completed reply; no new execution authority introduced.

## What didn't
- Initial guessed ADR path read returned "ENOENT: no such file or directory"; resolved exact filename once via find, then read it successfully.
- AC1/AC2/AC3 real-provider/browser walkthrough evidence remains absent; ADR evidence table explicitly says "Real-provider walkthrough still required" and "Paired device/browser scenario reports not yet collected."
- AC4 owner ratification remains outstanding: ADR metadata is "status: Proposed".
- Native-vs-chained semantics remain unresolved: voiceLiveTransport.ts instructs "You are a text-to-speech relay", cancels uninitiated replies, and reads back canonical text. Passing doubles cannot settle acceptance.
- Gate C supplied label is "in_progress", not an install failure. Did not run destructive compose teardown against existing shared maistro-* services; final-SHA Gate C UNVERIFIED.

## What might work next
- Owner/architecture: decide whether transcript -> canonical text -> provider readback satisfies native audio requirement; ratify/amend ADR without bypassing Goal -> Graph -> Run -> NodeRun -> Attempt.
- Run consented real-provider two-turn/barge-in/text-voice-End walkthrough and paired #2809 scenarios with device/browser reports and authorized artifact equivalence.
- Verify real wire silence after mute/end and complete revoked-membership/late-completion/draft-preservation matrix.
- Complete canonical clean-install Gate C on isolated runner at exact candidate SHA; do not infer it from older successful commits.
