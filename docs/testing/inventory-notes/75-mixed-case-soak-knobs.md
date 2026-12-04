---
inventory-delta:
  tests/: +1
---
# 75-mixed-case-soak-knobs

`tests/test_soak_compose_pressure.py` gains one case: the floor resolver
normalizes knob names to upper case, because `Settings` resolves its
environment case-insensitively (pydantic-settings defaults to
`case_sensitive=False`), so a Compose profile declaring
`Rate_Limit_Per_Minute=6000` or `Allow_Unsafe_Resource_Overrides=true` in
mixed case certifies exactly what a booting container would read.

Without the normalization this was a silent mis-certification, not a refusal:
the resolver treated a mixed-case knob as absent and reported the shipped
defaults (`rate_limit_per_minute=60`, `unsafe_overrides_enabled=False`) for a
profile the engine would actually boot at 6000 with unsafe overrides on.
The test pins both directions — mixed-case tightening and mixed-case override
licensing are honored, and the same knob in canonical case still fails closed —
and was shown to depend on the fix: with `.upper()` removed the resolver
silently ignored both mixed-case knobs, which is the regression the test names.
