---
inventory-delta:
  packages/maistro-core/tests: +20
---
# #3153 — required-package validation and package identity in resolutions

Second bounded slice on top of `3153-exact-widget-pins.md`. Five new shared
Workshop contract checks (memory/SQLite/PostgreSQL, 15 nodes): package
identity — publisher and the permissions the operator was shown — rides the
registration and every resolution and survives a restart; a template whose
``required_packages`` the trusted installed-package view cannot meet
(uninstalled, installed out of the declared range, or an ungenuine range)
refuses before any mutation with nothing stored and the prior layout
preserved; a met requirement imports. Five new consumer tests (memory, 5
nodes) cover the same refusal/acceptance taxonomy directly plus the
manifest-derived identity on a populated registration.

The trusted view is the caller's ``installed_packages`` mapping (package id →
installed version) — the extensions install service's own records, not a new
authority. Range grammar is the extension contract's one evaluator
(``range_violation``/``range_satisfied`` in ``maistro.extensions.compatibility``),
now shared with the Workshop importer; unknown ranges fail closed.

Not claimed here: #3140-owned staged activation/rollback/revocation and
atomic mounted-package reconciliation; representation/config/resource schema
vocabularies (the manifest widget contribution still declares id/host/title
only); real BFF/UI wiring.

Validation: all 38 Workshop conformance checks pass on all three legs with a
real isolated PostgreSQL 18 server (116 nodes), Workshop consumer tests 24
passed, ruff check/format clean, targeted mypy clean apart from the
pre-existing optional ``maistro_bootstrap.cli`` import note.
