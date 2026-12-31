---
inventory-delta:
  packages/maistro-core/tests: +39
---
# 3342-project-write-locks

Revoked-principal races for each Project write, plus the defaults/move and
rename/move snapshot cases, on the SQLite and PostgreSQL legs. One control
keeps an intact administrator able to write. One PostgreSQL case requires a
membership write to finish when the pool holds a single connection. Locked
refusals cover a Project or parent whose Workspace changed after the pre-write
check, a Project deleted before the locked re-read, a blank or undelegable
membership principal, a child that became a root before move or delete, and a
SQLite resource identity that already belongs to another Workspace.
