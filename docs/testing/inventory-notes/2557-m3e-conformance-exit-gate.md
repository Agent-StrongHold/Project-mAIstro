---
inventory-delta:
  tests/: +22
---
# M3-E conformance exit gate (#2557)

## What was added

`scripts/check-m3e-conformance-exit.py` with mirror tests in
`tests/test_check_m3e_conformance_exit.py`, plus the evidence ledger
`quality/m3e-conformance-evidence.json`.

Issue #2557 is the last gate of the Workspace composition chain: it may exit
only on real production evidence and explicitly forbids closure on mock-only
evidence, skipped or unavailable required scenarios, token-only screenshots,
and isolated component results. Nothing in the repo enforced that — two prior
implement attempts (jobs `e3d7aeab…`, `c1580afa…`) blocked on precisely this:
every acceptance criterion unmet at the head, with the composition work owned
by the open sibling chain (#2551 contract, #2552 registry, #2553 navigation,
#2554 composition runtime, #2555 contextual hosting, #2556 Agent composition,
#1048 integration, #2549 UAT, #2274 retirement) and the owner HTML on DRAFT
PR #2558.

This change implements the part of #2557 that is a gate concern and not
sibling implementation work: the deterministic exit instrument.

- While the ledger says `exit_ready: false` the check passes and prints which
  owning issue each unmet criterion waits on — the honest state while siblings
  are in flight, and the reason the issue must stay open.
- Flipping `exit_ready: true` is a closure claim. The gate then rejects closure
  unless every claim carries admissible evidence: every named browser journey
  and composition-conformance scenario mapped to a spec/test that exists in the
  tree plus a production CI run with `conclusion: success`; the versioned owner
  HTML with provenance, deterministic fixture and full screenshot matrix
  (desktop/mobile, light/dark, accessibility); the nav claim re-derived from
  `AppShell.tsx` itself so a legacy subsystem destination fails even if the
  ledger claims otherwise; migration inventory with linked commits, preserved
  M1/M2 gates, and the integrated UAT record. Forbidden evidence classes fail
  with the forbiddance the issue states verbatim.

The gate is deliberately not wired into a CI workflow yet: wiring browser
evidence requirements before the journeys exist would red every PR. It is the
enforcement instrument the DoD needs once the sibling chain lands.

## Why the counts move

One new test file in the root `tests/` suite: 22 tests covering the ledger
integrity, the honest-incomplete pass path, each forbidden evidence class,
claim coverage of every acceptance criterion, CI conclusion checks, journey
spec presence, the screenshot matrix, owner-HTML provenance, migration
inventory and preserved gates, the nav claim re-derivation (legacy
destination, missing Projects entry, utility justification/owner), and the
complete-admissible-claim pass plus `main()` exit codes.
