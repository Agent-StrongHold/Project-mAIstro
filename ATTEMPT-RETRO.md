# ATTEMPT-RETRO — #2888 repair round (lane auto-2888-2888-lightning-node-decision-1)

## What I tried
- Salvaged the preserved develop sync conflict: resolved `test_seed.py` (kept HEAD's #2888 slice-2 Lightning tests + develop's `test_curve_path_boundaries_...` verbatim; additive conflict), accepted develop's deletion of `ATTEMPT-RETRO.md`; committed merge `3501a43fcb` (parents 59ac575790 + 0857318467).
- Ran verifier failures' root cause to ground: all 5 check-*.log errors traced to the single conflicted `test_seed.py`.
- Ran the CI-exact battery: `uv sync --locked --all-extras`; ruff check/format; identity pytest; `scripts/check-suite-inventory.py`; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (no amendment needed — EXIT 0); `check-reachability.py`; `capture-baseline-provenance.py --mode verify`; `check-stale-baselines.py`; radon/workspace-retirement/principal-identity/contract-markers/reachability-dispositions/image-inventory/image-pins/workflow-inventory/execution-lifecycles/model-egress/backlog/wiring-reads/credential-authority/agent-store-writes/convergence-matrix/security-inventory/permission-matrix/route-permissions/enumerations/doc-links (all EXIT 0).
- Ran `check-ac-state.py --run-tests --ratchet` (EXIT 1) and `--run-tests --ratchet --mandate 0857318467` against real pgvector/pg18 Postgres on 127.0.0.1:5432 after `alembic upgrade head`.

## What worked
- Conflict resolution: ruff check (0 errors, was 22), ruff format (5067 files ok), identity suite 84 passed, suite inventory EXIT 0 (22546 in maistro-core/tests; existing note `auto-2888-...-c68a.md` documents slice-2 +4).
- 25/26 CI gates green at merge head, incl. vulture ledger (1256 reviewed identities → 1256 findings) and provenance verify ("reachability-baseline.json ... reproduce their derivations").
- Mandate half of acceptance-state fully green: criteria 2 claimed/0 unproven; chain 0/0/0; decision mandate "closed with owned evidence: 1" (ADR-027).

## What didn't
- acceptance-state RATCHET fails only on `design_coverage: 43.0099 falls below the floor of 46.3207` (grant `design_coverage@46.3207` at base) and `46.4747` (note fold max, e.g. `feat-2274-retire-legacy-routes.json`). Cause is inherited from develop's tip: its re-captured `quality/reachability-baseline.json` marks `maistro.decisions.nightly`, `maistro.decisions.refit`, `maistro.persistence.pg_decision_preferences` unreachable (byte-identical to develop's set; capture --mode verify EXIT 0 proves it faithful), plus new taken decisions. Develop's own corpus would measure ≈43.26 (75.267/174 simulated) — below its own grant floor. In-branch repair is mechanically forbidden: `--bank` writes only the candidate note (`_candidate_note_fold_weakening` flags 43.0099 < bounded base 46.3207 as inherited-evidence weakening); grants read at base (`authorized_floors`, check_ac_state_impl.py:1779); restoring evidence would require wiring develop's decision-engine modules to entry points (out of scope).

## What might work next
- SUPERVISOR (two-merge rule, precedented by the existing `design_coverage@46.3207` grant, `6c739f054f`/#2145, `e8793477ec`/#1853): land grant-only PR to develop `chore(quality): authorize design_coverage fall to measured 43.0099` (value is Fraction-stable at this corpus), then re-queue CI on this branch after re-syncing develop so the grant is in the base.
- Alternative (larger): restore evidence by wiring the three decision-engine modules to real entry points (#373-style connection work) — raises measured without a grant, but is develop-scope engineering, not this lane.
- Re-run `check-ac-state.py --run-tests --ratchet` locally after the grant lands; everything else is already green at `3501a43fcb`.
