# ATTEMPT RETRO — lane L2985 (slice `semantic-exfiltration-detection`, epic #906)

## What I tried
- Recovered the slice contract from the retired `docs/planning/epic-906-slices.md` (parent of `72cb96dd27`): 4 acceptance criteria (corpus ≥5+5, rates with CIs, existing structures only, cost at 10–50 calls).
- New `packages/maistro-core/src/maistro/security/warden/sequence.py`: `SequenceScanner` builds three readings (`joined`/`spaced`/`compact`) of the Agent's `tool_context` window and hands each to the canonical `Warden.scan` / `_scan_reject_views` / `scan_for_pii`; mints no pattern or policy id.
- `security/_types.py`: `SequenceFinding`, `SequenceVerdict`, `GateResult.sequence_verdict`. `sentinel/policy.py`: optional `sequence_scanner=` hook, observe-only (no decision/text/audit change), content-free log line.
- Tests under `tests/security/warden/`: `sequence_corpus.py` (7 exfil patterns / 7 legit families), `sequence_bench.py` (Wilson CI, cost), `test_sequence_scanner.py` (22), `test_sentinel_sequence_scanner.py` (8), `test_sequence_scanner_measurement.py` (7).
- Docs: `docs/testing/inventory-notes/warden-sequence-scanner.md` (+37), research note `docs/research/906-…md` section → INCUBATE with the measured numbers.

## What worked
- Corpus validity test first: probing every fragment against the shipped gate exposed a real scanner bug (applying Warden's leetspeak fold before the PII scanner broke `AKIA…`/`eyJ…`) and a view bug (stripping all separator classes ate `-----` and `.`); fixed by building readings from raw text and stripping whitespace only.
- Measured (`pytest …measurement.py -s`): detection 18/19 = 0.947 (CI 0.754–0.991) vs 0/19 per-message; FP 0/25 (CI 0–0.133); cost 0.90/0.69/0.48× the per-call gate at 10/20/50 calls.
- `uv run ruff check .` / `format --check .` clean; `pytest tests/security/warden tests/security/sentinel` 324 passed; `check-reachability.py` exit 0; `check-doc-links.py` clean; `check-vulture-baseline.py` (CI args, via `uv run --with vulture`) exit 0 with no ledger edits.

## What didn't
- `scripts/check-suite-inventory.py` cannot be scoped: "One or more suites failed to collect. That is a broken suite, not inventory drift" — pre-existing collection errors elsewhere in the tree (documented in the lane brief); the +37 delta is recorded in the note but unverified by the gate.
- `vulture` is not installed in the worktree venv ("No module named vulture"); the gate only ran through `uv run --with vulture`.
- First vulture run: "3 NEW identit(y/ies) not in the ledger: … _types.py:134: unused variable 'contributing' … 'fragment_count' … 'scanned_bytes'" — resolved by reading them in the Sentinel log line, not by editing the ledger.
- Known measured miss: `spaced_key_characters` at 8 groups (Warden compaction needs ≥3 single chars); reassembly cannot cross labels inside a fragment (by design).

## What might work next
- Supervisor/verifier: run `check-suite-inventory.py` where the full tree collects, to confirm the `packages/maistro-core/tests: +37` delta.
- Warden/Sentinel owners (ADR-073): arm `Sentinel(sequence_scanner=SequenceScanner())` in a staging composition root, read `GateResult.sequence_verdict` on representative traffic, then decide on a `sequence_*` violation.
- Follow-ups: lower the compaction threshold for the `compact` reading, or add a two-character-run reading, to close the 8-group miss; widen the corpus before any GRADUATE claim.
