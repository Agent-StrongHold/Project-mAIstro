## What I tried
- Frozen scope: #2724 only; assigned HEAD `573de1ea9f1f3d742901af940f78fa29c7fda919`, base `330ca84812cf0ec04d6b28044772de45d4030ffd`. Starting tree clean; preserved all prior commits.
- Read repository instructions and the supplied dispatch; verified HEAD is docs-only vs the previously validated `ed6e66cd82` (`git diff --stat ed6e66cd82..HEAD`).
- Prior job `84054ad6307f4` died to a provider 429 with `checks: []`; job dir had no driver `check-*.log`. Re-executed the whole battery fresh at this exact HEAD; logs in `/home/dev/maistro/jobs/d94b35f438e74080a25b445975f2fc4b/checks/`.
- Read the 5 newest captured comments (through 08:49:33Z): lane markers/retros only, no owner CI/UAT artifact.
- Battery: certification `--json`/`--gate`, CI-exact vulture, ruff check/format, interactions pack, certification+adversarial vectors, hive HITL, suite inventory, doc-links, `git diff --check`, fresh-PG `alembic upgrade head` (zero→077) and the seven-path real-PG pack with `MAISTRO_REQUIRE_PG_LEGS=1`.
- Updated `docs/testing/issue-2724-current-attempt.md`, wrote `docs/testing/issue-2724-validation-573de1ea9f.md`, rewrote this retro. No tests/source/quality ledgers changed; no inventory delta required.
## What worked
- Certification preflight exit 0: ADMISSIBLE, 9/9 landed, certified=False at `573de1ea9f1f…`; strict `--gate` exit 1 as designed (honest refusal while ledger claims nothing).
- **First real-PG legs at this exact SHA**: fresh PG18 db `cert2724_573de1e`, alembic zero→077, seven-path pack with `MAISTRO_REQUIRE_PG_LEGS=1`: 47 passed, 0 skipped (50.5 s), incl. SIGKILL uvicorn restart and one-use replica races.
- 111 interactions passed / 21 PG-gated skips; 188 vectors passed / 1 xfailed; 169 hive HITL passed. Vulture 1195=1195; ruff check/format exit 0 (8152 files); inventory 21 ok; doc links 0 broken; credentials verified absent from retained logs.
- Canonical forwarding uses settle_interaction and the Container graph_run_store; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged.
## What didn't
- AC4 remains UNVERIFIED: no candidate-pinned hosted CI or deployed email -> Entra AND Google -> scoped UI -> policy-required exact-effect signing UAT was executed or supplied. Lane may not push or manufacture evidence.
- Full AC1/AC2 deployed-provider certification and DoD remain UNVERIFIED (ADMISSIBLE 9/9 records composition availability, not deployment). The vector xfail documents the in-memory reference reconstruction limitation.
- No failing local scan exists to repair: vulture and every local gate are green at this head, so a ledger amendment would be speculative and is forbidden outside a CI-repair round.
## What might work next
- Owner supplies hosted CI and deployed positive/negative lifecycle UAT for both providers at an exact reachable candidate SHA; do not redispatch a ledger-repair lane without actual failing scan evidence.
- At that candidate, execute real-PG legs with MAISTRO_REQUIRE_PG_LEGS=1 and rerun strict certification, publishing AC-by-AC evidence without weakening the gate.
- Checked 1; certified 0; skipped issues 0; unexpected errors 0; BLOCKED on external certification evidence.
