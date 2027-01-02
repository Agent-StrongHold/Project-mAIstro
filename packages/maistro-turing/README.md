# maistro-turing

Autonoetic self-model extensions for the Maistro platform — the Turing agent runtime.

Where `maistro-core` provides the product-agnostic runtime (memory, routing, security), this
package adds the layer that gives an agent a model *of itself*: mood, personality, drives, and
the proactive producers that act on them without being prompted.

## Install

```bash
pip install maistro-turing            # pulls maistro-core
pip install -e packages/maistro-turing[dev]
```

Requires Python 3.11+.

## Layout

| Path | What |
|------|------|
| `bridge.py` | Adapters onto `maistro-core` memory and security |
| `self_model/` | Autonoetic identity — the agent's model of itself |
| `runtime/`, `runtime.py` | Actor, chat, and configuration |
| `producers/`, `producers.py` | Proactive producers: blog, reflection, curiosity, emotion |
| `cognition/` | Cognitive stages |
| `memory/` | Turing-specific memory extensions over core scopes |
| `providers/` | Model/provider adapters |
| `protocols.py` | Abstract interfaces for DI, mirroring `maistro.protocols` |
| `tiers.py`, `types.py` | Tier definitions and shared dataclasses |
| `tools/`, `schema/` | Tool surface and schemas |

`backend/` holds the Turing app service that consumes this library; it is not part of the
distributed wheel (`[tool.hatch.build.targets.wheel]` ships `src/maistro_turing` only). The
Astro `frontend/` was removed under the v1 cut list (D1/#289) — it had no tests and no CI job.

### Backend activation and service identity (#858)

The backend ships **no built-in service key**. It refuses to start unless an
explicitly governed service identity is configured, and `/health/ready`
reports unavailability when one is absent:

```bash
export TURING_SERVICE_KEY=$(python -m backend.provision)
# local dev: generate a unique key and store it in a 0600 dotenv file
python -m backend.provision --env-file .env.turing
```

The `turing-internal` identity is registered in the canonical `maistro.auth`
scope model — exactly the Turing-internal scopes (`turing:chat`,
`turing:vault_read`, `turing:vault_write`), pinned at startup to the route
allowlist, so configuration drift fails startup instead of widening the
identity. Rotation/revocation is an env or secret-file
(`TURING_SERVICE_KEY_FILE`) change plus a restart — never a source or image
change.

### Autonomous-layer controls envelope (#27)

The proactive layer (`maistro_turing.controls`) runs only under an explicit,
recorded operator activation — who, why, when, and optionally until when;
an expired or absent activation admits nothing. What runs inside it is
bounded: a per-activation budget (producer runs, episodic memory writes,
wall-clock deadline) charged before each action and refused at the bound, and
a sandbox (closed producer vocabulary plus a model output-token ceiling
enforced at the provider seam). It is reversible: the self-edit expansion
uninstalls back to the base envelope on the same gate instance, autonomy
stops deterministically when the activation ends, and every admitted run
lands in a bounded audit journal. Nothing here reopens the #54 dormancy seam
or introduces a second runtime, store, or credential.

## Tests

```bash
PYTHONPATH=packages/maistro-core/src:packages/maistro-turing/src \
  pytest packages/maistro-turing/tests -q
```

Status: implementation in progress. CI type-checks this package's `src/` in
`lint-and-type-check`; the `ci.yml` pytest matrix does not yet run its suite.

## License

Apache-2.0 — see [LICENSE](LICENSE).
