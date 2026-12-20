# ATTEMPT-RETRO — issue #3134 (resolve VCS, forge and tracker independently)

## What I tried
- Read dispatch evidence: issue #3134 body, ADR-121926-e83d (Proposed), SPEC-121926-eaae, provider-independence README; froze scope to the Project-side slice (#3135 VCS ops / #3136 forge conformance explicitly out).
- `packages/maistro-core/src/maistro/projects/types.py`: extended `RepoResourceBinding` with four independent role sections — `checkout` (VcsKind git/jj), `provider_instance` (explicit origin + namespace + immutable repository_id), `tracker` (forge-native | Jira-by-key), `review` (pull_request | merge_request) — plus cross-role model validation. Legacy `host` string preserved as hint.
- New `packages/maistro-core/src/maistro/projects/source_bindings.py`: `LEGACY_HOST_HINTS` explicit migration map (`migrate_legacy_host_binding` — pure, idempotent, fills only unset roles, never invents an origin), `FORGE_PROVIDER_SPECS` URL-shape metadata (github/gitlab/gitea families), `resolve_repo_links` with 14 typed `RepoLinkGapReason`s, `ProjectRepoLinkSource` (slug→binding, ambiguity = typed gap).
- `packages/maistro-core/src/maistro/builders/pipeline.py`: replaced hardcoded `https://github.com/{repo}` in decompose/implement prompt templates with `{issue_url}`/`{repository_url}` resolved through a `RepoLinkSource` protocol seam (`repo_link_source=` param); every unresolvable case renders an explicit `(link unavailable: <reason>; ...)` marker.
- Tests: `tests/projects/test_source_bindings.py` (44) + `tests/builders/test_builder_pipeline.py` (+4). Inventory note `docs/testing/inventory-notes/3134-independent-checkout-forge-tracker-bindings.md` (+42 node IDs, gate-verified).
- Gates run with CI-exact args: vulture, reachability, provenance capture/verify, suite inventory, ruff, mypy, diff-coverage (post-commit), scoped pytest.

## What worked
- All gates pass: vulture identity ratchet (1256→1253 after pruning 3 genuinely-fixed rows), reachability (1694 modules, 78 unreachable, no new), provenance re-derived via real `capture-baseline-provenance.py --mode capture` then `verify` OK, suite inventory OK (`--suite packages/maistro-core/tests`), ruff/mypy clean, 775+233+45+909 tests green.
- Wiring the new module through `builders/pipeline.py` satisfied the reachability ratchet with zero baseline growth.
- vulture `# noqa: V105` must sit on the **topmost decorator line** for decorated validators (`get_first_line_number` returns `decorators[0].lineno`) — verified empirically against vulture 2.16 API.
- 100% line coverage on `source_bindings.py` and `types.py` after adding the five degenerate-path tests.

## What didn't
- First `provider_instance` naming attempt: vulture's token-based usage scan made the two `SkillForge.forge` protocol-method ledger rows disappear (false fix). Avoided the ledger edit entirely by renaming the field to `provider_instance` (the issue's own wording) so no `forge` token is introduced.
- First vulture-baseline prune attempt used `json.dump` and reformatted the whole 1400-line ledger (merge hazard). Redone as a surgical 3-line deletion. To redo it I ran `git checkout HEAD -- quality/vulture-baseline.json` on my own just-made edit (recorded here for transparency; no prior-run work was touched).
- `check-suite-inventory.py --update` refuses on unrelated pre-existing collection failures (`maistro_ext_harness` / extension packages missing in this env); used `--suite packages/maistro-core/tests` scoping instead, which passes.

## What might work next
- #3135: consume `CheckoutBinding.vcs` (incl. `VcsKind.JUJUTSU`, marker removed then) behind the shared source-operation contract; the `V105`/`V107` markers on `review_url`/`JUJUTSU` name those consumers.
- #3136: forge adapters should render review URLs via `ResolvedRepoLinks.review_url` and compare against the exact published head per ADR-121926-e83d.
- If the `forge` token ever returns to `packages/*/src`, expect the two `core-public-api-surface` rows (`protocols/skills.py`, `skills/forge.py`) to resurface as new vulture debt — re-classify through a reviewed grant, don't re-mark.
