---
inventory-delta:
  tests/: +8
---

# #2557 M3-E gate hardening: artifact-requiring records + nav evasion cases + CI wiring

Scope frozen: issue #2557 only; the lane-owned exit gate
`scripts/check-m3e-conformance-exit.py`, its adjacent tests
(`tests/test_check_m3e_conformance_exit.py`), the CI provenance inventory
(`scripts/check-ratchet-provenance.py`), `quality.yml` + its obligations
fixture, and inventory notes. No sibling implementations, no grant edits, no
GitHub mutations. Starting head: `112c46d80a6f841fd69cb92d30fd296baa4bee48`
with the prior in-flight diff (artifact-requirement hardening) preserved and
finished.

## Defects found by re-running the deterministic gates (not assumed)

1. `uv run python scripts/check-ratchet-provenance.py` — **exit 1** at the
   starting head (and `tests/test_ratchet_provenance_repository.py::
   test_every_live_ratchet_has_explicit_provenance` failed): the new gate
   reads `quality/m3e-conformance-evidence.json` from the candidate tree
   with no provenance policy. This is what fails the CI
   `exact-debt-ledger` job (it runs the provenance inventory first).
   Fixed by a documented `CANDIDATE_AUTHORED` exception: the M3-E ledger is
   the candidate-authored closure-claim specification #2557 itself edits —
   it does not exist at the base revision (`git cat-file -e
   2f462f5ce:quality/m3e-conformance-evidence.json` fails), so there is no
   prior-state oracle to resolve against a base.
2. Once the provenance inventory was clean, its delegated gates ran and the
   reachability ratchet failed: `@tool/check-m3e-conformance-exit` was a NEW
   unreachable module absent from the trusted base. The two-merge rule means
   this branch can never self-authorize a new baseline entry, so the only
   honest in-branch fix is to make the script a reachability-graph root by
   naming it in a workflow. The gate is now a required step of the
   `quality-convergence` job in `.github/workflows/quality.yml` (it passes
   while the ledger honestly records `exit_ready=false`); the step's sha256
   was added to `tests/fixtures/ci_quality_obligations.json`. The script
   docstring's "not wired into CI yet" paragraph was updated to match
   (reconciliation: the earlier deferral predates the reachability
   requirement; wiring now is safe precisely because the honest state
   passes).
3. `uv run ruff format --check .` flagged one over-long line in the
   in-flight test diff — reformatted.
4. Fail-open probe of the delivered checker (in-flight diff): an admissible
   `evidence_class` label with no `paths` satisfied the screenshot-matrix
   and UAT records while verifying nothing. `_record_findings` gained
   `require_artifacts` (screenshot matrix + UAT must cite ≥1 existing
   artifact path); 3 nav re-derivation evasion cases were added
   (concatenated, interpolated-template and spread-after-literal entries
   fail closed as "cannot be re-derived").

## Validation executed (all at the final tree)

- `uv run pytest tests/test_check_m3e_conformance_exit.py tests/test_ci_quality_split.py tests/test_ci_vulture_ownership.py tests/test_check_ratchet_provenance.py tests/test_ratchet_provenance_repository.py tests/test_check_workflow_inventory.py tests/test_check_convergence_matrix.py -q` — **371 passed**.
- `uv run ruff check .` — passed; `uv run ruff format --check .` — 7671 files already formatted.
- `uv run python scripts/check-ratchet-provenance.py` — **exit 0**, all delegated ratchets OK (reachability: 79 unreachable, no candidate-approved expansion; 56 quality JSON consumers have explicit provenance).
- `uv run python scripts/check-shipped-surface-truth.py` — exit 0.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI's exact arguments) — **exit 0**, 1208 reviewed identities -> 1208 findings, no ledger amendment needed.
- `uv run python scripts/check-convergence-matrix.py` — exit 0 (52 subsystems classify all 1563 production modules).
- `uv run python scripts/check-workflow-inventory.py` — exit 0 (34 workflows dispositioned).
- `uv run python scripts/check-suite-inventory.py --suite tests/` — ok after this note (the `+8` covers the 7 new collected cases from this repair plus the +1 net from the journey tests landed at `112c46d80` without a note).
- Live gate: `uv run python scripts/check-m3e-conformance-exit.py` on the committed honest ledger — **exit 0**, NOT exit-ready, each unmet criterion mapped to its owning sibling issue.

## Acceptance disposition (unchanged in substance)

AC-5 forbiddance instrument is delivered and hardened (quoting,
non-literal/spread destinations, malformed claims, journey class, artifact
paths). AC-1..AC-4 and the CI/UAT DoD remain UNMET and owned by the open
sibling chain (#2551, #2552–#2556, #1048, #2549, #2274; owner HTML on
unmerged DRAFT PR #2558). The gate itself is now CI-wired and keeps
`exit_ready=false` honest; the issue stays open until real exit proof,
exactly as the issue's DoD requires.
