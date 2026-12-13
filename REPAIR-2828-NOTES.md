# Issue #2828 repair snapshot

- Assigned worktree and branch: auto-2828-2828-needs-you-one-decision-stream-across.
- Starting HEAD verified: 8682e4f31bd9f9d7126fdb297f9586d751ffde06; worktree initially clean.
- Frozen item: #2828, specifically reported exact-debt-ledger/vulture CI failure. No other issues or PRs will be processed.
- Inputs frozen: dispatch-context.json and check-0.log through check-4.log in job fb9627f59b5d40158bc1a4c7a22f63a9.
- Inspect existing decision-stream implementation, adjacent tests, governing ADRs, and actual scanner output before edits. Only reviewed retained identities may be banked under the explicit CI-repair exception.
- Acceptance remains six issue criteria; no claim of UI/runtime completion from earlier attempts is trusted.
- Driver logs inspected: dependency sync, ruff check/format, 37 tests, and core suite inventory passed. These logs do not contain the reported failing exact-debt-ledger run.
- Reproduced canonical vulture gate locally: PASS, 1196 findings / 1196 reviewed identities, unclassified=0, never_allowlist=0, base b51b303cface. No evidence supports a ledger amendment or dead-code deletion at the assigned HEAD. No ledger changes planned.
- Assumption: this is a writer CI-repair round, not permission to invent a worksurface or execution authority. Any unproven criteria will be reported, not cosmetically repaired.
- Architecture evidence: DecisionStreamRegistry is process-local dictionaries/list (decision_stream.py:130-134); FleetComms composes it, while corrective_result only returns a string (layer.py:142). These are not proof of durable cross-surface decisions or next-turn model delivery.
- Documentation lookup ADR-058-workspaces-as-core-product-primitive.md: not found; skipped. Resolve actual filename before reading; no edit based on the missing path.
- CI workflow inspected: exact-debt-ledger comprises provenance, shipped-surface, and vulture checks. All three independently PASS with RATCHET_BASE_REV=b51b303cfaced2402ce528fe1c4ab2a3850e9c94; logs /tmp/2828-{provenance,shipped,vulture}.log.
- Governing ADRs read: ADR-051 (Accepted: existing durable Invocation approval boundary), ADR-081226-69ee (Accepted: canonical Graph/Run/NodeRun/Attempt), ADR-058 (Proposed, not authority). Reconciliation: a process-local fleet registry cannot replace durable HITL/approval settlement; no competing execution/authorization path will be added in this CI-repair.
- First production-reference scan included nonexistent packages/hive-conductor/src; explicitly skipped that path, so it is NOT evidence of absent UI integration. Resolve actual package layout for the final scan.
- Existing tests reviewed: test_rejection_reason_composes_the_corrective_tool_result directly calls FleetComms.corrective_result; it does not invoke a model. test_revision_change_invalidates_an_earlier_approval changes revision by making a second decision, not editing an artifact. Claims of complete AC-2/AC-3 coverage are unsupported.
- Independently executed: ruff check / format PASS; fleet_comms pytest PASS (82 tests); core suite inventory PASS (20854, existing +14 note). No tests added or removed this round.
- Corrected production scan: no fleet_comms/corrective_result/DecisionStreamRegistry references anywhere in packages/hive-conductor. Actual #1049 route is backend/routes/attention.py:34, calling services.attention.list_attention, not FleetComms.attention. HITL settlement uses ApprovalStore.resolve (backend/routes/hitl.py:426), not this registry.
- CLI evidence: run_envelope at cli.py:310 discards _apply return values; main only prints digest. Existing test_cli tests use private _apply for correction/audit echoes, not an actual model turn. Inventory prose needs qualification, not additional test-count debt.
- Executed production acceptance probes (uv run python, subprocess uses python -m maistro.fleet_comms): independent composition roots record approved/rejected for identical asks, both as first decisions; separate CLI processes likewise disagree. CLI stdout is byte-identical with and without corrective_result; no retry-differently text is printed. Fresh FleetComms has no prior audit; event ids restart. Exact-revision lookup denies rev-4 but old rev-3 stays approved until another decision arrives. These reproduce real limitations, not passing acceptance tests. Output: /tmp/2828-acceptance-probes.log.
- Coverage: uv run coverage run --data-file=/tmp/2828-coverage --branch --source=packages/maistro-core/src/maistro -m pytest packages/maistro-core/tests/fleet_comms -x -q PASS; coverage xml PASS; check-diff-coverage.py /tmp/2828-coverage.xml --base b51b303cfaced2402ce528fe1c4ab2a3850e9c94 PASS (90% lines / 80% branch arcs). This is diff coverage only, NOT the publish-set aggregate floor.
- Corrected docs/testing/inventory-notes/2828-decision-stream.md: retain +14 count, qualify registry tests versus product behavior, remove unsupported next-model-turn / end-to-end CLI / #1049-integration claims. No production or ledger changes justified by the reported CI failure.

