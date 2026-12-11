# Container Resource Containment

This is the security containment policy for the supported Docker/Podman Compose
profiles. It is a final host boundary, not a replacement for bounded request
bodies, graph fan-out, queue admission, or subprocess budgets in the runtime.
Those correctness controls must still reject or shed work before a container
reaches its ceiling.

## Effective Compose controls

The profiles use service-level Compose keys because the documented deployment
mode is ordinary Docker Compose or Podman Compose:

| Control | Compose key | Policy |
|---|---|---|
| Resident memory | `mem_limit` | finite service-specific ceiling; never omitted or `unlimited` |
| Swap-inclusive memory | `memswap_limit` | equal to `mem_limit`, so swap cannot extend the ceiling |
| Process tree | `pids_limit` | finite service-specific ceiling |
| CPU quota | `cpus` | positive finite quota, chosen by service role |

`deploy.resources.limits` is intentionally not used. It is a Swarm deployment
configuration and is not an enforceable limit when an operator runs the
repository's documented `docker compose ... up` or `podman compose ... up`
commands. `scripts/check-compose-resources.py` validates every shipped
Compose profile, supported overlay, and the Phoenix add-on; CI fails if a
service is missing a key, outside the safety range, or uses the ineffective
Swarm-only shape.

The production reference profile (`deploy/docker-compose.prod.yml`) uses these
ceilings:

| Role | Memory | PIDs | CPU quota |
|---|---:|---:|---:|
| nginx load balancer | 256 MiB | 128 | 0.5 CPU |
| API replica | 2 GiB | 512 | 2 CPUs |
| Hive Conductor | 2 GiB | 512 | 2 CPUs |
| PostgreSQL primary or replica | 2 GiB | 512 | 2 CPUs |
| Redis | 512 MiB | 256 | 0.5 CPU |

The default full stack uses the same role policy. The engine and Conductor
ceilings include room for legitimate Python worker, browser, and image/text
composition subprocesses while bounding the entire container process tree.
They are not a promise that an arbitrary workload fits; operators should size
the host and tune runtime admission below these ceilings.

## OOM and recovery semantics

A memory-limit breach is expected to kill the offending container process. The
Compose `restart: unless-stopped` policy then recreates long-running services;
it does not make the request or in-flight graph work succeed. The load balancer
removes an API replica when its readiness check fails, while `/health/live`
becomes available again only after the replacement process starts. PostgreSQL
and Redis recovery must be checked with their health checks before API traffic
is considered ready.

After pressure, operators should inspect the evidence before increasing a
limit:

```bash
docker inspect -f '{{.State.OOMKilled}} {{.RestartCount}}' <container>
docker compose -f deploy/docker-compose.prod.yml ps
docker compose -f deploy/docker-compose.prod.yml logs --tail=200 <service>
```

A PID ceiling can similarly terminate a process that cannot fork. This is a
contained service failure, not a host-wide recovery guarantee. The health and
restart behavior above is why health checks must remain attached to every
long-running profile service.

## Unsafe and tuning profiles

No supported production profile exposes an override that removes or makes
these controls effectively unbounded. A local operator may create an explicit
source-only development override for debugging, but that is outside the
installer and production support contract and must not be used to certify a
release. Performance tuning changes host size, concurrency admission, worker
counts, and service-specific values within the checked safety ranges; it does
not remove the containment ceiling.

The release soak does not treat a green idle health check as pressure evidence.
`scripts/soak-compose-pressure.py` is the executable pressure case: it reads a
service's ceiling from a shipped profile (failing closed when the profile is
out of policy), replays it verbatim onto the real Docker/Podman daemon,
drives memory pressure until the cgroup kills the container, verifies the
restart policy recreates it, drives PID fan-out until the fork budget is
exhausted, and records `OOMKilled`/restart evidence, the contained spawn
count, and host liveness as JSON (`--output`). The RC soak for #860 runs it
against the release candidate stack and keeps the JSON artifact with the
release evidence.

The same record carries the other two layers of the resource floors (#75), so
the evidence says what the stack *enforces*, not only what the Compose text
says. Beside the replayed deployment `ceiling`, `resource_floors.application`
and `resource_floors.admission` hold the engine's request-body, rate-limit,
circuit-breaker, and active-root-Run ceilings, resolved from the same
service's `environment` through the engine's own `Settings` defaults and
startup validation (`SECURITY.md`, *Configurable limits and their enforced
floors*). A policy knob the profile leaves unset is the shipped default. A
profile whose environment would be refused at startup — a value below a
declared floor without `ALLOW_UNSAFE_RESOURCE_OVERRIDES=true`, or an incoherent
one in any mode — fails the driver closed before any pressure run. A knob
written as a `${...}` reference, a bare host pass-through, or read from
`env_file` cannot be resolved from the profile and is refused for the same
reason the gate refuses an interpolated `mem_limit`: the driver will not
 certify a value it cannot read.

## References

- `deploy/docker-compose.prod.yml` - production reference topology
- `docker-compose.yml` - default full stack
- `scripts/check-compose-resources.py` - rendered-profile policy gate
- `scripts/soak-compose-pressure.py` - executable memory/PID pressure case for the release soak (#860); its evidence JSON records the deployment ceiling beside the application and admission floors (#75)
- [security floors in SECURITY.md](../../SECURITY.md#configurable-limits-and-their-enforced-floors) - defaults, enforced minima, and the one explicit unsafe override
- [deployment topology](deployment-topology.md)
- [sizing guidance](sizing.md)
