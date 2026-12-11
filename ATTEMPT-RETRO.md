# ATTEMPT-RETRO — lane L26, issue #26 (EPIC M4-F) decomposition salvage, job 98645584d4f54219b5c7afab82af4fab

## What I tried

- Salvaged the deliverable at head `b7e9d39d3b` (a 426-line `docs/planning/epic-26-slices.md` written in ~2.5 min by the failed free-model run that overwrote the glm-5.4 version `5fe6491703`). Chose to repair it in place after re-verifying every claim, not to trust or restore either version.
- Files touched: `docs/planning/epic-26-slices.md` only (16 targeted edits, +66/−40, commit `57be487614`). `epic-26-slices.json` unchanged (already valid). No product code, no tests, so no inventory note.
- Evidence commands: dispatch-context extraction (epic body, 199 comments, timeline, 8 PRs); `git diff --stat 3d56461f939f 7a040339… -- <cited files>` (empty); line-exact prints of `corpus.py:11/42-47/101-106/153-166`, `index.py:62`, `test_retrieval_quality.py:278`; `uv run pytest packages/maistro-registry/tests -q`; `uv run maistro-registry eval . --json`; probe scripts in `/tmp/verify26/` (per-query kept-term coverage and normalized score, in-fence headings, SPEC-256 heading nesting, supersession chain, index size/sha); `git archive HEAD docs/adr docs/specs KNOWN-GAPS.md` rebuild; `scripts/check-doc-links.py`, `check-suite-inventory.py`, `check-backlog-consistency.py`; ruff check/format.
- Decisions: docs commit kept separate from this retro; every number in the doc re-measured at the branch head; unverifiable attributions replaced with the verifiable authority or the epic's own wording.

## What worked

- All file:line citations held — cited files are byte-identical across old base `3d56461f939f`, HEAD and develop base `7a040339` (`git diff --stat` printed nothing for both pairs).
- Numbers reproduced exactly: 476 units (226 adr / 234 spec / 16 known-gap), fingerprint `6bb554510d7ba4a5`, eval 0.9583 / 0.9583 / 0.9268 over 24 golden queries (1 no-answer, 2 supersession), 54 documents with in-fence headings (134, 126 are `#` lines), index 4,095,105 bytes with sha256 `ca6f423fc3b97f65` identical across two builds and the `git archive` rebuild; S3 feasibility 0.6667 coverage / 0.6619 normalized on the no-answer probe, answerable minima 0.8333 / 1.7681.
- Status partition exhaustive (2 governing + 4 in-progress + 2 historical + 4 non-governing = 12 members); ADR-046 and SPEC-080126-3a7c superseded-by `ADR-082126-f69c`; SPEC-256 `### Pure-function claims…` sits under `## Acceptance criteria` (next `##` is `Testing`).
- Gates: registry suite 84 passed; check-doc-links "broken relative links: 0"; check-suite-inventory "21 suite(s) match"; check-backlog-consistency OK; ruff "All checks passed!" / "7929 files already formatted". Structure check: 7 slices in order, md/json slugs and priorities agree, every "Depends on" names only lower-numbered slices.

## What didn't

- The HEAD text contained claims that were false or unverifiable: "aggregate ceiling is 23/29 ≈ 0.79 and the floors are unattainable" (true ceiling is 23/24 ≈ 0.958 — the measured value); stale "Its 195 comments … captured 2026-12-11T04:45Z … `3d56461f939f`"; "`render --terms`" (no such subcommand; it is `SearchResult.render()` via `search --terms`); ADR-081226-6b46 cited as the `execute_model_chat` authority (0 hits for `execute_model_chat|egress|gateway` in that ADR); "(#813/#814, closed)" (#813 is absent from the dispatch snapshot). All corrected.
- First edit call failed: "Could not find edits[4] … must match exactly including all whitespace" — the prior text had 2-space indentation on line 126 and a different wrap; re-issued with byte-exact matches.
- No `check-*.log` files exist in the job directory (`manifest.checks: []`), so there was no driver-run check output to inspect; all acceptance validation was run here.

## What might work next

- Supervisor: build the PR from the docs commits only (`5fe6491703` + `57be487614`); `b7e9d39d3b` bundled the previous retro into a docs commit, so cherry-pick `57be487614` rather than merging that commit wholesale if the retro must stay out.
- If the epic proceeds: start S1 (ratifying ADR) using the corrected ceiling statement (23/24 under today's metrics) and S2 with the structural fence-heading test, which fails against today's parser on 54 documents.
- S3 calibration instrument: the per-query coverage / normalized-score probe used here (kept-term coverage of the top hit; top score over summed idf of kept terms) separates today's single negative (0.67 / 0.66) from every answerable query (≥ 0.83 / ≥ 1.77); add ≥ 5 negatives before trusting it.
