## What I tried
- L2724 lane (prior round, job d8271c33, head 72482cf): frozen scope #2724; read dispatch issue, prior result.json, accepted ADR-083026-6c72, canonical_settlement.py and adjacent HTTP/PG tests; changed only ATTEMPT-RETRO.md and docs/testing/issue-2724-current-attempt.md; ran CI-exact vulture, ruff check/format, strict certification, focused PG/shipped-door/restart/adversarial tests, HITL regression and suite inventory, all via `uv run`.
- #2867 lane (incoming develop 48254f8d): salvaged mid-merge state, committed merge 09ff216ab1; pinned shipped packs test to the twelve-pack M3-E cohort (#2867); fixed real shell defect in `payload_model()` (uncaught KeyError made step-3 fail-closed unreachable); two new named pins in `packages/maistro-design/tests/test_packs.py`; inventory note 2867-m3e-cohort-contract-pin.md (delta +2).
- This round (job 499831c6): develop sync merge into 72482cf conflicted only on per-lane scratch ATTEMPT-RETRO.md — resolved in place preserving both lanes and the staged #2867 implementation; committed the merge; re-ran focused gates on the merged head.

## What worked
- L2724: vulture 1196 reviewed identities / 1196 findings, unclassified 0; ruff check+format clean; retained PG container verified asyncpg revision 077, MAISTRO_REQUIRE_PG_LEGS=1 pack 146 tests, 0 skipped; focused cert/vector/gateway pack 307 passed 1 xfailed; hive hitl-or-interaction 169 passed; suite inventory 21 suites / 41618 identities.
- #2867 lane: hive backend 5424 passed / 125 skipped; maistro-design 782 passed; full-tree inventory 41274 unique identities; mypy clean in 1204 files; promotion surface, radon, reachability, shipped-surface all exit 0.
- This round: merge resolution committed; validation results recorded below (see docs/testing/issue-2724-current-attempt.md).

## What didn't
- L2724: job directory had no `check-*.log` files; `scripts/check-external-interaction-certification.py --gate` exited 1 — ADMISSIBLE but not certified (exit_ready=false, candidate_sha=null, claims={}). Deployed email/Entra/Google/browser-UI/exact-effect-signing UAT and exact-candidate hosted CI remain UNVERIFIED — an owner-evidence boundary, not an evidenced code defect.
- #2867 lane: prior round's `payload_model()` claim was false (KeyError crash, wrong schema-less assumption); `uv run` at root cannot import maistro_design (needs `--package maistro-design`); `PackManifestSnapshot` has no `model_dump`.
- This round: this job's directory also contains no `check-*.log` files; driver validation still cannot be inspected.

## What might work next
- Release owner supplies completed green hosted CI at the exact candidate and deployed email → Entra AND Google → scoped UI → policy-required exact-effect signing → canonical continuation positive/negative UAT; then record truthful pinned claims, rerun fail-loud real-PG legs and strict certification. Do not bank missing evidence, weaken gates or repeat local-only rounds.
- #2867 lane (optional, deferred): payload models for InventorySnapshot/CurriculumOutline/Manuscript + whitelist entries + manifest bumps, now guarded by the named pins; JSON exports when #2866's importer lands.
