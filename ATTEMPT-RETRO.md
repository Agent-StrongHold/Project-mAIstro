# Attempt retrospective — L2704 round 1 (job 1f9fc525c17c43e0bbbddc690e4c1374)

## What I tried
- Snapshot: epic #2704 (M7) verification+repair at head `98ed831603`; dispatch-context.json extracted via python (no `gh` calls — prior round died on GitHub rate limits, so none were made).
- Verified every reachable claim in the epic lane's landed deliverable `docs/planning/epic-2704-decision-gates.md` §3 and `docs/planning/epic-2704-slices.md`: D1–D4 ADR status (`grep status docs/adr/ADR-120726-a70e* ADR-120826-5aba* ADR-120826-d3e5* ADR-120826-2711*` → all `Proposed`), slice landing-evidence paths (all 6 files exist), `AccountProvisioner` protocol at `adoption/service.py:144`, call site ~`:513`, fail-closed `get_account_provisioner() -> None` (503) at `api/adoption.py:~164`, `MAISTRO_REFERRAL_EXPIRY_DAYS` env read at `workspaces/referral_attribution/model.py:20`.
- Ran the full local battery (see `/home/dev/maistro/jobs/1f9fc525c17c43e0bbbddc690e4c1374/check-local-validation.log`): 2 fitness suites, B8 suites, check-adr-index, check-backlog-consistency, check-doc-links, ruff check/format.
- Re-measured the §3 table with the fitness test's own AST identifier counter at three heads (47fe63e702, a83f69db4c, 98ed831603) via `git archive` extracts in /tmp; found the shipped table stale; repaired §3 in place (fresh numbers, per-row scope, provenance paragraph).

## What worked
- Both load-bearing ratchet properties hold at every head measured: commercial tokens in the execution spine = **0**; owner-only values bound to literals = **0**. `test_m7_commercial_boundary.py`: 6 passed (before and after the doc edit). B8 funnel certification: 27 passed, 1 strict-xfail (AC3 mid-cycle cancellation — recorded, by design). `test_adoption_b8_certification.py`: 6 passed. check-adr-index / check-backlog-consistency / check-doc-links: OK. ruff: clean (only pre-existing invalid-noqa warnings on `graph/nodes/discovery_scout.py:66-67`, `discovery_source_fetch.py:66-67`).
- Method proof: my counting reproduces the doc's spine row exactly at its own commit (161; graph 89) — so the stale rows are a stale snapshot, not a method mismatch.

## What didn't
- The §3 table shipped by PR #2749 does not reproduce at its own commit `a83f69db4c`: `referral` identifiers 126 (doc said **0** — contradicts the B5 engine the same prose records as landed), `billing` 118 (doc 91), `trial` 131 (doc 55), files 1416 (doc 1 396). The exact source head of the old rows is UNRESOLVED (2-investigation limit reached; recorded in the doc as no longer load-bearing).
- Ratification of D1–D4 and the native GitHub hierarchy reconciliation remain owner/GitHub acts — out of my authority (no GitHub mutations).

## What might work next
- Supervisor: validate this repair, then treat the remaining slices as gated — Slice 2 (`progressive-conversion-external-principal`, B1 #2714) is the only child with no landed code and stays blocked until the owner ratifies D1/D4 (all four ADRs still `Proposed`) and #1248 is reconciled.
- When D lanes land, re-run only the §3 re-measure (using the AST identifier counter in `test_m7_commercial_boundary.py`) to keep the table honest; do not re-derive from prose.
- The strict-xfail in `test_m7_b8_funnel_certification.py:908` (AC3 vs ADR-120826-5aba mid-cycle cancellation) must be removed by whoever reconciles that ADR tension — an XPASS is a hard failure there.
