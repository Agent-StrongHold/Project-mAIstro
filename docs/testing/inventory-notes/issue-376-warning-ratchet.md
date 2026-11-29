---
inventory-delta:
  tests/: +8
---
# Issue 376 warning-debt ratchet repair

The existing CLI accepted warning decreases without requiring corresponding
baseline reductions, leaving a reusable warning allowance in later PRs.
Eight new cases in `tests/test_check_frontend_accessibility.py` exercise
`scripts/lint-frontend.mjs` with controlled
ESLint JSON. Both complete removal and partial reduction must fail until the
baseline is reduced; CI leaves the baseline untouched; explicit baseline
updates record partial and complete reductions; unchanged debt passes; new
groups and growth fail; errors cannot consume warning allowances. A subprocess-only fixed clock keeps
these tests independent of the real date without bypassing expiry in production.

The two original source-gate cases move from the uncollected `scripts/tests/`
tree to the inventoried `tests/` suite; their +2 is recorded in the original
issue note. This note records only the eight additional cases.

No checked-in debt baseline or grant is changed. This fixes cross-PR count
ratcheting, not same-file/rule replacement detection; individual finding
identity remains a review limitation. Browser conformance is separate from
these gate regressions.

Executed browser follow-up: the existing modal axe check failed because the
selected ReAct label used decorative `#5a9a4a` text on `#fafafa` (3.26:1,
required 4.5:1). Selected strategy text now uses the theme accent token. The
existing browser axe test iterates all four strategy selections with contrast
enabled; no browser test node was added. Credential and sanitizer journeys
remain separate checks of the actual shipped UI / real component boundary.
The rebuilt isolated Compose app passed all 16 Chromium credential, modal, and
sanitizer checks after the repair. This does not prove whole-product 320px /
200% zoom, both-theme, touch-target, or Canvas browser conformance.
