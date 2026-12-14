## What I tried
- Frozen scope: issue #2724 at `70823457481010403e014b7b013f6699a636e327`; requested vulture repair gate, focused acceptance validation and evidence notes only.
- Inspected `git log --oneline -20`, `git diff --stat`, clean status and supplied dispatch issue body. Preserved prior implementation and commits; no GitHub mutations.
- Read accepted ADR-083026-6c72, proposed ADR-120826-b7f4, canonical settlement source and adjacent tests. No change to canonical execution authority.
- Ran CI-exact vulture, ruff check/format, strict certification, focused 6-file pytest battery, hive HITL/interaction regressions, suite inventory and diff whitespace check (1200-second timeouts, Python via `uv run`).
- Updated `docs/testing/issue-2724-current-attempt.md` and this retrospective only. No new tests, inventory delta, source or ledger edits warranted.

## What worked
- CI-exact vulture exit 0: 1195 reviewed identities / 1195 findings, unclassified 0. No actual ledger repair needed.
- `ruff check .` and `ruff format --check .`: exit 0, 8121 files formatted.
- Focused core/server/certification/vector battery: 318 passed, 1 xfailed (reference in-memory reconstruction, not production evidence).
- `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q`: 169 passed, 5381 deselected.
- Suite inventory: 21 suites / 41758 unique identities, zero duplicates; `git diff --check` passed.
- Source preflight reports `ADMISSIBLE` with all 9 prerequisite surfaces landed at exact tested SHA.

## What didn't
- No driver `check-*.log` files exist in supplied job directory; no driver verification claimed.
- `uv run python scripts/check-external-interaction-certification.py --gate` exits 1: `certified=False`; ledger still `exit_ready=false`, `candidate_sha=null`, `claims={}`. Output: job `e8e4bf432c404dd4ac1f264e5fbaee7e/worker-certification.log`.
- Initial guessed ADR filename returned `ENOENT`; resolved actual path locally before reading. No unresolved ref was executed.
- Hosted CI and deployed Entra/Google UAT at candidate remain UNVERIFIED; current-round real-PG/restart legs not rerun. Prior rounds' results are historical only.
- Prior attempts stalled at external owner-evidence availability; local-only code or ledger churn cannot establish that evidence.

## What might work next
- Owner supplies green hosted CI and deployed email -> Entra AND Google -> scoped UI -> exact-effect signing -> canonical continuation positive/negative UAT, pinned to candidate SHA.
- Run fail-loud real-PG battery at that candidate; record truthful claims only after evidence exists, then rerun strict certification.
- Stop dispatching local-only repair rounds without new failure evidence or owner artifacts. Checked=1, done=1 bounded assessment, skipped=0 issues; strict certification blocker remains.
