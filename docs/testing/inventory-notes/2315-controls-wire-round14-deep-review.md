---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 14: adversarial deep review at merge head `6ad54ed7d3dc`

No test added, no production edit, zero suite delta. This round re-examines
the prior review findings against reachable behavior at the exact head and
closes the two UNVERIFIED gates the earlier rounds could not reach.

## Acceptance-state gate measured locally (was UNVERIFIED)

With a scratch Postgres (same DSN shape CI's `quality-acceptance` service
uses): `uv run alembic upgrade head`, then `scripts/check-ac-state.py
--run-tests --ratchet --mandate ebd1fe32bebd` (PR `base.sha`, confirmed via
API) → exit 0. Every mandate OK. The conservative local policy first failed
on one unbanked improvement — `design_coverage` measured 45.4467 against the
45.122 floor banked at `b2ba2280d`; the delta is this branch's own round-11
commit `8b74525e4`. Banked per the gate's own instruction
(`--run-tests --ratchet --bank`): only
`quality/ac-state-notes/auto-2315-2315-wire-security-unenforced-controls-onto-the.json`
changed, and only upward (design_coverage folds by maximum, so the floor got
stricter, not looser). Re-run with the mandate: exit 0. CI's own log for the
`Quality / Acceptance state` job at this head shows the same unbanked
finding and declines to fail at PR time (merge-group slack rule); the bank
pre-empts the run entitled to demand it.

## Reachability/disposition/vulture gates with CI's exact arguments

- `uv run python scripts/check-reachability.py` → exit 0 (1560 production
  modules, 75 unreachable).
- `uv run python scripts/check-reachability-dispositions.py` → exit 0
  (28 groups disposition all 75; 29 CONNECT, 20 LIBRARY, 26 RETIRE).
- `check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` → exit 0 (1208 reviewed → 1202 findings,
  all baselined).

## Prior findings, re-adjudicated

1. *trust_boundary product reachability* — facts confirmed at this head:
   `maistro.tools.sandbox.server` has exactly one src importer
   (`maistro_server/main.py:883`, shutdown cleanup); no subprocess,
   entry-point, compose or MCP-catalog launch path exists
   (`mcp_defaults.platform_mcp_catalog` seeds only Atlassian Rovo;
   filesystem-local stays unseeded per task #29). So the grant enforcement
   (all five data ops checked at server.py:210/234/255/281/303;
   `sandbox_destroy` at :315 deliberately capability-reducing and
   grant-popping) cannot execute on any shipped path. The residual stands,
   but it is a *scope ruling*, not a repairable defect: the mechanism is
   real and fail-closed (expired-grant denial pinned by
   `test_expired_workspace_grant_denies_the_operation`), the ledger does
   not claim a product path
   (`test_trust_boundary_is_not_claimed_as_a_seeded_product_path`), and
   the issue boundary forbids inventing the Conduit/sidecar mount that
   #29 owns. Owner must either bless "mechanism shipped, entry point
   awaits #29" or direct RETIRE; no in-scope code change closes it.
2. *Live CI* — refreshed read-only at `6ad54ed7d3dc`: 76 SUCCESS,
   3 SKIPPED (service legs), 5 in progress, 0 failed at verification time.
   The five pending remain UNVERIFIED by the dispatch rule.
3. *Acceptance-state gate* — resolved above; green locally with the
   mandate, SUCCESS in CI.
4. *Double JWT verify in the rate-limit middleware + cookie-only BFF
   session cannot reach admin health diagnostics* — confirmed as
   documented (rate_limit.py:157 resolves through the same canonical
   resolver the route dependency re-runs; fail-closed, latency cost only).
   Non-blocking.

## Acceptance scorecard

- guardrail: on the Workspace Agent tool path (`agents/base.py:893-909`,
  one guardrail per strategy execution) — met.
- strike_recovery: production reader `api/strikes.py:68` over the
  Container-wired service — met.
- task_policy: admission gate in `TaskQueue.submit`
  (`tasks/queue.py:742,786-787`), denyable by configuration
  (`container.py:3053-3058` → `TASK_POLICY_DENIED_PAIRS`), wired in every
  backend shape (`main.py:752`, `engine.py:526`,
  `task_backend.py:155-186`) — met.
- trust_boundary: enforced inside the sandbox MCP server; product entry
  point awaits the #29 seed — residual above, owner ruling required.
- warden.flag_response: RETIRE with a conflict proof
  (`test_security_unenforced_park_2315.py`) — met via the issue's
  "(or retiring them)" clause.
- auth backends: OIDC selector live (`api/auth.py:230-278`), demo cookie
  unreachable (`test_demo_cookie_backend_is_never_selected`), static key
  RETIRE row — met.
- dispositions pruned + gates green: met (both reachability gates and
  vulture proven above).
- #1202 coordination: the branch adds no scanner module; tool-result
  scanning stays Sentinel/Warden — met.
