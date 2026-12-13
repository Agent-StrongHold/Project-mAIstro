# Attempt retrospective — combined lane scratch (pre-merge resolution)

This file is per-lane scratch history. Two lanes' retros were combined when this
branch merged the develop base 48254f8d248fa (M3-E cohort #2867/#2869). The
current attempt's own retro is appended below by the active lane at the end of
its run.

## Lane L2864 (this branch: commerce package, issue #2864, PR #2871)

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
- Trusted-base gates exit 1 by design (authorizations read from the merge base —
  the two-merge rule): vulture 66 identities, reachability 16 modules, radon 2
  blocks, execution-lifecycles `commerce.types::OrderStatus`. Requires a grant
  commit on develop first; no branch-side change can clear them.

## Develop-side lane (M3-E cohort #2867/#2869, merged in via 48254f8d24)

- Salvaged a mid-merge state (MERGE_HEAD 78980f73d2 = origin/develop ancestor,
  staged auto-merges intact): resolved the single conflicted file
  (`ATTEMPT-RETRO.md`, per-lane scratch) and committed the merge as 09ff216ab1.
- `packages/hive-conductor/backend/tests/test_design_packs_route.py`: updated the
  shipped-packs pin to the twelve shipped packs (M3-E cohort #2867), and
  `test_canvas_is_a_binding_not_a_pack` asserts the cohort's canvas shape
  (only social_media_workshop binds canvas).
- `packages/maistro-design/src/maistro_design/packs/artifacts.py`: real shell
  defect — `payload_model()` documented "or `None`" but raised KeyError for a
  declared kind with no registered schema (caught only ValueError), making
  `parse_pack_artifact`'s step-3 PackArtifactError fail-closed unreachable for
  the three new kinds. Fixed: `except (ValueError, KeyError)`.
- `packages/maistro-design/tests/test_packs.py`: two new named pins —
  `test_m3e_workshop_backends_match_the_issue_contract` and
  `test_m3e_payload_kinds_are_named_and_fail_closed` (schema-less kinds fail
  closed; the workshop's operations_plan reuses the registered OperationsPlan
  schema and validates a real emission).
- New inventory notes `docs/testing/inventory-notes/2867-m3e-cohort-contract-pin.md`
  and `2867-m3e-workshop-packs.md` recorded via `check-suite-inventory.py --update`.
- Full hive backend suite on the committed head: 5424 passed, 125 skipped,
  0 failed; full maistro-design suite: 782 passed, 1 skipped.
