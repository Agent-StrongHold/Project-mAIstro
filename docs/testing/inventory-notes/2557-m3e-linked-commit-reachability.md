---
inventory-delta:
  tests/: +2
---

# #2557 linked-commit reachability tests (CI-repair round)

Scope frozen: issue #2557 only; the lane-owned exit gate
(`scripts/check-m3e-conformance-exit.py`), its test file, and the
`exact-debt-ledger` CI repair already committed at `218581c56`/`1be143b1f`.
No sibling implementations, no grant edits beyond the permitted vulture-ledger
verification, no GitHub mutations.

## What the delta records

Commit `1be143b1f` hardened the gate's `migration-inventory` claim (a linked
commit was accepted on 40-hex shape alone, so forty zeroes could substantiate
migration evidence) and added two negative-control tests without recording the
suite delta — the drift this note closes:

- `test_linked_commit_forty_zeroes_rejected` — a well-formed but nonexistent
  SHA must fail the closure claim (`does not resolve to a commit`).
- `test_linked_commit_not_in_tree_history_rejected` — a real orphan commit
  object absent from the reviewed tree's history must fail
  (`not reachable from this tree's history`), so only commits reachable from
  HEAD count as evidence.

The fixture tree became a real `git init` repository for the same reason. No
tests were removed or renamed; collected count for
`tests/test_check_m3e_conformance_exit.py` is 69.

## Validation executed at head `1be143b1f` (CI-repair round)

- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` (CI's exact argv):
  1208 reviewed identities -> 1208 findings, unclassified 0, never-allowlist 0,
  exit 0 — the `exact-debt-ledger` failure is resolved at this head.
- `uv run python scripts/check-ratchet-provenance.py`: exit 0 (all ten
  ratchets OK, no candidate-approved expansion).
- `uv run python scripts/check-shipped-surface-truth.py`: exit 0.
- `uv run python scripts/check-m3e-conformance-exit.py`: exit 0, honest
  NOT-exit-ready state, six `waiting_on` entries naming the owning issues.
- `uv run pytest tests/test_check_m3e_conformance_exit.py -x -q`: 69 passed.
- `uv run pytest tests/test_ci_quality_split.py tests/test_check_suite_inventory.py
  tests/test_check_workspace_retirement.py tests/test_ratchet_provenance_integration_base.py
  -q`: 220 passed.

Issue-wide acceptance (production browser journeys, owner-HTML fixture matrix,
composition conformance, UAT) remains honestly `exit_ready: false` in
`quality/m3e-conformance-evidence.json`, blocked on the sibling chain — the
gate enforces exactly that state.
