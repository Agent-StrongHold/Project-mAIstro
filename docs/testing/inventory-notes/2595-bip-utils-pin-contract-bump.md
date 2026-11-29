---
inventory-delta:
  tests/: +0
---

# #2595 bip-utils 2.12.2 -> 2.13.0: pin-contract moves with the lock

Dependabot bumped `uv.lock` only; the Conductor identity wheel contract asserts
its own copy of the pin in six places and the two image gates (Gate C's
in-build smoke at `packages/hive-conductor/Dockerfile:222` and security.yml's
`containers` job, which failed at "Build hive-conductor image") break on the
mismatch. Per the precedent recorded in `issue-348-lock-enforced-images.md`,
the ARG, the workflow assertions, `backend/requirements.txt`, and the
support-matrix doc move together.

One existing test's expectation was updated, no tests added or removed:
`tests/test_hive_conductor_image_split.py::test_the_build_smoke_still_pins_the_contract_version_and_identity`
now expects `ARG BIP_UTILS_VERSION=2.13.0` — the test exists precisely to
force this drift to be resolved consciously. Suite counts are unchanged.

Local proof (CI's exact shapes, Docker `hive-conductor:pr-2595-local` built
from this branch): pybuild smoke passes for both `INSTALL_OBSERVABILITY` 0/1;
security.yml identity probe prints `identity=operational python=3.13.18
bip-utils=2.13.0 coincurve=21.0.0 pynacl=1.6.2`; `uv export --locked
--package hive-conductor` + `check-image-lock-reconciliation.py` with CI's
member list: OK, 74 distributions exactly the locked set; trivy 0.73.0
(HIGH,CRITICAL, --ignore-unfixed, .trivyignore.yaml) exit 0; grype
--fail-on high --only-fixed exit 0. Remaining `2.12.2` strings in the tree
are historical repair notes and `test_check_image_lock_reconciliation.py`'s
synthetic fixture data (paired with a fictional `auditable==1.2.3`), not
contracts.
