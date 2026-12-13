## What I tried
- Froze #2724 at `08299192e7bf2a3df2166fc0cfff786885eb3114`; inspected `git log --oneline -20`, `git diff --stat`, status, supplied dispatch/prior result and historical failed driver log. Initial tree clean; no work discarded.
- Read accepted execution-runtime, canonical-store and Hybrid approval ADRs; inspected canonical settlement, shipped startup composition and adjacent tests.
- Added `docs/testing/issue-2724-repair-round.md` with current acceptance limits instead of another speculative source repair. Prior attempts lacked owner release artifacts, not local implementation work.
- Ran `uv run ruff check .`, `uv run ruff format --check .`, exact CI vulture command, certification preflight/strict gate, scoped core/server tests, certification vectors, backend HITL selection and suite inventory; ran `git diff --check`.
- No source/test/ledger/grant changes, no remote mutation; no inventory delta because no tests added or removed.

## What worked
- Exact vulture command: `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exits 0: 1196 reviewed identities = 1196 findings, unclassified 0. No ledger amendment justified.
- Root lint/format exit 0 (8056 formatted files); historical C901 failure does not reproduce.
- Core forwarding/OIDC tests: 40 passed; server gateway/composition: 39 passed; certification/vectors: 188 passed, 1 documented xfail; backend HITL: 90 passed. All command paths/results in repair-round note.
- Suite inventory: 21 suites match, 0 duplicate identities. Diff whitespace check passes.
- Preflight: ADMISSIBLE 9/9, certified=False. Canonical forwarding remains the only lifecycle route.

## What didn't
- Strict certification gate exits 1: "Verdict: **ADMISSIBLE** (admissible=True, certified=False)". Ledger still has `exit_ready:false`, `candidate_sha:null`, `claims:{}`.
- Current job supplied no `check-*.log`. Scoped dispatch has only progress/retrospectives, not independent exact-candidate hosted CI or deployed email/Entra AND Google/UI/signing UAT.
- Reference reconstruction test remains XFAIL: "the in-memory reference store loses outstanding tokens on reconstruction". Not durable-restart evidence; real-PG/restart paths were not re-executed this round.
- One note edit was refused: "Could not find the exact text"; corrected edit succeeded without any lost work. Initial dispatch extraction was overbroad; unrelated rows were not pursued.

## What might work next
- Release owner must supply hosted CI and deployed whole-path evidence for both providers at an exact candidate SHA, including exact-effect policy-required signing and positive/negative outcomes.
- Then populate the existing certification ledger and require `uv run python scripts/check-external-interaction-certification.py --gate` exit 0; rerun real-PG/restart legs and acceptance battery at that candidate.
- Do not redispatch identical local scans without new owner artifacts or a concrete new failure. Preserve canonical settlement and governed-approval refusal; OIDC MFA is not an exact-effect signature.
