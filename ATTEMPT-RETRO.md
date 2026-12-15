# ATTEMPT-RETRO — L2863 verification round 5 (catalog package #2863, head 7e5f22e8fe20)

## What I tried
- Read this job's `check-[0-4].log` driver logs: uv sync, ruff check, ruff format (8031
  files), pytest `packages/maistro-catalog/tests` 43 passed, suite inventory 43/43 ok.
- Pulled the real CI failure via GitHub API: at 7e5f22e8fe20 the ONLY failing check is
  `formal-conformance` (pull_request run 49418960170, job 152113985144; no merge_group
  run exists at this sha) and its ONLY failing step is step 4 "Enforce M1 convergence
  freeze". Every other check (86) is success.
- Reproduced the freeze locally with CI's base sha: `check-m1-convergence-freeze.py
  --base 09ad85d61e` → rc=1 "new architecture subsystem(s) require the
  m1-convergence-exception label: Product catalog". With `--exception` plus
  `M1_CONVERGENCE_EXCEPTION_PLAN` carrying all four required markers → rc=0.
- Closed the round-4 "CI-side only" gap: ran `alembic upgrade head` (rc=0, 76 revisions)
  and the full `formal/models/` suite (installed `maistro-evolve` into the venv first)
  against a dedicated pgvector/pg18 container → **672 passed**.
- Re-verified issue DoD from production behavior: dragons-new-friend loads from YAML
  (typed required vars, 4 wizard steps, compatible products, version+parent lineage),
  `validate_input`/`render_wizard_step` enforce field rules; jungle-coloring (non-book)
  loads through the same loader; `maistro-catalog` CLI renders templates/formats/widgets;
  widget manifests expose canonical capability refs only (no endpoint fields, no
  HTTP/LLM code in the package).

## What worked
- Driver battery re-run green: ruff check clean, format 8031 files, 43 catalog tests,
  suite inventory `ok: 1 suite(s) match the recorded inventory`.
- Formal-conformance payload proven green locally: oracle-independence rc=0, lifecycle
  proof "PROVED: 13/13 stages, 62/62 checks", alembic rc=0, formal models 672 passed.
- Freeze exception path proven: with label semantics (`--exception`) + the four
  `required_plan_fields` markers → rc=0 "no unapproved new architecture island".

## What didn't
- The freeze cannot be cleared in-tree: the exception is PR-side policy (label
  `m1-convergence-exception` on PR #2873 + four plan-field markers in the PR body,
  read via `GITHUB_EVENT_PATH`; `scripts/check-m1-convergence-freeze.py:420-439`).
  Removing the honest "Product catalog" matrix row would game the detector and hide a
  real subsystem — rejected as policy-violating. Worker cannot mutate GitHub.
- `formal/models/` initially errored in this venv (`ModuleNotFoundError: No module named
  'maistro_evolve'`) — CI installs it explicitly; fixed locally with
  `uv pip install -e packages/maistro-evolve` (venv-only, no tree change).

## What might work next
- Supervisor: add `m1-convergence-exception` to PR #2873 and put the four markers
  (Architecture rationale: / Canonical owner: / Disposition owner: /
  Retirement/convergence path:) in the PR body — proven rc=0 above; that alone clears
  the only red gate.
- Merge-queue re-evaluation after the label lands; hosted CI covers pip-audit/e2e-ui
  (unchanged surfaces).
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints;
  #2866 importer; JSON exports after it lands.

(Prior rounds: see git history — round 4 `f8c09e74ab`/develop sync 09ad85d61e; rounds
1–3 summarized there, incl. wheel proof and harness namespace fix `dec73d27da`.)

## Historical appendices (full text preserved in git history)
- **#2884 implement round 2 (L2884, develop `330ca84812` / #2898)**: stale-baseline
  provenance capture adapter (`scripts/capture-baseline-provenance.py`) +
  `quality/stale-baseline-inventory.json` (golden manifest / reachability baseline /
  egress list registered with frontier-pinned provenance) wired into
  `Quality / Reachability` in quality.yml; 37 tests in
  `tests/test_capture_baseline_provenance.py` (+37,
  `docs/testing/inventory-notes/2884-stale-baseline-capture-adapter.md`); full battery
  green at `2fd7ea7b42` incl. reachability exit 0, vulture CI argv exit 0, root
  `pytest tests/` 7349 passed.
- **#2889 decomposition repair round 2** (`8bb5b86db7`, text below survived via this
  merge's base `09ad85d61e`): develop sync via two conflict resolutions
  (`683040f48a`/`8bb5b86db7`); slice-plan re-validation 13 passed; production-code
  claim re-verification (CoinLedger single method, `runs/admission.py`, 7 ADRs, AC
  match).
- **#2889 salvage round 1** (`f7f4497819`→`192eeb06be`): salvaged Slice 3 zero-balance-gate placement outside the admission spine per ADR-120826-2711 Decisions 2–3; fixed nonexistent `graph/admission.py`→`runs/admission.py`; marked `fleet_ops/quota_pacing.py` new-in-epic; fitness gate 5 passed.
- **#2888 decomposition lane** (`5fe850ae09`): 7 Lightning-node slices with evidence-first file:line citations (`epic-2888-slices.{md,json}`).
- **L2886 round** (`0d811a2355`): run-scoped approval refusal guard in `governed_invocation.py` + ADR-121426-1c9d (Proposed) + 4 refusal tests.
