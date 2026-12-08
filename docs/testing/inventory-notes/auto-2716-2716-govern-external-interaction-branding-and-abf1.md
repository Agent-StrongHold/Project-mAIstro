---
inventory-delta:
  packages/maistro-core/tests: +1
---
# auto-2716-2716-govern-external-interaction-branding-and-abf1

Added one parametrized case (`"https://["`) to the existing
`test_a_logo_url_that_is_not_a_plain_https_asset_is_refused` test in
`packages/maistro-core/tests/branding/test_tenant_branding_policy.py`.

This covers the new `ValueError -> BrandingPolicyError` branch in
`safe_logo_url` that catches `urlsplit` rejecting malformed IPv6 URLs.
