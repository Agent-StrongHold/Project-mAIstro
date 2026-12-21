# Epic #15: acceptance evidence and M2 attachment (#2931)

## Scope and decision reconciliation

This is a bounded evidence checkpoint, **not epic closure or integration
approval**. Production inspected at `0857318467063b6aff2433620cc0b0e6d7afc84a`;
this change adds tests/documentation only. The retired slice ledger at
`72cb96dd27^:docs/planning/epic-15-slices.json` contains only the slice title,
not acceptance prose. Accordingly this report uses parent #15's eight captured
acceptance criteria. Sibling migrations are not silently included here.

Accepted [ADR-081226-6b46](../adr/ADR-081226-6b46-capability-provider-binding-invocation.md)
places authorization, Provider selection and physical effect identity at
`Capability -> Provider -> Binding -> Invocation`.
[ADR-063](../adr/ADR-063-credential-pool-and-rotation.md) owns credential rotation;
[ADR-083026-1cb1](../adr/ADR-083026-1cb1-one-execution-correlation-context.md)
keeps correlation descriptive, not an authorization source. Execution remains
`Goal -> Graph -> Run -> NodeRun -> Attempt`.

The captured #15 amendment allows explicitly owned Jira/Airtable migration debt
under #1195; it does not allow arbitrary bypasses. A dispositioned inventory is
not proof that every effect has migrated. Likewise the M2 attachment proof below
is not proof that #57/#59/#60/#66 policies are completely implemented.

## Acceptance matrix

Test paths below are relative to `packages/maistro-core/tests/` unless stated.
All executions are local; external providers are simulated, not contacted.

