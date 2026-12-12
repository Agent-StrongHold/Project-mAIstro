# EPIC M6 (#452) decomposition — slice plan

Epic: [#452](https://github.com/Agent-StrongHold/Project-mAIstro/issues/452) —
"Close deferred cleanup and low-priority correctness without destabilizing
earlier milestones" (milestone M6, priority P2, area foundation; milestone
tracker #415, parent program #453).

This plan was produced at base `47fe63e702`, re-verified at develop base
`321354779f`, and re-verified again at `7375160644` (product code unchanged
between `47fe63e702` and `7375160644`; `git diff 321354779f..7375160644` touches
only sibling-lane planning docs and `ATTEMPT-RETRO.md`, and the net branch diff
vs `origin/develop` carries zero lines under `packages/`, `scripts/`,
`.github/`, `formal/`, `quality/`) by reading the epic, its 75
comments/timeline, all declared direct deferred children captured in the
dispatch context (2026-12-11), and the reachable code at that head. It does not re-open any closed child's scope; it decomposes the
**epic's own exit contract** — the seven steering checkpoints and the
child-chain closure rule — into sequenced slices the backlog can carry.

## State at the decomposition base (evidence, not assumptions)

This is a **closure epic, not an implementation epic**. Every declared direct
deferred child is already closed as `completed` (dispatch-context capture,
2026-12-11): #399–#411, #441, #863, #1115/#1116/#1117, #1191/#1205/#1206/
#1207, and native sub-issue #1333. Milestone tracker #415 closed 2026-10-23.
Code spot-checks at `47fe63e702` confirm the closures landed:

- **#1191** — `LLMProportionalityJudge.judge` returns
  `ProportionalityVerdict.unavailable` on provider failure, timeout and
  malformed envelopes, never a silent allow
  (`packages/maistro-core/src/maistro/security/dag_shape/proportionality.py:111`).
- **#1205** — `quota.billing.daily_budget` is a compatibility alias importing
  canonical `normalized_daily_budget` from `maistro.types.model`
  (`packages/maistro-core/src/maistro/quota/billing.py:15,33-40`);
  `router/scarcity.py:34-43` consumes the same canonical function.
- **#1206** — `jira.wait_for_subtasks` is a *governed* polling node with a
  host-approved interval floor
  (`packages/maistro-core/src/maistro/graph/nodes/jira_wait_for_subtasks.py:1,30,47`)
  plus `packages/maistro-core/tests/graph/nodes/test_jira_wait_poll_bounds.py`.
- **#1207** — `transform.format_markdown` declares the empty-substitution
  contract and has no missing-field error path
  (`packages/maistro-core/src/maistro/graph/nodes/transform_format_markdown.py:9,87`).
- **#403** — regression lock
  `test_future_invoke_route_gets_no_implicit_authority_or_exemption`
  (`packages/hive-conductor/backend/tests/test_auth_middleware.py:222-256`).
- **#404** — `_FORBIDDEN_CLONE_SCHEMES = ("git://",)`
  (`packages/maistro-core/src/maistro/tools/git/server.py:63`).
- **#399** — fabricated demo rows are demo-mode-only and never substitute for
  the truthful roster (`packages/hive-conductor/backend/main.py:234-238`).
- **#405/#406/#407** — installer renders explicit
  `-f compose.override.yml` (`packages/maistro-bootstrap/src/maistro_bootstrap/materialize.py:47-48`);
  `scripts/check-dependency-namespaces.py` gates the pytoniq `examples`
  namespace; bootstrap owns compose invocation.
- **#400/#401** — no `stream1` workflow under `.github/workflows/`; no
  `scripts/install-maestro.sh`.
- **#402** — `MAISTRO_ACCESS_TOKEN` survives only as a legacy-migration test
  subject (`tests/test_secret_env.py:742-781`).
- **#408/#409/#410/#411** — ADR-001 front matter reads `status: Superseded`;
  `get.ps1` has an `AnswersFile` parameter (schema v1, `get.ps1:37-44`);
  `get.sh` fetches the requested ref by explicit refspec before switching
  (`get.sh:30-32`); `formal/models/` carries state-transition properties
  replacing the old `>= 0` tautologies
  (`formal/models/test_design_registry_state.py:90,147`).
- **#863** — pg store carries planner-stable index work
  (`packages/maistro-core/src/maistro/runs/pg_store.py:168,231`).

What actually keeps #452 open:

1. **The epic body is stale.** 18 of 19 body child checkboxes (`#441` is
   checked) and all 7 steering checkpoints render unchecked — and four
   additional children (`#1115`/`#1116`/`#1117`/`#1333`) are omitted from the
   body checklist — while every underlying issue is closed and the code has
   moved. The closeout audit reopened #452 on 2026-10-24 with the rule
   "trackers close only when their child chain closes"; the children have
   since closed, but no re-audit has reconciled the epic record.
2. **Closure labels are not evidence.** Per the verification discipline, each
   child's acceptance contract must be checked against reachable code before
   the epic may claim "no deferred issue still misrepresents a
   security/release/product contract". The spot-checks above cover 14 of 23
   children; a complete per-child table does not exist yet.
3. **Checkpoint-specific consistency questions remain open on the record:**
   #1195's MIGRATE-vs-RETIRE disposition vs #1206's retained-node evidence;
   #863's stay-in-M6 condition vs open #860; the advisory-judge failure
   policy statement #1191 requires; and the #1205 no-second-quota-authority
   pin the epic singles out.

## Slices (dependency order)

### Slice 1 — `child-closure-evidence-audit` (P2)

Re-derive each direct deferred child's acceptance evidence against reachable
code at the audit head. Closure labels, prior verifier claims and issue
checkboxes are inputs, never conclusions.

Scope:

- one evidence table row per child (#399–#411, #441, #1115, #1116, #1117,
  #1191, #1205, #1206, #1207, #863, #1333): acceptance criteria →
  file:line/test that satisfies it → verdict VERIFIED or GAP;
- cohort order: installer/release (#401/#402/#405/#406/#407/#409/#411),
  security (#399/#403/#404), governance/CI/docs (#400/#408/#410/#441/#1115/
  #1116/#1117), runtime/quota (#1191/#1205/#1206/#1207), persistence/scale
  (#863/#1333);
- any GAP becomes a named defect routed to the earliest owning milestone per
  the epic's intake rule — gaps are repaired or the child is reopened; they
  are never papered over by the epic record.

Acceptance criteria:

- the evidence table is complete (23/23 children) and cites file:line or
  executed commands, not closure labels;
- every VERIFIED row's citation re-derivable by a reviewer at the audit head;
- zero unresolved GAP rows at slice end — each gap is either repaired under
  this slice or split out as its own defect with an owner and milestone.

Depends on: nothing.

### Slice 2 — `quota-single-authority-pin` (P2)

Execute the epic checkpoint "#1205 cannot become a second quota authority
beside #1196/#718".

Scope:

- prove the single `daily_budget` authority structurally:
  `quota.billing.daily_budget` aliases `maistro.types.model.
  normalized_daily_budget` and `router.scarcity` uses the same canonical
  function; no second formula copy is reachable from production code;
- confirm billing-cycle handling validates the supported vocabulary and fails
  explicitly on unknown values (no silent "non-daily means monthly");
- confirm the Mistral verifier, if retained, is wired only behind a confirmed
  response schema with an explicit field contract, or is retired;
- add or extend an executed pin test (import-level or behavior-level) so a
  future caller cannot resurrect a divergent quota interpretation silently.

Acceptance criteria:

- an executed test demonstrates the alias delegates to the canonical
  implementation and that an unknown billing cycle fails visibly;
- grep/import inventory shows exactly one `daily_budget` formula in
  production code paths, cited in the slice record;
- the pin's failure mode is documented: a second authority appearing breaks
  CI rather than shipping.

Depends on: Slice 1 (uses the audit table's #1205 row as its baseline).

### Slice 3 — `advisory-proportionality-policy-check` (P3)

Execute the epic checkpoint "#1191 remains M6 only while proportionality is
advisory" — verify the closed state is still true, not re-implement it.

Scope:

- confirm `LLMProportionalityJudge` failure paths produce `unavailable`
  dispositions (timeout, provider exception, malformed envelope) and that
  callers cannot reinterpret them as affirmative allows;
- confirm the degraded proceed-on-unavailable policy, wherever it lives, is
  recorded in audit/metrics as an explicit disposition and hard Warden/
  Sentinel gates stay authoritative ahead of it;
- confirm the documentation states the layer is advisory and defines its
  failure policy; repair any drift found (doc-level, not redesign).

Acceptance criteria:

- cited tests cover model timeout, provider exception, malformed response and
  explicit allow/deny, and a hard-gate-refusal interaction;
- a cited doc passage states the advisory policy; the slice record maps each
  #1191 acceptance bullet to its evidence;
- any drift found becomes a defect per Slice 1's routing rule.

Depends on: Slice 1.

### Slice 4 — `pm-polling-disposition-reconciliation` (P3)

Execute the epic checkpoint "#1206 closes obsolete if #1195 retires Jira wait
polling" by reconciling the two records with the shipped tree.

Scope:

- establish #1195's actual disposition from its closure record (MIGRATE vs
  RETIRE) and reconcile it with the code: `jira.wait_for_subtasks` and
  `airtable.poll` exist as governed polling nodes at the base head;
- if MIGRATE was chosen: confirm each retained external request rides the
  canonical Capability → Provider → Binding → Invocation effect (no raw PAT
  material in node inputs, fail-closed on missing/disabled Binding) and cite
  it; if RETIRE was chosen: the retained bounded node is a contradiction and
  Slice 1's routing rule applies;
- confirm #1206's retained-branch evidence (host-approved interval floor,
  corrupted-`first_seen` repair path) stays consistent with whatever
  disposition is recorded.

Acceptance criteria:

- one recorded disposition, consistent across #1195, #1206 and the code,
  cited in the slice record;
- node inputs carry selection parameters only — no reusable secret material
  where the canonical credential/binding system supplies it;
- the `test_jira_wait_poll_bounds.py` coverage bullets map 1:1 to #1206's
  acceptance bullets.

Depends on: Slice 1.

### Slice 5 — `scale-debt-promotion-gate` (P3)

Execute the epic checkpoint "#863 remains M6 only while #860 does not show
release-impacting failure" and keep the promotion trigger armed.

Scope:

- confirm #863's landed state: planner-stable retention/queue/status indexes
  in the pg store (`pg_store.py` #863-cited index definitions) and the N+1
  Recent-Runs repair from #1333;
- check #860's current status: while the RC load soak has no release-impacting
  failure to report, #863 stays closed in M6 — record that decision and the
  condition that would promote residual scale debt upstream;
- no new index or query work in this slice unless the audit table surfaced a
  GAP; then it follows Slice 1's routing rule.

Acceptance criteria:

- the slice record states the promotion condition explicitly (what #860
  evidence would reopen which item) and cites #863/#1333's landed artifacts;
- zero unreviewed scale-debt rows left in the audit table.

Depends on: Slice 1.

### Slice 6 — `epic-closeout-record` (P2)

The final gate: reconcile the epic record with the verified child chain and
produce the closure bundle for the owner's closeout re-run. Workers never
close issues; this slice produces the evidence that lets the owner do it.

Scope:

- map each of the epic's seven steering checkpoints to its evidence: child
  dispositions (S1), no deferred issue misrepresenting a security/release/
  product contract (S1), no-second-quota-authority (S2), advisory judge (S3),
  #1206/#1195 consistency (S4), #863/#860 (S5), and #415 closed (dispatch
  evidence);
- produce the corrected epic-body text: child checkboxes and steering
  checkpoints updated to match reality, stale prose fixed, no acceptance
  language weakened;
- verify the final invariant chain: no `milestone:M6` issue remains open
  except #452 itself, #452's only remaining reason to be open is the closeout
  re-run, and #453's M6 entry (#415) is closed.

Acceptance criteria:

- all seven steering checkpoints mapped to executed evidence or dispatch-
  context citations; zero UNVERIFIED rows;
- the corrected body text is delivered for the owner to apply (no GitHub
  mutation by workers);
- the closeout bundle names exactly what the closeout audit must check to
  close #452, and routes any residual defect to its owning milestone.

Depends on: Slices 1–5 (it reconciles their outcomes into the epic record).

## Dependency graph

```
S1 child-closure-evidence-audit ──┬─→ S2 quota-single-authority-pin ─────────┐
                                  ├─→ S3 advisory-proportionality-policy ────┤
                                  ├─→ S4 pm-polling-disposition-reconcile ───┼─→ S6 epic-closeout-record
                                  └─→ S5 scale-debt-promotion-gate ──────────┘
```

S1 is the hard prerequisite (evidence before claims). S2–S5 are mutually
independent checkpoint verifications that consume S1's table. S6 is the
sequential closeout. The epic stays open until S6's bundle exists and the
owner's closeout re-run accepts it.
