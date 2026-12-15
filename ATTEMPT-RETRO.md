## What I tried
- Frozen scope: issue #2724, start 7916d79c98, supplied base b186f8b8f5; finish the already-started merge only, then validate certification and exact-debt gates.
- Initial `git log --oneline -20`, `git diff --stat`, and `git status` found three unresolved merge files; saved incoming diff to /home/dev/Git/wt/incoming-2724-f1e719.patch before changes.
- Prior rounds repeatedly stopped on missing external certification evidence, not a demonstrated scanner defect. This round first salvages the pending merge rather than repeating their approach.
- Historical retros remain in both merge parents and the external incoming patch; this file records only this attempt.
## What worked
- Confirmed MERGE_HEAD resolves exactly to assigned base b186f8b8f5846073278919dffdf5c220fbb86a3e.
- Ruff check/format pass (8164 files); CI-exact vulture passes 1195=1195, no ledger repair justified.
- Fresh vectors/certification tests: 188 passed, 1 xfailed; preserved stacked decisions + fleet_comms + provenance tests: 143 passed.
- Resolved provenance conflicts using full `capture-baseline-provenance.py --mode capture`, then `--mode verify` passed: 1636 modules; unreachable identities unchanged, all three inventory rows preserved. Only generated count/digest change; no grant or debt allowances changed.
## What didn't
- Initial `git status`: "You have unmerged paths." No check-*.log files were supplied in the job directory.
- Strict certification `--gate` exits 1: "Verdict: **ADMISSIBLE** (admissible=True, certified=False)". Deployed Entra/Google lifecycle UAT and candidate-pinned hosted CI remain UNVERIFIED.
## What might work next
- Resolve generated provenance conflicts from their producers, run focused validation, then record fresh results and commit the preserved merge.
