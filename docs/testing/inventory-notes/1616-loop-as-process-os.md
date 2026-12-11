---
inventory-delta:
  packages/maistro-core/tests: +8
---
# 1616-loop-as-process-os

Issue #1616 (M7 steering): position the loop as the process OS — any imagined
work that can name a Goal and a Rubric runs the loop; everything else (Canvas,
Builders, foreign harnesses) is a node. The change amends the #790 ADR/spec
pair, the README, the ADR index summary, and the extensions README copy, and
pins the positioning with one new fitness file.

Where the +8 comes from — `packages/maistro-core/tests/fitness/
test_loop_is_the_product.py` (new file, 8 node IDs, no parametrization):

- `test_governing_spec_does_not_close_the_cohort_at_product_game_book` — the
  governing spec (SPEC-093026-7a90) must keep the open-cohort extension-rule
  language and must not regain the removed `pack selects shape: product |
  game | book` control-flow phrasing.
- `test_governing_spec_states_the_no_rubric_no_loop_gate` and
  `test_governing_spec_positions_the_loop_as_the_process_os` — the spec keeps
  the "no rubric, no loop" gate and the iff-condition positioning
  (process OS for work that can name a Goal and a Rubric).
- `test_governing_spec_records_the_non_goals` and
  `test_readme_records_the_non_goals` — the four #1616 non-goals (not a
  messaging claw, not a coding harness, not Stronghold, not an Atelier app)
  stay named in both the spec and the README.
- `test_readme_loop_section_shows_goal_and_rubric_before_tools` — the
  README's own loop example obeys the rule it states: Goal and Rubric appear
  before the first Canvas/Builders/Deck mention in the section.
- `test_readme_loop_section_does_not_equate_the_loop_with_canvas_or_chat` —
  the loop section keeps the "not Canvas / not a personal-assistant channel"
  denials.
- `test_open_cohort_manifests_exist_in_the_one_registry_tree` — the eight
  pack manifests stay in the one `maistro_design.packs` registry tree and no
  `packages/maistro-<pack>` pack-as-product package appears (#990 shape 5).

All phrase matching normalizes markdown line-wrapping first, so docs
re-wrapping cannot silently break or satisfy a check. Verified before
committing: each doc-dependent test fails against the git-HEAD blobs of the
amended documents and passes against the amended tree.
