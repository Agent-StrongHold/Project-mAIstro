# ATTEMPT RETRO — L2863 round 12 (verification/handoff at 490c3542cd0c)

## What I tried
- Inspected driver logs (check-0..4: uv sync, ruff, format, 45 catalog tests, inventory — all OK).
- Re-ran every formal-conformance step locally on fresh pg18 (`maistro-2863-pg`, port 55777):
  alembic upgrade head OK; `pytest formal/models/ --timeout=300 --hypothesis-seed=0` → 672 passed
  (after `uv pip install -e packages/maistro-evolve`, mirroring CI's pip install);
  `scripts/extension_lifecycle_proof.py` → 13/13 stages, 62/62 checks.
- `check-formal-oracle-independence.py --base b186f8b8f5` → OK.
- Reproduced freeze: exit 1 "new architecture subsystem(s) require the m1-convergence-exception
  label: Product catalog"; with `--exception` + `M1_CONVERGENCE_EXCEPTION_PLAN` carrying the four
  markers → exit 0 (deterministic, no GitHub mutation).
- Vulture with CI's exact args (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`)
  → 1195=1195; radon → 124=124; reachability 1635 modules exit 0; stale drift + provenance
  re-derivation (#2884) both exit 0.
- Verified develop sync: merge-base(HEAD, origin/develop) = b186f8b8f5 = develop tip (block resolved
  by dab74fc490). `git diff --numstat origin/develop -- quality/` → provenance-only changes, no rows lost.
- Mapped all 4 issue checkboxes + DoD to code/tests; live DoD demo: dragons-new-friend and
  jungle-coloring-adventure both load via `load_all_templates_from_dir()` and render wizard step 0.

## What worked
- Every tree-side gate green on this exact head (see commands above). Formal models 672 passed
  independently re-confirms prior claim; no code changes needed this round.
- Freeze exception path proven deterministic: 4 markers in the plan → exit 0.

## What didn't
- Freeze step on PR #2873 still fails in CI: PR has no `m1-convergence-exception` label and its
  body lacks the 4 markers (dispatch snapshot: labels [], body = claim-stake only). Workers cannot
  mutate GitHub — supervisor action required. Nothing in-tree can clear it without weakening the gate.

## What might work next
- Supervisor (GitHub-side only): add label `m1-convergence-exception` to PR #2873 AND append the
  4 markers to the PR body (`Architecture rationale:` / `Canonical owner:` /
  `Disposition owner:` / `Retirement/convergence path:`) — simulated pass verified exit 0.
- Cross-package deferrals stand (open #2861/#2862 own consumption): ext-sdk CAPABILITIES vocabulary
  has no catalog.* (verified from source at packages/maistro-ext-sdk/src/maistro_ext_sdk/manifest.py:82-95);
  ExtensionManifest has no ui/widgets slot; shell rendering pending core.shell split. Do not re-attempt
  wiring here — it is #2861's contract change.
