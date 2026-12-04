---
inventory-delta:
  tests/: +12
---
# #75: release soak evidence carries every resource floor

`tests/test_soak_compose_pressure.py` gains twelve cases for the half of
`scripts/soak-compose-pressure.py` that records what the stack *enforces*
rather than only what the Compose text says.

#75 asks that the effective admission, application and deployment resource
floors be observable in release evidence. The deployment ceiling was already
there (`ceiling`, replayed onto the daemon). The application floors and the
admission ceilings were not: `SECURITY.md` even still said the supported
Compose profiles "do not set them yet (#862)" and listed six governed floors
when `quality/security-resource-floors.json` declares eight.

The driver now resolves `resource_floors.application` and
`resource_floors.admission` from the same service `environment` a booting
container would read — the shipped `Settings` default when a knob is unset,
the profile's value when it is set — and runs the result through
`validate_resource_policy`, the startup check itself. The new tests pin:

- the shipped `docker-compose.yml` engine service sets no policy knob, so the
  stack runs the independently declared floors (`quality/security-resource-floors.json`
  is the oracle, not the implementation constants — the #321 rule);
- a tightened service environment (lower rate limit, lower Workspace ceiling,
  opt-in system ceiling) is reflected verbatim, from both the list and the
  mapping forms of `environment`, and unrelated variables are ignored;
- a weakening environment (`RATE_LIMIT_PER_MINUTE=6000`) is refused with the
  startup message naming the knob and `ALLOW_UNSAFE_RESOURCE_OVERRIDES`, and
  the override licenses it — but never an incoherent value (`0`, `nan`, a
  non-positive system ceiling) in any mode;
- a knob the driver cannot read from the profile is refused rather than
  guessed: a bare host pass-through, a `${...}` interpolation, a non-numeric
  value, a non-Compose `environment` shape, or any `env_file`;
- `main` writes `resource_floors` beside `ceiling` into the `--output` record,
  and a profile that would run below a floor exits `1` *before any
  `docker run`* — the fail-closed path never launches a pressure run against a
  stack it would be certifying.

The fail-closed test was shown to depend on the real validator: replacing
`validate_resource_policy` with an identity function makes the driver accept
`RATE_LIMIT_PER_MINUTE=6000`, which is the regression the test names. The
live pressure phases remain daemon-free here and are executed by the
`soak-pressure` workflow against a real daemon (#860).
