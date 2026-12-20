# ATTEMPT RETRO — lane L3022 (issue #3022, slice `public-catalog-support` of epic #939)

## What I tried
- Parsed `dispatch-context.json`; recovered the retired slice scope from git history
  (`git show 7e88b7380a:docs/planning/epic-939-slices.md`, slice 3, five ACs). Prior attempt
  (job fde97c12...) died on a groq 413/TPM error before any work — started fresh.
- Grounded the seam in current code: `CatalogService`/`InMemoryCatalogStore`
  (catalog_service.py), `catalog_json.py` (signed, snapshot-digested document format, reused
  verbatim), `policy.py` org layer, container wiring (`_wire_extension_health_store` posture),
  sqlite store conventions (sqlite_store.py/sqlite_health_store.py), `RegistryProvenance`
  derivation at resolution.py:1157.
- Implemented: new `extensions/public_catalog.py` (protocol + in-memory store +
  `PublicCatalogNotConfigured`), new `extensions/sqlite_catalog_store.py` (durable twin, both
  seams, append-only revisions, fail-closed re-parse/re-hash on read), `CatalogService` gains
  `publish_public_catalog`/`public_catalog` + opt-in-aware merged discovery (`_effective_pairs`,
  private seed wins), `OrgExtensionPolicy.public_catalog_opt_in` (+ audit summary), container
  wiring (`_wire_catalog_store`, `_public_catalog_opt_in` from the policy engine), server
  policy body/view/route, `__init__` exports, `_vulture_whitelist.py` entries for the
  contract-ships-first surface, two `durable-table-retention.json` rows.
- Tests: new `test_public_catalog_seam.py` (26 collected, parametrized over both store legs),
  +4 container wiring cases, +1 policy-API round-trip case; reconciled the pinned
  `CatalogService` method-surface mutation test; inventory note
  `docs/testing/inventory-notes/3022-optional-public-catalog-seam.md` (+30 core / +1 server,
  recorded via `check-suite-inventory.py --update`).
- Validation: full extensions suite 1394 passed/9 skipped; maistro-server suite 910 passed/20
  skipped; `ruff check .` + `format --check .` clean; mypy core+server (only 6 pre-existing
  base errors, reproduced by stash-diff); vulture base-vs-candidate scan diff = no new debt;
  radon ratchet 0 new/regressed; xenon clean on all touched modules; interrogate floors pass;
  durable-table gate ok (145); doc-links 0 broken; backlog-consistency OK; branch policy 12/12;
  gate self-checks (suite-inventory/durable-table/vulture/route-contracts) 201 passed; lifecycle
  proof harness `PROVED: 13/13 stages, 62/62 checks`.

## What worked
- Reusing `catalog_json.parse_catalog_json` as the publication gate: tamper tests (digest
  mismatch, re-digest, attacker-signed splice) all fail closed with zero seam-specific crypto.
- Parametrizing the seam suite over both store legs caught a real asymmetry early; the
  memory/sqlite legs share every rule except restart/history (durable-only, by contract).
- The append-only-revision + re-hash/re-parse-on-read design makes "tampered durable row fails
  closed at read" testable with plain SQL tampering.

## What didn't
- Two of my first tests encoded a wrong premise: editing only entry metadata and re-digesting
  yields a coherent document by the parser's documented internal-consistency contract
  (trust lives with the registered publisher at install time). Rewrote the case as the
  attacker-signed-splice refusal, which is the real authenticity boundary.
- My first `edit` batch left a dead `_with_manifests` (vulture caught it) and broke an edit's
  uniqueness twice; fixed by exact-context edits.

## What might work next
- Slice 4 (`registry-admin-surface`) adds the governed HTTP publish/rotate surface over this
  seam; the whitelisted `publish_public_catalog`/`public_catalog`/history methods are its
  callers-to-be (comment in `_vulture_whitelist.py` documents this).
- Slice 5 (`lifecycle-reproof-closeout`) extends `docs/extensions/lifecycle-proof.md` and the
  proof script to the new seams; the `distribution` stage still says "no public seam yet"
  (deliberately untouched — that doc is slice 5's deliverable).
- Org policy durability (opt-in surviving restart without re-assertion) is existing engine
  posture (in-memory), not this slice's scope; if a future slice makes the policy layer
  durable, the catalog seam needs no change.
