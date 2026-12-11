## What I tried
- Verification round on the committed decomposition (HEAD `8cba8c6774`): no doc repair needed; this round independently re-checked every claim instead of trusting prior verification.
- Reproduced G5 with real probes at this head: SDK `manifest_from_dict` rejects contract `>=1.1.0,<2.0.0` ("does not include the contract version this SDK publishes (1.0.0)") while harness `load_manifest_bytes` accepts it; SDK accepts version `1.0.0-rc.1` while harness rejects "must be MAJOR.MINOR.PATCH"; `Draft202012Validator(public_json_schema())` reports 0 errors on the future-floor manifest.
- Confirmed the three contract literals (SDK `contract.py:40`, host `compat.py:137`, harness `contract.py:27`), SDK `pyproject.toml` `packages = ["src/maistro_ext_sdk"]` (examples not packaged), `release.yml` `PUBLISH_SET` + `verify-wheel-imports.py`, and all three gates in `ci.yml`.
- Re-ran the full evidence battery and mechanical deliverable checks (JSON shape, md/json consistency, link resolution, diff scope).

## What worked
- `uv run pytest packages/maistro-ext-sdk/tests packages/maistro-ext-harness/tests -q` → **420 passed**.
- Production extension suites (`test_extension_contract_conformance.py`, `test_extension_reference_execution.py`, `test_compat.py`) → **97 passed**.
- All three gates: `check-extension-imports.py` ok; `check-reference-extension.py` ok (clean venv); `check-extension-scaffold.py` 5 families + negative control refused.
- `uv run ruff check .` → passed; `uv run ruff format --check .` → 7928 files formatted.
- Deliverable assertions: 6 JSON items, exact keys, unique kebab slugs, valid priorities; md headings match JSON order/titles; every slice has Scope+Acceptance; relative links resolve.
- Diff scope: lane commit touches only the two 938 docs (+ this retro); broad develop-base diff is inherited branch history from other lanes.

## What didn't
- Job directory has no `check-*.log` files — driver verification stays UNVERIFIED; all evidence above is locally re-executed instead.
- One probe import initially failed (`manifest_from_dict` lives in `maistro_ext_sdk.validation`, not `.manifest`; `public_json_schema` likewise), then matched the doc exactly — the doc never names a wrong module.
- Published-index release-byte behavior remains unexecuted locally (no publishing run); slice 4 keeps this as an explicit gap.

## What might work next
- Supervisor: seed the six slices (no slug collisions with other epics/backlog — verified); execute slice 2 parity and slice 3 drift-guard first, each with differential tests + `inventory-delta:` notes.
- Finding "ATTEMPT-RETRO.md conflicts with two-doc scope" is reconciled: the current dispatch harness addendum re-mandates this retrospective in the final commit; it is process metadata, not a planning deliverable.
- Slice 4 must stage the version-matched example against the exact release wheel; do not require examples inside the wheel.
- Final closure (slice 6) stays an owner decision; nothing here closes or mutates GitHub issues.
