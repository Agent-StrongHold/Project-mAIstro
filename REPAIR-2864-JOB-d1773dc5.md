# Issue #2864 repair snapshot

- Scope frozen: issue #2864 only, supplied dispatch-context.json and check-0..4.log, starting head d1078914e33b4271834626ec4be5195c880edf2c, supplied base 2d35c37280b87e0def8cc9729770f84c404cebfb. No GitHub mutations or re-enumeration.
- Initial worktree clean; inherited work preserved. This is the writer CI-repair lane, not the read-only verifier role.
- Named target: reproduce exact-debt-ledger with CI-exact commands; amend only genuinely evidenced retained vulture identities if needed. Previous lifecycle block must be independently checked, not bypassed.
- Acceptance snapshot: Order data/lifecycle; POD provider estimate/preflight/submit sandbox + secret backend; truthful artifact preflight; order/status widgets with server reauthorization; finalized BookMaker artifact through shell to sandbox; non-book orders without Canvas.
- Initial diff is inherited (55 files); no implementation changes yet. Ambiguity: role wording mixes verifier/writer; proceeding as assigned repair writer.
- Reproduced named vulture command: PASS, 1190 findings, unclassified 0, commerce-unused-function 0. No evidenced ledger amendment warranted.
- Independently ran lifecycle gate against resolved supplied base: FAIL, `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`. No grant edits permitted in this lane.
- All supplied driver logs inspected: sync/lint/format, 128 tests and inventory pass. Initial log-3 read had a directory typo; corrected read succeeded.
- Independent targeted suite: 128 passed (0.83s), only pytest dependency warnings. Inventory: 128 unique, zero duplicates, matches recorded baseline; no test changes, so no inventory delta needed.
- Other exact-debt-ledger steps independently PASS with explicit supplied base: check-ratchet-provenance.py (60 consumers) and check-shipped-surface-truth.py --require-clean. Named failure does not reproduce; do not invent scanner debt.
- Acceptance inspection: test_cli.py:54-65 generates blank PDFs; :68-82 stubs Lulu HTTP. Therefore this suite does NOT prove a finalized BookMaker export or live sandbox submission. widgets/order_table.py:97-175 produces action metadata only; services/commerce.py:170 submits directly, without a governed Binding/Invocation dispatch. Existing widget tests only test presentation. These acceptance criteria remain UNVERIFIED.
- Read accepted ADR-032 in full: candidate-only lifecycle requires already-landed authorization. Incorrect guessed ADR filename read returned ENOENT; resolved actual filename before further inspection.
- Read accepted ADR-081226-6b46 in full: authorized Binding/Invocation is the fulfillment seam, not provider registration or action metadata. No alternate authorization path introduced.
- Independent ruff check . PASS; ruff format --check . PASS (8069 files); commerce --help PASS (installed console entry point); git diff --check PASS.

## Acceptance / handoff

- Order: types.py:413 onward has variables, artifact references, price/cost; test_types.py lifecycle/serialization/cost tests and service/CLI tests passed. No payment processing added. Integration still blocked by the independently failing lifecycle gate.
- POD provider: test_lulu_provider.py tests sandbox default (:184), estimates (:203), SecretBackend resolution (:378), containment (:443), and remote totals (:498) all passed; submission is exercised with stub HTTP only, not live sandbox.
- Preflight: services/preflight.py:178 onward validates both local artifacts, refuses remote input with ARTIFACT_NOT_LOCAL, and uses PDF parsing. test_services.py:610-709 validates page counts/containment/remote refusal and passed, alongside CLI PDF tests.
- Widgets: presentation tests passed; server-side governed action authorization remains UNVERIFIED (no execution handler established).
- BookMaker DoD: actual finalized export + live sandbox order remains UNVERIFIED. Generated blank PDFs and stubbed network are narrower evidence.
- Non-book: test_cli.py::TestNonBookPattern::test_custom_format_order_lifecycle passed, without Canvas.
- Hosted CI is UNVERIFIED. No GitHub mutations, branch sync, grant changes, ledger edits, or production/test edits performed. Named exact-debt-ledger passes all three steps locally; policy block cannot be repaired by candidate self-authorization.
- Checkpoint: checked 1 issue; done 0; skipped 0; errors 1 blocking policy gate. Next: authorized owner lands prior lifecycle authorization, canonical governed widget execution is implemented/tested in its proper seam, and approved live artifact/sandbox validation is performed. Verdict BLOCKED; do not interpret local CI repair handoff as integration approval.
