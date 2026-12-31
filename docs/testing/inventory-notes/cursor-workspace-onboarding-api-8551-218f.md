---
inventory-delta:
  packages/maistro-server/tests: +29
---
# cursor-workspace-onboarding-api-8551-218f

Adds 27 maistro-server tests for caller-owned project onboarding: create, scan,
deploy refusal, events, webhook token checks, scanner failure paths, and a
timed-out scanner child that is killed. Two further tests pin that the
module loads without importing `fcntl` and that the Windows lock helpers
call `msvcrt`. The scan-failure tests also require that a scanner exception
is not returned to the caller.
