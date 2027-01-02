# maistro-engine

## Purpose

Shared Python runtime and monorepo substrate for AI agent platforms: orchestrator, agents, memory, security, skills, tools, and related packages. **v1.0 ships Workspaces** (`packages/hive-conductor`) alongside the library; Stronghold and Canvas book-maker are downstream. See [README.md](README.md), [ROADMAP.md](ROADMAP.md), [BACKLOG.md](BACKLOG.md), and [docs/adr/](docs/adr/) for governance and ADRs.

## Stack

- Python **3.12+** (strict typing with mypy)
- **uv** workspace — root meta-package `maistro-workspace`; code in `packages/*`
- **FastAPI**, **SQLAlchemy** (async) + **asyncpg**, **Alembic**, **LiteLLM**, **structlog**
- Packages: `maistro-core`, `maistro-server`, `maistro-turing`, `maistro-canvas`, `maistro-bootstrap`, `maistro-registry`, `maistro-evolve`, `maistro-rsi`, `maistro-design`, `maistro-ext-sdk`, `maistro-ext-harness`; reference app `packages/hive-conductor`

## Build and test commands

| Step | Command |
|------|---------|
| Install deps | `uv sync` |
| Run tests | `uv run pytest` |
| Lint / format | `uv run ruff check .` and `uv run ruff format .` |
| Typecheck | `uv run mypy packages/maistro-core/src packages/maistro-server/src packages/maistro-turing/src packages/maistro-canvas/src packages/maistro-bootstrap/src packages/maistro-registry/src packages/maistro-evolve/src packages/maistro-rsi/src packages/maistro-design/src packages/maistro-ext-sdk/src packages/maistro-ext-harness/src` |
| Expected dirs | `./scripts/verify-monorepo-layout.sh` |
| DB migrations | `uv run alembic upgrade head` (requires Postgres) |
| Local stack | `docker compose up -d` (Postgres + LiteLLM + Langfuse per README) |

## Architecture pointers

- **Canonical library:** `packages/maistro-core/src/maistro/` — agents, memory, classifier, router, builders, protocols, types, agent spec/recipes/spawner, etc.
- **HTTP API:** `packages/maistro-server/src/maistro_server/` — FastAPI app (thin wrapper over core). Prefer `from maistro_server...` in tests and tooling; do not reintroduce a second `maistro.main` at repo root.
- **ADR/spec registry CLI:** `packages/maistro-registry/src/maistro_registry/` — `maistro-registry` console script.
- **Legacy snapshots:** the former `code-worth-implementing-from-*` and `legacy-maistro-site/` trees (once under `potential-dead-code/`) were **removed** per [`docs/specs/SPEC-178`](docs/specs/SPEC-178-legacy-snapshot-retention.md) — their behavior ships under `packages/` (graph execution per [`SPEC-177`](docs/specs/SPEC-177-hyperagent-graph-execution.md)) or lives in the sibling repos; git history retains provenance. New Python work belongs under `packages/*/src/`.
- **Canvas:** `packages/maistro-canvas/src/maistro_canvas/`
- **Turing extensions:** `packages/maistro-turing/src/maistro_turing/`
- **ADRs:** `docs/adr/` — start at [docs/README.md](docs/README.md)
- **v1.0 release contract:** [ROADMAP.md](ROADMAP.md) (Workspaces product, M1 convergence, blockers)
- **Item backlog:** [BACKLOG.md](BACKLOG.md) — CI-checked; run `uv run python scripts/check-backlog-consistency.py` after edits
- **Workspace cutover:** [docs/architecture/WORKSPACE-CUTOVER-PLAN.md](docs/architecture/WORKSPACE-CUTOVER-PLAN.md)
- **Project context:** [CLAUDE.md](CLAUDE.md)

## PR conventions

- Prefer focused PRs per package or concern; keep cross-package changes explainable in the PR description.
- Run `uv run pytest` and ruff before pushing when you touch Python.
- Link ADR updates when behavior or public contracts change.

## Quality ratchets and grants

