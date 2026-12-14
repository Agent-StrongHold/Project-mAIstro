# ATTEMPT-RETRO — L2863 CI-repair round (maistro_catalog shipped-surface registration) at 4589612aee

## What I tried
- Salvaged the mid-merge state inherited from 16d9a0b4c2: resolved the expected `ATTEMPT-RETRO.md` conflict from merging origin/develop c8580af36f by keeping this lane's retro (develop-side rows preserved in origin/develop history) → merge 6279aafc90; `git diff --numstat origin/develop -- quality/` empty (no ledger damage).
- Reproduced all 8 hosted-CI test failures locally — every one funnels to `maistro_catalog` missing from shipped-surface registrations (FIRST_PARTY_OWNERS, both namespace policies, radon DEFAULT_SCAN, xenon roots, interrogate floors, convergence matrix).
- Registered the namespace: `scripts/check-dependency-namespaces.py` FIRST_PARTY_OWNERS, `product_private_namespaces` in both `extensions/namespace-policy.json` and `extensions/reference-gallery/namespace-policy.json`, `scripts/check-radon-baseline.py` DEFAULT_SCAN, xenon run line + catalog interrogate floor in `quality.yml`.
- Refactored `cli.py` `main`'s C(15) if-chain into a dispatch table (docstrings added) so the widened radon scan banks zero new debt — grants read from the merge base, so banking was not an option.
- Added "Product catalog" ownership+disposition rows to `CONVERGENCE-MATRIX.md` (KEEP, ADR-035/ADR-031, `none` unreachable) with the census marker recomputed (53/75/31).
- Removed never-imported `maistro-core` + `pydantic-settings` runtime deps from `packages/maistro-catalog/pyproject.toml` (pip_audit_gate direct-dependency usage gate), re-resolved `uv.lock`.
- Updated `tests/fixtures/ci_quality_obligations.json` step digests for exactly the two deliberately-edited quality.yml steps (interrogate, xenon).

## What worked
- All gates re-run with CI's argv, exit 0: radon 124=124; vulture 1195=1195; xenon 124 blocks=baseline, 0 module/average (catalog contributes none); dependency-namespaces; extension imports (both policies); convergence matrix "53 subsystems classify all 1631 production modules"; reachability; suite inventory (22 suites, no delta — zero tests added); ratchet provenance; shipped-surface truth `--require-clean`; promotion surface; merge markers; doc links.
- Full root `tests/` tree: **7237 passed, 142 skipped, 0 failed** (952s); catalog suite 40/40; live CLI `templates/template/formats/format/widgets` all render; mypy catalog clean (5 files); ruff check+format clean (8015 files).
- Local pip-audit exit 0 ("0 known, all triaged in ALLOWED") + usage gate OK — proves the hosted Supply-chain failure is the logged registry outage, and surfaced the real branch-caused dep-justification failure that the outage had been masking.

## What didn't
- My first interrogate floor (-f 74) was wrong twice: the refactor's undocstringed handlers dropped coverage 74.0→69.5%; fixed by adding docstrings (75.6%) and flooring at the measured 75, not by lowering.
- A first "xenon count 0" was bogus — `uv run xenon` failed to spawn in the locked venv (CI installs it separately) and `grep -c` counted nothing; installed xenon and re-measured to 124.
- pip_audit_gate's dependency-usage check is invisible in hosted CI logs: the audit step exits first on the registry outage, so the gate step never runs — local audit success is the only way to see it.

## What might work next
- Hosted CI re-run on 4589612aee: only pip-audit should need a re-run (infra outage per its own log message); expect the rest green. docker-build/hive-e2e/wheel-imports remain locally unproven, as in all prior rounds.
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints; the "renders in the shell" UI-scope owner decision (#2860/#2862) stays open.
- When #2866's JSON workspace-pattern importer lands in-tree, the catalog's four patterns may need JSON exports alongside the YAML.
