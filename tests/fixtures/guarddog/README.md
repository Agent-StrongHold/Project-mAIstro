# Recorded GuardDog scan evidence

Committed GuardDog reports that back version-specific entries in
`scripts/js_dependency_gate.py`'s `GUARDDOG_EXCEPTIONS` ledger.

## Why these exist

`GUARDDOG_EXCEPTIONS` is keyed `(package, rule) -> Exception(versions=...)`, and
the gate treats a version that is not listed as a **new finding** ("a new
version is a new finding"). The rule set a package fires is only knowable by
scanning it, so before #2696 the only place that could catch a stale ledger was
CI's `js-supply-chain` job with a live GuardDog scan: Dependabot's vite
8.3.8 -> 8.4.0 bump (`packages/hive-conductor/frontend`) went red on six rows
with nothing local saying why or what the re-review had to measure. A committed
report turns that review into an artifact: the PR that appends a version to a
`versions` tuple ships the scan the appended version was read out of, and
`tests/test_js_dependency_gate.py::TestGuardDogExceptionsBindToScanEvidence`
replays the gate over it offline.

The same failure repeated in #2692: vitest 5.1.1 -> 5.1.2
(`packages/maistro-canvas/frontend`) went red on the single
`("vitest", "threat-filesystem-read")` row, whose re-triage was recorded in the
row's prose but shipped no report. A rationale nobody can re-read is the state
this directory exists to end, so the vitest pair is committed here too and the
binding checks now run over every recorded `(package, version)`, not vite alone.

## Provenance

Generated with the same GuardDog version CI installs from
`requirements-dev-tools.txt` (`guarddog>=3.2.0`, resolved to 3.2.0), with the
same flags `scripts/js_guarddog_scan.py` uses:

```sh
guarddog npm scan vite -v 8.3.8 --no-sandbox --output-format json
guarddog npm scan vite -v 8.4.0 --no-sandbox --output-format json
guarddog npm scan vitest -v 5.1.1 --no-sandbox --output-format json
guarddog npm scan vitest -v 5.1.2 --no-sandbox --output-format json
```

The `vitest-5.1.2.json` report is the scan `scripts/js_guarddog_scan.py` produced
for `packages/maistro-canvas/frontend` at this lockfile (taken from the merged
per-surface report, so it is the exact bytes the gate consumes); the 5.1.1 report
is a direct scan of the version the lockfile resolved before the bump.

Each file is wrapped in the merged per-surface shape the gate consumes
(`{"<package>": <report>}`), i.e. what `js_guarddog_scan.py` writes to
`js-guarddog-reports/<surface-slug>.json`.

The reports are otherwise verbatim GuardDog output — `results`, `risks`,
`issues`, `errors`, `risk_score` — except the top-level `path`, which is the
ephemeral download directory of the machine that ran the scan and is redacted to
`"<redacted: guarddog ephemeral download dir>/<package>"`. No gate reads `path`.

## Adding a report

Scan the locked version, wrap it as above, and keep the file name
`<package>-<version>.json`. Then either extend the matching
`GUARDDOG_EXCEPTIONS` row with that version or record why the firing is a real
finding. Add the `(package, (reviewed…, bumped))` entry to that class's
`RECORDED` / `RECORDED_SURFACE` tables: the binding tests fail if a `versions`
tuple grows past the evidence, if a fired rule lacks an approval row, if the
bumped version fires a rule the reviewed version did not, or if a committed
report is not claimed by the table (`test_table_and_committed_reports_agree`).
