---
inventory-delta:
  packages/maistro-core/tests: +1
---
# #2315 — round 3: deep-review resolution, the flag_response park proven forced

No new wiring. The deep-review blocker ("flag_response invoked on the
chat/tool path — UNVERIFIED, needs a policy decision") is resolved by
turning the round-2 park rationale into demonstrated evidence:

`test_flagged_tool_result_is_contained_not_warned_and_shown`
(`packages/maistro-core/tests/test_security_unenforced_park_2315.py`)
runs ONE Warden-flagged tool result through both contracts on the same
fixture: the shipped `Sentinel.process_output` containment refuses the
content outright (`blocked=True`, empty sanitized text) even for the soft
tier (`WardenVerdict.blocked=False`, what heuristic/semantic/LLM layers
produce), while `build_flagged_response` returns the same content plus its
warning banner ("still visible, not blocked"), with the detection layer
resolved via the existing `Sentinel._detection_layer` mapping. The two
disclosure outcomes are mutually exclusive for one event, so wiring
`flag_response` onto the tool_result path necessarily replaces containment
with disclosure. Mutation-verified: flipping the Sentinel threshold to a
warn-class tier (`... and warden_verdict.blocked`) fails this test — the
park can only be closed by that Sentinel policy-threshold decision, which
belongs to the security-policy owner, exactly as the disposition records.
