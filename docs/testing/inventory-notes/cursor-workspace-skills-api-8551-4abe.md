---
inventory-delta:
  packages/maistro-server/tests: +12
---
# cursor-workspace-skills-api-8551-4abe

Skill record reads and writes in `tests/api/test_skills_api.py` (+12): create,
list, update, toggle, and delete; unsafe create and update refusals; stored
and ad-hoc scans; forge; reload from the same file; a non-admin write refusal;
persist-failure rollback; a missing skill and an absent principal; an
unreadable store; the production `/v1/skills` mount; malformed store rows and
a clean ad-hoc scan; and a write with no store path.
