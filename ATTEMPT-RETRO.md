## What I tried
- Frozen scope: issue #2724; assigned starting HEAD 3acdcbfa3cdb53afec2eab5d5aecfb64ff42d0bd, develop base 2d35c37280b87e0def8cc9729770f84c404cebfb. No GitHub mutations or new issue enumeration.
- Found an unfinished merge of that exact base, not a clean starting tree. Preserved worktree/index diffs in ../incoming-2724.patch and ../incoming-2724-index.patch before editing.
- Resolving the supplied merge without discarding the incoming wallet implementation; previous retros remain in both parent histories and the preserved patch.
- Prior attempts repeatedly reached an external certification evidence blocker, not a reproduced vulture defect. Validate the bounded repair hypothesis rather than inventing code changes.
## What worked
- Both merge refs resolve; incoming wallet tests retain inventory note 2889-wallet-balance-model.md. Full provenance capture resolved only the module count/digest conflicts, preserving all unreachable identities and all three inventory rows.
- Fresh working-tree checks: vulture 1195=1195, ruff check/format, provenance verify and suite inventory pass. Wallet tests 41 passed; interactions 111 passed/21 skipped; vectors 188 passed/1 xfailed; hive HITL 169 passed.
- Certification preflight is ADMISSIBLE (9/9); strict --gate exits 1, refusing certification honestly. Logs: job 586936d4e0db45d9a07e489c709ac468/worker-*.log.
## What didn't
- Initial git status reported "UU ATTEMPT-RETRO.md", "UU quality/reachability-baseline.json", and "UU quality/stale-baseline-inventory.json".
- Job directory supplied no check-*.log files; no driver validation can be claimed.
- First stale-baseline invocation exited 2: "the following arguments are required: --inventory"; rerun with CI arguments required.
- Deployed email/Entra/Google and hosted CI evidence remain UNVERIFIED. Initial certification report names pre-merge HEAD, so it is not evidence at a finished merge SHA.
## What might work next
- Commit the preserved merge, validate its exact SHA with the strict certification check and corrected stale-baseline command; do not claim old-SHA or skipped PostgreSQL tests as deployed certification.
- Hosted CI and deployed provider UAT cannot be inferred from local passing tests.
