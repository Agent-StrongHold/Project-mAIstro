---
inventory-delta:
  packages/maistro-ext-harness/tests: +20
---
# 3032-harness-family-plugins-m9e

Added `packages/maistro-ext-harness/tests/test_platform_families.py` (+19) and
one test to `test_import_hygiene.py` (+1) for issue #3032 (slice
`harness-family-plugins-m9e` of epic #942): the production
`register_family` plug-ins that bridge the M9-E platform-side suites into the
harness (`maistro_ext_harness.platform_families`, opt-in via the new
`platform` extra and the `--platform-families` CLI flag).

- Provider-adapter cases (`provider/*`, one per `run_adapter_conformance`
  check) run over a fabricated external-style capability-provider package and
  record per-check verdicts inside the machine-readable harness report; the
  shared protocol/security suite runs alongside them.
- The connector/source suite runs as `connector/platform-suite` over a
  fabricated connector/tool package, with harness-supplied in-memory stores
  and a minimal secret authority provisioning declared refs.
- Tool/Skill cases (`toolskill/*` for tool, `skill/*` for skill) parse the
  manifest as the platform family contract and run the platform exposure
  check; the full scenario battery is opt-in via `build_conformance_tool()`.
- Teeth: a taxonomy-lying adapter fails its named case; a spec smuggling a
  secret-shaped field fails every adapter case with the parse error; a
  connector with a non-namespaced id fails with the suite's violations; an
  entrypoint object whose identity disagrees with the accepted manifest fails
  the contract case. Seam-less family members are refused (capability-provider)
  or recorded as explicit not-applicable with the seam names in the detail
  (connector, battery, placeholder skill) — never silent skips.
- Bridge behavior: install fails closed without the product importable
  (`PlatformSuitesUnavailable`, nothing registered), install is idempotent,
  builtin case ids stay unique across families, plug-ins registered before
  the engine's lazy built-in registration survive it (a CLI-ordering
  regression the suite caught against the real gallery provider run), and
  the CLI flag writes a JSON report end-to-end (exit 0 conforming; exit 2
  when the platform suites are unavailable).

The `+1` in `test_import_hygiene.py` extends the existing extra-fence pin to
the second fenced file (`platform_families.py` may import `maistro`, like
`signing.py` may import `cryptography`) and requires the `[platform]` extra
to declare it. No existing tests were removed or weakened; the full harness
suite passes at 301 with the registry save/restore fixture keeping the new
plug-ins from leaking into sibling test modules.
