---
inventory-delta:
  packages/maistro-core/tests: +48
---
# 3134 independent checkout forge and tracker bindings

Forty-eight tests added under `packages/maistro-core/tests` for issue #3134
([M3 PI-5] Resolve VCS, forge and tracker independently for each Project,
ADR-121926-e83d): forty-four in the new
`projects/test_source_bindings.py`, four in
`builders/test_builder_pipeline.py`. Nothing was removed or moved between
suites, so there is no compensating change hidden in this number.

- `test_source_bindings.py` exercises the Project-side binding contract: legacy
  `host` hints migrate only through explicit mappings (pure, idempotent,
  identity-preserving); provider metadata renders canonical issue/review URLs
  for the GitHub, GitLab and Gitea families; and the acceptance matrix — two
  private instances with identical repo names, nested namespaces, custom base
  URLs, different trackers (forge-native / Jira / unbound) and local-only
  projects — resolves by instance identity or fails with a typed
  `RepoLinkUnresolved` gap. Rebinding never rewrites a captured snapshot,
  migration never mutates the persisted row, and resolution never touches
  membership or role state.
- `test_builder_pipeline.py` pins the Builders prompt contract: decompose and
  implement prompts carry URLs resolved from the bound provider instance, and
  unconfigured, unbound, local-only, ambiguous and tracker-less repositories
  render explicit typed-gap markers — the hardcoded `https://github.com/{repo}`
  prompt URLs are gone and nothing selects an ambient provider in their place.

Ledger note: three `pydantic-declarative-field` rows were pruned from
`quality/vulture-baseline.json` in the same change (`jira_bindings`,
`repo_bindings`, `site_url` on `projects/types.py`) — this change is their
first production consumer, so the "fixed debt must be pruned in the same PR"
half of the identity ratchet applies. No new debt was banked; the new
pydantic-dispatched validators carry `# noqa: V105` markers per the established
ClaimRule/`maistro_design` precedent.
