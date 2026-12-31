---
inventory-delta:
  packages/maistro-server/tests: +14
---
# cursor-workspace-quotas-api-8551-9289

Provider, model, and outcome quota reads in `tests/api/test_quotas_api.py`
(+14): empty provider usage and the settings panel; recorded usage with
unmeasured limits; expired cycle usage excluded from the current panel;
unreported usage that does not invent a percentage;
models discovered from the configured gateway; an unconfigured or empty
gateway; a gateway failure; an empty catalog; empty and recorded outcomes;
an outcome-store failure; a tracker failure; an absent principal and an
unconfigured door; and the production `/v1/quotas` mount.