## Acceptance disposition

| Criterion | Executed evidence | Disposition |
| --- | --- | --- |
| AC-1 two surfaces, one outcome | Existing shared-registry tests pass; independent roots and actual CLI processes accept contradictory outcomes. | NOT PROVEN for production surfaces; process-local only. |
| AC-2 model sees rejection next turn | Existing direct method tests pass; real CLI silently discards corrective_result. No Workspace consumer. | UNVERIFIED next model turn; current CLI cannot provide correction echo. |
| AC-3 artifact edit invalidates approval | Existing test invalidates on a second decision; probe proves exact-revision denial but old record remains approved. | Partial registry evidence; actual artifact-edit path UNVERIFIED. |
| AC-4 every decision audits | Existing event tests pass; probe proves fresh root loses history. | Process-local only; durable audit/replay UNVERIFIED. |
| AC-5 keyboard/screen-reader worksurface | Existing a11y spec filenames identified, none connected to this stream; no walkthrough supplied. | UNVERIFIED. |
| AC-6 extends #1049, no second inbox | Existing tests only compose FleetComms ledger; real #1049 route projects services.attention, with no fleet import anywhere in hive-conductor. | NOT PROVEN; fleet ledger is separate from Workspace Attention. |

## Repair round at 9003bebee3 (develop-synced head, 2026-12-13)

This round repaired the two production gaps above with evidence-backed code,
not cosmetics. The merge of origin/develop (d1564fe1e2) was resolved first
(only conflict: ATTEMPT-RETRO.md; quality ledgers numstat-verified intact).

