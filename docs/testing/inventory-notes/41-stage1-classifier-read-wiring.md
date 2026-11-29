---
inventory-delta:
  packages/maistro-core/tests: +11
---
# 41 — stage-1 classifier read wiring (M1-B1 consumption wiring)

Stage 1 of the M1-B1 coordination contract (`docs/coordination/41-draft.md`,
issue #41): thread the #1851 identity vocabulary and the #1852 read-side
classifier into the live claim loop without changing any live decision.

## What moved

- `packages/maistro-core/tests/tasks/test_idempotency_generation_read_wiring.py`
  is new. It pins the wiring contract from both sides: the three verdicts the
  classifier governs (inclusive expiry -> takeover, unexpired mismatch -> the
  409 class, a bound row -> replayed) coincide with the live `_assess`
  answers; the whole legacy lease-state domain and every row the exact DTO
  constructors refuse defer to the live assessment (a 100+-case sweep proves
  the thread can only echo the live answer); and the thread is load-bearing —
  a seeded claim row reaches the classifier as a decoded
  `LegacyAdmissionRecord`, a fresh INSERT consults nobody, and a classifier
  crash surfaces instead of silently degrading.
- `packages/maistro-core/tests/tasks/test_admission_generation_assessment.py`
  replaces the leaf's "live loop must not import the classifier" sentinel
  with its reviewed stage-1 successor: the read side in
  `tasks/idempotency.py` is now the classifier's exactly-one production
  importer, and a third consumer still fails that test.
- `packages/maistro-core/tests/runs/test_runs_admission_identity_publication.py`
  widens the vocabulary's scanned edges to the published-name imports and
  pins the reviewed consumer set: publication, #1852 classifier, #1893 codec,
  the stage-1 read-side consumer, and the never-executed vulture whitelist.
  `AdmissionAssessment` joins the pinned published names.

Net effect recorded in the front-matter delta above: the new wiring suite's
test count, minus the sentinel tests that became their stage-1 successors
(renamed/re-purposed in place, so the delta is the new file only).
