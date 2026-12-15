## What I tried
- Frozen scope: issue #2724 only, starting SHA 28a700f18f766c6eeb41eb24143728a39f7eed6f, assigned base 2d35c37280; initial tree clean, all prior commits preserved.
- Read captured dispatch, repository instructions, accepted ADR-081226-69ee, proposed ADR-120826-b7f4, canonical settlement implementation and OIDC test boundary.
- Ran requested CI-exact vulture gate before considering repair; no speculative source/ledger edits.
- Ran ruff check/format, suite inventory, doc links, certification JSON/strict gate, vector tests, core and hive HITL regressions, diff check.
- Wrote docs/testing/issue-2724-validation-28a700f18f.md and this retrospective; no tests or inventory changes.
## What worked
- Vulture: 1195 reviewed identities = 1195 findings, zero unclassified; no gate repair needed.
- Ruff check/format pass (8160 files), inventory 21 suites match, doc links zero broken, diff check clean.
- Certification/vector tests: 188 passed, 1 xfailed; core HITL pins 39 passed; hive HITL/interaction 169 passed.
- Certification preflight resolves shipped composition: ADMISSIBLE landed=9/9 at exact starting SHA.
- Kept bounded scope instead of repeating a full PG battery that cannot resolve missing hosted/deployed evidence.
## What didn't
- No check-*.log files in supplied job directory; driver verification unavailable.
- Strict certification command exits 1: "#2724 ADMISSIBLE at 28a700f18f766c6eeb41eb24143728a39f7eed6f: landed=9/9 missing=none". ADMISSIBLE is not CERTIFIED.
- Ledger still records "exit_ready": false, "candidate_sha": null, "claims": {}.
- Captured dispatch contains no candidate-pinned status/check source; deployed Entra/Google lifecycle UAT unavailable. Real-PG legs were not rerun and remain UNVERIFIED this round, not inherited from prior reports.
## What might work next
- Owner supplies hosted CI and deployed positive/negative email-to-Entra AND Google-to-scoped-UI-to-policy-required-signing UAT at a reachable candidate SHA.
- At that candidate execute real-PG legs with MAISTRO_REQUIRE_PG_LEGS=1, record AC-by-AC evidence, then run strict certification without weakening it.
- Do not assign another vulture ledger repair without an actual failing scan; this round's exact scan is green.
- Checked 1; certified 0; skipped 0; unexpected errors 0; BLOCKED on external certification evidence.
