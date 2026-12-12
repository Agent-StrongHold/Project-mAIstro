# Attempt retro — lane L552 salvage (job 1082f4e630a24ded8685320e806c1003)

## What I tried
- Found one uncommitted salvage file: `packages/hive-conductor/Dockerfile` (adds
  `RSI_MODEL_GRAMMAR_FILE=/app/maistro_rsi_grammar/model_identifiers.py` to the runtime
  ENV and copies `packages/maistro-rsi/src/maistro_rsi/model_identifiers.py` into the
  image). Backed it up to `~/Git/wt/incoming-552-dockerfile.patch` before touching it.
- Verified the fix against the committed slice (07fae6d821): `rsi_execution_policy.py`
  `_model_grammar_path()` prefers the env override; in the image,
  `/app/backend/services/rsi_execution_policy.py` → `parents[3]` = `/`, so the
  workspace-layout fallback cannot find the grammar — the env override is required.
- Normalized the salvage's two-line COPY to one line: two line-based parsers
  (`test_workspace_authority_durable.py::_image_path_of_default_roster`,
  `scripts/check-build-context.py::_copy_sources`) only tolerated the multi-line form
  by accident (trailing `\` tokenized, bogus `copies['\\']` entry banked).
- Validated: `uv run ruff check .`, `uv run ruff format --check .`,
  `scripts/check-build-context.py`, `scripts/check-image-inventory.py`,
  `scripts/check-suite-inventory.py` ×3 suites,
  `.venv/bin/python -m pytest` on the 3 backend RSI test files,
  `uv run pytest` core sandbox + maistro-rsi reachability,
  standalone grammar load via `spec_from_file_location`,
  `DOCKER_HOST=... docker build --check -f packages/hive-conductor/Dockerfile .`.

## What worked
- All green: 143 backend RSI tests, 56 passed + 7 skipped core/rsi, ruff clean,
  build-context/image-inventory/suite-inventory gates ok, BuildKit `--check`:
  "Check complete, no warnings found."
- Standalone load evidence: grammar module imports stdlib-only, `validate_identifier`
  works from the exact path the image will use — the comment's claim holds.
- Committed tests already pin the regression: missing grammar refuses
  (`test_a_missing_grammar_refuses_rather_than_forwards`) and the bound module is the
  canonical file (`test_the_grammar_is_the_canonical_module_not_a_copy`).

## What didn't
- My first standalone-load probe expected `validate_identifier('../etc/passwd')` to
  raise — it didn't. Reading the grammar: `.` and `/` are in `ALLOWED_CHARACTERS`
  (`A-Za-z0-9._/:+-`) by design (gateway aliases like `openai/gpt-4o`); traversal
  semantics are out of the grammar's scope. My expectation was wrong, not the code.

## What might work next
- An image build + smoke (`docker build … && docker run … python -c "import services.rsi_execution_policy"`)
  would prove the in-container grammar resolution end-to-end; `--check` lint + the
  standalone load are the evidence here.
- Slice 3 (`rsi-canonical-work-consumer`, #50) still needs verified canonical
  Invocation/Event seams + M3 work-source contracts and the durable-run-record.
- A gvisor/`runsc` host would let the same receipt run without Kata.
