# Attempt retrospective — #2864 CI-repair round 3 (L2864): debt eliminated at the source, exact-debt-ledger green in-branch

## What I tried
- Re-verified every claim from prior rounds first-hand: ran the exact-debt-ledger
  job's three CI-exact steps (RATCHET_BASE_REV=origin/develop) and found
  `check-ratchet-provenance.py` itself failing on 16 NEW commerce modules in the
  reachability + reachability-dispositions ratchets (prior rounds only reported
  vulture/radon/execution-lifecycles).
- Built the DoD shell path as a real production entry point instead of a grant:
  `packages/commerce/src/commerce/cli.py` (36 subcommands over the real
  composition root: session JSON stores implementing all four store ports,
  PreflightServiceImpl, provider registry, widgets), `__main__.py`,
  `[project.scripts] commerce = "commerce.cli:main"` (uv.lock unchanged).
- Registered `commerce.cli` (STATIC_ROOTS) + `commerce.__main__` (DYNAMIC_ROOTS)
  in `scripts/check-reachability.py` — the documented maistro_registry.cli /
  maistro_ext_harness precedent for a package's own console script.
- Made the hollow preflight honest: `PreflightServiceImpl.preflight_order` now
  validates real local PDFs (root-threaded containment) and refuses remote URLs
  with `ARTIFACT_NOT_LOCAL` (ERROR) instead of the old passed=True WARNING;
  added a generic handler for non-catalog formats (validate_page_count path).
- Wired SecretBackend into `LuluFulfillmentProvider` (explicit args > backend >
  env; lazy async resolution), added upload_artifact/list_print_jobs/wait_for_job/
  remote cost-quote, host format-store pricing, refactored `submit_order` (C11→B)
  and `preflight_cover` (C13→B).
- Consumed the retained API surface from the CLI (protocol/store/widget/client
  methods, ArtifactType members, ProductFormat fields, Money.from_dollars,
  spine_width_inches...), then pruned the eliminated rows: vulture −68 (54
  protocol-and-adapter-port + 12 pydantic-declarative-field + 2 core-public-api),
  radon −2 stale, reachability −16, dispositions −1 group. `--update`-style
  exactness verified by gate exit codes, not assumptions.

## What worked
- exact-debt-ledger is green in-branch: provenance=0, shipped-surface=0,
  vulture=0 (CI-exact argv + RATCHET_BASE_REV=origin/develop). radon=0,
  reachability=0, dispositions=0. No grant needed for any of them.
- Commerce suite 88→128 (all pass), ext-harness 273 pass, suite inventory ok,
  ruff check/format full-repo clean, mypy clean for new code (remaining notes
  are pre-existing maistro.* import-untyped patterns).
- The end-to-end shell path was proven with real PDFs: finalized artifact →
  attach → confirm → real preflight (PASS at correct bleed/wraparound sizes) →
  sandbox print job via stubbed HTTP client; honest refusals verified (remote
  URLs, unconfigured provider, path containment, odd page counts).
- Two latent defects found by the new tests and fixed: OrderRecord.to_dict
  dropped cents fields (pricing lost on round-trip);
  CommerceService.estimate_order_cost had no production caller.

## What didn't
- `check-execution-lifecycles.py` still exits 1 **by design**: exactly one
  identity — `commerce.types::OrderStatus` (banked DOMAIN in-branch) — is NEW
  vs the trusted base and `load_authorizations` reads grants at the base SHA
  (scripts/ratchet_provenance.py). No branch-side edit can authorize it; the
  vocabulary cannot be "fixed away" because it is the feature.
- The develop-side grant is therefore reduced from 66 vulture + 2 radon + 16
  reachability + 16 dispositions + 1 lifecycle rows to ONE lifecycle row.

## What might work next
- Land ONE grant commit on develop amending `quality/ratchet-authorizations.json`:
  `execution-lifecycles` += `commerce.types::OrderStatus` (owner/issue/reason).
  Every other ledger is now exact with zero commerce debt — after that grant,
  the trusted-base sweep is green with zero further tree changes.
- Optionally (consumer slice on epic #2860): wire commerce widgets into
  hive-conductor for server-side governed-action reauthorization; the widgets
  already ship required_permissions metadata.
EOF