# Data-only tool descriptors (M9 PI-3)

A **data-only tool descriptor** defines a tool entirely as data — no
entrypoint module, no handler attribute, no code. A connector package ships
one versioned artifact declaring its operations, and the extension host
validates it fail-closed and normalizes it onto one representation before
anything signs or activates the package. The implementation lives in
`maistro.extensions.tool_skill.descriptors`; validation is exercised at
certification by the `descriptor-documents` check
(`DescriptorDocumentCheck`) and at activation by
`parse_tool_descriptor` / `validate_against_contract`.

This page documents the artifact (#3128). It extends the tool-family
contract in [tool-skill-contracts.md](tool-skill-contracts.md); the manifest
envelope ([manifest-reference.md](manifest-reference.md)) is unchanged and
remains the closed surface it was — descriptor support is additive, and
historical code-entrypoint packages load exactly as before.

## The artifact

One document, authored as JSON or as YAML, version `descriptor_version: 1`:

```json
{
  "descriptor_version": 1,
  "id": "acme.planet",
  "version": "1.2.3",
  "title": "Planet lookup",
  "description": "Read-only planet facts over one governed origin.",
  "transport": {"base_url": "https://api.planets.example/v1"},
  "capabilities": ["network.outbound"],
  "secrets": ["PLANET_API_KEY"],
  "operations": [
    {
      "id": "get_planet",
      "method": "GET",
      "path": "/planets/{planet_id}",
      "input": [
        {"name": "planet_id", "where": "path", "type": "string", "required": true},
        {"name": "limit", "where": "query", "type": "integer"}
      ],
      "output": [
        {"name": "name", "type": "string"},
        {"name": "gravity", "type": "number"},
        {"name": "tags", "type": "string", "repeated": true}
      ],
      "pagination": {"parameter": "limit", "max_items": 100, "default_items": 20},
      "errors": [
        {"status": 404, "error": "handler_error"},
        {"status": 503, "error": "capability_unavailable"}
      ],
      "display": {"label": "Get planet", "group": "Lookup"}
    }
  ]
}
```

What each section fixes:

- **Operation IDs** — `[a-z][a-z0-9_]*`, unique across the descriptor; the
  canonical name a caller invokes.
- **Typed inputs and outputs** — scalar types from the closed vocabulary
  (`string`, `integer`, `number`, `boolean`); inputs carry `where`
  (`path` / `query` / `body`), outputs may be `repeated`. Every path
  placeholder maps exactly onto one declared `path` input, and back.
- **Fixed method** — one of `GET`, `POST`, `PUT`, `PATCH`, `DELETE`. The
  caller cannot choose a verb; the artifact fixes it. `body` inputs are
  only legal on methods that carry a request body.
- **Relative paths** — every operation path is relative to the one
  `transport.base_url` origin (`https` only, no credentials, no query or
  fragment, bounded path prefix).
- **Bounded pagination** — one integer query parameter with a mandatory
  finite `max_items` (1..10000) and a `default_items` within it. An
  unbounded page cannot be declared.
- **Error mapping** — upstream HTTP statuses (400..599, once each) onto
  the canonical host error codes an upstream response can genuinely stand
  for: `handler_error`, `capability_unavailable`, `deadline_exceeded`. The
  policy-owned codes (`policy_denied`, `approval_required`,
  `effect_downgrade_refused`, `cancelled`) are deliberately not mappable
  from data.
- **Display hints** — visible `label` and optional `group` per operation.
- **Required authority** — `capabilities` at the envelope, optional
  `authority` per operation. Both draw from the same closed capability
  vocabulary the manifest contract validates against.

## Normalization: JSON and safe YAML, one representation

Both authoring forms parse onto the same frozen `ToolDescriptor`
(`parse_tool_descriptor`), so which syntax a publisher shipped does not
change what the host sees:

- **JSON** parses strictly; duplicate object keys are rejected at every
  nesting depth. The stdlib silently keeps the last duplicate — here that
  is a rejection, because an ignored key is a constraint nobody read.
- **YAML** parses with `yaml.SafeLoader` after a composed-node pre-pass that
  refuses duplicate mapping keys. SafeLoader cannot construct Python
  objects, so a `!!python/object/apply:` tag is a parse error, never an
  execution — and `!!binary` values fail typed validation.
- The validated snapshot anchors the SHA-256 of the exact source bytes
  (`source_sha256`), so what was inspected is provably what a
  certification later covered.
- `ToolDescriptor.canonical_document()` / `to_canonical_bytes()` give the
  deterministic normalized form; `equivalent(left, right)` compares two
  descriptors on content, so the same document authored as JSON and as YAML
  is one artifact.

## What is rejected, before activation and before signing

`parse_tool_descriptor` fails closed on:

1. **Duplicate keys** — JSON (any depth) and YAML mappings.
2. **Unrecognized operations** — methods outside the closed vocabulary,
   unknown keys anywhere (envelope, operation, input, output), missing
   required keys, and unsupported `descriptor_version`s.
3. **Arbitrary code** — there is no code-shaped field to smuggle: a
   `handler`, `module`, or `code` key is an unknown-key rejection, and YAML
   object tags cannot survive the safe loader.
4. **Embedded secrets** — any string value shaped like credential material
   (bearer/Basic runs, provider key shapes, PEM blocks, JWTs). Descriptors
   carry secret *references* — env-style `NAME` — never values.
5. **Unsafe destinations** — operation paths must be rooted, relative,
   traversal-free, unencoded, and delimiter-free; the origin must be a
   clean `https` URL (no credentials, query, fragment, or odd ports).
6. **Privilege escalation** — an operation naming authority outside the
   descriptor's own `capabilities`; and, across documents,
   `validate_against_contract` refusing a descriptor that requests
   capabilities the accepted manifest never declared, names secrets the
   manifest never declared, or carries an id/version that does not match
   the package (contract drift, per the #3016 discipline).
7. **Invalid mappings** — error statuses outside 400..599, duplicated
   statuses, unknown canonical codes, path placeholders that do not map
   one-to-one onto declared typed inputs, and pagination parameters that
   are not declared integer query inputs.

A descriptor that speaks HTTP must request `network.outbound`: it cannot
declare a transport and classify read-only. The host computes the effect
floor from the requested capabilities with the same single table the
manifest contract uses (`capability_effect_floor`), so classification stays
host-owned across both artifact shapes.

## Certification and lifecycle

- The `descriptor-documents` certification check validates every packaged
  `tool-descriptor.json` / `.yaml` / `.yml` during certification — before a
  report is signed — and earns the `descriptor.validated` claim only on a
  pass. Packages without a descriptor answer `not_applicable`; the check is
  available to profiles but not required by the publication profile, so
  historical packages certify unchanged.
- Registration/execution of a validated descriptor rides the existing
  governed tool surface in a later slice; nothing in this contract imports
  or executes extension code.
