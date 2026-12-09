---
inventory-delta:
  packages/maistro-core/tests: +7
---

# #2726 — distinguish decision presence from ratification

Seven parameterized boundary regressions exercise the existing readiness gate
against temporary ADR records. Only a top-level `status: Accepted` in valid
YAML front matter ratifies the linked decision. Proposed (including historical
acceptance), Superseded, missing status/header, malformed YAML and non-mapping
headers remain blockers. A body mention of acceptance cannot ratify a record.

This repairs actual evidence: D2/D3/D4 records in the candidate are Proposed,
but the previous gate treated their issue links as ratification. Production
settlement and policy dependencies remain unresolved; the strict readiness
xfail is retained and its reason updated, not weakened. No ledger is edited.

Validation results are recorded in
[the round-18 report](../issue-2726-round18-validation.md).
