---
inventory-delta:
  packages/maistro-core/tests: +1
---
# auto-2707-2707-deliver-external-interactions-through-b7e3

## What moved

One new case appended to
`packages/maistro-core/tests/capabilities/test_credential_routing.py`
(14 → 15 collected in that file; the suite total moves by the same 1). No case
was removed, renamed, or edited, so the delta is purely additive.

`test_anonymous_provider_bypasses_credential_acquisition` closes the resolver
half of the anonymous-relay contract that PR #2747's adapter tests already
proved on the executor half. `CredentialRouting.resolver` now hands a provider
that declares `require_auth=False` through unwrapped, so a Binding with no
`credential_refs` (an internal SMTP relay) resolves instead of being reported
`Unavailable` by a pool acquisition that could only fail. The case drives the
composed `context.invocations.invoke(...)` path with `routing.resolver` /
`routing.executor` — the same composition production uses in
`invoke_email_delivery` — and asserts the executor saw the unwrapped provider
(`seen == [resolved]`) and the Invocation completed.

A/B-probed: stashing the one-line resolver change makes exactly this case fail
(the provider comes back `Unavailable`), restoring it makes it pass.
