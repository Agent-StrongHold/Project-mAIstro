# ATTEMPT-RETRO — L2863 repair round (CI-repair: maistro_catalog namespace/scope registration)

## What I tried
- Resolved the expected `ATTEMPT-RETRO.md` re-conflict from merging origin/develop (c8580af36f: #2839 fusion, #2880) into the L2863 branch by keeping this landing lane's retro; develop-side rows remain in origin/develop history (appendix below). No reset/clean/restore.
- Driver checks at 16d9a0b4c2 all passed (uv sync, ruff check, ruff format, 40 catalog tests, suite inventory). This round targets the hosted-CI registration gaps, not the issue's product code.
- CI evidence: every failed job except pip-audit funnels to `maistro_catalog` missing from (a) FIRST_PARTY_OWNERS, (b) both namespace policies, (c) radon DEFAULT_SCAN, (d) interrogate floors; convergence-matrix test fails on the same unclassified root. pip-audit is an infra outage ("pip-audit produced no usable report after 3 attempts (last exit ${status}) — registry/network outage; retry the job").
- Reproduced each failing gate locally with CI argv, fixed the registrations, re-ran to green.

## What worked
- Driver's deterministic battery confirms the catalog package itself is sound (40/40 tests, inventory match) — repairs are config-only.
- All four issue bullets have executable evidence at 587eefba77 (retained from prior round): template variables/validation/wizard/versioning+lineage tests + live CLI render, ProductFormat spec/pricing/active pins, 3 widget manifests via `create_widget_manifests()` (types.py:449) with canonical capability refs (test_cli_widgets_expose_capability_refs), non-book jungle-coloring pattern through the same loader.

## What didn't
- `git merge-tree` dry-runs over per-lane scratch files are unreliable (prior rounds' "0 conflict markers" claim was wrong for ATTEMPT-RETRO.md).
- pip-audit CI failure is environmental (registry outage in the run log) — no code change can fix it; retry required.
- "Renders in the shell" remains proven at CLI scope only; no hive-conductor code references maistro_catalog (grep clean). UI-scope reading needs #2862's core.shell split — owner call open.

## What might work next
- Hosted CI re-run on this head; expect only pip-audit to need a re-run.
- Follow-ups unchanged: SQLModel persistence + maistro-server catalog endpoints; fold "renders in the shell" into #2860's WidgetRegistry/CompositionRuntime (WORKSPACE-CUTOVER-PLAN P0.6); `# noqa: vulture -` rationale migration needs the two-merge grant dance.

## Historical appendices (full text in git history)
- **Develop-side (L2827 #2839/#2867/#2869 rounds, `fb5ff64db2`/`48254f8d24`)**: fusion graph nodes + M3-E workshop packs landed on origin/develop; their retros are preserved at `c8580af36f`.
- **L2863 rounds 1–2 (`6a6172400c`/`587eefba77`)**: catalog package implementation, verifier-evidenced round, develop-sync merge; head 16d9a0b4c2.
