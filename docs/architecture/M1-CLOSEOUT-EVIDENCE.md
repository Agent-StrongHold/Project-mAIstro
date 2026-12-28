# M1 Closeout Evidence — verified 2026-12-14

Status pack for milestone M1 ("Full architecture convergence", issue #5), verified
against `origin/develop @ fb5ff64db2` on 2026-12-14. This document is triage
evidence: it states, per acceptance criterion, what is proven by which
issue/PR/file, and names what is not proven. It claims no work and closes nothing.

## Update 2026-12-28

Evolve (#51, #1064, #2870) has since moved to `v1.2 — Deferred`. Those issues no
longer gate M1, and the #459 parity suite no longer requires an Evolve scenario.
The rows below are the 2026-12-14 snapshot.

## Scope corrections

- The release-closeout items #330, #339, #346, #564 are **M3 by reclassification**
  (their bodies record #446's reclassification). M1 must not reabsorb them.
- **M1-C is not childless.** Open children: #51, #1036, #1064, #2870 (+ epic #14).
  M1-A (13/13 closed), M1-B (0 open), M1-E (46/46 closed) are childless; M1-D has
  #56 (and follow-up #2614) open.

## The 16 open M1 issues

| Tier | Issue | Pri | State |
|---|---|---|---|
| 0 — close on existing work | #2870 → PR #2875 | P2 | In repair; failing Coverage + Quality gates + Vulture ratchet run |
| 0 | #459 → PR #2877 | P1 | All 12 checks green; flipped to ready 2026-12-14 |
| 0 | #465 | P2 | Truth-sweep audit — evidence work |
| 1 — build | #56 | P1 | Intervened: dispatched for implementation (M1-D2 egress) |
| 1 — build | #1064 | P1 | Sequenced behind #2870 |
| 1 — build | #62 | P1 | Intervened: dispatched for implementation (M1-E2 recovery) |
| 2 — policy-gated | #1036 | P0 | Lane PR #2473 merged 2026-11-22; remainder gated on historic-record policy ruling (owner ruling 2026-12-01 lifted DESIGN_BLOCKED; route integration unshipped; 7 ACs unchecked) |
| 2 — evidence | #12, #13, #15, #16 | P0 | Epic closeouts; verdicts below |
| 2 — evidence | #14, #446, #5 | P0 | Close after #51/#1036/#1064/#2870/#465 resolve or are carved out |

## Epic closeout verdicts

| Epic | Verdict | Blocker |
|---|---|---|
| #12 M1-A | Ready, conditional | Formal CI link for #37's joint certification; confirm closure-gate scripts gate M1-A |
| #13 M1-B | Ready | None — reopen checklist resolved; #41/#47 closed as one proof |
| #14 M1-C | Not ready | #51, #1036, #1064, #2870, #465 |
| #15 M1-D | Ready-with-caveat | #56 (epic's own closure rule); #2614 is follow-up, not blocker |
| #16 M1-E | Ready-with-caveat | #62 (declared prerequisite for #804) |

Full AC→evidence tables were posted as comments on the epic issues
(#12–#16) on 2026-12-14.

## Stall diagnosis for repair lanes

- **#2875**: fails Coverage (publish-set floor + diff coverage), Quality (Pillars
  1–4, 7, 8) and the Vulture Ratchet run. A ratchet-run failure alongside a quality
  failure matches the repo's documented pattern: a floor delta that needs an
  authorization merged from base *before* the change (two-merge rule). Repair
  should separate "missing grant" from "missing code" before another code cycle.
- **#2395** (the real #339 closeout; L339 is held on it): only Coverage fails;
  Quality green — diff-coverage-sized, likely missing tests, not a ratchet.

## Honest limits of this pack

Evidence was gathered against a read-only tree extract of `origin/develop`; lane
and issue states are as of 2026-12-14 and move daily. Any row here can rot; the
closeout gate (`scripts/check-closure-targets.py`, `check-convergence-matrix.py`,
`check-ac-state.py`, `quality/` ledgers) remains the authority, not this document.
