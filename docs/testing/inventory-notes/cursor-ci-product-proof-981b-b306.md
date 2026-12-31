---
inventory-delta:
  packages/maistro-core/tests: +7
---
# cursor-ci-product-proof-981b-b306

Added seven maistro-core Warden tests. Four parametrized cases require
`Warden.scan` to flag catalog-style base64 instruction payloads after the
detection fold. One scan case and one heuristic case require a decoded
homoglyph payload to be folded before token search. One heuristic case
requires a padded 40-character encoding to match the base64 detector.
