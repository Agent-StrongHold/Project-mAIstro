## What I tried
- Preserved clean starting HEAD b0f6d2d641 and its prior implementation; inspected git log/diff, supplied dispatch snapshot and prior result, repository instructions, accepted canonical-store and crypto-approval ADRs, proposed interaction ADR, production verifier/gateway composition and adjacent tests.
- Changed only docs/testing/issue-2724-validation-b0f6d2d641.md and this retrospective. Frozen scope: #2724; no new test nodes, no inventory delta, no ledger edits.
- Re-executed ruff check/format, exact vulture command, route permissions, enumerations/provenance, public routes, radon, reachability, suite inventory, certification preflight and strict closure gate.
- Ran certification/vectors, core durable-runs/interactions, server gateway/composition and four real-PG test modules. Created isolated maistro_cert2724_cd35fb08, migrated to 077, ran fail-loud PG legs, dropped only that scratch database.
- Strategy changed from speculative implementation/scanner repair to one independently reproducible acceptance assessment: determine whether any actual CI debt exists before editing a ledger. No GitHub mutation or integration action.

## What worked
- Exact vulture gate: 1196 reviewed identities = 1196 findings, unclassified=0; no evidence-driven ledger amendment needed.
- Ruff check/format passed (8020 formatted files); eight other local gates/preflight exited 0; all 21 suite inventories match.
- Certification/vectors: 188 passed, 1 xfailed; real-PG legs: 33 passed, 0 skipped; core durable-runs/interactions: 1036 passed, 93 skipped, 4 xfailed; server gateway/composition: 39 passed.
- docs/testing/issue-2724-validation-b0f6d2d641.md records exact commands, starting SHA, evidence limits and all four ACs plus DOD. Existing skip/xfail nodes are not certification evidence.
- Production inspection confirms main.py:848 composes RefusingExternalPrincipalVerifier; oauth_login.py:632 defines the provider producer but the package-wide caller search finds only tests.

## What didn't
- `uv run python scripts/check-external-interaction-certification.py --gate` exited 1: "Verdict: **ADMISSIBLE** (admissible=True, certified=False)". A green preflight is not production certification.
- principal.py's shipped verifier always raises "no external principal verifier is composed for this deployment". Deployed Entra/Google email/UI/signing/continuation and hosted CI at the exact tested SHA remain UNVERIFIED; local verifier doubles cannot resolve this.
- No driver check-*.log files were present in the supplied job directory; checks were rerun directly rather than inherited.
- One guessed descriptive ADR filename returned "ENOENT: no such file or directory"; recorded not found/skipped, resolved actual filenames, made no architectural assumption from it.
- No product repair was justified by the assigned vulture gate: it already passes. Broad provider wiring was previously attempted and reverted for dependency/gate violations; repeating it here would not establish deployed evidence.

## What might work next
- Product identity/gateway owner: compose the real Entra/Google producer at the existing verifier seam without making maistro-server depend on hive-conductor; preserve canonical settlement/authorization and fail-closed defaults.
- Authorized supervisor/operator: publish hosted CI plus deployed email -> provider -> scoped UI -> policy signing -> real-PG continuation UAT at one pinned SHA. Keep exit_ready=false until every criterion is proven.
- Do not repeat this unchanged local battery or fabricate a vulture debt edit as a substitute for the missing runtime composition and live evidence. Handoff verdict BLOCKED; checked=1, done=0, skipped=0, unexpected errors=0.
