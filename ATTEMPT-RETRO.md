# ATTEMPT-RETRO — L2863 round 10 (verifier-evidenced repair: README example + wizard-field fail-closed, head 358bcf4ea6)

## What I tried
- Re-verified from source, not from prior claims. Driver check-*.log (ruff/format/catalog pytest 43/inventory)
  all passed; reproduced the formal-conformance failure myself: `check-m1-convergence-freeze.py --base 2d35c37280`
  → exit 1 "…require the m1-convergence-exception label: Product catalog". Read the checker + workflow: the
  `--exception` flag only comes from the PR label, the plan text only from the PR body (GITHUB_EVENT_PATH) —
  no in-tree path exists; removing the honest matrix row would be gate evasion, not repair.
- Proved the sanctioned pass path works: `--exception` + four required markers via
  `M1_CONVERGENCE_EXCEPTION_PLAN` → exit 0. Oracle independence OK.
- Re-verified prior findings live at this head: README Usage example raised `TypeError: Protocols cannot be
  instantiated` AND used `trim_size_in=...` which the concrete model forbids; `WizardStep(fields=['TYPO...'])`
  rendered `fields=[]` with `is_complete=True`; render is `types.WizardStepRender`, not the protocol dataclass;
  catalog.* refs absent from ext-sdk closed CAPABILITIES (grep, venv lacks maistro_ext_sdk).
- Repairs committed (`358bcf4ea6`): README Usage rewritten to the executable surface and executed end-to-end;
  `ProductTemplate._validate_wizard_step_fields` model validator fails closed on wizard steps naming unknown
  variables (constructor + YAML load both loud now); +2 tests + inventory note (41683 ids, 22 suites match).
- Gate battery with CI argv: ruff check/format clean; catalog pytest 45; suite-inventory ok; vulture 1195=1195
  (base origin/develop); reachability 1634/75; capture verify ok 3; stale-baselines ok 3; shipped-surface-truth
  complete; ratchet-provenance 60 consumers; interrogate 76.7% ≥ 75; xenon exit 0.
- Formal-conformance merge_group payload on fresh pgvector/pg18 (:54330): alembic → 076; `pytest formal/models/
  -q --timeout=300 --hypothesis-seed=0` → **672 passed** (100s); lifecycle proof PROVED 13/13, 62/62 checks.
- Live DoD smoke: `maistro-catalog template dragons-new-friend` (4 wizard steps, 6 vars, version 1);
  `--json widgets` → 3 widgets with static capability refs; jungle coloring template same package unchanged.

## What worked
- Executing the README example verbatim caught a second latent bug the first fix missed (`trim_size_in` ctor arg).
- The wizard validator is safe for shipped data: all shipped template YAML resolves (checked before editing).
- Formal models needed `uv pip install -e packages/maistro-evolve -e formal/` in a worktree venv (documented trap).

## What didn't
- Cannot clear the freeze in-tree (label + 4 body markers are PR #2873 GitHub state; workers cannot mutate GitHub).
- `maistro_ext_sdk` not importable in the root venv — verified the capability vocabulary from source instead.
- `check-stale-baselines.py` needs `--inventory quality/stale-baseline-inventory.json` (bare call errors).

## What might work next
- Supervisor (GitHub-side, only remaining step): add label `m1-convergence-exception` to PR #2873 AND append the
  four markers to the PR body (`Architecture rationale:` / `Canonical owner:` / `Disposition owner:` /
  `Retirement/convergence path:`). Label alone never authorizes; `validate_exception_plan` fails closed.
- Criteria 3/4 remain package-level only (manifest data structures + static refs, no model egress in package):
  the widget consumption pipeline and capability-ref governance resolution are owned by open #2861/#2862.
  Wiring catalog.* into the ext-sdk closed vocabulary is a cross-package contract change not attempted here.
- Protocol/type duplication (six same-named pairs, cross-isinstance False) is a design smell, not a criterion
  gap; only worth touching alongside the #2861 consumption work.
