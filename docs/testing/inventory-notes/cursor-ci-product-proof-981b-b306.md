---
inventory-delta:
  packages/maistro-core/tests: +16
  tests/: +14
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
