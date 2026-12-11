# ATTEMPT-RETRO — lane L26, issue #26 (EPIC M4-F) decomposition, job d68d50e5a0764426ae24d92ba9adacd5

## What I tried
- Deliverable was the epic decomposition (not implementation): wrote
  `docs/planning/epic-26-slices.md` (7 slices, dependency order, scope +
  acceptance criteria per slice) and `docs/planning/epic-26-slices.json`
  (7 items, keys exactly `slug`/`title`/`p`). Committed as `5fe6491703`.
- Read the dispatch snapshot: epic body, 189 comments (all harness pings, no
  owner design discussion), timeline (cross-refs only #450, #8, PR #1742),
  linked PR #1742 (merged 2026-10-10, +4827/-10 — the pipeline already landed).
- Read the landed code in full (`retrieval/{corpus,terms,index,expand,search,quality}.py`,
  `cli.py`, `citations.py`, `walk.py`, `schema.py`), the 5 retrieval test files,
  the README, the M4 sweep note and the `auto-26-repair-*` inventory notes.
- Executed evidence at head `47fe63e702`: registry suite, `eval` (incl. threshold
  legs), the no-answer probe, index build twice (byte-identical), stale-index
  legs on a scratch corpus, `git archive` pin reproducibility, walk-parity and
  scratch-tree probes, heading/title extraction probes, latency, 2-document corpus.
- Gates: `check-doc-links.py`, `ruff check .`, `ruff format --check .`,
  `check-backlog-consistency.py`, `check-suite-inventory.py`, plus a JSON/md
  agreement check and a script that prints every cited `file:line`.

## What worked
- `uv run pytest packages/maistro-registry/tests -q` -> 84 passed.
- `uv run maistro-registry eval .` -> recall@10 0.9583, MRR 0.9583, nDCG 0.9268
  over 24 golden queries, fingerprint `6bb554510d7ba4a5`, 476 units;
  `--min-mrr 0.96` exits 1, `--min-mrr 0.9 --min-recall 0.9` exits 0.
- Stale-index legs exit 2 on edit and on removal; two builds share sha256
  `ca6f423f…`; `git archive 47fe63e702 docs/adr docs/specs KNOWN-GAPS.md`
  rebuilds the byte-identical index.
- Probes produced concrete gaps: no-answer query -> 10 ranked results, exit 0,
  and `test_retrieval_quality.py:278` requires that; supersession query ranks
  two `[Superseded]` docs above the active successor; 54 documents have
  code-fence comments counted as headings; 115 lose validated-title terms;
  nested / non-prefixed ADRs are invisible to retrieval while
  `docs/specs/OUT-OF-SCOPE.md` would be indexed as an unvalidated unit.
- All doc gates exit 0 at the docs commit (0 broken relative links).

## What didn't
- Nothing blocked the deliverable. Self-inflicted, all corrected before commit:
  - two `file:line` citations were wrong on first draft (`index.py:53` -> 62,
    `corpus.py:104-108` -> 101-106, README `:76-78` -> `:77-78`); caught by a
    script that prints the cited lines, not by reading.
  - the first dependency-graph ASCII was misaligned; regenerated programmatically.
  - one shell invocation exited 126 ("/home/dev/Git/wt/auto-26-26-decomposition:
    Is a directory") from my own malformed command line; rerun correctly.
- Prior job `1bcfe98f6f7f4ae29b216bea602e540a` died before any work:
  `provider error (openrouter/cohere/north-mini-code:free): 404` — environment,
  not reproducible under this job's model; no salvage was needed (tree was clean).
- Harness tension, not a failure: the retro file is mandated at the root while
  the deliverable allows only the two planning docs -> separate commit.

## What might work next
- Supervisor: open the PR from `5fe6491703` only (drop the retro commit) if the
  owner wants the diff limited to the two docs.
- Implementers, in order: S1 ADR ratifying metric/target, inclusion rules
  (incident = explicit non-member), seam, authority rule; S2 ingestion with the
  structural heading test shown failing against today's parser (SPEC-256 yields
  three code-comment "H1"s); S3 abstention calibrated on >= 5 no-answer probes,
  replacing the assertion at `test_retrieval_quality.py:278`; S4 authority via
  `citations.ACTIVE_AUTHORITY_STATUSES` + public replacement-chain helper;
  S5 location; S6 pinned corpus (`git archive` at the recorded revision) + CI
  eval step; S7 closeout note.
- Re-measure before pinning: S2 changes term streams, so S3 calibration and S6
  floors must be taken from S2's output, not from the numbers recorded here.