| #15 acceptance | Executed evidence | Boundary / remaining proof |
| --- | --- | --- |
| 1. Real shipped composition uses the governed seam | `capabilities/test_container_wiring.py::test_container_model_client_records_invocation` exercises real Container bootstrap and model client with fake HTTP transport, then checks canonical Invocation and usage. Production `container.py::_wire_capability_effects` selects the backend stores; `capabilities/model_chat.py::ModelChatEgress` calls governed `invocations.invoke`. | Composition is exercised; installed Workspace/HTTP/browser end-to-end behavior is **UNVERIFIED** here. |
| 2. Capability, Provider, Binding, Invocation and credential identity are distinct and connected | `capabilities/test_credential_routing.py`, `test_binding_invocation.py`, `test_model_binding_bootstrap.py` and `test_issue55_hardening.py` all ran in the capabilities suite. New `test_m2_same_seam.py` asserts selected Provider, Workspace/Project/principal, Run/NodeRun/Attempt and canonical terminal event identity on durable SQLite wiring. | Real deployment credential rotation across every shipped consumer is **UNVERIFIED**; passing isolated/composition tests does not certify all product routes. |
| 3. All in-scope shipped effects have Invocation evidence or retirement (narrow #1195 exception) | Direct-effect and foreign-harness gates executed. The direct-effect gate finds 45 sites (2 canonical, 29 model, 10 PM polling, 4 tool), all dispositioned. `quality/direct-effect-call-sites.json` explicitly retains Jira/Airtable migration dispositions owned by #1195. | Scanner inventory is bounded to recognized AST boundaries. **NOT CERTIFIED**: the post-commit model-egress report classifies **7 reachable escapes awaiting #56 migration**, despite the ratchet passing. Those findings require sibling migration/reachability disposition evidence; no general exception follows from #1195. |
| 4. Zero unowned reachable bypasses, including PM polling | `uv run python scripts/check_direct_effects.py` passed: inventory matches code and every discovered site is dispositioned. | Proves reviewed inventory consistency, not absence of unrecognized dynamic callers. Reachability/disposition review beyond the scanner is **UNVERIFIED**. |
| 5. Logical identity survives supported restarts/replica races | `capabilities/test_effect_replica_conformance.py` ran; new `test_m2_same_seam.py` closes/reopens file-backed SQLite, preserves policy events, refuses current denied policy even for a completed effect, and replays the same Invocation without another dispatch. | PostgreSQL legs skipped without a test database. PostgreSQL restart/contention proof is **UNVERIFIED** in this run. |
| 6. P0.11 quota admission and usage reconciliation cannot be bypassed | Entire `quota/` suite ran, including `test_invocation_quota_boundary.py`, `test_durable_quota_contract.py`, and canonical recorder tests; `capabilities/test_reconciled_usage_quota.py` ran. Production `_wire_capability_effects` attaches quota and completion recorder to the Invocation service. | 31 quota cases skipped, including PostgreSQL. Full ordinary-provider live usage and alternate shipped strategy/route coverage are **UNVERIFIED**. Numeric budget ceilings require a trusted estimator; the default production estimator deliberately cannot infer token/money bounds. |
| 7. CI rejects new raw product callers outside Provider boundaries | Direct-effect and foreign-harness gates passed; scanner regression suites are listed in the validation record below. `.github/workflows/quality.yml` invokes model and foreign-harness gates. | **86 scanner regression tests passed**, demonstrating recognized bypass rejection, not universal dynamic effect detection. The passing model ratchet prevents expansion; it does not prove zero existing escapes. |
| 8. M2 strengthens this same seam, without a second migration | New `capabilities/test_m2_same_seam.py`: two cases (DENY / policy dependency outage) attach via `CapabilityEffectContext.with_policy_evaluator`; `_wire_capability_effects(effect_context=...)` returns that exact context. Binding, Invocation, Event, Approval, quota, usage and credential collaborators stay identical. Refusal occurs before Provider resolution. An allowing attachment writes to the original ledger, then reopening preserves identity/dedup. | **SQLite attachment mechanism proven**, not M2 completion. Production already uses this hook in `capabilities/durable_hitl_approval.py` and `graph/nodes/infra_approval_action.py`. Actual #57/#59/#60/#66 policy behavior and PostgreSQL attachment remain **UNVERIFIED** here. |

## M2 attachment recipe (existing API, no new authority)

At composition, derive `secured = effects.with_policy_evaluator(evaluator)` and
supply that context through the existing `effect_context` argument. The evaluator
receives the Binding, request and canonical `InvocationPolicyContext`; deny or
outage must stop before Provider resolution. This API replaces the evaluator,
not automatically composes policies: a deployment's stronger evaluator must
preserve its baseline requirements rather than accidentally widen authorization.

The hook wraps the existing Invocation service and retains its durable approval,
effect-identity, quota and accounting collaborators. It does not create a Goal
store, scheduler, Run lifecycle, alternate event stream or direct Provider path.
Tests using an injected evaluator demonstrate attachability only; they do not
justify bypassing shipped-path security acceptance.

## Reproduction and observed results

- `uv sync --locked --extra dev`: passed.
- `uv run pytest packages/maistro-core/tests/capabilities -x -q`: **988 passed,
  11 skipped**, including the final allowing-attachment refinement.
- `uv run pytest packages/maistro-core/tests/quota -x -q`: **283 passed,
  31 skipped**. Skips are not acceptance evidence for PostgreSQL.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`:
  passed, **22544** collected; the new inventory note accounts for **+2**.
- `uv run python scripts/check_direct_effects.py`: passed, **45** dispositioned sites.
- `uv run python scripts/check-foreign-harness-egress.py`: passed.
- `uv run pytest tests/test_check_direct_effects.py tests/test_check_model_egress.py tests/test_check_foreign_harness_egress.py -x -q`:
  initially **72 passed, 1 failed**, because the shipped model inventory test
  encountered the same base-equals-HEAD safety refusal described next.
  Post-commit rerun is recorded below.
- `uv run python scripts/check-model-egress.py`: initially refused comparison:
  `the base revision resolves to HEAD itself (085731846706)`.
  The assigned develop base `eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa`
  has merge-base `0857318467063b6aff2433620cc0b0e6d7afc84a` with the starting
  HEAD, so setting that base before a commit also refused. No gate or ledger was
  modified to suppress this safety check. Post-commit result is recorded below.
- `uv run ruff check .` and `uv run ruff format --check .`: passed after formatting
  the new test. Existing invalid-`noqa` warnings are unrelated to this change.
- Sensitivity check: in-process `unittest.mock.patch.object` replaced
  `CapabilityEffectContext.with_policy_evaluator` with `lambda self, policy: self`,
  then ran the new test with `pytest.main`. It failed as expected with
  `DID NOT RAISE ... InvocationDenied`; ignoring attached policy cannot pass.
  No production file was modified by this check.

### Post-commit checks

With `RATCHET_BASE_REV=eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa`,
the model-egress gate passed against effective base `085731846706` and candidate
`09cb549ad983`. It reports **14 physical model callers: 7 reachable escapes,
6 unreachable library/diagnostic callers, 1 approved Provider boundary**.
The same explicit-base scanner regression command passed **86 tests**.
Ruff check, format check and `git diff --check` also passed.

The reported escape modules are `mcp.character` and `mcp.story` (Canvas frontend
server), `maistro.builders.responses_callable`,
`maistro_evolve.providers.openai_compatible`, `maistro_rsi.free_router`,
`maistro_rsi.gateway`, and Hive `services.legacy_dag_node`. For example, the
report identifies physical model posts at
`packages/maistro-core/src/maistro/builders/responses_callable.py:553` and
`packages/hive-conductor/backend/services/legacy_dag_node.py:713`.
These are actual scanner findings, not newly discovered runtime certification:
no claim that every reported module is a supported shipped entrypoint is made
without the corresponding reachability/product-path proof. Existing migration
owners must reconcile them before epic closeout; this evidence-only slice does
not change their dispositions or suppress the gate.

No driver check logs were supplied in this job. Prior provider/preflight failures
are not verification results. Required follow-up: installed product-path proof,
PostgreSQL legs, and complete sibling migration/egress certification before
asserting all eight epic criteria are met. Do not close #15 from this slice.
