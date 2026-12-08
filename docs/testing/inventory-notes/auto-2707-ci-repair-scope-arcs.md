---
inventory-delta:
  packages/maistro-core/tests: +16
---
# auto-2707-ci-repair-scope-arcs

## What moved

Sixteen new cases, all appended to one existing file
(`packages/maistro-core/tests/delivery/test_email_adapter.py`): 109 → 125
collected node IDs in `packages/maistro-core/tests/delivery`, and the suite
total moves by the same 16. No case was removed, renamed, or edited, so the
delta is purely additive. Nothing outside `maistro-core/tests` changed count.

This is the CI-repair round on PR #2747 (issue #2707), not new feature scope.
Two gates were red for want of evidence rather than for want of code:

* **Coverage gate (diff coverage)** named
  `packages/maistro-core/src/maistro/capabilities/providers/email.py` at
  **76.6% of 64 changed branch arcs (floor 80%)**, partial at 14 lines. The
  sixteen cases take that file to **64/64 arcs (100%)**, measured with CI's own
  producer command (`coverage run --branch --source=packages/maistro-core/src/maistro
  -m pytest packages/maistro-core/tests`) and CI's own judge
  (`scripts/check-diff-coverage.py coverage.xml --base b6fde2b834`).
* Two review findings on the same PR changed behavior that had no test at all:
  the P1 delivery-scope check in `delivery/governed.py` and the P2
  address-masking in `delivery/receipts.py`. Both are now asserted, and both
  were A/B-probed: reverting either fix in place makes exactly its own cases
  fail (`'sent' == 'dropped'` for the scope check; the raw mailbox
  `sam.rex@example.org` reappearing in the receipt error for the masking).

| section | cases | axis |
|---------|-------|------|
| delivery scope | 3 | a channel's Binding is not a process-wide permit |
| recipient privacy in errors | 2 | masking survives a provider's own error text |
| shipped SMTP transport decisions | 3 | TLS/STARTTLS/plaintext selection, per-recipient refusal |
| provider unwrapping + pre-connection refusals | 3 | anonymous relay, missing credential, foreign provider/request |
| rendering and link resolution | 5 | verbatim body, Binding-owned `Reply-To`, resolver refusals, string allowlist |

## Why these axes and not more mocks

Every case asks a question a gate or a review finding already named, and each one
asserts an outcome the production path decides — not a stub's own assumption:

* the transport cases monkeypatch `smtplib.SMTP`/`SMTP_SSL` **under the shipped
  `_connect`/`_smtp_deliver`**, so the code under test is the real wire logic and
  only the socket is absent. `test_email_smtp_loopback.py` still owns the real
  socket; these own the two security modes a loopback relay cannot offer.
* `test_a_recipient_the_server_declines_is_a_proven_no_send` pins the retry
  contract that makes restart safe: a per-recipient 5xx *returned* (not raised)
  is `EffectNotApplied`, and the connection is still closed.
* the scope cases assert `status == "dropped"`, `attempts == 0`, **and** that no
  Invocation row exists, so a refusal cannot be mistaken for a failed send that
  burned a retry.

## Reproducing

```
uv run coverage run --branch --source=packages/maistro-core/src/maistro \
  -m pytest packages/maistro-core/tests --timeout=30 -q
uv run coverage xml -o coverage.xml
uv run python scripts/check-diff-coverage.py coverage.xml --base b6fde2b834
uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests
```
