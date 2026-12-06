---
inventory-delta:
  tests/: +0
---

# #2700 bip-utils 2.13.0 -> 2.14.1: pin-contract moves with the lock

Dependabot bumped `uv.lock` only; the Conductor identity wheel contract asserts
its own copy of the pin in six places, and seven CI gates failed on the
mismatch — all at the same single point: the in-build smoke at
`packages/hive-conductor/Dockerfile:222` (`assert m.version('bip-utils') ==
'2.13.0'` against a lock that now installs 2.14.1). docker-build,
hive-conductor-e2e, hive-conductor-compose-durability, hive-conductor-e2e-ui,
Gate C — canonical clean install, and security.yml's `containers` job
(Container scan + SBOM + cosign) all fail while building that image;
integration-scope then fails closed because its required producers concluded
failure. Per the precedent recorded in `2595-bip-utils-pin-contract-bump.md`,
the ARG, the workflow assertions, `backend/requirements.txt`, and the
support-matrix doc move together.

One existing test's expectation was updated, no tests added or removed:
`tests/test_hive_conductor_image_split.py::test_the_build_smoke_still_pins_the_contract_version_and_identity`
now expects `ARG BIP_UTILS_VERSION=2.14.1` — the test exists precisely to
force this drift to be resolved consciously. Suite counts are unchanged.

`coincurve==21.0.0` and `pynacl==1.6.2` stay: the lock gates
`coincurve-fork` behind a `python_full_version >= '3.14'` marker, so the
shipped CPython 3.13.18 image still resolves `coincurve` 21.0.0 (2.14.1's
dropped `ecdsa` dependency and added `cryptography` dependency are not part of
the asserted contract).

Local proof (this branch, `uv sync --locked --extra dev` environment):
`importlib.metadata` reports `bip-utils=2.14.1 coincurve=21.0.0 pynacl=1.6.2`;
the Dockerfile:222 identity shape minus the CPython 3.13.18 assertion passes
(`ConductorSeed.generate()` -> `did:key:z` -> `zero()`); the
`packages/maistro-core/tests/identity` suite passes against bip-utils 2.14.1;
`tests/test_hive_conductor_image_split.py` passes with the updated ARG
expectation; `uv export --locked --package hive-conductor --no-dev
--no-emit-workspace` carries `bip-utils==2.14.1` for the shipped-set
reconciliation gate.
