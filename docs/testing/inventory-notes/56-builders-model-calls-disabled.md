---
inventory-delta:
  packages/maistro-core/tests: +5
---

# Builders direct model calls stay disabled (#56)

`packages/maistro-core/tests` gains five tests. One pins that the shipped
TUI source constructs no `ResponsesAPICallable` or `LiteLLMCallable`. One
drives chat submit and checks the turn starts without a thinking line. One
checks a failed Run whose error names #3385 is shown as the disable message.
`test_builders_model_calls_disabled.py` adds a TurnRunner refusal that never
constructs the gateway callable, and a canonical turn that fails the Run
without a model POST.

No tests were removed and no skips were added.
