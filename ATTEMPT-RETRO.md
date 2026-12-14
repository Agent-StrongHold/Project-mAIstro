## What I tried
- Preserved existing implementation at 02bd617e4d; initial git log -20 / diff --stat showed clean salvage with repeated validation-only rounds.
- Read dispatch snapshot, accepted ADR-120326-b51e, App.tsx, shell gate, host contract tests and real-App mount tests.
- Ran exact assigned vulture gate, focused backend pytest, node boundary tests, production build, browser mount tests, ruff check/format, retirement/branding/inventory/merge-marker gates.
- Recorded frozen scope, executed results and criterion-by-criterion gaps in 2862-REPAIR-ROUND8.md; no invented ledger changes, tests or production changes.
- Replaced this retrospective for round 8; prior retrospective remains in git at 02bd617e4d:ATTEMPT-RETRO.md, prior evidence in 2862-VALIDATION.md unchanged.

## What worked
- Vulture: "1195 reviewed identities  ->  1195 findings", zero unclassified findings. No ledger repair needed.
- Node boundary tests 5/5; backend shell/degraded tests 14 passed; frontend browser mount tests 3 passed; production npm build passed.
- Temporary new shell re-export caused actual npm build to fail before compilation with "core.shell boundary violation"; probe removed in finally.
- Ruff clean (8026 formatted files); retirement 89 entries match; branding gate green; inventory 21 suites / 41554 unique identities; merge-marker gate green.

## What didn't
- AC1 remains incomplete: fresh npm build emitted "Goals" 10.38 kB, "Backlog" 22.75 kB, "DagRuns" 9.82 kB and "DagBuilder" 20.89 kB. App.tsx:27-51 still compiles subsystem pages.
- Missing inspection path: "ENOENT: no such file or directory" for scripts/check-shell-boundary.cjs; skipped and used the real frontend .mjs path named by tests.
- No check-*.log files were supplied. Hosted CI and full integrated worksurface features remain UNVERIFIED; local checks do not establish all acceptance criteria.

## What might work next
- Extract remaining subsystem UI using existing module/package contribution seams, prove contextual replacements, then retire routes per ADR decision 7 and existing retirement inventory; do not purge routes speculatively.
- Validate complete worksurface tabs/pattern picker/import-export/widget registry through reachable production UI; this round did not establish them.
- Re-run hosted CI after actual product changes; do not repeat ledger amendments or verification-only rounds expecting AC1 to change.
