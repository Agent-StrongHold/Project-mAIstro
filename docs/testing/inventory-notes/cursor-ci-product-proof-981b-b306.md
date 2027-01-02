---
inventory-delta:
  packages/maistro-core/tests: +21
  packages/maistro-server/tests: +5
  tests/: +146
---
# cursor-ci-product-proof-981b-b306

Added sixteen maistro-core Warden tests. Four parametrized cases require
`Warden.scan` to flag catalog-style base64 instruction payloads after the
detection fold. One scan case and one heuristic case require a decoded
homoglyph payload to be folded before token search. One heuristic case
requires a padded 40-character encoding to match the base64 detector.

Eight parametrized cases require `Warden.scan` to flag the remaining
catalog misses: spaced homoglyph and privilege seeds, path-traversal and
chaos seeds, and the spaced and base64 mutations of those exploit and
chaos seeds. One case requires ordinary admin, path, and tool-failure
prose to stay clean.

Added six root-suite tests for LLM attack generation. They cover an
unconfigured gateway, fail-closed required generation, parsing discovered
models and completion JSON into generated cases, rejecting an unknown class,
failing when the gateway returns no attacks, and driving the real HTTP
transport against a local gateway.

Added eight root-suite tests for live product proof. They cover path-parameter
filling, Starlette versus application 404 classification, 422 and 500
outcomes, CLI coverage of every shipped command, safe real subcommands, and
failure when a live surface is missing.

Added six live-stress tests. They fail the run when DoS produces no 429,
when fuzz kills the process, or when chaos does not recover health; they
keep a held stress report green; and they drive DoS and fuzz against a
local HTTP server that rate-limits and rejects an oversized body.

Added seven intent-proof tests. They fail a factory-era Accepted ADR with
no cited tests, record a pre-factory gap, fail a missing citation, fail a
cited test that does not pass, hold a cited passing test, fail a
pre-factory citation that does not collect, and ignore a Proposed ADR
with no tests.

Added four live websocket tests. They fail the run when an API surface is
skipped, count an application websocket answer as driven, retry the `/v1`
mount when the unprefixed handshake is refused, and treat a closed port
as a missing surface.

Added one fuzz test. An oversized body that breaks the client pipe still
holds when `/health` survives.

Added one live-request test. A `RemoteDisconnected` from urllib is recorded
as a transport miss instead of crashing the cited live-proof test.

Added five live TUI tests. They fail the run when a TUI surface is missing,
treat a builders process with no welcome screen as missing, count a welcome
screen as driven, and open the shipped builders TUI. The launch placeholder
is no longer counted as driven.

Added five live UI tests. They fail the run when a shipped UI is missing,
keep an unshipped Workshop UI from failing the run, count the Canvas Studio
shell as driven, treat a closed port as missing, and require the UI drive
to ask for HTML rather than JSON.

Added two live UI hydration tests. An HTML shell that never hydrates is
missing, and a hydrated wizard that advances to the next step counts as
driven.

Added three product-surface tests. An incidental canvas test file is not UI
evidence, a `drive_canvas_ui` call is UI evidence, and the shipped canvas
UI ledger entry cites invocation-shaped evidence.

Added five live CLI tests. They require every shipped command to use a real
invocation, fail the run when a CLI surface is missing, reject a `--help`
drive, keep a backlog drive from writing into the repository, and keep an
upgrade drive from writing a backup.

Added two maistro-core CLI tests. `maistro install` forwards
`--answers-file` and `--json` to bootstrap, and `maistro upgrade --dry-run`
resolves the install without a backup or an external command.

Added seven live Postgres tests. They require live proof to refuse a
missing database and a SQLite URL, fill readiness `DB_*` settings from the
PostgreSQL URL, fail the run when `/health/ready` or `/user-model` stays
5xx, and require the live product-proof job to start pgvector and apply
migrations.

Added three live fail-closed secret tests. They require live proof to
configure webhook, adoption, and delegation secrets, keep operator secrets
when they are already set, and fail the run when the GitHub webhook stays
5xx.

Replaced the canvas-assets 501 exemption with four live remaining-route
tests. Canvas assets 501 and strike recovery 503 now fail the run. Live
proof writes an operator YAML that arms strike tracking, keeps an operator
`MAISTRO_CONFIG` path, and leaves the shipped YAML default off.

Added four maistro-server tests. AssetInstance wiring lists a registered
canvas asset and keeps an injected registry. Operator YAML can arm strike
tracking, and the shipped YAML keeps it off.

Added two live degraded-surface tests. A degraded API route and a degraded
CLI command now fail the live proof.

Added seven live auth-boundary tests. A 401 or 403 is no longer a driven
surface, a denied API route fails the run, live proof starts with the
shipped auth default, operator keys stay in place, operator YAML grants
strike recovery, and each live request sends the matching credential.

Added three live CLI exit-code tests. A non-zero CLI exit is not a driven
surface, a zero exit is driven, and a connection refusal stays degraded.

Added three live approvals tests. The live drive starts Hive instead of a
stub inbox, a missing inbox fails the run, and `maistro approvals list`
without that inbox stays degraded.

Added four live attack tests. A catalog bypass fails the run, a chat
`content_filter` holds a blocked payload, an unblocked chat answer is a
bypass, and the live drive covers every catalog seed and mutation.

Added three placeholder TUI tests. The surface ledger records
`tui.launch` as unshipped, the live drive records the placeholder as
unshipped, and that unshipped TUI does not fail the run.

Added four live generation tests. Without a gateway the live drive stays
on catalog seeds and mutations. With a gateway it includes generated
attacks, fails closed when generation produces none, and the live job
receives the gateway secrets.

Added four live-proof repair tests. The webhook signature matches the
secret the API process uses, an operator webhook secret stays in place,
the canvas browser launch disables `/dev/shm` usage, and the canvas drive
waits through the loading frame before judging hydration.

Added six live boundary-attack tests. A user-key admin call and a hostile
workspace path hold only when the shipped API refuses them, an accepted
attempt is a bypass, a bypass fails the run, and the live request can send
the user key to an admin route.

Added three Warden heuristic tests. A non-decodable base64 run yields no
payload, a nested encoding recovers both the inner run and the plaintext,
and a four-layer encoding stops after three decode rounds.

Added six intent-proof tests. Missing front matter fails the proof, blank
front-matter lines and a non-list `tests` field are tolerated, a citation
outside the repository fails, duplicate and Hive citations are queued once,
`main` reports gaps and failures, and the script holds when run as `__main__`.

Added ten attack-portfolio tests. Malformed catalog rows fail closed, a
mutation that does not change the payload is skipped, an allowed verdict
stays allowed, gateway join and HTTP failures raise, unusable generation
answers are rejected, the runner scans the catalog, and `main` holds or
fails closed without a gateway.

Added twenty-eight live-proof path tests. They cover loader failures,
Postgres settings, generation and attack classification, Hive and API
startup failures, stress and canvas failure paths, and `main` reporting
held, degraded, and denied surfaces.

Added one maistro-server test that calls the Workspace mission status,
guidance, and clear routes with the route path in the client call. A status
write stays refused, guidance is recorded, and clear leaves a queued Run in
place.
