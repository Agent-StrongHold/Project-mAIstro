---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---
# #2726 round 15 — develop 1b989adf31 (D4 #2745) merged, readiness gate re-pinned

## Candidate and scope

Starting HEAD: `37167c3da10ab139a0fd21b522c6c07bcd1dafd9` (clean; the prior
attempt had already committed its round-14 evidence before dying on a
provider token-limit error — nothing was salvaged from an uncommitted tree).
Supplied develop base: `1b989adf31feb4e4420a410d6edbe161f629254b` (D4,
#2711 via PR #2745). Conflict-free merge at candidate
`be07d69c0bf7fa1a9fcfccce9e3d30b3855e4feb`. `uv.lock` and `pyproject.toml`
are untouched by the merge; `git diff --numstat 1b989adf31 HEAD -- quality/`
is empty. No push, no GitHub mutation, no ledger/grant edit, no production
code change.

## What this round changed

1. **Merge** of the one new develop commit: ADR-120826-2711 (D4, Proposed)
   plus its executed boundary suite
   `packages/maistro-core/tests/fitness/test_commercial_ownership_boundary.py`
   (+5 test nodes, already carried by develop's own
   `commercial-ownership-boundary-fitness.md` note — not this round's delta).
2. **Readiness gate repair**
   (`packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`,
   test-side only, no node-count change): the D4 record claims its issue as
   `- Issue: #2711 (D4), epic #2704`
   (`docs/adr/ADR-120826-2711-commercial-ownership-between-maistro-and-stronghold.md:281`),
   and the claim reader only accepted a line-final annotation, so the merged
   record was silently reported missing — the round-11 false-negative class
   with a new input shape. `_adrs_linking_issue` now accepts text after the
   annotation (`(?:[,\s].*)?$` tail); the detector control pins the new hit
   by filename, keeps the #2710 annotated form, the #999999 and prefix-
   collision negatives, and adds a fresh mention-is-not-a-claim negative
   (`_adrs_linking_issue(2716) == []` — #2716 appears only on D4's
   `- Implementation:` line and B4 has no record). The main gate's docstring,
   `xfail(strict=True)` reason and assert message were re-pinned to develop
   `1b989adf31` and now name exactly the four real gaps: B7 #2723 settlement
   surface, B4 #2716 tenant authority, B2 #2715 trial/entitlement migration,
   D1 #2708 (B5's `076_referral_attribution.py` already satisfies the
   migration scanner). The gate still fails under `--runxfail` — strict xfail
   preserved, nothing weakened.
3. **Evidence doc refresh**
   (`docs/testing/issue-2726-certification-evidence.md`): round-15 section,
   AC1/AC5 boundary updates reflecting ADR-120826-2711's Stronghold-side
   settlement ownership, verdict re-pinned to the new candidate. Status
   stays **BLOCKED**.

Repair method note: the gate passed *before* the fix only because the reader
silently dropped D4's claim line — the docstring's own rule ("an annotated
claim is still a claim") contradicted the regex. The fix makes detection
match the documented contract instead of weakening any negative case.

## Executed validation at `be07d69c0b`

| Command | Result |
| --- | --- |
| `git merge 1b989adf31` | no conflicts |
| `git diff --numstat 1b989adf31 HEAD -- quality/` | empty |
| `uv run python scripts/check-test-duplicates.py` (pre-merge check) | PASS |
| `uv run pytest packages/maistro-core/tests/fitness packages/maistro-core/tests/adoption packages/maistro-core/tests/referral packages/maistro-core/tests/workspaces/referral_attribution -q` | 205 passed, 8 skipped, 5 xfailed (+5 vs round 14 = D4's boundary tests) |
| `uv run pytest packages/maistro-server/tests/api/test_adoption_b8_certification.py packages/maistro-server/tests/api/test_adoption_api.py -q` | 20 passed |
| `uv run pytest packages/maistro-core/tests/fitness/test_m7_b8_funnel_certification.py packages/maistro-core/tests/fitness/test_m7_certification_readiness.py --runxfail -q` | exit 1: 5 failed, 25 passed — the three AC2 duplicate-provisioning reproductions, the AC3 cancellation divergence, the readiness gate (four gaps listed) |
| `uv run ruff check .` | PASS |
| `uv run ruff format --check .` | PASS (7833 files) |
| `uv run python scripts/check-suite-inventory.py` | PASS |
| `uv run python scripts/check-contract-markers.py` | PASS |
| `uv run python scripts/check-reachability.py` | PASS |
| `uv run python scripts/check-test-duplicates.py` | PASS |
| `uv run python scripts/check-merge-markers.py` | PASS |
| `uv run python scripts/check-doc-links.py` | PASS |

Production anchors re-confirmed at this candidate (round-14 findings
unchanged): `evaluate_referral_qualification` has no production consumer
(`referral/qualification.py:614`, re-exports only);
`adoption/service.py:361→482` still provisions without a pre-provision
claim; `referral/qualification.py:580-582` still forces
`month_completed=False` on early termination;
`maistro_server/api/adoption.py:164-172` still defaults the provisioner to
`None`. The 8 skips are B5's PG-DSN-requiring attribution tests, unchanged.

**Verdict: BLOCKED.** D4 is record-and-seam evidence: it assigns commercial
money movement to Stronghold and executes the engine-side boundary, but the
AC1 E2E settlement consumer, AC2 exactly-once side effects, AC3 ledger
reversal, AC4 tenant-policy resolution and AC5 realized cost remain
unproven on their production paths.
