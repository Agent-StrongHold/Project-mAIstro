## What I tried
- Frozen scope #2724: starting HEAD 3acdcbfa3cdb53afec2eab5d5aecfb64ff42d0bd; assigned develop base 2d35c37280b87e0def8cc9729770f84c404cebfb. No GitHub mutations or subagents.
- Found unfinished merge of that exact base; backed up worktree/index as ../incoming-2724.patch and ../incoming-2724-index.patch before editing.
- Preserved incoming wallet source/tests/inventory note. Resolved ATTEMPT-RETRO.md and count/digest conflicts via full capture-baseline-provenance.py --mode capture; committed merge e91cbd31007a337267359fc8d122905364e613c0.
- Read AGENTS.md, supplied dispatch issue body, accepted ADR-081226-69ee/ADR-083026-6c72, shipped gateway/settlement wiring and adjacent composition tests.
- Ran CI-exact vulture, ruff check/format, provenance capture/verify, reachability, stale-baseline gate, suite inventory, wallet tests, certification preflight/strict gate, interactions/vectors/HITL tests.
- Recorded full commands, actual evidence limits and acceptance disposition in docs/testing/issue-2724-validation-e91cbd3100.md. Worker logs live in job 586936d4e0db45d9a07e489c709ac468.
## What worked
- Merge completed without discarding work; previous retros remain in parent histories and preserved patch. No source reimplementation or new tests; incoming inventory note retained.
- Quality reconciliation preserved 75 unreachable identities/all three provenance rows; real walk reports 1635 modules. Capture/verify, stale-baseline and reachability pass.
- Vulture 1195 reviewed identities = 1195 findings, ruff check/format pass; suite inventory 21 suites match; wallet tests 41 passed.
- At committed e91cbd3100: interactions 111 passed/21 skipped; vectors 188 passed/1 xfailed; hive HITL 169 passed. Preflight ADMISSIBLE, 9/9 landed. Canonical graph_run_store/settle_interaction wiring preserved.
## What didn't
- Initial git status: "UU ATTEMPT-RETRO.md", "UU quality/reachability-baseline.json", "UU quality/stale-baseline-inventory.json"; repaired by preserving merge, not restarting.
- Initial stale-baseline invocation exited 2: "the following arguments are required: --inventory". Corrected CI argv passes.
- Strict certification exits 1: "#2724 ADMISSIBLE at e91cbd31007a337267359fc8d122905364e613c0: landed=9/9 missing=none"; not CERTIFIED.
- No driver check-*.log files supplied. No current-SHA real-PG run, hosted CI or deployed email/Entra/Google/scoped UI/signing UAT proven. Earlier-SHA real-PG results are not current evidence.
- Prior attempts repeated an external-evidence blocker, not a local vulture defect; no speculative ledger amendment made.
## What might work next
- Owner supplies candidate-pinned hosted CI and deployed positive/negative lifecycle UAT for both providers; do not redispatch scanner repair without an actual failing scan.
- At that reachable candidate, run real-PG legs with MAISTRO_REQUIRE_PG_LEGS=1, publish AC-by-AC evidence and rerun strict certification without weakening it.
- Checked 1; certified 0; skipped issues 0; corrected invocation errors 1; BLOCKED on external certification evidence.