The repo gates on per-identity ledgers in `quality/*.json` (vulture, radon,
promotion surface, reachability, direct effects). **Suite inventory is separate:**
`scripts/check-suite-inventory.py` records per-suite test counts in
`docs/testing/inventory/baseline.json`, with per-change deltas in
`docs/testing/inventory-notes/` — not node identities, and not the grant workflow
below. See [docs/quality-gates.md](docs/quality-gates.md). Two rules account for
most blocked PRs:

- **A floor raise takes two merges.** `ratchet_provenance.load_authorizations`
  reads `quality/ratchet-authorizations.json` **from the merge base**, not from
  your branch, so a grant never authorizes the change that introduces it. Land
  the grant first, then the change. The gates say so when they fail
  ("candidate baseline edits cannot approve them") — believe them rather than
  re-running.
- **Banking is not authorizing.** Most ratchets check twice: your ledger must
  match the scan *and* the new debt must be authorized from the base. A clean
  candidate ledger with no grant still fails.

Run a gate with **CI's exact arguments** — `grep` the workflow. The vulture
scan is `packages/*/src --min-confidence 60 --exclude '*/third_party/*'`; its
defaults (`packages`, `tests`) bank rows the blocking job can never see.

**`quality/*.json` merge cleanly while losing rows.** Two branches append, git
auto-resolves to one side, nothing conflicts and nothing asks. After any merge
or `git checkout <ref> -- quality/...`, diff row counts against `origin/develop`
before trusting it; compare with `git diff --numstat origin/develop -- quality/`
(`git checkout` updates both index and worktree, so a bare `git diff --numstat`
can print nothing even when rows were replaced). `vulture-baseline.json` is a
**multiset** — it carries intentional
duplicates, so never pass its lists through `set()`.

## Verification definition of done

Apply these obligations to human and agent changes through the existing
governed CI/RSI paths; a checklist is not a substitute for execution evidence.

- **Test integrity:** new executable tests belong to a declared suite and run
  in an applicable CI profile. Reconcile test inventory deltas, preserve
  protected node identities, and show the regression fails before the fix.
  Do not claim discovery or execution completeness until #2537 is proven.
