## What I tried
- Scoped work to #2810 at 968b21bf4858; inspected supplied dispatch issue body/check-0..4 logs, repository instructions, proposed ADR-121226-9f2e and accepted ADR-083026-5fab.
- Inspected production voice broker/routes/transport and adjacent backend/transport tests; recorded evidence in REPAIR-2810-THIS-ROUND.md.
- Merged exact assigned develop base 204e5e01d385 as a439098beb90 (five dependency manifest/lock paths; no conflicts). No moving-target fetch or GitHub mutations.
- Ran uv sync --locked --extra dev; uv run ruff check .; uv run ruff format --check .; scoped voice/CSP pytest; transport node tests; frontend npm ci/build; exact vulture, security inventory, enumerations, typed-client and ADR-index gates.
- No production patch, tests, inventory changes or ledger amendments: no lane-scoped scanner defect reproduced. Earlier retrospective remains in git history at 968b21bf4858.

## What worked
- Post-sync voice/CSP pytest: 68 passed; transport node tests: 7 passed. These exercise shipped code with boundary doubles, not real-provider graduation.
- Frontend clean npm install, typechecking and production build passed after dependency sync; ruff check/format passed.
- Required vulture command passed against supplied base 204e5e01d385: 1256 reviewed identities / 1256 findings, unclassified=0. Security inventory, enumerations, typed-client and ADR-index gates passed.
- Preserved incoming implementation; clean starting tree required no salvage patch. Exact captured base merged without conflicts; no services stopped.

## What didn't
- ADR-121226-9f2e:116 says "Real-provider walkthrough still required"; :117 says "Paired device/browser scenario reports not yet collected." No real-provider walkthrough or paired reports executed here.
- ADR :118 says "Real-browser audio-privacy verification still required"; :119 says "Owner ratification outstanding". Mock I/O tests cannot discharge these requirements.
- Gate C not run: workflow lines 59–65/168 removes local state and volumes; docker ps confirmed shared fixed-name maistro services. Supplied "in_progress" is pending evidence, not a reproduced failure.
- One initial ADR filename lookup returned "Path not found"; scoped find resolved the exact filename. No unresolved validation command failures.
- Prior ac-state failure was not rerun; no assertion it is resolved.

## What might work next
- Owner: resolve native-duplex versus canonical-text read-back semantics and review proposed ADR; keep Live disabled by default.
- With approved provider budget, execute AC1 real-provider two-turn/barge-in/text/voice/end walkthrough and compare authorized artifacts; collect AC2 paired scenario/device/browser/failure reports.
- Execute AC3 real-browser outgoing-audio/privacy, revocation, late completion and draft-preservation checks; attach redacted evidence rather than treating doubles as service proof.
- Run canonical Gate C on a disposable runner at final commit; inspect prior ac-state drift separately without weakening gates or self-authorizing grants.
