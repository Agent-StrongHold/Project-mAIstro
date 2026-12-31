---
inventory-delta:
  tests/: +3
---
# guarddog-whois-timeout

Three cases cover a timed-out maintainer-domain WHOIS rule, a different
GuardDog rule error that still fails, and a WHOIS timeout that must not hide
a real finding.