- **Mutation integrity:** preserve the trusted-base provenance guard and
  per-source ratchet (#330). Missing measurements, skipped targets, tool errors
  and unexplained critical survivors are not evidence. Seed floors only from
  reviewed measured artifacts; a candidate cannot authorize its own baseline.
  Do not lower existing configured thresholds.
- **Replay integrity:** use canonical Run/NodeRun/Attempt and immutable
  versioned golden oracles (#463/#62). Prove supported recovery across process
  restart and version boundaries with real durable state, effect identity,
  authorization and explicit uncertain outcomes. Do not claim a dimension
  marked not-characterized as proven.
- **Architectural integrity:** use the ADR -> spec -> AC -> passing test ->
  reachable production path chain (#164/#165/#166), and applicable shared
  adapter conformance (#965). A marker or source reference alone is not proof.
- **Evidence integrity:** bind evidence to the exact candidate and applicable
  profile, distinguish skipped/unsupported/unmeasured from passing, preserve
  independent negative controls and base-authorized exceptions.

## Verifying your own work

- **Confirm the push landed.** `git add -A && git commit … && git push` skips the
  push when `commit` exits non-zero — which it does after a conflict-free
  `git merge`, because the merge already committed. Compare
  `git rev-parse HEAD` with `git rev-parse origin/<branch>` afterwards.
- **A missing module and a real violation both exit 1.** A fresh `git worktree`
  venv has base deps only; run `uv sync --locked --extra dev` before trusting a
  gate's exit code, and read its output rather than its status.
- **Show a new test fails against the regression it names.** A test can pass for
  the wrong reason — a fixture that pins the value under test, or a bound that
  encodes the current machine's speed. Assert structure over wall-clock timing
  where the code allows it, and check the degenerate paths, not just the happy
  one.
- **CI failures are often not yours.** Runner shutdowns, and tests that assert a
  transient UI state or a latency bound, fail on PRs that cannot have caused
  them. Read the log before changing code.

## Security and secrets

- Never commit `.env`, API keys, or credentials. Root `.gitignore` already ignores `.env` and `.env.local`.
- Prefer env vars and documented placeholders in `mcp.json` / deployment config.

## What not to edit

- Generated / build output: `dist/`, `build/`, `__pycache__/`, `*.egg-info`
- Remote-synced Cursor rules under `.cursor/rules/imported/` (managed by Cursor, not hand-edited)

## Install and scaffolding

- **Feature slices / Copier commands:** [docs/install/resolver-matrix.md](docs/install/resolver-matrix.md). Run `uv sync --extra bootstrap` then `uv run maistro-install` (interactive TUI or `--answers-file`). JSON plan: `--json`; compose build (no `up`): `--no-dry-run --apply` when answers set `stack_bringup: root_full`. See [SPEC-180](docs/specs/SPEC-180-maistro-install-bootstrap.md).

## Subagent context

Subagents start with a **clean context**. Put durable notes under [`.cursor/context/`](.cursor/context/) and **paste paths or excerpts into Task prompts** when delegating. See [.cursor/context/README.md](.cursor/context/README.md).

## Learned User Preferences

- Recorded owner decisions: [docs/architecture/OWNER-DECISIONS.md](docs/architecture/OWNER-DECISIONS.md).

- Treat all engineering changes, defaults, and PRs as production public-release work rather than homelab workarounds or personal gateway wiring.
- Prefer dynamic model discovery from configured gateways/providers over hardcoded or static model lists.
- Verify Workspaces/UI changes against the real browser UI backed by a full stack (reachable Postgres + engine), not only pytest or a degraded host-only backend.
- Sequence release work as v1.0 = Workspaces/Workshop UI (`M3`) + trustworthy execution spine and single governed model egress (`M1`) + the persistent Agent, its memory and the M2 security work it depends on (owner decision 2026-12-29, [OWNER-DECISIONS.md](docs/architecture/OWNER-DECISIONS.md)), v1.1 = the rest of the M2 security cage (Warden/Sentinel) and builders, and v1.2 = deferred tracks (Factory, External HITL, Lightning/Wallets, Evolution).
- Preserve the `M`-series GitHub milestone structure (`M1`/`M3` for v1.0, `M2` for v1.1 except the Agent-dependent security work pulled into v1.0, and `v1.2 — Deferred` for deferred work).
- Use date-based hash IDs (`ADR-MMDDYY-XXXX` / `SPEC-MMDDYY-XXXX` per `ADR-062026-9b30`) for all new ADRs and specs; never use sequential `ADR-NNN` or `SPEC-NNN` numbering.
- Model Workshop's outer shell as a clean Chrome-style top tab strip with no global left nav bar (individual surfaces may opt into an internal sidebar), keeping `Know`, `Do`, `Write`, `Make`, and `Build` as user-deletable, editable starter tab templates on top of composable custom tabs.
- Keep Workshop domain-neutral by default: treat PM Fleet (Jira/Confluence/Airtable) and Sorrel as single-persona scenarios rather than hardcoded default UI, and expose connectors and grouped Template Packs (e.g., Socials, Artist, Engineering, PM, Shop) as opt-in Library addons disabled until installed.
- Follow the shared Workshop UX grammar: always-present Agent bar with live context-weight transparency, consistent `You`/`Agent`/`Gate`/`System` actor attribution, visually distinct dashed reversible agent proposals, "Pin and Agent fills empty slots" with reasons plus `Pin`/`Not this` controls, tabs-first pages with optional zoomable `Canvas | Tabs` overview mode, and zero overlap or overflow across wide desktop, laptop, tablet, and phone viewports.
- Treat shared UI concept art and HTML mockups as exploratory reference rather than locking in a visual direction until explicitly approved.
- Follow specs with acceptance criteria and real behavioral tests (never smoke or tautology tests that pass when controls are weakened), targeting at least 95% coverage on new spec modules and pushing mutation-testing kill rates on critical modules as close to 100% of killable mutants as possible.

## Learned Workspace Facts

- Root `docker-compose.yml` exposes Postgres on `127.0.0.1:5433` on the host while container `.env` uses `postgres:5432`; running `hive-conductor` directly on the host with `DATABASE_URL` pointing at `postgres:5432` leaves `/health` and auth working via SQLite (`~/.conductor`) while `GET /v1/workspaces` fails with HTTP 500 (`EmbeddedRuntimeUnavailable`) because canonical workspaces require the embedded `maistro-core` Container backed by reachable Postgres.
- In `hive-conductor` backend running directly on the host (outside Compose derivation), gateway model discovery (`GET /v1/settings/models`) and chat completion read `LITELLM_API_BASE` (fallback `LITELLM_PROXY_URL`) and `LITELLM_API_KEY` (fallback `LITELLM_PROXY_KEY`), not `LITELLM_BASE_URL`.
- `hive-conductor` first-run setup stores accounts in `~/.conductor` (override with `CONDUCTOR_DATA_DIR` to isolate local previews without touching real user state) with strict role separation: admin accounts (default `maistro-admin`) are intentionally blocked (HTTP 403) from Chat and reserved for Credentials, Providers, and Settings; use a daily user account (default `maistro-user`) for Chat and Workspace UI flows.
- `README.md` is gated by `scripts/check-release-consistency.py` (requires `<!-- release-status:begin -->` / `<!-- release-status:end -->`), `scripts/check-retired-guidance.py`, `scripts/check-shipped-surface-truth.py` (`quality/shipped-surface-truth.json`), `tests/test_branch_policy.py`, and `tests/test_installer_entrypoints.py`.
- Avoid running concurrent `npm` install/build commands in `packages/hive-conductor/frontend`; serialize frontend `npm ci` / `npm run build` runs to prevent corrupting `node_modules`.
- When `hive-conductor` backend routes or request/response schemas change, regenerate `packages/hive-conductor/frontend/src/api/types.gen.ts` with `uv run python scripts/dump-hive-openapi.py` and `npm --prefix packages/hive-conductor/frontend run gen:api`.
- After adding or removing production Python modules or touching baseline derivation inputs, re-derive provenance ledgers (`quality/reachability-baseline.json`, `quality/model-egress.json`, `quality/stale-baseline-inventory.json`) via `uv run python scripts/capture-baseline-provenance.py --mode capture` instead of hand-editing `_generated_from` or digest pins.
- New ADRs and specs require updating `docs/adr/ADR-INDEX.md` (`scripts/check-adr-index.py`) and passing `maistro_registry.cli validate` and `lint .`.
- Running `hive-conductor` directly on the host over local HTTP requires `SESSION_COOKIE_SECURE=false`, `ALLOW_INSECURE_TRANSPORT=true`, `MAISTRO_AGENTS_DIR` pointing at the agents directory, `packages/maistro-design/src` on `PYTHONPATH` (when `uv sync --extra dev` omits `maistro-design`), and PostgreSQL 17+ with the `pgvector` extension for Alembic migrations; once built, `backend/main.py` serves `packages/hive-conductor/frontend/dist` directly on the same port.
- In Playwright browser checks against `hive-conductor`, do not wait for `networkidle` because the SPA polls `GET /v1/profile` every 2 seconds and prevents `networkidle` from settling.
- Mutation testing (`.github/workflows/mutation.yml` via `scripts/mutation_pr_gate.py` and `.github/workflows/mutation-nightly.yml` via `scripts/mutation_packet.py`) governs files in `quality/mutation-critical-files.json` (monotonic growth) using `cosmic-ray` plus the custom `maistro/ReplaceStringWithEmpty` operator on `develop`; `scripts/mutation_targets.py` maps each source file to narrow mirror or stem-subdirectory tests, and `cosmic-ray`'s local distributor mutates files in place sequentially, so never run concurrent sweeps against the same source file.
- Adding HTTP routes or outbound HTTP calls in `hive-conductor` requires classifying routes in `quality/shipped-surface-truth.json` (`scripts/check-shipped-surface-truth.py`) and updating the `SECURITY.md` outbound HTTP census (`scripts/check-security-inventory.py`); `scripts/check-closure-targets.py` rejects `Closes #N` in PR bodies when issue closure criteria are unmet (use `Refs #N` instead).
