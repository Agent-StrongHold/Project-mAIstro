# ATTEMPT-RETRO — lane L900, issue #900 (EPIC M8-B), job 3c83329d (validation round)

## What I tried
- Starting head `27903609940` already held the prior attempt's deliverable (clean
  tree, `manifest.checks: []`, no `check-*.log`), so this round was independent
  verification, not re-implementation.
- Pulled the epic body, its 33 comments, #879 and leaves #904/#914–#917/#919 from
  `dispatch-context.json` — zero `gh` calls (the previous block was an API rate
  limit, not a develop sync conflict).
- Re-resolved every file:line anchor in `docs/planning/epic-900-slices.md` against
  the tree (~60 anchors via awk/grep), every quoted note sentence against
  `docs/research/9*.md`, and ADR provenance via `git log --diff-filter=A`.
- Re-ran the 154/227/37 pytest sets, 12 doc/registry gates, ruff check/format, a
  JSON↔md contract script, and a one-off eligibility probe (`filter_candidates`
  over the bench catalog). `git merge-tree --write-tree HEAD origin/develop` to
  assess mergeability against develop base `7a04033` without touching the tree.
- Applied ten evidence-based corrections to the md only; `epic-900-slices.json`
  is untouched. The corrections are itemised in the doc's validation section.

## What worked
- Pytest counts reproduce exactly: 154 passed (3.31s), 227 passed, 37 passed.
- All 12 gates exit 0 after the edits; `check-doc-links.py` 0 broken / 3975
  files; ruff clean / 7929 files formatted.
- Probe confirmed Slice 2's premise: band open → 5/5 arms eligible for a complex
  `Ctx`; `min_tier="large"` → 1/5 (`arm0`).
- Contract script 9/9 PASS: array of 7, exact `slug`/`title`/`p` keys, kebab
  slugs, P∈{P0..P3}, md headings == JSON in order, Scope/Acceptance/Depends in
  every slice.
- The five leaf commits exist with zero `packages/*/src` paths;
  `git log af79968833..HEAD -- <router paths>` is empty.

## What didn't
- First-round text was wrong where only a probe shows it: `resolve_model_chat_provider`
  has no direct production caller (reached only via `ModelChatEgress.complete`
  l.571–576); ground rule 5 said "the M8-B harnesses import no `maistro` module"
  but `bench_outcome_routing.py` l.64–67 imports `score_candidate` at runtime
  (`test_module_imports_no_maistro_module` exists only in the rsi harnesses);
  `litellm_config.yaml` range was l.25–62 (really l.25–144, and the 21st
  `model_name` is an `openai/*` passthrough).
- Three quotes were paraphrases presented as verbatim (#914 trigger, #916 "half
  the world's", the shared #915/#919 "#904 not merged" sentence).
- Two `edit` calls failed atomically: "Could not find edits[4] … must match
  exactly" — the file viewer re-wrapped lines; fixed by reading exact text with
  `awk`/`cat -A` before editing.
- `git merge-tree` reports `CONFLICT (add/add): Merge conflict in
  ATTEMPT-RETRO.md` against origin/develop — only the retro file conflicts; the
  two deliverable docs merge clean.

## What might work next
- Supervisor: both deliverable docs are merge-clean against `7a04033`; only
  `ATTEMPT-RETRO.md` add/add-conflicts with develop's copy (another lane's
  retro) — apply the campaign's retro-file convention at PR time rather than
  re-running this lane.
- Seed all seven slices; schedule Slice 2 (`b3-production-eligibility-replay`)
  first — its premise is now measured (5→1 eligible arms) and it needs no
  telemetry or credentials.
- Future edits to this doc: keep JSON slugs byte-equal to the
  `### Slice N — \`slug\`` headings and re-run the contract script.
- Slice 5 implementers: the prompt store is in-memory and the harness may not
  import `maistro` — ground the counts in a companion test, as the slice now
  specifies.
