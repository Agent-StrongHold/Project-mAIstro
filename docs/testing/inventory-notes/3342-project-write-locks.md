---
inventory-delta:
  packages/maistro-core/tests: +22
---
# 3342-project-write-locks

Revoked-principal races for each Project write, plus the defaults/move and
rename/move snapshot cases, on the SQLite and PostgreSQL legs. One control
keeps an intact administrator able to write.
