---
inventory-delta:
  packages/maistro-server/tests: +19
---
# cursor-workspace-design-api-8551-9293

Design catalog, project, render-refusal, and consistency coverage in
`tests/api/test_design_api.py` (+19): skills, packs, systems, and discovery
are readable; a member can create, list, and open a Workspace-scoped project;
a foreign caller gets 404; render and render-job polling stay 501; consistency
refuses a mismatched snapshot and evaluates a matching one; a missing store or
spine is 503; an unready engine is 503; unknown skills and incomplete discovery
are refused; anonymous and blank principals are 401; a skill filter lists only
that skill; a missing project is 404; an unknown design system and a bad trust
tier are refused; catalog load failure and a missing design package are 503;
binding a store keeps the loaded engine; a design error and a missing pack
package are refused; the production door binds a PostgreSQL project store when
a session factory exists and stays unbound when that store package is missing;
and the production `/v1/design` mount.
