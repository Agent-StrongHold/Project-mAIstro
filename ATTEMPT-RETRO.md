## What I tried
- Preserved clean starting HEAD cafae4f723180ff0e070c858a0d958b74de485c9 after `git log --oneline -20`, `git diff --stat`, and status; prior implementation/retros remain in history.
- Froze scope to #2724 and supplied dispatch; read prior validation, certification ledger, adjacent forwarding source/tests, Proposed interaction ADR and Accepted crypto-bound approvals ADR.
- Ran exact vulture repair command, certification --json/--gate, ruff check/format, eight-path focused pytest pack, hive HITL/interaction regressions, suite inventory and doc-link checks.
- Added docs/testing/issue-2724-validation-cafae4f7.md with current measurements and explicit acceptance limits. No speculative source, claim or ledger changes; no tests added.
## What worked
- Vulture: 1195 reviewed identities = 1195 findings, unclassified=0, never_allowlist=0. No repair justified.
- Focused pack: 305 passed, 1 xfailed (reference-store reconstruction limitation); hive regressions: 169 passed.
- Ruff check/format passed (8141 files); inventory matched 21 suites / 41845 unique identities; doc links: zero broken.
- Preflight: ADMISSIBLE, 9/9 surfaces, missing=[], certified=false at exact starting HEAD.
## What didn't
- Strict certification exited 1: "#2724 ADMISSIBLE at cafae4f723180ff0e070c858a0d958b74de485c9: landed=9/9 missing=none". Availability is not certification; ledger remains exit_ready=false and claims empty.
- Supplied job directory contains no `check-*.log`; driver verification unavailable. Newest supplied comments contain only progress markers and repeated retros, not new owner CI/UAT artifacts.
- Guessed ADR filename read failed: "ENOENT: no such file or directory". Resolved actual d0dc filename to save-as-template provenance; did not infer execution-spine governance from it.
- Real-PG tests and deployed Entra/Google UAT were not re-executed this focused round; prior green claims are not new evidence.
## What might work next
- Owner supplies green hosted CI and deployed email → both Entra and Google → scoped UI → exact-effect signing positive/negative UAT pinned to a candidate SHA.
- Re-execute real-PG lifecycle legs at that candidate, record truthful certification claims, then require strict --gate success.
- Do not repeat local-only repair without a new failing gate or new owner artifact. Previous full retro preserved at cafae4f723:ATTEMPT-RETRO.md.
- Checked 1 issue; certified 0; skipped 0 issues; BLOCKED on external evidence, not unbanked vulture debt.