- AC-1/AC-4 repair: `SqliteDecisionStreamStore`
  (`decision_store.py`, `BEGIN IMMEDIATE` + `UNIQUE(kind, subject, revision)`)
  behind the same decide/get/audit protocol as the extracted
  `MemoryDecisionStreamStore`; `DecisionStreamRegistry` takes an optional
  `store`, CLI takes `--decision-store`. New tests pin: two roots over one
  store file get one outcome (second echoes first's decision id); audit and
  consults replay after restart; revision invalidation stamps across roots;
  a mid-transaction failure rolls back clean. Two real
  `python -m maistro.fleet_comms --decision-store` subprocesses share one ask:
  the second's contradicting decision returns already-decided with the first
  outcome (probe-verified failure mode without the store: both record).
- AC-2 repair: `run_envelope` now appends the decision-stream op echoes under
  `## Decision stream` (previously discarded; output was byte-identical with
  and without `corrective_result`). Verified the distinguishing assertions
  (`## Decision stream` section, composed "retry differently" text) fail
  against the discard behavior; the mere reason string also appears via the
  attention line, so tests assert the composed result, not the coincidence.
- Vulture discipline: the `sqlite3.Row` shortcut minted a new debt identity
  (`row_factory`); replaced with the codebase's canonical
  `cursor.description` column-dict pattern (as metering.py/sqlite_learnings.py
  document) — no ledger amendment made, gate passes 1196/1196.
- Gates re-run at this head: ruff check/format PASS; fleet_comms 90 tests
  PASS; core inventory 20862 with the new +8 note (2828-decision-stream-
  durability.md) PASS; all 21 suites inventory PASS; diff coverage vs merge
  base d1564fe1e2 PASS (90% lines / 80% arcs, per file); exact-debt-ledger's
  three checks PASS (provenance, shipped-surface, vulture 1196/1196,
  unclassified 0); mypy maestro-core PASS except the pre-existing
  maistro_bootstrap import-not-found environment artifact.

### Acceptance disposition after this round

| Criterion | Executed evidence | Disposition |
| --- | --- | --- |
| AC-1 two surfaces, one outcome | Two real CLI processes + two composed roots over one durable store share one outcome (subprocess + registry tests). | PROVEN for surfaces that share the store; module-global registry stays process-local by design. |
| AC-2 model sees rejection next turn | Envelope caller receives the composed corrective result verbatim (in-process driver test + third subprocess probe reads the reason across processes). | PROVEN at the batch-driver boundary; no Workspace/model-runner consumer exists yet. |
| AC-3 revision change invalidates approval | Cross-root stamping test; approval_applies re-read False after another root decides the new revision. | PROVEN at the registry/store level; artifact-lifecycle hook remains an integration question. |
| AC-4 every decision audits | Durable audit table; restart replay test. | PROVEN for the durable store; memory store unchanged (process-local by default). |
| AC-5 keyboard/screen-reader worksurface | No worksurface composes this stream. | UNVERIFIED (needs frontend work + owner walkthrough). |
| AC-6 extends #1049, no second inbox | Fleet-level one-inbox tests pass; hive routes still project services.attention. | NOT PROVEN as a Workspace integration. |

## Reproduction of key counterexamples

Use `uv run python` with:

```python
from maistro.fleet_comms.layer import FleetComms

ask = dict(
    lane="chat",
    kind="tool-permission",
    subject="shell.exec",
    revision="rev-3",
    at="2026-12-12T09:00:00",
)
a, b = FleetComms(), FleetComms()
first = a.decide(**ask, outcome="approved", reason="read only")
second = b.decide(**ask, outcome="rejected", reason="unreviewed command")
assert first.record.outcome != second.record.outcome
assert not second.already_decided
assert FleetComms().decision_audit() == ()
```

For the real CLI, send JSON `{day: "2026-12-12", commands: [...]}` via stdin
to `uv run python -m maistro.fleet_comms`. Use the ask fields above plus
`op: "decide", outcome: "rejected", reason: "unreviewed command"`.
Append `{op: "corrective_result", kind: "tool-permission", subject:
"shell.exec", revision: "rev-3"}` and compare stdout: identical, no correction
instruction. A separate invocation deciding approved also succeeds as a new decision.

## Handoff

- Verdict: NEEDS-REPAIR for actual product acceptance; reported exact-debt-ledger failure is not reproducible at assigned HEAD.
- Do not repeat another ledger-only repair round on this same HEAD: all exact-debt-ledger steps already pass.
- Next work should extend the existing durable ApprovalStore/HITL authority with revision/reason metadata and project its records into services.attention, not promote a parallel registry into another authority. Then assert actual model-input delivery and keyboard/screen-reader deciding against the same durable row.
- No new scheduler, Goal store, decision authority, authorization bypass, grants, or GitHub mutations introduced. No test-count changes. No owner walkthrough, merged acceptance commits, whole publish-set coverage run, or browser/a11y run claimed.
- Final docs validation initially found `unformatted: File would be reformatted` at REPAIR-2828-NOTES.md:42:1 (Python fenced snippet). Applied the exact suggested formatting; final ruff check / format (7954 files) and git diff --check all PASS. Final core inventory also PASS (20854).
- Progress: {checked: 1, done: 0, skipped: 0, errors: 0, next: "production decision/HITL/Attention integration and worksurface evidence"}. Focused CI validation completed; issue acceptance unresolved.

## Round 3 — CI-gate repair at merged head 634cb6fd52 (2026-12-13)

Named CI failures at 5d6d09c33e, each reproduced and fixed with CI's exact argv:

1. `test` / `coverage` jobs — durable-table inventory: the two runtime SQLite
   tables minted by `fleet_comms/decision_store.py` (`decision_stream_records`,
   `decision_stream_audit`) had no retention entries. Added both to
   `quality/durable-table-retention.json` (134 -> 136; SQLite-only, data_class
   audit, retention undecided, issue #325 — INSERT-only stores, no DELETE
   anywhere, per the capability_approvals/learning_stage_transitions
   precedent). `uv run python scripts/check-durable-table-inventory.py` ->
   "ok: 136 durable tables"; `tests/test_check_durable_table_inventory.py` ->
   37 passed.
2. `lint-and-type-check` job — frontend-typed-client ratchet failed at
   5d6d09c33e against the moved develop base; resolved by merging
   origin/develop (c205346872) into the branch (merge commit 634cb6fd52,
   conflict: ATTEMPT-RETRO.md only, resolved L2828-primary + appendices;
   quality/ numstat-verified untouched). CI's exact command
   `uv run python scripts/check-frontend-typed-client.py` -> exit 0, "none
   new". mypy with CI's exact 10-package argv -> "Success: no issues found in
   1107 source files".
3. `SAST / Bandit` job — 3 Medium+ B608 findings, all in
   `fleet_comms/decision_store.py` (f-string SELECTs interpolating
   `_RECORD_COLUMNS`; every data value already a bound parameter). Refactored
   the three call sites to prebuilt module-level SELECT literals
   (`_SELECT_DECISION_SQL`, `_SELECT_STALE_APPROVALS_SQL`) — no `# nosec`
   suppression minted, statements are now literals. bandit with security.yml's
   exact argv -> Medium+ count 0; semgrep (CI argv) -> 0 findings; gitleaks
   over c205346872..634cb6fd52 -> no leaks. `fleet_comms` suite -> 90 passed;
   `decision_store.py` statement coverage 62/62 = 100%.

Re-proven debt gates at the merged head: ratchet-provenance (RATCHET_BASE_REV
=origin/develop) exit 0; shipped-surface-truth exit 0; vulture
`packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0,
1196/1196 (no ledger amendment). ruff check + format --check (7966 files)
clean; suite inventory 21/21 suites ok.

Unchanged from prior rounds: AC-5 (worksurface keyboard/screen-reader
deciding + owner walkthrough) and AC-6 (Workspace attention projection of the
stream, no second inbox) remain the open product work; hive-conductor still
has zero FleetComms references.

## Round 4 — independent verification at assigned head d9f8fc5cb4 (2026-12-13)

Verifier round for the inherited NEEDS-DEEP-REVIEW block: every earlier claim
was re-checked against reachable behavior at this exact head; no tree edits
beyond these notes and ATTEMPT-RETRO.md.

Named merge-queue failures, re-proven with CI's exact argv:

- `test` job (the one failure this round's brief names): the durable-table
  inventory assertion. `uv run python3 scripts/check-durable-table-inventory.py`
  -> "ok: 136 durable tables"; `uv run pytest
  tests/test_check_durable_table_inventory.py -q` -> 37 passed. The
  "RuntimeError: Event loop is closed" lines in the same CI log are
  documented pre-existing teardown noise, not failures
  (.github/workflows/quality.yml:114-116: "the same pre-existing noise
  develop's passing runs print; they are not failures").
- `lint-and-type-check`: `check-frontend-typed-client.py` -> exit 0, "ok: 14
  raw fetch and 67 hand-typed declaration(s) tolerated, none new"; `uv run
  mypy` with ci.yml's exact 10-package argv -> "Success: no issues found in
  1215 source files".
- `coverage` (root gates tree): same durable-table assertion as `test` -> the
  two checks above cover it; suite inventory re-run -> 21/21 ok, 41207 unique
  identities, 0 duplicates.
- `SAST / Bandit`: security.yml's exact bandit argv over maistro-core src,
  hive-conductor backend, maistro-server src -> Medium+ count 0.
- exact-debt-ledger re-proven: ratchet-provenance OK (0 violations, 56
  consumers), shipped-surface-truth OK, vulture CI argv 1196 findings / 1196
  reviewed / unclassified 0, no ledger amendment; ruff check + format --check
  clean (7966 files).

Acceptance re-validation beyond the driver logs:

- fleet_comms suite re-run: 90 passed. Key AC tests inspected for
  meaningfulness, not just pass/fail: test_two_roots_over_one_durable_store
  _get_one_decision asserts the echo carries the first decision's id and
  outcome; test_two_real_cli_processes_decide_one_ask drives two real `python
  -m maistro.fleet_comms --decision-store` subprocesses.
- Independent cross-process probes (uv run python, /tmp/probe-2828*.py):
  process #2's contradicting decision returned already-decided with the
  original rejected outcome; its corrective_result carried the reason
  verbatim with the retry-differently instruction; a rev-4 decision stamped
  the rev-3 approval invalid and the rev-3 corrective says it "no longer
  applies"; the audit trail replays with the stable decision id. Without
  `--decision-store`, two processes still record contradicting outcomes —
  the memory default is process-local by design.
- Inventory notes verified honest: 2828-decision-stream-durability.md (+8)
  and 2828-decision-stream.md (+14) carry inventory-delta front-matter and
  explicit verification-limits sections matching reality. No test-count
  change this round, so no new inventory note.
- Architecture fact confirmed by grep: zero FleetComms/fleet_comms
  references in packages/hive-conductor (exit 1). The production permission
  path is the HITL answer route settling the Container-selected ApprovalStore
  (routes/hitl.py:240-255, #55/#1192/#2423) — the canonical ADR-051 boundary.
  The #1049 attention projection (services/attention.py) projects hitl_node_
  run, failed_run, agent_message, optimizer_proposal, evolve_pack_promotion,
  discovery_item — no decision-stream source.

### Acceptance disposition after this round

| Criterion | Disposition |
| --- | --- |
| AC-1 two surfaces, one decision | PROVEN at the library + CLI boundary (tests + cross-process probe). NOT proven for product surfaces: no production consumer composes the stream. |
| AC-2 rejection reaches next turn | PROVEN at the batch-driver boundary (reason verbatim + retry-differently, cross-process). No Workspace/model-runner consumer exists. |
| AC-3 revision invalidates approval | PROVEN at registry/store level, cross-process probe confirms stamping + corrective text. |
| AC-4 every decision audits | PROVEN: durable audit table, restart/process replay with stable ids. |
| AC-5 keyboard/screen-reader worksurface | UNVERIFIED — no worksurface composes the stream; the owner walkthrough the issue demands is a human artifact no agent lane can produce. |
| AC-6 extends #1049, no second inbox | NOT PROVEN as Workspace integration — hive-conductor has zero FleetComms references; routes/attention.py projects services.attention; no route reads the durable store. |

Verdict: NEEDS-REPAIR. The named CI failures are fixed and proven at this
head; the remaining work is the concrete product integration the prior three
retros already scoped: project the decision stream into the #1049 Workspace
attention (extend, never fork, the services.attention projection and the
ApprovalStore/HITL authority — no second inbox, no competing authority), then
a worksurface deciding that row with keyboard/screen-reader paths, then the
owner walkthrough. Frontend/worksurface + a11y evidence and the walkthrough
are the human-gated pieces this lane cannot manufacture.
