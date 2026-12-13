## What I tried
- Salvaged the inherited mid-merge state (merge of develop base 78980f73d2, conflict on ATTEMPT-RETRO.md): backed both sides up to `../incoming-2864-*.patch`, resolved with a combined document, committed merge e92ee810fc.
- Fixed repo-gate failures prior attempts never ran: 41 ruff errors + 15 unformatted files in `packages/commerce` (auto-fixes + hand fixes: F841, RUF059, B007), all green now.
- Fixed the canonical-env defect: `uv sync --locked --extra dev` did not install the member, so `uv run pytest packages/commerce/tests` died with `ModuleNotFoundError: No module named 'commerce'`. Added `commerce` to the root dev extra + `[tool.uv.sources]` (same pattern as maistro-ext-harness #974), `uv lock`/`uv sync`. Tests now collect and pass: 88.
- Removed genuinely dead code: `validate_order_status_transition` (exact duplicate of `OrderRecord.can_transition_to`, which carries full-table tests), its `TestValidateOrderStatusTransition` (−3), unused `SAFETY_MARGIN_IN`/`GUTTER_MARGIN_IN`.
- Wired `validate_shipping_address` into `LuluFulfillmentProvider.submit_order` — honest refusal with the error list before any provider call (+2 tests: refusal needs no credentials; valid address then fails with the documented credential RuntimeError). Exported the 4 unreferenced domain errors (`FulfillmentProviderError`, `ArtifactNotFoundError`, `InvalidArtifactError`, `CostEstimationError`) in `__init__.__all__`.
- Fixed `PreflightServiceImpl.__init__` missing `-> None` (strict mypy); mypy on commerce now shows only the 2 pre-existing `maistro.types.errors` py.typed errors (maistro-core ships no py.typed — repo-wide, documented in-file).
- Vulture ledger (CI-repair authorization): ran `--update` with CI argv — banked 66 reviewed commerce identities (12 pydantic-declarative-field, 54 protocol-and-adapter-port) in canonical `path::message` format, pruned 5 stale rows (health_check, 2× client_secret, 2 broken-format commerce rows), emptied `commerce-unused-function` with an updated rationale.
- Suite inventory: added `packages/commerce/tests` RECIPES row + SUITE-INVENTORY.md table row + baseline row (0) + note `docs/testing/inventory-notes/auto-2864-commerce-package-order-fulfillmentprovider.md` with `inventory-delta: packages/commerce/tests: +88`.

## What worked
- `uv run ruff check .` / `ruff format --check .`: exit 0 (7999+ files).
- `uv run pytest packages/commerce/tests -q`: 88 passed in the canonical env.
- `uv run python scripts/check-suite-inventory.py`: ok, 22 suites, 41352 unique node IDs.
- CI-argv mypy (10 packages): "Success: no issues found in 1216 source files"; radon, promotion-surface, reachability-dispositions, shipped-surface-truth --require-clean, test-duplicates, verify-monorepo-layout.sh: all exit 0.

## What didn't
- `check-vulture-baseline.py` (CI argv) still exits 1: "New Vulture debt is not authorized by the trusted base... land a reviewed grant first." Authorizations are read from the merge base 78980f73d2 (`ratchet_provenance.load_authorizations`), so no branch-side edit can pass it; candidate bookkeeping is complete and exact.
- `check-ratchet-provenance.py` (and the reachability sub-gate) exits 1: 16 commerce modules are built-but-never-wired ("current unreachable module missing from candidate baseline" / not authorized from base). Same two-merge grant class; reachability-baseline.json edits were NOT authorized for this lane (brief authorizes only vulture-baseline).
- Earlier "reach-exit=0" in this session was a pipe artifact (`$?` measured `tail`); corrected to direct exit-code measurement.

## What might work next
- Land the vulture grant in develop first (66 identities, exact rows in quality/vulture-baseline.json on this branch), then merge this branch; same for the 16 reachability module dispositions. Both grants are mechanical copies of this branch's candidate rows.
- Wire commerce into hive-conductor (widget registration + governed actions) and a shell path for the DoD ("finalized BookMaker artifact → preflight → sandbox fulfillment order from the shell") — this also makes most banked identities genuinely reachable and lets them leave the ledgers.
- Add `py.typed` to maistro-core (separate issue) to clear the 2 commerce mypy errors.
