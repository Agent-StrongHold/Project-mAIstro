# maistro-rsi

Recursive self-improvement on the agent's own codebase: agents that branch,
patch, and benchmark candidate changes inside isolated microVM sandboxes
(`MicroVmSandbox` protocol), then promote only governed winners.

Wires together the monorepo's sandbox execution environment, the
`maistro-evolve` fitness machinery, and `maistro-bootstrap` builders.
Part of the maistro-engine monorepo and released in lockstep with the root
`VERSION` file (ADR-073126-c4e1).

## Deferred activation

RSI remains an M5 deferred feature, not a production release capability. Docker
and image probes do not activate it. Supported Conductor starts and review
approvals require an operator-recorded activation contract; unattended execution
also requires ADR-093 Tier 2 or better. Local CLI/wrapper invocations are explicit
operator tooling, not evidence of production containment or a supported bypass.
See the [activation contract and 20-child reconciliation](../../docs/planning/rsi-activation-contract.md)
for entry paths, restart/cancellation/report-trust decisions, and re-enable gaps.
Missing, unavailable, stale, malformed, or candidate-mismatched required quarantine
evidence refuses shipping; generated reports must not claim gates that did not run.

## Development

```bash
uv sync --locked
uv run pytest packages/maistro-rsi/tests
```
