---
inventory-delta:
  packages/maistro-server/tests: +17
---
# cursor-workspace-profile-api-8551-1e36

Profile read and update in `tests/api/test_profile_api.py` (+12): an absent
profile reads empty and stores nothing; put, patch, and delete round-trip;
profiles stay scoped to the caller; anonymous and blank principals are
refused; persist failure is 503; a newer schema refuses to load; an
unconfigured door reloads from disk; unreadable stores and bad records
refuse; a failed update or delete keeps the previous record; a read-back
mismatch is 503; and the production `/v1/profile` mount.
