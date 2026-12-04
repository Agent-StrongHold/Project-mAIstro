---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 18: verify-round repair + develop-tip sync at merge head `f4196fc25`

No test added, no production edit, zero suite delta. This round (a) repairs the
one deterministic failure the previous verify round hit, (b) merges the
declared develop base `13dd8e660` into the branch and resolves the conflict,
and (c) re-certifies the full battery at the merged head.

## The check-5 failure, and its repair

The verify driver's `scripts/check-suite-inventory.py --suite
packages/hive-conductor/backend/tests` failed **at parse time**, before any
collection: the round-17 note recorded its delta as a nested YAML structure
(`suites: [- path/before/after/reason]`), while `parse_delta` only accepts
flat `<suite>: <±count>` lines — "cannot read \`suites:\` as \`<suite>:
<±count>\`". A delta the gate cannot parse would silently become zero, so it
raises instead. Repair: rewrote the front matter to the canonical flat form
(`packages/maistro-core/tests: +3`), keeping the factual delta and moving the
before/after rationale into prose. The +3 was re-verified against commit
`d8b98a74`'s actual diff — exactly 3 new test functions in
`test_microvm_sandbox.py`, no other suite moved — before being trusted.

## Develop-tip sync (PR #2590 was flagged CONFLICTING)

`origin/develop` was exactly one commit ahead: `13dd8e660` (#2664 — release
soak evidence records every resource floor, #75). Merge base `2f462f5ce`.
Overlap analysis: the branch modified nothing under `scripts/` or `tests/`
since the base, so develop's soak-driver rework lands as-is; the only
textual conflict was `CHANGELOG.md`'s `### Security` section, where both
sides added entries (branch: cross-spawn advisory closure; develop: #75 soak
floors). Union resolution keeps both entries verbatim. `quality/` was
untouched by the merge; `git diff --numstat origin/develop -- quality/`
shows only this branch's own reviewed ledger deltas (reachability pruning,
vulture 1208→1201, ac-state banking), no rows silently dropped.

## Full battery at head `f4196fc25` (develop base `13dd8e660`)

- `uv run python scripts/check-suite-inventory.py` (CI exact args, full run)
  → ok 21/21 suites, 39309 unique identities, 0 duplicates, RC=0. The 13 new
  identities are exactly the two #75 notes' recorded deltas (+12, +1) — the
  incoming notes arrived in the correct flat form.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` (CI exact args) → RC=0,
  1208 reviewed → 1201 findings, base correctly re-resolved to `13dd8e660`.
- `uv run ruff check .` → exit 0; `uv run ruff format --check .` → 7691
  files formatted.
- Lane pytest: core security/sandbox + server-API battery (13 files) →
  **289 passed**; hive engine/atomicity/task-policy battery → **79 passed**;
  incoming soak battery `tests/test_soak_compose_pressure.py` → **40 passed**.
- `scripts/check-reachability.py` → exit 0 (1562 modules, 75 unreachable);
  `check-reachability-dispositions.py` → 28 groups OK;
  `check-convergence-matrix.py` → 52 subsystems OK;
  `check-backlog-consistency.py` → 167 items OK;
  `check-doc-links.py` → 0 broken relative links.

## Acceptance re-check against reachable behavior (not prior claims)

- Controls on the Workspace Agent path: `ToolGuardrail` instantiated per
  strategy execution in `agents/base.py` (block-before-dispatch); `task_policy`
  consulted by `TaskQueue.submit` (`tasks/queue.py`) with denials supplied by
  configuration at Container composition (`apply_configured_denials`);
  `StrikeRecoveryService` read by the mounted `/v1/admin/strikes/*` router;
  `trust_boundary` grants enforced on `MicroVMSandbox.exec` (factory-minted
  grant, `check_permission` before launch) and in the MCP sandbox server.
- Auth: `build_auth_providers` selects `JWTAuthProvider` from settings and
  wraps the cookie backend; no `src` construction path for
  `DemoCookieAuthProvider`/`StaticKeyAuthProvider` (grep clean), pinned by
  `test_demo_cookie_backend_is_never_selected`; both RETIREd with named
  successors in `security-legacy-auth-backends`.
- Dispositions/reachability: gates green above; group rationale names the
  enforcement surfaces and the #29 owner ruling on the MCP catalog seed.
- #1202 coordination: no scanner module added by this branch; trust_boundary
  contributes permission checks through the single grant factory, not a
  second content scanner.

Residual risks: CI has not run on `f4196fc25` itself (no-push lane); the
changed files are docs-only plus the merge, and every gate that reads them
was executed locally with CI's exact arguments. The MCP sandbox server path
remains unseeded in the filesystem-local catalog pending #29's owner ruling —
recorded as such in the disposition rationale.
