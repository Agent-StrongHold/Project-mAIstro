---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
---

# #2315 — round 5: repair-round verification, no code change needed

Verification-only round at `5819b3e2ac0f` (merge of `cd75f22aee51` into the
branch). The prior repair round had already fixed the only recorded local
failure — `ruff format --check` flagging
`packages/maistro-server/tests/api/test_ws.py:237` under the ruff 0.15.12 →
0.17.2 bump — so this round re-proved the full battery at HEAD and found
nothing left to repair. Zero-delta note: no test moved.

## Executed evidence at HEAD `5819b3e2ac0f`

- `uv run ruff check .` — pass; `uv run ruff format --check .` — pass
  (7526 files; the flagged `test_ws.py` hunks format clean under 0.17.2).
- `uv run pytest packages/maistro-core/tests/security/test_unenforced_controls_wire_2315.py
  packages/maistro-core/tests/test_security_unenforced_park_2315.py
  packages/maistro-core/tests/tools/sandbox/test_server.py -x -q` — 43 passed.
- `uv run pytest packages/maistro-server/tests/api/ -q` — 726 passed, 14 skipped.
- `uv run pytest packages/maistro-core/tests/tasks/ packages/maistro-core/tests/tools/
  packages/maistro-core/tests/auth/ -q` — 1524 passed, 22 skipped (queue/admission
  regression surface around the new acceptance-policy gate).
- Ledger gates with CI's exact arguments:
  `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` — 0 unclassified, ratchet OK;
  `scripts/check-reachability.py` and `scripts/check-reachability-dispositions.py`
  — OK (27 groups / 75 unreachable modules); `scripts/check-suite-inventory.py`
  — 21 suites match; `scripts/check-wiring-reads.py` — ledger matches.
- `uv run mypy --strict packages/maistro-core/src` (quality.yml's exact gate
  command) — no issues in 863 files.
- Repo integrity: `git cat-file -e` on base, HEAD and `HEAD^{tree}` all OK;
  every object in `base..HEAD` present (`git fsck` "missing tree" lines are
  outside this branch's range — prior round's empty-object preflight error
  does not reproduce).

## Acceptance mapping (why verdict is handoff-ready, not repair)

1. **Controls on the Workspace Agent path** — `guardrail` on the Agent tool
   invocation (`packages/maistro-core/src/maistro/agents/base.py`), `strike_recovery`
   read by `packages/maistro-server/src/maistro_server/api/strikes.py`,
   `task_policy` gating `TaskQueue.submit` before any claim/receipt/Run
   (`packages/maistro-core/src/maistro/tasks/queue.py`, wired through
   `Container.task_acceptance_policy` → `configure_task_queue`), `trust_boundary`
   grants gating every sandbox tool op
   (`packages/maistro-core/src/maistro/tools/sandbox/server.py`).
   `flag_response` stays parked — forced, mutation-verified contract conflict
   with shipped Sentinel containment (round 3 note and its test), recorded in
   `quality/reachability-dispositions.json`.
2. **Auth backends selected; demo-only quarantined** —
   `build_auth_providers` selects `JWTAuthProvider` (+ optional
   `CookieAuthProvider` BFF wrap) from configuration;
   `auth_demo_cookie` has no construction path, pinned by
   `test_demo_cookie_backend_is_never_selected`; `auth_static`/`auth_composite`
   parks carry rationale in the dispositions ledger.
3. **Dispositions pruned; gates green** — baseline lost `auth_cookie`,
   `auth_jwt`, `task_policy`, `trust_boundary`; both reachability gates pass
   locally with CI arguments.
4. **#1202 coordination** — no new content scanner; the sandbox wiring uses
   `trust_boundary` permission grants (access authority), and Sentinel keeps
   its own `check_permission` — two same-named functions on two unrelated
   authority planes (`security/sentinel/policy.py` vs
   `security/trust_boundary.py`; the name split is not documented in
   `sentinel/delegation.py`, which is about grant_ref vs grant_id).
