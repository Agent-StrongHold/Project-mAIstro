# ATTEMPT-RETRO — issue #2724 lane, verifier/writer round at `be147ecf` (job `dc7e8037`)

## What I tried
- Snapshot: sole frozen item #2724 at exact HEAD `be147ecf284e402252e745e69a89092d61dc63d6` (prior round's
  end head, unchanged), base `c1ebe17811a9` confirmed ancestor; fresh `git fetch origin develop` shows
  origin/develop still at `c1ebe17811a9` — no drift, no sync needed. Tree clean, prior work preserved.
- Read job `dispatch-context.json`, issue ACs, prior result.json (job `6456c9b8`), 9 prior retros, the
  certification ledger + gate script, and the supplied prior failing artifact
  (`jobs/a4641f06211b470f9a4c360004bd6e03/check-1.log`, verify phase at PR #2751 head `fc8b692a5743`).
- Resolved the stale prior finding: that log's C901 (`lifespan` complexity) does not reproduce at this
  head (`ruff check packages/hive-conductor/backend/main.py` exit 0); recorded in the attempt doc.
- Deliberately broke the no-change cycle: instead of re-running only the static battery, implemented the
  one AC1 evidence upgrade the ledger itself names ("pool reconstruction is not a full process restart"):
  new `packages/maistro-server/tests/api/test_process_restart_2724.py` — real uvicorn subprocess (shipped
  `maistro_server.main.app`, real PG spine via `DATABASE_URL`, shipped OIDC verifier composed from
  `EXTERNAL_OIDC_PROVIDERS`) → external view 200 → **SIGKILL** → fresh subprocess settles with a newly
  minted token (201), replay 404, `uses=1` + settlement row from PG → operator recovery tick → COMPLETED.
- Reused retained container `maistro-2724-fe241628-pg` (port 55557, alembic 077, data preserved), stopped
  after use. Added inventory note `docs/testing/inventory-notes/2724-a10-real-process-restart.md`
  (`inventory-delta: packages/maistro-server/tests: +1`), appended a dated repair note to the ledger's
  AC1 waiting_on (minimal 1-line diff, original serialization preserved), wrote this round's section in
  `docs/testing/issue-2724-current-attempt.md`. No product code changed; no grants; no GitHub mutations.

## What worked
- The new restart node passed first try and again inside the required-PG server pack: **50 passed,
  0 skipped** (was 49 + this node), core pack **31 passed, 0 skipped**, alembic 077.
- Full fresh battery green at this SHA: ruff check/format exit 0 (8048 files); CI-exact vulture 1196=1196;
  inventory 21 suites / 41340 nodes with the delta note accepted; certification preflight ADMISSIBLE 9/9
  exit 0; CI-exact no-arg gate exit 0; `--gate` exit 1 fail-closed as designed; certification+vectors
  188+1x; core seams 50; internal HITL 90.
- Ledger edit kept to exactly one changed line by reproducing the original 1-space-indent JSON
  serialization (first `json.dump` attempt reformatted 46 lines — caught by `git diff --stat` and redone).

## What didn't
- The assigned job directory again has **no `check-*.log`** (10th consecutive round): driver verification
  remains uninspectable, so all green evidence above is fresh in-lane execution, not driver confirmation.
- AC4 is still structurally impossible from this lane: hosted CI at the tested SHA `be147ecf` requires a
  push (prohibited) and deployed Entra/Google whole-path UAT (delivered email, scoped UI, required
  exact-payload signing) needs a deployed provider test bed the lane does not have. PR #2751's last
  hosted run predates this head; no new hosted evidence appeared.

## What might work next
- Authorized release operator only: publish/pin candidate SHA `be147ecf284e402252e745e69a89092d61dc63d6`,
  obtain hosted CI at that exact SHA, execute deployed Entra AND Google whole-path UAT (delivered email,
  scoped UI, required exact-payload signing, real process restart, revocation/forwarding), then flip
  `exit_ready` per the ledger contract and let `--gate` verify the claim.
- If another local round is admitted: the remaining in-lane divergences recorded in the ledger are the
  URL token-carriage divergence (A4's door refuses URL carriage) and the `interaction_invites` retention
  decision owned by #325 — both need an owner decision, not another validation pass.
