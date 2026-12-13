# Attempt retrospective — #2864 repair round (L2864, exact-debt-ledger focus)

## What I tried
- Ran the vulture gate with CI's exact argv; triaged its 66 new identities: all are
  declarative surface under existing policy rules (12 `pydantic-declarative-field`,
  54 `protocol-and-adapter-port`), none genuinely dead → no code deletions; the
  branch's candidate ledger already matched the scan exactly.
- Explained the 3 "no longer found" rows (`health_check`, `client_secret` ×2): commerce
  defines same-named members, making those names used repo-wide. Prune is correct.
- Registered the new package in every shipped-surface ledger its gates demand:
  `extensions/namespace-policy.json` + reference-gallery policy (`commerce` →
  product_private_namespaces); `quality/reachability-baseline.json` (16 identities);
  `quality/reachability-dispositions.json` (LIBRARY group `commerce-library-surface`);
  `docs/architecture/CONVERGENCE-MATRIX.md` (ownership+disposition rows, census 76);
  `quality/execution-lifecycles.json` (`commerce.types::OrderStatus` → DOMAIN);
  `quality/radon-baseline.json` (2 C-blocks); radon `DEFAULT_SCAN` + xenon roots
  + `XENON_BASELINE: 126`; `FIRST_PARTY_OWNERS["commerce"]`; interrogate floor 46.
- Security repair: `LuluClient._get_client` now borrows `maistro.http.get_shared_client`
  (guarded SSRF transport) instead of constructing a private `httpx.AsyncClient`.

## What worked
- After the edits: `check-extension-imports.py` (both policies), `check-reachability.py`,
  `check-reachability-dispositions.py`, `check-convergence-matrix.py`,
  `check-security-inventory.py`, `check-shipped-surface-truth.py --require-clean`,
  `check-dependency-namespaces.py` all exit 0; ruff clean; 88 commerce tests pass;
  298 previously-failing gate tests pass; CI mypy argv: "Success: no issues found in
  1216 source files"; suite inventory matches (88).

## What didn't
- The trusted-base gates still exit 1 by design (authorizations are read from the
  merge base f5bf1e6b — the two-merge rule): vulture 66 identities, reachability 16
  modules (+ the same 16 in `check-reachability-dispositions-provenance.py`), radon
  2 blocks (`LuluFulfillmentProvider.submit_order@11`, `preflight_cover@13`),
  execution-lifecycles `commerce.types::OrderStatus`. No branch-side change can clear
  them; `tests/test_check_execution_lifecycles.py::test_the_shipped_ledger_matches_the_shipped_code`
  fails for exactly this reason.

## What might work next
- Land ONE grant commit on develop amending `quality/ratchet-authorizations.json`:
  `vulture` += the 66 `path::message` identities (exact rows already sit in this
  branch's `quality/vulture-baseline.json` under `pydantic-declarative-field` and
  `protocol-and-adapter-port`); `reachability` += the 16 commerce module identities;
  `radon` += the two `<key>@<complexity>` keys above; `execution-lifecycles` +=
  `commerce.types::OrderStatus`. Each entry needs owner/issue/reason.
- Then merge this branch; every trusted-base gate goes green with zero tree changes.
- Consumer slice remains open per the DoD: wire commerce into hive-conductor
  (widget registration + governed actions) and the shell path for a finalized
  BookMaker artifact reaching a sandbox fulfillment order.
