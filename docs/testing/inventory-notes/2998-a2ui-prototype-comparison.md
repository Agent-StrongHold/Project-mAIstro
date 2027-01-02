---
inventory-delta:
  packages/maistro-core/tests: +27
---
# #2998: M8-J slice 5 — A2UI data-driven surface prototype vs generate-then-sanitize baseline

`interactions/test_m8j_a2ui_prototype_comparison_research.py` is the
evidence-only comparison leaf for epic #909 slice 5
(`m8j-generative-ui-a2ui-prototype-comparison`). 27 collected node IDs (7
parametrized pre-render refusals + 6 sanitize-after interceptions + 6
sanitizer-output cleanliness cases + 8 single-case tests). It adds the
deterministic comparison instrument: the data-driven path's closed-catalog
pre-render refusal, server-side surface records with governed action re-entry
through the shipped `maistro.extensions.ui` machinery, and a Python model of
the shipped #768 `sanitizeVisualArtifactMarkup` contract for the
generate-then-sanitize baseline. No product code is touched; the leaf records
the sink-scope asymmetry (`eval` text passes the HTML sink) and the
interaction-cost proxy at matched task completion.
