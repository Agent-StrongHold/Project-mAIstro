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

## Provenance

Generated with the same GuardDog version CI installs from
`requirements-dev-tools.txt` (`guarddog>=3.2.0`, resolved to 3.2.0), with the
same flags `scripts/js_guarddog_scan.py` uses:

```sh
guarddog npm scan vite -v 8.3.8 --no-sandbox --output-format json
guarddog npm scan vite -v 8.4.0 --no-sandbox --output-format json
```

Each file is wrapped in the merged per-surface shape the gate consumes
(`{"<package>": <report>}`), i.e. what `js_guarddog_scan.py` writes to
`js-guarddog-reports/<surface-slug>.json`.

The reports are otherwise verbatim GuardDog output — `results`, `risks`,
`issues`, `errors`, `risk_score` — except the top-level `path`, which is the
ephemeral download directory of the machine that ran the scan and is redacted to
`"<redacted: guarddog ephemeral download dir>/vite"`. No gate reads `path`.

## Adding a report

Scan the locked version, wrap it as above, and keep the file name
`<package>-<version>.json`. Then either extend the matching
`GUARDDOG_EXCEPTIONS` row with that version or record why the firing is a real
finding. The binding tests fail if a `versions` tuple grows past the evidence,
or if a fired rule lacks an approval row.
