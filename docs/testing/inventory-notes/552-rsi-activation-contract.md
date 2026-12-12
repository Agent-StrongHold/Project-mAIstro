---
inventory-delta:
  packages/maistro-rsi/tests: +19
  packages/hive-conductor/backend/tests: +29
---

# 552 slice `rsi-activation-contract`: the activation gate and digest-bound quarantine evidence

Implements slice 1 (P0) of [the epic #552 slice plan](../../planning/epic-552-slices.md):
RSI is disabled until the operator records an activation contract, and quarantine
evidence is bound to the diff it judged. Lane `auto-552-552-rsi-activation-contract-1`.

## Production changes

- `packages/hive-conductor/backend/services/rsi_activation.py` (new) — the
  activation contract: an operator-recorded JSON file (`rsi_activation_contract_file`)
  whose decisions (`backend` = `REQUIRED_ISOLATION`, `topology`,
  `cancellation`, `restart`, `report_trust`, provenance + bounded `expires_at`)
  are validated with exact-token matching. Missing / malformed / incomplete /
  unsupported-version / expired contracts refuse; refusals ride the policy
  error so the HTTP observability contract stays uniform and kind-only.
- `packages/hive-conductor/backend/routes/rsi.py` — `POST /v1/rsi/runs` (both
  modes) resolves `require_activation()` before the containment probe, and the
  review route's `approve` verb (the one that lands RSI output on a real
  checkout) refuses without the contract, before any decision sidecar is
  written. `reject`/`revise`/`resume` stay operable — the gate is the narrow one.
- `packages/hive-conductor/backend/services/rsi.py` — `status()` reports a
  truthful, path-free `activation` state.
- `packages/hive-conductor/backend/config.py` — `rsi_activation_contract_file`
  setting; unset is the refusing default.
- `packages/maistro-rsi/src/maistro_rsi/quarantine.py` — every
  `quarantine_scan` verdict now carries `diff_sha256` of the diff it judged;
  `diff_sha256` is defined here once and re-exported by `promotion_gate`
  (no import-closure growth).
- `packages/maistro-rsi/src/maistro_rsi/selfbranch.py` — the shipping gate is
  the three-way conjunction: verdict present **and** cleared **and** bound to
  the shipped diff's digest. Stale (other content), candidate-mismatched and
  malformed (unattesting) verdicts refuse like an absent one. The default PR
  body names the quarantine evidence it shipped under and claims nothing when
  no binding evidence exists (generated guidance cannot assert an unbacked pass).
- `packages/maistro-rsi/SPEC.md` — selfbranch-5 row pins the digest binding and
  enumerates stale/mismatched/malformed among the refusals.

## Tests added (48 node IDs; per-file detail)

- `packages/hive-conductor/backend/tests/test_rsi_activation_contract.py` (+29, new):
  unconfigured/empty deployment refuses; every degraded decision (wrong/missing
  token, bad or naive timestamps, blank approver) refuses naming the decision;
  malformed JSON and non-object contracts refuse; unknown versions refuse in
  both directions; expiry measured against an injected `now` (structure, not
  wall-clock); the backend binding follows the policy constant; the HTTP
  acceptance battery — a supported-profile attempt with green probes and an
  authorized repo refuses 400 with the run service never reached, starts once
  the contract is recorded, greenfield hits the same gate, a contract revoked
  between attempts disables RSI without a restart; the review-approve alternate
  entry path refuses without recording anything while reject stays operable;
  status labels disabled/activated truthfully and never exposes exception
  paths or recorded host values (CodeQL `py/stack-trace-exposure`).
- `packages/maistro-rsi/tests/test_sensitive_paths.py` (+1): the activation loader
  escalates, lookalike neighbour spellings do not, and the policy version pin
  moves to `rsi-sensitive-paths-v3` with the widened surface.
- `packages/maistro-rsi/tests/test_quarantine.py` (+4): every verdict
  `quarantine_scan` returns (flagged, clean, pending, rejected) carries the
  judged diff's digest, and different content yields a different binding.
- `packages/maistro-rsi/tests/test_selfbranch.py` (+5): a cleared verdict
  rendered for other content is refused (no push, no PR); a cleared verdict
  attesting no diff is refused; the generated PR body names the shipped
  quarantine evidence (digest-bound) and never renders an unattested verdict
  as a pass.
- `packages/maistro-rsi/tests/test_spec_conformance.py` (+9): the spec pins the
  binding and the refusal enumeration; the code must conjoin presence, cleared
  and digest binding; and an absence-as-pass substitution battery proves the
  detectors fail the fail-open disjunction, the dropped digest operand, and a
  tautological digest comparison. Conjunction assertions match on
  whitespace-normalized source so a reformat is not a regression.

Existing batteries updated, no gate weakened: the containment success-path
fixture composes `rsi_activated`; the dispatch lifecycle's backend-attestation
refusal test passes activation explicitly so it keeps testing the backend gate;
the review-decision tests that reach the approve verb carry the fixture.

## Executed evidence (this head, branch `auto-552-552-rsi-activation-contract-1`)

- `uv run pytest packages/maistro-rsi/tests -q` — **1900 passed, 4 skipped**
  (full suite; baseline 1887 + this note's +19 = 1906 collected).
- `uv run pytest` over the five Conductor batteries (`test_rsi_activation_contract.py`,
  `test_rsi_execution_containment.py`, `test_rsi_container_dispatch.py`,
  `test_rsi_review_decisions.py`, `test_auth_routes.py`) — **163 passed**
  (baseline 5419 + this note's +29 = 5448 collected).
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-rsi/tests`
  and `--suite packages/hive-conductor/backend/tests` — after this note's
  deltas, both suites reconcile (previously DRIFT +18 / +28).
- `uv run ruff check .` / `uv run ruff format --check .` — clean.
- `uv run python scripts/check-doc-links.py` — clean.

## Residual (explicitly UNVERIFIED here, assigned to later slices)

- No real-backend (Tier 2+) HTTP containment run, image canary, restart/fencing
  receipt or frontier campaign was executed — that is slices 2, 3 and 7.
- The activation contract gates the shipped entry paths; deeper export/merge
  path binding (harvest targeting, selfbranch export, review renderers) is
  slices 4–6.
