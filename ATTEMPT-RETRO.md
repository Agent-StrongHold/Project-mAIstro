# Attempt retrospective — lane L2981 (issue #2981, epic #906 slice taint-provenance-labels)

## What I tried
- Arrived to a mid-merge worktree: develop sync (MERGE_HEAD eebe672ba4, #3186) conflicted only on `ATTEMPT-RETRO.md` (ours = L2981 retro, theirs = L2966 retro). Resolved in place keeping ours, committed the merge as e569f72afb; `git merge-tree origin/develop HEAD` is clean; `quality/*.json` byte-identical to develop.
- Recovered the slice's four ACs from the retired ledger (`6f5b71c11b^:docs/planning/epic-906-slices.md`, S1) — the issue body carries none.
- Independently re-verified every AC (no prior verifier ever produced findings: three verify jobs died on provider 429/400, one repair on quota; this job dir has no check-*.log, consistent with the prior retro).
- Found and repaired one real AC3 defect: `run_matched_workload` let each arm keep its own `Sentinel.process_output` default (`compress_tool_result=True` bare vs `False` via `labeled_post_call`), so the arms ran different pipelines and the delta was attachment cost minus compression cost. Fix in `tests/research/_flow_labels.py` (one flag threaded to both arms, recorded on `BenchmarkReport`); replaced the re-implementing test with a spy on the real benchmark (parametrized x2); re-measured; corrected research note 906; inventory note +31 -> +32. Commit ac89e74896.
- Cross-checked the merged-in #3186 test (`tests/test_m8_emerging_direction_dispositions.py`) against this branch's WATCH -> INCUBATE flips in note 906: 15/15 pass; README label `WATCH (per candidate)` stays the family-level convention (epic #906 remains WATCH until slice S8).

## What worked
- Battery on the repaired tree: `ruff check .` / `ruff format --check .` clean; research 104 passed; learnings+security 1928 passed/26 skipped; `check-suite-inventory.py --suite packages/maistro-core/tests` and `--suite tests/` ok; `check-doc-links.py` 0 broken; `check-test-duplicates.py` ok; vulture at CI's exact args 1256 -> 1256 (no ledger amendment warranted).
- Mutation proof: reverting the baseline arm to its default makes the spy test fail with `{(None, False), (None, True)} == {(None, False)}` (plus the explicit-flag assertion on the True case) — the exact defect shape.
- Measurement reproduced at the matched production configuration: 383.2 -> 393.4 us/op (+2.7%); three runs spanned +2.7..+4.2% (same WSL2/i5-13500/CPython 3.12.14 machine and day as the original record).

## What didn't
- The prior "matched by construction" test re-implemented both arms in the test body and inherited the same default asymmetry, so it passed while the benchmark was mismatched; `outputs_equivalent` also held because compression is a no-op on the tiny fixtures.
- `check-suite-inventory.py --update` without `--suite` still fails on unrelated suites' env collection errors; scoped `--suite packages/maistro-core/tests` worked (as the prior retro recorded).
- Could not confirm PR #3189's `mergeable` state on GitHub (no mutations; the prior round hit a gh rate limit) — local `merge-tree` is the evidence.

## What might work next
- Supervisor: move PR #3189's head to ac89e74896 (or later) so the resolved merge lands; the branch merges clean onto origin/develop eebe672ba4.
- Next slice evidence is unchanged: false-positive and developer-burden measurement on real tool paths; the unwrapped re-quote downgrade stays the recorded gap for Slice 3.
- If the benchmark is re-run for the note, keep `compress_tool_result=True` (production default) and record the configuration — the report now carries it.
