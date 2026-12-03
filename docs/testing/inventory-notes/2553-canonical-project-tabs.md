---
inventory-delta:
  packages/hive-conductor/backend/tests: +10
  packages/maistro-core/tests: +6
  packages/maistro-server/tests: +2
---
# 2553-canonical-project-tabs

Canonical Project tabs (#2553): the product's primary navigation becomes the
Workspace's canonical Project tree, with rename added end-to-end so tabs can
be managed, not only read.

**maistro-core +6** — two rename tests in the three-backend Project scope
conformance suite, so each leg runs them twice:
- `test_a_rename_changes_the_name_and_nothing_else`: rename is
  identity-preserving (same project id, parent, workspace, defaults) and the
  new name survives a fresh store on the same substrate — the durable-read
  assertion, not just the writer's in-memory view. Children still resolve
  their lineage through the renamed Project.
- `test_a_rename_refuses_root_and_enforces_authority`: the Root Project's
  name is refused (its label is the Workspace's own), an unknown Project id
  with a principal is the scoped denial (no existence oracle), a principal
  without Workspace ADMINISTER meets the same `ProjectScopeDenied` every
  other structure write raises, and the owner's rename lands.

**maistro-server +2** — the canonical API surface for the same operation:
- `test_owner_renames_project_and_identity_survives`: `PATCH /workspaces/{ws}/projects/{id}`
  returns the same id with the new name, the store really holds it, and root
  rename is a 409 naming the rule.
- `test_rename_refuses_non_owner_and_foreign_ids`: contributor 403; a
  foreign Workspace's Project id and an unknown id are the same 404 — the
  rename door is no existence oracle.

**hive-conductor/backend +10** — the HTTP door the product tab strip uses
(`routes/workspace_projects.py`, backed by the one canonical store via
`services/project_authority.py`): canonical identity reads (Root anchor,
children, nested children, lineage), two Projects selected independently in
one Workspace with rapid alternation, rename keeping identity, foreign and
unknown ids as one 404, membership revocation turning an open tab into that
same 404, non-member writes refused at the middleware gate, anonymous 401,
delete refusing non-empty (409) then admitting bottom-up with the deleted
deep link staying dead, a deleted Workspace's whole context refusing, and
the Workspace rename never forking the Root Project.

Frontend behavior (tab strip, Project host deep-link page, landing-restore
of Project paths) is exercised by `tsc`, the ESLint ratchet, and the
keyboard-control check in this branch, plus browser-level proof in the new
`tests/e2e/project-tabs.spec.ts` (Playwright, runs in CI's
`hive-conductor-e2e-ui` job): five browser+API specs against the real
composed stack — create/select/rename with the canonical API cross-checked,
a foreign id refusing in both the browser and the API, a deleted Project's
tab disappearing while its deep link stays dead, two Projects in one
Workspace alternating rapidly with each host showing its own id, and
recent-return restore landing on the last Project under the #1050 contract
(with the restore-aggressiveness band pinned as the test's own input and
put back, so shared stacks carrying `off` stay correct). Tab lookups are
scoped to the Projects tablist with `exact` names: the Workspace strip is a
sibling tablist, and substring tab matching makes any "Root…" workspace tab
a strict-mode ambiguity that is a test bug, not a product one. The suite is
Playwright-collected, not pytest-collected, so it adds no row to the
`check-suite-inventory` counts above.
