# Issue #2315 — repair round 11: credential precedence closed, both parks decided (2026-12-02)

Starting head `e2de69002b1f` (verify round at `e2cff3b68` returned
NEEDS-DEEP-REPAIR with six findings). The reported queue blocker — PR #2590
CONFLICTING against the develop tip — is resolved by `1f92ed14a`, which merges
`origin/develop@9989b6de0` (maistro-factory machine contracts, #2634). That
merge is conflict-free: `git merge-tree --write-tree HEAD origin/develop`
returned a tree with exit 0, and the merge needed no resolution beyond git's
own. develop is now an ancestor of this branch.

Every finding below was reproduced before being fixed, and each fix has a test
that was **run against the pre-fix code to confirm it fails there** (command
and count recorded in
`docs/testing/inventory-notes/2315-controls-wire-round11-repair.md`).

## 1. The ambient session cookie shadowed a presented bearer (fixed)

`verify_api_key` gated on `request.headers.get("authorization")` and then ran
`build_auth_providers`' chain `[CookieAuthProvider, JWTAuthProvider]`.
`CookieAuthProvider.authenticate` ignores its `authorization` argument — it has
to, the BFF surface exists because JavaScript cannot read the token — so the
cookie answered for any request that merely *named* a header. Executed probe
(reproduced, then pinned): `POST` + `Bearer <alice jwt>` + carol's admin cookie,
no `X-Maistro-Request` → carol; `Bearer garbage` → carol, issuer never
consulted. Both halves of ADR-113026-c5ef's premise were false at once.

Fix, in `packages/maistro-server/src/maistro_server/api/auth.py`:

- `_authenticate_via_providers` suppresses providers whose `scheme` is in
  `AMBIENT_CREDENTIAL_SCHEMES` when the caller presented a bearer. A bearer is
  judged by the key index and then the issuer; if both refuse it, `401`.
- `_check_cookie_csrf` keys on `bearer_presented` (the parsed `HTTPBearer`'s
  answer) instead of header existence, so `Authorization: Basic …` no longer
  opens the gate — the cookie is still that request's effective credential.

`resolve_principal` (WS handshake, rate-limit bucketing) inherits both rules, so
the REST dependency and the non-REST resolvers cannot disagree. The BFF surface
is unchanged for a caller that names no bearer: the fix restricts when the
cookie backend may speak, it does not disable it.

Recorded as **AC-6** with a dated `## Amendment (2026-12-02)` section
(ADR-073's convention). A second `Implemented` history entry was tried and
rejected: ADR-097 requires `implemented:` to match the single Implemented
lifecycle entry, so `check-adr-index.py` fails on it.

## 2. The task-acceptance gate could not deny in a deployed process (fixed)

`deny_agent` had no production caller: `TaskQueue._enforce_acceptance_policy`
ran on every submit and could only ever return "allow". Added a configuration
surface, and the gate now says no in production:

- `Settings.task_policy_denied_pairs` (`TASK_POLICY_DENIED_PAIRS`,
  `["user:agent", …]`), validated by `validate_task_policy_denials`.
- `maistro.security.task_policy.parse_denied_pair` states the syntax once (split
  at the first colon, so an agent id may contain one), and
  `apply_configured_denials` installs the list — raising rather than dropping an
  unparsable entry, because a silently ignored denial reads as an enforced one.
- `create_container` calls it on the same policy instance the server hands its
  queue (`main.py`), and the hive engine's stub-path policy installs it too.

`check_budget` / `set_budget_limit` stay uncalled in src and stay banked in
`quality/vulture-baseline.json`: `TaskCreate` carries no token/cost/wall-clock
facts, so calling the check would be theater. The budget dimension is the
deadline work's; the finding this closes is the refusal path, and
`deny_agent`'s now-stale ledger row was pruned (1210 → 1204 reviewed
identities, gate exit 0).

## 3. `trust_boundary` — overclaim corrected, product path still an open decision (documented, not invented)

The verifier is right that the reachability ledger's "reachable" for
`maistro.security.trust_boundary` is an import edge: its one src caller is
`maistro.tools.sandbox.server`, whose only production import is
`maistro_server.main`'s shutdown cleanup, and `mcp_defaults` deliberately keeps
the filesystem sidecar unseeded (#29). Seeding it onto a shipped catalog is a
product decision this lane does not get to invent, and routing the grant through
the Agent tool path would put a second authorization authority beside the
container's own `_safe_path`/dangerous-command gates — prohibited.

What this round fixes is the claim. `test_security_unenforced_park_2315.py` no
longer sorts `trust_boundary` into a `_CONNECTED` set; the group rationale now
names `maistro.tools.sandbox.server`, says the sidecar is unseeded, and points at
#29, and `test_trust_boundary_is_not_claimed_as_a_seeded_product_path` pins that
wording so it cannot drift back. **Residual: acceptance criterion 1 is met for
guardrail, strike_recovery and task_policy, and met-as-mechanism-only for
trust_boundary. Closing that needs an owner decision on the catalog seed.**

## 4. The two open parks became recorded decisions (fixed)

- `warden.flag_response` → **RETIRE**. The conflict test that used to justify
  "parked until someone decides" is now the evidence for the decision: one
  Warden-flagged tool result run through both contracts yields mutually
  exclusive disclosures, and Sentinel's `post_call` audit row already discharges
  the notify-admin duty. `replaced_by` names both.
- `auth_static`, `auth_demo_cookie` → **RETIRE** in a new
  `security-legacy-auth-backends` group, naming the per-principal key index
  (#843) and `build_auth_providers` (#2315) as their successors. "Quarantined
  because nothing constructs it" is not the acceptance criterion; the issue's
  own alternative is retiring. `auth_composite` remains a CONNECT park with a
  named root.

No module is deleted: a RETIRE disposition is a decision, and deletion waits on
#35 behavioural parity.

## 5. Demo-mode policy identity (fixed)

`EngineService.task_acceptance_policy` returned a fresh
`InMemoryTaskAcceptancePolicy` per access — a denial written through one access
was invisible to the queue fed by the next. Memoized on the engine (same pattern
as `capabilities`) and now configured on creation. The pre-existing test compared
two *engines*, which is exactly why it passed against the bug; it asserts
two-access identity now, and a new test drives a denial through the property into
`LocalTaskBackend.submit`.

## 6. Ledger serialization noise (fixed)

`quality/reachability-dispositions.json` is rewritten with `ensure_ascii=True`,
restoring develop's `\u2014` escapes. `git diff --numstat origin/develop` for the
file is 17/12, entirely inside the two security groups; five unrelated groups are
byte-identical to develop again.

## Validation at this head

| Check | Result |
|---|---|
| `uv run ruff check .` / `ruff format --check .` | clean |
| `uv run pytest packages/maistro-core/tests` | 18292 passed, 1385 skipped, 7 xfailed |
| `uv run pytest packages/maistro-server/tests` | 815 passed, 18 skipped |
| `.venv/bin/python -m pytest packages/hive-conductor/backend/tests` | 4777 passed, 120 skipped |
| `uv run mypy` on the four changed src files | no issues |
| `check-reachability.py` | 1544 modules, 75 unreachable, exit 0 |
| `check-reachability-dispositions.py` | OK: 28 groups / 75 modules (29 CONNECT, 20 LIBRARY, 26 RETIRE) |
| `check-convergence-matrix.py` | OK: 52 subsystems classify all 1544 modules |
| `check-security-inventory.py` | OK: 65 cited paths, 23 rows match |
| `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0, 1210 → 1204, stale `deny_agent` row pruned |
| `check-wiring-reads.py` | 10 unread → 10 unread, matches |
| `check-suite-inventory.py --suite` core / server / hive | ok 19684 / 833 / 4897 (delta note verified by removing it: expected 826 vs collected 833) |
| `check-adr-index.py`, `check-adr-status-language.py`, `check-contract-markers*.py`, `check-ac-state.py`, `check-compliance.py`, `check-deployment-claims.py`, `check-credential-authority.py`, `check-backlog-consistency.py`, `check-doc-links.py`, `check-merge-markers.py`, `check-release-consistency.py`, `check-closure-targets.py` | all exit 0 |

**Not verified here:** GitHub CI at this head (no push from this lane), and the
one-shot `#1202` coordination claim — no duplicate content scanner appears in the
diff, but live coordination was not observable from the worktree.
