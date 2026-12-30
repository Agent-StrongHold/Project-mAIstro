---
inventory-delta:
  packages/maistro-core/tests: +1
---
# 3352-gateway-headers

`test_gateway_result_omits_provider_response_headers` checks that a gateway
call returns the model body without storing provider response headers on it.
