---
inventory-delta:
  tests/: +7
---

# #2724: prevent false prerequisite and certification claims

Seven regression cases extend `tests/test_external_interaction_certification.py`:

- Three read the actual optional post-settlement adoption module files. Their
  references to external interactions must not land the canonical waiting-NodeRun
  contract (A1); M7 adoption consumes settlement evidence, not execution authority.
- Three read the actual composition, registration and security-header sources in
  the presence of a real contract marker elsewhere. Membership denial prose and
  account-registration invitation fields must not land A2/A4.
- One records evidence for every criterion on an empty production tree. Missing
  prerequisites must still block certification; retain the strings for inspection
  without promoting them to verified acceptance.

These are certification-tool regressions, not external lifecycle certification.
The existing fabricated-product positive corpus still must become admissible and
complete evidence on that corpus must still certify. No tests are removed.
