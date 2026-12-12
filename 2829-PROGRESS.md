# Issue #2829 frozen work snapshot

- Only issue #2829; starting HEAD b5f8b725a95f1b49347a63294089773695132b8a.
- Salvage: routes/evolution.py, services/{attention,evolution,evolution_graph,evolve_domain_store,pack_search}.py and tests/{test_evolution_pack_search,test_pack_search_domain}.py under packages/hive-conductor/backend.
- Additional bounded deliverables: relevant ADR-088 update, suite inventory note, this progress record, ATTEMPT-RETRO.md; regression tests in the same package as evidence requires.
- Backups: ../incoming-2829.patch and ../incoming-2829-{pack_search,test_evolution_pack_search,test_pack_search_domain}.py.
- Prior abort diagnosis: repeated rate/provider exhaustion without a durable commit; supplied retros describe unrelated #552, not usable evidence for #2829. Preserve existing implementation, validate smallest domain slice first, commit locally.
- Ambiguity: supplied path is under ~/Git/wt rather than ~/Git/worktrees; use assigned worktree as explicitly required. Writer role applies (implementation assignment).
- Dispatch snapshot read locally; no check-*.log files in job directory. No GitHub actions or list refreshes.
- Acceptance snapshot: unchanged charter/recovery/replay tests; evidence/hash gated benchmark promotion; ledger-bounded truthful stop; identical restart/replay state; ADR-088 search/retirement update. Human preferred approval, archived populations, governed-call/charter continuity are proposed-contract checks.
- Status: implementation complete; repairs verified (approval-route import bug fixed with
  regression test; store-double protocol conformance); ADR-088 updated; inventory note
  recorded (+28); full hive backend suite 5388 passed / 121 skipped; ruff clean; committed.
- Acceptance evidence: AC1 charter/recovery/replay unchanged and passing; AC2 promotion +
  eval-hash refusal tests; AC3 budget ledger truthful-stop tests; AC4 restart/replay
  identical-domain tests (SQLite + service restore); AC5 ADR-088 search/retirement section.
