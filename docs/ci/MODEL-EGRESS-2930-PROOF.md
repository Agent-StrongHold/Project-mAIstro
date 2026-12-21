# Model-egress dispositions and ratchet proof (#2930)

Refs #15. This is census/CI evidence, **not** closure of #56 or proof that all
model traffic is governed. ADR-081226-6b46 remains authoritative: physical effects
must use Capability → Provider → Binding → Invocation, correlated to the canonical
Goal → Graph → Run → NodeRun → Attempt spine. No new authorization path is added.

## Reproduce

From this branch, use the verified pre-change revision as the trusted base:

```sh
uv sync --locked --extra dev
export RATCHET_BASE_REV=0857318467063b6aff2433620cc0b0e6d7afc84a
uv run python scripts/check-model-egress.py --report /tmp/model-egress-report.json
uv run pytest tests/test_check_model_egress.py -x -q
```

CI must use its event base, not this historical revision. The required
`Quality / Model egress` job in `.github/workflows/quality.yml` supplies
`RATCHET_BASE_REV`, checks out full history, and runs the model-egress checker
followed by the design checker. A clean checkout whose merge base is itself
correctly refuses comparison; do not replace that refusal with a pass.

## Observed production-source census

Metric v2 finds **14 caller modules: 7 reachable escapes, 6 unreachable callers,
1 approved Provider boundary**. The downstream direct-effect check finds 45
sites, with every site dispositioned. Counts describe the measured source tree,
not live network observations. The report includes source path, line, qualname,
callee and endpoint family for each site.

`quality/model-egress.json` stores identities, not approval verdicts. Report
classes are derived from the gated reachability artifacts and the named Provider
boundary. Separately, `quality/direct-effect-call-sites.json` records the
following reviewed site dispositions/owners (not newly granted by this document):

| Caller module | Reachability class | Site disposition / owner |
| --- | --- | --- |
| `maistro-canvas-frontend-server::mcp.character` | reachable escape | migrate / #59 |
| `maistro-canvas-frontend-server::mcp.story` | reachable escape | migrate / #59 |
| `maistro.builders.responses_callable` | reachable escape | migrate / #56 |
| `maistro.capabilities.providers.llm_gateway` | approved boundary | intentional infrastructure / #56 |
| `maistro_evolve.providers.openai_compatible` | reachable escape | intentional infrastructure / #56 |
| `maistro_rsi.autorun` | unreachable, CONNECT | migrate / #56 |
| `maistro_rsi.free_router` | reachable escape | migrate / #56 |
| `maistro_rsi.gateway` | reachable escape | migrate / #56 |
| `services.canonical_corpus` | unreachable, RETIRE | migrate / #56 |
| `services.eval_bootstrap` | unreachable, RETIRE | migrate / #56 |
| `services.legacy_dag_node` | reachable escape | migrate / #56 |
| `services.skill_optimizer` | unreachable, RETIRE | migrate / #56 |
| `services.ui_auto_climb` | unreachable, RETIRE | migrate / #56 |
| `services.ui_hill_climber` | unreachable, RETIRE | migrate / #56 |

Here “migrate” abbreviates `MIGRATE_TO_GOVERNED_INVOCATION`; infrastructure
abbreviates `INTENTIONAL_LIBRARY/INFRASTRUCTURE`. Reachability and site disposition
answer different questions: RETIRE is an outstanding reviewed plan, not evidence
that code was deleted; the evolve infrastructure label does not make it the
approved model Provider boundary. Existing ownership is not a general M1 bypass
exception. No ledger rows, grants or analyzer definitions were changed.

## Behavioral proof

`tests/test_check_model_egress.py` exercises production call-site detection and
scans the shipped source tree. Six additional temporary-Git cases execute the
real baseline resolver and grant loader, replacing a caller with a new identity
while preserving the count. Candidate inventory banking and a candidate-authored
grant fail for reachable, unreachable and boundary-labeled callers alike. The
matching controls pass only when that grant already exists in the trusted base,
and then invoke the downstream census. Report labels are never authorization.

The stale-row regression now keeps the live caller both trusted and banked,
asserting only the stale-row failure. Previously unauthorized/missing live-caller
failures could mask a broken shrinking ratchet. Existing tests also cover migrated
predecessors, absent baselines, route-text false positives and the approved
Provider's actual physical dispatch sites.

## Executed validation

- Model-egress checker: passes, including the downstream 45-site census.
- `uv run pytest tests/test_check_model_egress.py -x -q`: **44 passed** with
  the explicit pre-change baseline above.
- `uv run pytest packages/maistro-core/tests/test_model_egress_container_composition.py -x -q`:
  **6 passed**. The shipped Container/resolver path dispatches through real
  Binding/Invocation authorities with mocked physical transport; it also refuses
  missing/disabled bindings. This is not a live-provider test.
- In-memory negative control: substitute candidate-file grant loading for the
  trusted-base loader; all three candidate-only cases fail on acceptance of the
  unauthorized replacement. A second in-memory mutation disables stale-row
  detection; the strengthened stale-row test then fails as expected. No
  repository source was mutated for these controls.
- `uv run ruff check .` and `uv run ruff format --check .`: pass.
- `uv run python scripts/check-suite-inventory.py --suite tests/`: passes,
  **7,623 collected**, including the documented six-case delta.
- `uv run python scripts/check-design-model-egress.py`: passes (38 Python modules,
  four Design Studio pages).

## Limits

Passing this ratchet means no unapproved **new identity**, not zero model bypasses.
The seven reachable escapes above remain visible debt in the existing ownership
artifacts. Their migration/runtime verification belongs to the respective egress
lanes; this proof does not close them or the parent epic. The census population
is completions-family physical egress; image and foreign-harness checks remain
separately governed. Static reachability is not itself runtime Invocation proof.
