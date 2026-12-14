# ATTEMPT-RETRO — #2890 decomposition lane (auto-2890-2890-decomposition)

## What I tried
- Read the dispatch context (`/home/dev/maistro/jobs/aed25be4f0eb4871a65df5c298fe5eca/dispatch-context.json`): issue #2890 body (4 scope bullets) + 22 comments. Prior attempt (job `21c1c1e5ae114bd28adb9314029e972e`) died on a provider 429 with `checks: []` — nothing to build on; started fresh.
- Synced the moved develop base first: branch was 2 behind origin/develop and fast-forwardable → `git merge --ff-only origin/develop` → `5fe850ae09` (the lane brief's develop base; brought in the sibling `epic-2888-slices.md`/`.json` via PR #2894). No conflicts possible (ff-only, clean tree).
- Verified every gap claim against this tree before writing: ADR-027 `status: Deferred` at `docs/adr/ADR-027-lightning-federation.md:6` with a conductor↔conductor-only `FriendHandshake` (`:95-105`, no user/maistro subject); in-process attenuation precedent at `packages/maistro-core/src/maistro/identity/lifecycle.py` (`Capability` Literal `:39`, `CapabilityToken` `:113`, `verify_capability_token` `:353`, unknown-token-is-revoked `:216-218`); ADR-068 (Accepted) "subset of that human's authority — never more" `:97`; ADR-084 `Proposed` `:6`; ADR-024 (Accepted) BIP-322 standard `:93` + scoped federation trust VCs `:85`; ADR-023 (Accepted) mobile-wallet BIP-322 signing `:85` + cold admin key `:88`; grep for `bip322|BIP-322|BIP322` over `packages/**/*.py` → zero hits; `_PATHS` at `_crypto.py:50-58` has no Lightning path (comes from #2888 slice 2).
- Wrote `docs/planning/epic-2890-slices.md` (6 slices, dependency order, per-slice scope + acceptance criteria, verified-state section, cross-epic dependency and reconciliation notes) and `docs/planning/epic-2890-slices.json` (6 items, exact `{slug,title,p}` schema, P0×3/P1×2/P2×1).
- Validated: JSON schema assertion (6 items, exact keys, kebab slugs, P0-P3, unique slugs) → OK; `uv run python scripts/check-doc-links.py` → 0 broken relative links (4020 files); `uv run ruff check .` → All checks passed; `uv run ruff format --check .` → 8016 files already formatted; `uv run python scripts/check-backlog-consistency.py` → OK (167 items).

## What worked
- Evidence-first decomposition: every gap claim in the MD is a verified file:line (e.g. ADR-027's handshake genuinely names no user subject; no BIP-322 code exists; the in-process fail-closed revocation rule at `lifecycle.py:216-218` is the attenuation precedent the epic cites).
- `--ff-only` develop sync aligned the branch with the sibling #2888 decomposition, so cross-epic dependencies (slices 1/2/5/6 of #2888) reference docs that actually exist in the tree.
- Scope stayed exact: `git status` shows only the two new planning docs.

## What didn't
- Nothing blocking. The prior lane's three failures were provider 429s, not approach failures; no repeat needed.
- Note for consumers of this JSON: `ruff format` wants trailing commas in `.json` (invalid JSON) — same pre-existing behavior as the sibling `epic-2888-slices.json`; ruff passed because the gate doesn't reformat JSON.

## What might work next
- Supervisor validates `docs/planning/epic-2890-slices.json` and seeds the 6 slices into the backlog; owner reviews the PR.
- Slice seeds should encode the cross-epic blockers: `obo-delegation-decision-adr` after #2888 slice 1; `bip322-message-sign-verify` after #2888 slice 2 (paths only, no node needed — BIP-322 simple signatures verify offline); `user-to-maistro-delegation-chain` after `bip322-message-sign-verify`; `obo-handshake-peer-verification` after #2888 slice 6 + the chain slice; `grant-coupling-scope-consistency` parallel to the handshake slice; `obo-signet-adversarial-certification` last.
