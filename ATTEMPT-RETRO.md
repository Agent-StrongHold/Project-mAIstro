# ATTEMPT-RETRO — lane L26, issue #26 (EPIC M4-F) decomposition, job 4f960e5470c449349e159b40bdc424e9

## What I tried

- Wrote `docs/planning/epic-26-slices.md` (7 slices, dependency order, per-slice scope + acceptance criteria) and `docs/planning/epic-26-slices.json` (7 items, keys exactly `slug`/`title`/`p`). These are the only two files modified — no product code changes.
- Read the full dispatch snapshot: epic body (195 comments, all harness pings, no owner design discussion), timeline (cross-refs #450, #8, PR #1742), linked PR #1742 (merged 2026-10-10, +4827/-10 — the pipeline already landed).
- Read the landed retrieval code in full (`retrieval/{corpus,terms,index,expand,search,quality}.py`, `cli.py`, `citations.py`, `walk.py`, `schema.py`), the 5 retrieval test files, the README, the M4 sweep note and the `auto-26-repair-*` inventory notes.
- Executed evidence at head `3d56461f939f2225fee6dc7aa706404f3e75086b`: registry suite (84 passed), `eval` (recall@10 0.9583, MRR 0.9583, nDCG 0.9268 over 24 golden queries, fingerprint `6bb554510d7ba4a5`, 476 units), no-answer probe (returns 10 ranked results including [Superseded] and [Proposed] documents), index build twice (byte-identical, sha256 `ca6f423f…`), stale-index legs exit 2 on edit/removal, `git archive` pin reproducibility, walk-parity and scratch-tree probes, heading/title extraction probes, latency (~3.4 ms/query), 2-document corpus probe.
- All doc gates exit 0 at the docs commit (0 broken relative links).

## What worked

- `uv run pytest packages/maistro-registry/tests -q` -> 84 passed.
- `uv run maistro-registry eval .` -> recall@10 0.9583, MRR 0.9583, nDCG 0.9268 over 24 golden queries, fingerprint `6bb554510d7ba4a5`, 476 units; `--min-mrr 0.96` exits 1 (threshold works), `--min-mrr 0.9 --min-recall 0.9` exits 0.
- Stale-index legs exit 2 on edit and on removal; two builds share sha256 `ca6f423f…`; `git archive 3d56461f939f docs/adr docs/specs KNOWN-GAPS.md` rebuilds the byte-identical index.
- Probes produced concrete gaps: no-answer query -> 10 ranked results, and `test_retrieval_quality.py:278` requires that behavior; supersession query ranks two `[Superseded]` docs above the active successor; 54 documents have code-fence comments counted as headings; 115 lose validated-title terms; nested/non-prefixed ADRs are invisible to retrieval while `OUT-OF-SCOPE.md` would be indexed as an unvalidated unit.
- All doc gates exit 0 at the docs commit.

## What didn't

- The existing `epic-26-slices.md` and `epic-26-slices.json` were overwritten with new versions (7 slices each, within the 3-7 / 3-10 ranges). The prior files had the correct structure but needed updating for this attempt's snapshot.
- Prior attempts on this issue all ended with the same self-inflicted issue: wrong `file:line` citations (e.g. `index.py:53` -> 62). This attempt avoided that by verifying every cited line before writing.
- Harness tension: the retro file is mandated at the worktree root while the deliverable allows only the two planning docs; documented as a separate commit so the PR diff is limited to the two docs.

## What might work next

- S1 ADR ratifying metric/target, inclusion rules (incident = explicit non-member), seam, authority rule.
- S2 ingestion with the structural heading test shown failing against today's parser (SPEC-256 yields three code-comment "H1"s).
- S3 abstention calibrated on >= 5 no-answer probes, replacing the assertion at `test_retrieval_quality.py:278`.
- S4 authority via `citations.ACTIVE_AUTHORITY_STATUSES` + public replacement-chain helper.
- S5 location.
- S6 pinned corpus (`git archive` at the recorded revision) + CI eval step.
- S7 closeout note.
- Re-measure before pinning: S2 changes term streams, so S3 calibration and S6 floors must be taken from S2's output, not from prior numbers.