## What I tried
- Froze issue #2724 at assigned head 7ab09f0815 and supplied dispatch-context.json; initial git log/diff/status showed clean, committed salvage. Assigned base is an ancestor.
- Read accepted runtime/canonical-store/Hybrid ADRs and proposed interaction ADR; inspected shipped gateway composition in maistro_server/main.py:97-145.
- Ran CI-exact vulture, certification default/--gate, ruff check/format, vectors/certification tests, core graph/interactions/server API tests, Hive HITL/interaction tests.
- Wrote docs/testing/issue-2724-validation-7ab09f0815.md and this retrospective; no source, test, inventory or ledger changes.
- Strategy change: prior rounds repeatedly exhausted local validation without external evidence; stop after focused blocker confirmation, not another full PG/provenance loop.

## What worked
- Vulture: 1195 reviewed identities = 1195 findings, exit 0; no genuine exact-debt defect demonstrated.
- Ruff check and format pass (8167 files already formatted).
- Vectors/certification: 188 passed, 1 xfailed; core/server: 3671 passed, 190 skipped, 4 xfailed; Hive: 169 passed.
- Default certification preflight: 9/9 surfaces, ADMISSIBLE, certified=False. No competing execution authority introduced.

## What didn't
- Strict certification command exited 1: "Verdict: **ADMISSIBLE** (admissible=True, certified=False)". Local admissibility is not production certification.
- Job directory contains no check-*.log files, so driver verification cannot be inspected.
- AC4 remains UNVERIFIED: captured PR #2751 is draft/dirty at 00bb5399dd54, not this candidate; no new candidate-pinned hosted CI or deployed provider UAT established.
- Fresh metadata labels program "deferred:v1.2" with description "Owner-deferred until v1.2; redesign required before implementation." Not authority to invent a redesign here.
- Real-PG legs were not re-executed in this focused round; AC1/AC2 deployed and PG lifecycle certification remain UNVERIFIED, not inherited from prior claims.

## What might work next
- Owner clarifies deferred/redesign disposition and supplies exact-candidate hosted CI plus deployed email→Entra AND Google→scoped UI→policy-required signing positive/negative UAT.
- Once external evidence exists, execute real-PG acceptance legs with MAISTRO_REQUIRE_PG_LEGS=1 and validate evidence claims through strict --gate.
- Do not retry local debt/provenance repairs without an actual failed check. Checked 1, done 0, skipped 0, unexpected errors 0; next: owner evidence.
