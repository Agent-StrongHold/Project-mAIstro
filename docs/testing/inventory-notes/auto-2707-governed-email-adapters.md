---
inventory-delta:
  packages/maistro-core/tests: +95
---
# auto-2707-governed-email-adapters

## What moved

Five new files under `packages/maistro-core/tests/delivery/`, 95 collected node
IDs. Nothing was removed, renamed, or edited in an existing test, so the delta is
purely additive. `test_dispatch.py` and `test_wiring.py` are unchanged and still
collect 14 cases between them.

| file | cases | axis |
|------|-------|------|
| `test_email_adapter.py` | 47 | boundary, refusal, retry classification, no-raw-egress structure |
| `test_email_smtp_loopback.py` | 7 | a real SMTP session against loopback |
| `test_email_durability.py` | 9 | restart / race / replay over a durable SQLite ledger |
| `test_invitation_replies.py` | 25 | invitation composition + the email-reply refusal |
| `test_governed_wiring.py` | 7 | `create_container` registration + dispatch verdict handling |

## Why these and not more mocks

Issue #2707 asks for governed email delivery with six acceptance criteria. Four of
them ("real email delivery with invitation link", "retries and delivery failures
observable", "no raw egress", "no duplicate logical invitation on restart") are
claims about behavior that a mocked SMTP client cannot establish — a mock proves
the caller's own assumption about the wire. So:

* `test_email_smtp_loopback.py` runs the shipped `smtplib` transport against an
  in-process server on 127.0.0.1 and asserts on **what the server received**: the
  invitation token in the body, the delivery-id `Message-ID`, and (for a 550 at
  `RCPT TO`) that nothing was queued. No external relay, credential, or network
  is required, so the case is deterministic on a fresh runner.
* `test_email_durability.py` reopens the same SQLite file from a *new* effect
  context with a *new* transport object and asserts the transport's call count,
  not just a returned status. A replayed "sent" from a cache would pass a status
  assertion; `calls == 0` cannot come from one.
* Two cases drive the failure split that makes the restart guarantee meaningful:
  an `EffectNotApplied` outcome is re-driven after restart (exactly one send), an
  `UNKNOWN` one is refused (`dropped`, "unsafe to repeat"). Either half alone
  would be idempotent-and-useless or useful-and-duplicating.

## Negative controls

`test_a_revoked_binding_stops_a_queued_delivery`,
`test_disabled_binding_refuses_and_records_no_effect`,
`test_send_without_a_stable_identity_is_dropped_before_any_egress` and
`test_recipient_outside_the_binding_domains_is_refused_before_connecting` all
assert the transport was never touched — a refusal that reaches a relay is a bug
even when the returned status looks right.

`test_reply_ingress_has_no_settlement_surface_at_all` and
`test_reply_carries_no_body_field` are structural: `ReplyIngress` takes one
argument and exposes one method, and `EmailReply` has no content field. They fail
if anyone later adds an opt-in flag that turns an inbound email into a
resolution, which is the failure #2707 AC-5 exists to prevent and which a
behavioural test on the default would not catch.

`test_delivery_package_holds_no_socket_or_http_client` and
`test_only_the_email_provider_imports_smtp` read the package by AST rather than
exercising it, because "no raw egress" is a claim about what callers *cannot*
write. `test_durable_request_record_never_carries_the_invitation_token` is the
same idea on the data side: it asserts the token and the relay password are absent
from `Invocation.model_dump_json()`.

## What the cases found (not pre-existing passes)

Three defects surfaced while writing them, each now pinned by a case above:

1. `delivery.dispatch()` rewrote any non-raising channel return to `status="sent"`
   — a governed channel that reported `failed`/`dropped` was indistinguishable
   from a success. `test_a_dropped_verdict_does_not_burn_the_retry_budget` and
   `test_a_failed_verdict_is_retried_then_reported_with_its_reason` hold the fix.
2. The email executor rejected `CredentialBackedProvider`, so every send through
   a credential-routed Binding failed (the wrapper arrived, not the provider).
3. Concurrent Invocations on one shared `aiosqlite` connection raise
   `OperationalError: cannot start a transaction within a transaction`. The race
   case therefore uses two connections/workers, which is also the scenario the
   epic names ("concurrent replicas"). Single-connection intra-process races remain
   a pre-existing durable-backend limitation, recorded as a residual risk rather
   than papered over here.

## Not covered here

Live provider certification (a real SES/Graph relay, real MX delivery, SPF/DKIM
alignment) is #2724's AC, not this issue's; these tests deliberately need no
credential and no internet. Invitation minting/redemption is #2713's suite — this
adapter consumes an opaque `invitation_ref` through an injected resolver, which is
why the token appears only in a transport envelope and never in a request model.
