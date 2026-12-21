---
inventory-delta:
  packages/maistro-turing/tests: +39
---
# 2948-autonomy-controls

Issue #2948 slice `turing-activation-budget-sandbox-controls`: explicit operator
activation, budget, sandbox and reversibility envelope for Turing's autonomous
layer. Added `packages/maistro-turing/tests/test_autonomy_controls.py` (+39
tests, 0 removed) plus `packages/maistro-turing/src/maistro_turing/controls.py`
and `uninstall()` on `TuringSelfEditInstall`:

- **Activation** — `activate()` refuses blank operator/reason and naive or
  inverted timestamps; `covers()` boundary semantics (start inclusive, expiry
  instant closed, no-expiry never expires); the cycle refuses an expired
  activation with nothing charged or journaled, and the producer body never
  ran.
- **Budget** — negative bounds refused, zero bounds a valid fail-closed
  posture; ledger charges counted, refused charges spend nothing;
  `BudgetExhaustedError` names `producer-runs` / `memory-writes` / `deadline`
  (deadline instant closed); naive charge timestamps refused.
- **Sandbox** — unknown producer names refused at construction; empty
  allowlist admits nothing; `SandboxedProvider` clamps `None` and
  above-ceiling `max_tokens` to the ceiling and refuses non-positive
  requests, proven against a recording provider seam.
- **Budgeted memory seam** — writes under the bound delegate and charge; a
  write at the bound is refused *before* delegation (wrapped store receives
  nothing); reads delegate uncharged.
- **Cycle composition** — refusal ordering (activation → sandbox → budget)
  with each earlier refusal leaving zero charges; happy path journals
  activation id/producer/timestamp/output; declined producers charged and
  journaled; budget exhaustion stops further runs; end-to-end BlogProducer
  run through both seams (provider call clamped 2000 → 512, memory write
  charged, journal entry recorded); zero memory-write budget fails loudly
  mid-flight with nothing stored.
- **Journal** — capacity validated; bounded trimming oldest-first (#859).
- **Reversibility** — `uninstall()` requires operator facts; restores the
  base envelope on the *same* gate instance (identity asserted, no second
  gate); expanded prompt section refused while base section still passes;
  operator-granted binding closed post-uninstall; Persona stays
  confirmation-gated (never an envelope domain in any tier); uninstall record
  carries who/why/when; policy-level idempotence.
